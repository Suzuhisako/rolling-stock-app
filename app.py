import base64
import json
import os
import re
from datetime import date, datetime, timezone, timedelta
from typing import Any, Literal
import io
from PIL import Image
from flask import Flask, jsonify, redirect, render_template, request, url_for
from google.cloud import firestore
from pydantic import BaseModel, Field
import vertexai
from vertexai import agent_engines
from dotenv import load_dotenv
from google.genai import types
import threading
import smtplib
from email.message import EmailMessage


load_dotenv()

app = Flask(__name__)

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "commanding-fact-481507-n7")
DATABASE_ID = os.environ.get("FIRESTORE_DATABASE", "(default)")
COLLECTION_NAME = os.environ.get("INVENTORY_COLLECTION", "rolling_stock")

AGENT_ENGINE_LOCATION = os.environ.get("AGENT_ENGINE_LOCATION", "us-central1")
AGENT_ENGINE_RESOURCE = os.environ.get("AGENT_ENGINE_RESOURCE", "").strip()

_db: firestore.Client | None = None
_remote_agent: Any = None


_db = None
_db_lock = threading.Lock()


def get_db():
    global _db
    if _db is None:
        with _db_lock:
            if _db is None:
                _db = firestore.Client()
    return _db


def get_remote_agent() -> Any:
    """Vertex AI Agent Engine のリモートエージェントを取得します。"""
    global _remote_agent
    if _remote_agent is None:
        if not AGENT_ENGINE_RESOURCE:
            raise RuntimeError("環境変数 AGENT_ENGINE_RESOURCE が設定されていません。")
        vertexai.init(project=PROJECT_ID, location=AGENT_ENGINE_LOCATION)
        _remote_agent = agent_engines.get(AGENT_ENGINE_RESOURCE)
    return _remote_agent


class StockExtraction(BaseModel):
    item_name: str = Field(
        description="備蓄品・食品の名称（例：アルファ米 五目ごはん、保存水 2L）"
    )
    expiration_date: str | None = Field(
        default=None,
        description="食べ切る目安日・賞味期限・消費期限（YYYY-MM-DD形式。不明ならnull）",
    )
    quantity: int = Field(default=1, ge=1, description="数量（明記されていなければ1）")
    category: Literal["食料", "水・飲料", "生活用品", "その他"] = Field(
        default="食料", description="備蓄カテゴリ"
    )


def normalize_date_str(raw_date: str | None) -> str:
    if not raw_date:
        return ""
    cleaned = raw_date.strip().replace(".", "-").replace("/", "-")
    for fmt in ("%Y-%m-%d", "%Y-%m"):
        try:
            dt = datetime.strptime(cleaned, fmt)
            if fmt == "%Y-%m":
                return dt.strftime("%Y-%m-01")
            return dt.strftime("%Y-%m-%d")
        except ValueError:
            continue
    return raw_date


JST = timezone(timedelta(hours=9))

def calc_days_left(expiration_date_str: str | None) -> int | None:
    if not expiration_date_str:
        return None
    try:
        exp_date = datetime.strptime(expiration_date_str.strip()[:10], "%Y-%m-%d").date()
        today_jst = datetime.now(JST).date()
        return (exp_date - today_jst).days
    except ValueError:
        return None
    
def shrink_image_bytes(raw_bytes: bytes, max_side: int = 1600, quality: int = 88) -> bytes:
    with Image.open(io.BytesIO(raw_bytes)) as img:
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side))
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=quality, optimize=True)
        return out.getvalue()

def _extract_json_from_text(text: str) -> dict[str, Any]:
    """エージェント応答から JSON オブジェクトを抽出します。"""
    fenced = re.search(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    candidate = fenced.group(1).strip() if fenced else text.strip()

    if not candidate.startswith("{"):
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start != -1 and end != -1 and end > start:
            candidate = candidate[start : end + 1]

    parsed = json.loads(candidate)
    if not isinstance(parsed, dict):
        raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed

def _query_agent_text(prompt_text: str, user_id: str = "stock-app") -> str:
    """Agent Engine にプロンプトを送り、テキスト応答を結合して返します。"""
    remote_agent = get_remote_agent()
    session = remote_agent.create_session(user_id=user_id) # type: ignore[attr-defined]
    session_id = session["id"] if isinstance(session, dict) else session.id

    chunks: list[str] = []
    event_count = 0

    for event in remote_agent.stream_query(
        user_id=user_id,
        session_id=session_id,
        message=prompt_text,
    ): # type: ignore[attr-defined]
        event_count += 1
        print("RAW_EVENT:", repr(event))

        # 辞書またはオブジェクトから content / parts を安全に取得
        content = (
            event.get("content")
            if isinstance(event, dict)
            else getattr(event, "content", None)
        )
        parts = (
            content.get("parts")
            if isinstance(content, dict)
            else getattr(content, "parts", None)
        )
        if parts:
            for part in parts:
                text = (
                    part.get("text")
                    if isinstance(part, dict)
                    else getattr(part, "text", None)
                )
                if text:
                    chunks.append(text)

    #print("STREAM_EVENT_COUNT:", event_count)
    joined = "\n".join(chunks).strip()
    print("AGENT_JOINED_TEXT:", repr(joined))
    return joined


def _query_agent_multimodal(
    prompt_text: str,
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
    user_id: str = "stock-app",
) -> str:
    agent = get_remote_agent()
    session = agent.create_session(user_id=user_id)  # type: ignore[attr-defined]
    session_id = session["id"] if isinstance(session, dict) else session.id

    b64_data = base64.b64encode(image_bytes).decode("utf-8")

    message_payload = {
        "role": "user",
        "parts": [
            {
                "inline_data": {
                    "mime_type": mime_type or "image/jpeg",
                    "data": b64_data,
                }
            },
            {
                "text": prompt_text,
            },
        ],
    }

   
    chunks = []
    event_count = 0  

    if os.getenv("DEBUG_IMAGE_LOGS") == "1":
        print("IMG_BYTES_LEN:", len(image_bytes), "B64_HEAD:", b64_data[:24])    

    for event in agent.stream_query(  # type: ignore[attr-defined]
        user_id=user_id,
        session_id=session_id,
        message=message_payload,
    ):
        event_count += 1
        content_out = event.get("content") if isinstance(event, dict) else getattr(event, "content", None)
        parts_out = (
            content_out.get("parts", [])
            if isinstance(content_out, dict)
            else getattr(content_out, "parts", []) or []
        )
        for part in parts_out:
            text = part.get("text") if isinstance(part, dict) else getattr(part, "text", None)
            if text:
                chunks.append(text)

    #print("STREAM_EVENT_COUNT:", event_count)
    return "".join(chunks)


@app.route("/")
def index():
    docs = get_db().collection(COLLECTION_NAME).stream()
    items = []
    for doc in docs:
        data = doc.to_dict() or {}
        exp_str = data.get("expiration_date", "")
        items.append(
            {
                "id": doc.id,
                "item_name": data.get("item_name", ""),
                "expiration_date": exp_str,
                "quantity": int(data.get("quantity", 1)),
                "category": data.get("category", "食料"),
                "days_left": calc_days_left(exp_str),
            }
        )

    # 期限が近い順（日付なしは後ろ）に並べ替え
    sorted_items = sorted(
        items,
        key=lambda x: (x["expiration_date"] == "", x["expiration_date"]),
    )
    return render_template("index.html", items=sorted_items)


@app.route("/api/analyze", methods=["POST"])
def analyze_image():
    if "image" not in request.files:
        return jsonify({"error": "画像が選択されていません"}), 400

    file = request.files["image"]
    image_bytes = file.read()

    prompt_text = """
    あなたは防災備蓄品の在庫管理アシスタントです。
    画像から備蓄品の情報を読み取り、余計な説明や前置きを省いて JSON のみで返してください。

    読み取りルール:
    - item_name: パッケージ記載の商品名（例: スパゲッティ、携帯おにぎり鮭）
    - expiration_date: 「賞味期限」「消費期限」「期限」などの日付表記を探してください。2031.11 や 2029.4.23 のようなドット区切り・スラッシュ区切り・年月のみ（YYYY.MM / YYYY-MM）の表記も見逃さず、YYYY-MM-DD または YYYY-MM 形式で返してください。どうしても見つからない場合のみ null にしてください。
    - quantity: 数量（明記がなければ 1）
    - category: 「食料」「水・飲料」「生活用品」「その他」のいずれか
    """

    shrunk_bytes = shrink_image_bytes(image_bytes)
    reply_text = _query_agent_multimodal(
        prompt_text=prompt_text,
        image_bytes=shrunk_bytes,
    )

    if not reply_text:
        raise ValueError("Agent Engine returned an empty text response.")

    try:
        data = _extract_json_from_text(reply_text)

        parsed = StockExtraction.model_validate(data)
        return jsonify(
            {
                "item_name": parsed.item_name,
                "expiration_date": normalize_date_str(parsed.expiration_date),
                "quantity": parsed.quantity,
                "category": parsed.category,
            }
        )
    except Exception as e:
        import traceback

        print("ANALYZE_ERROR:", repr(e))
        traceback.print_exc()
        return jsonify({"error": f"AI読み取りに失敗しました: {e}"}), 500    


@app.route("/items", methods=["POST"])
def add_item():
    item_name = (request.form.get("item_name") or "").strip()
    expiration_date = (request.form.get("expiration_date") or "").strip()
    category = (request.form.get("category") or "食料").strip()
    try:
        quantity = max(1, int(request.form.get("quantity", 1)))
    except ValueError:
        quantity = 1

    if item_name:
        get_db().collection(COLLECTION_NAME).add(
            {
                "item_name": item_name,
                "expiration_date": normalize_date_str(expiration_date),
                "quantity": quantity,
                "category": category,
                "created_at": firestore.SERVER_TIMESTAMP,
            }
        )

    return redirect(url_for("index"))


@app.route("/items/<item_id>/decrement", methods=["POST"])
def decrement_item(item_id: str):
    doc_ref = get_db().collection(COLLECTION_NAME).document(item_id)
    snap = doc_ref.get()
    if snap.exists:
        current_qty = int((snap.to_dict() or {}).get("quantity", 1))
        if current_qty - 1 <= 0:
            doc_ref.delete()
        else:
            doc_ref.update({"quantity": firestore.Increment(-1)})
    return redirect(url_for("index"))


def _send_expiry_email(subject: str, body: str) -> None:
    sender = os.environ["GMAIL_SENDER"]
    password = os.environ["GMAIL_APP_PASSWORD"]
    recipient = os.environ["ALERT_RECIPIENT"]

    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content(body)

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(sender, password)
        smtp.send_message(msg)


@app.post("/jobs/expiry-check")
def job_expiry_check():
    expected_token = os.environ.get("CRON_SECRET", "")
    provided_token = request.headers.get("X-Cron-Secret", "")
    if not expected_token or provided_token != expected_token:
        return jsonify({"error": "unauthorized"}), 401

    milestone_days = {14, 7, 3, 1}
    expired_lines = []
    soon_lines = []

    docs = get_db().collection(COLLECTION_NAME).stream()
    for doc in docs:
        data = doc.to_dict() or {}
        qty = int(data.get("quantity", 1))
        if qty <= 0:
            continue

        exp_str = data.get("expiration_date", "")
        days = calc_days_left(exp_str)
        if days is None:
            continue

        name = data.get("item_name", "") or "名称未設定"
        if days <= 0:
            label = "本日期限" if days == 0 else f"{abs(days)}日超過"
            expired_lines.append(f"・{name}（残り {qty}／{label}・期限 {exp_str}）")
        elif days in milestone_days:
            soon_lines.append(f"・{name}（残り {qty}／あと {days} 日・期限 {exp_str}）")

    if not expired_lines and not soon_lines:
        return jsonify({"sent": False, "reason": "no_milestone_items"}), 200

    lines = ["防災備蓄ストックの期限通知です。", ""]
    if expired_lines:
        lines.append(f"【期限当日・期限切れ（{len(expired_lines)}件）】")
        lines.extend(expired_lines)
        lines.append("")
    if soon_lines:
        lines.append(f"【期限間近：14日・7日・3日・1日前（{len(soon_lines)}件）】")
        lines.extend(soon_lines)
        lines.append("")
    lines.append("確認画面: https://rolling-stock-app-1040851497776.asia-northeast1.run.app")

    subject = f"【備蓄期限アラート】期限切れ・当日{len(expired_lines)}件／期限間近{len(soon_lines)}件"
    _send_expiry_email(subject, "\n".join(lines))
    return jsonify({"sent": True, "expired": len(expired_lines), "soon": len(soon_lines)}), 200

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)