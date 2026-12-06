import base64
import io
import json
import os
import re
from collections import defaultdict
import threading
from datetime import datetime, timedelta, timezone
#from email.message import EmailMessage
from typing import Any, Literal
import requests
import vertexai
from dotenv import load_dotenv
from flask import Flask, jsonify, redirect, render_template, request, url_for, Response
from google.cloud import firestore
from pydantic import BaseModel, Field
from PIL import Image
from vertexai import agent_engines
import urllib.parse

load_dotenv()

app = Flask(__name__)

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "commanding-fact-481507-n7")
DATABASE_ID = os.environ.get("FIRESTORE_DATABASE", "(default)")
COLLECTION_NAME = os.environ.get("INVENTORY_COLLECTION", "rolling_stock")

AGENT_ENGINE_LOCATION = os.environ.get("AGENT_ENGINE_LOCATION", "us-central1")
AGENT_ENGINE_RESOURCE = os.environ.get("AGENT_ENGINE_RESOURCE", "").strip()

DEFAULT_OWNER_EMAIL = (
    os.environ.get("ALERT_RECIPIENT") or "tabei_h@jcom.home.ne.jp"
).strip().lower()

_db: firestore.Client | None = None
_db_lock = threading.Lock()
_remote_agent: Any = None

PWA_SW_SCRIPT = """
<script>
  if ("serviceWorker" in navigator) {
    window.addEventListener("load", () => {
      navigator.serviceWorker.register("/static/sw.js").catch((err) => {
        console.error("Service Worker registration failed:", err);
      });
    });
  }
</script>
"""

_MANIFEST_JSON = json.dumps(
    {
        "name": "防災備蓄ストック管理",
        "short_name": "備蓄管理",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "background_color": "#ffffff",
        "theme_color": "#2e7d32",
        "icons": [
            {
                "src": "/static/icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "/static/icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
        ],
    },
    ensure_ascii=False,
)

PWA_HEAD_TAGS = f"""
<link rel="manifest" href="data:application/manifest+json;charset=utf-8,{urllib.parse.quote(_MANIFEST_JSON)}">
<meta name="theme-color" content="#2e7d32">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="備蓄管理">
<link rel="apple-touch-icon" href="/static/icon-192.png">
"""


def get_db() -> firestore.Client:
    global _db
    if _db is None:
        with _db_lock:
            if _db is None:
                _db = firestore.Client(project=PROJECT_ID, database=DATABASE_ID)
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


def get_current_user_email() -> str:
    """IAP ヘッダーからログイン中のユーザーメールアドレスを取得します。"""
    raw_header = request.headers.get("X-Goog-Authenticated-User-Email", "").strip()
    if ":" in raw_header:
        email_part = raw_header.split(":", 1)[1].strip().lower()
        if email_part:
            return email_part
    if raw_header:
        return raw_header.lower()
    return DEFAULT_OWNER_EMAIL


def _item_belongs_to_user(data: dict[str, Any], user_email: str) -> bool:
    """ドキュメントが対象ユーザーのものかを判定します（既存データはデフォルト所有者に帰属）。"""
    owner = (data.get("owner_email") or "").strip().lower()
    if owner:
        return owner == user_email
    return user_email == DEFAULT_OWNER_EMAIL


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
    session = remote_agent.create_session(user_id=user_id)  # type: ignore[attr-defined]
    session_id = session["id"] if isinstance(session, dict) else session.id

    chunks: list[str] = []
    for event in remote_agent.stream_query(  # type: ignore[attr-defined]
        user_id=user_id,
        session_id=session_id,
        message=prompt_text,
    ):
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

    return "\n".join(chunks).strip()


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

    chunks: list[str] = []
    if os.getenv("DEBUG_IMAGE_LOGS") == "1":
        print("IMG_BYTES_LEN:", len(image_bytes), "B64_HEAD:", b64_data[:24])

    for event in agent.stream_query(  # type: ignore[attr-defined]
        user_id=user_id,
        session_id=session_id,
        message=message_payload,
    ):
        content_out = (
            event.get("content")
            if isinstance(event, dict)
            else getattr(event, "content", None)
        )
        parts_out = (
            content_out.get("parts", [])
            if isinstance(content_out, dict)
            else getattr(content_out, "parts", []) or []
        )
        for part in parts_out:
            text = (
                part.get("text")
                if isinstance(part, dict)
                else getattr(part, "text", None)
            )
            if text:
                chunks.append(text)

    return "".join(chunks)


@app.after_request
def inject_pwa_assets(response):
    """HTML レスポンスに PWA マニフェストと Service Worker 登録を自動挿入します。"""
    if (
        response.content_type
        and "text/html" in response.content_type
        and response.status_code == 200
    ):
        html = response.get_data(as_text=True)
        modified = False
        if 'rel="manifest"' not in html and "</head>" in html:
            html = html.replace("</head>", f"{PWA_HEAD_TAGS}\n</head>", 1)
            modified = True
        if "/static/sw.js" not in html and "</body>" in html:
            html = html.replace("</body>", f"{PWA_SW_SCRIPT}\n</body>", 1)
            modified = True
        if modified:
            response.set_data(html)
    return response


@app.route("/")
def index():
    current_user = get_current_user_email()
    docs = get_db().collection(COLLECTION_NAME).stream()
    items = []
    for doc in docs:
        data = doc.to_dict() or {}
        if not _item_belongs_to_user(data, current_user):
            continue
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

    sorted_items = sorted(
        items,
        key=lambda x: (x["expiration_date"] == "", x["expiration_date"]),
    )
    return render_template("index.html", items=sorted_items, current_user=current_user)


@app.route("/api/analyze", methods=["POST"])
def analyze_image():
    if "image" not in request.files:
        return jsonify({"error": "画像が選択されていません"}), 400

    current_user = get_current_user_email()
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
        user_id=current_user,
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
    current_user = get_current_user_email()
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
                "owner_email": current_user,
                "created_at": firestore.SERVER_TIMESTAMP,
            }
        )

    return redirect(url_for("index"))


@app.route("/items/<item_id>/decrement", methods=["POST"])
def decrement_item(item_id: str):
    current_user = get_current_user_email()
    doc_ref = get_db().collection(COLLECTION_NAME).document(item_id)
    snap = doc_ref.get()
    if snap.exists:
        data = snap.to_dict() or {}
        if not _item_belongs_to_user(data, current_user):
            return jsonify({"error": "forbidden"}), 403
        current_qty = int(data.get("quantity", 1))
        if current_qty - 1 <= 0:
            doc_ref.delete()
        else:
            doc_ref.update({"quantity": firestore.Increment(-1)})
    return redirect(url_for("index"))



LINE_PUSH_URL = "https://api.line.me/v2/bot/message/push"

def _get_line_headers() -> dict:
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN is not set")
    return {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }

def _owner_to_line_user_id(owner_email: str) -> str:
    """Map owner_email (or fallback) to a LINE userId (U...)."""
    normalized = (owner_email or "").strip().lower()
    my_id = os.environ.get("LINE_USER_ID_ME", "").strip()
    daughter_id = os.environ.get("LINE_USER_ID_DAUGHTER", "").strip()

    my_email = os.environ.get("OWNER_EMAIL_ME", DEFAULT_OWNER_EMAIL).strip().lower()
    daughter_email = os.environ.get("OWNER_EMAIL_DAUGHTER", "").strip().lower()

    if my_email and normalized == my_email:
        return my_id
    if daughter_email and normalized == daughter_email:
        return daughter_id

    # Fallback to primary owner's LINE userId if unmapped
    return my_id or daughter_id


def _send_line_push(line_user_id: str, text: str) -> None:
    """Send a push message to a single LINE userId (U...)."""
    token = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN", "").strip()
    if not token:
        raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN is not set")
    if not line_user_id or not text:
        return

    payload = {
        "to": line_user_id,
        "messages": [
            {
                "type": "text",
                "text": text[:4900],
            }
        ],
    }
    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {token}",
    }
    resp = requests.post(LINE_PUSH_URL, headers=headers, json=payload, timeout=15)
    resp.raise_for_status()


@app.post("/jobs/expiry-check")
def job_expiry_check():
    expected_token = os.environ.get("CRON_SECRET", "")
    provided_token = request.headers.get("X-Cron-Secret", "")
    if not expected_token or provided_token != expected_token:
        return jsonify({"error": "unauthorized"}), 401

    milestone_days = {14, 7, 3, 1}
    grouped_expired: dict[str, list[str]] = {}
    grouped_soon: dict[str, list[str]] = {}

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

        owner = (data.get("owner_email") or DEFAULT_OWNER_EMAIL).strip().lower()
        name = data.get("item_name", "") or "名称未設定"

        if days <= 0:
            label = "本日期限" if days == 0 else f"{abs(days)}日超過"
            grouped_expired.setdefault(owner, []).append(
                f"・{name}（残り {qty}／{label}・期限 {exp_str}）"
            )
        elif days in milestone_days:
            grouped_soon.setdefault(owner, []).append(
                f"・{name}（残り {qty}／あと {days} 日・期限 {exp_str}）"
            )

    all_owners = sorted(set(grouped_expired.keys()) | set(grouped_soon.keys()))
    if not all_owners:
        return jsonify({"sent": False, "reason": "no_milestone_items"}), 200

    sent_count = 0

    for owner in all_owners:
        expired_lines = grouped_expired.get(owner, [])
        soon_lines = grouped_soon.get(owner, [])

        subject = (
            f"【備蓄期限アラート】期限切れ・当日{len(expired_lines)}件／期限間近{len(soon_lines)}件"
        )
        lines = [
            subject,
            "",
            "防災備蓄ストックの期限通知です。",
            "",
        ]
        if expired_lines:
            lines.append(f"【期限当日・期限切れ（{len(expired_lines)}件）】")
            lines.extend(expired_lines)
            lines.append("")
        if soon_lines:
            lines.append(f"【期限間近：14日・7日・3日・1日前（{len(soon_lines)}件）】")
            lines.extend(soon_lines)
            lines.append("")
        lines.append("確認画面: https://rolling-stock-app-1040851497776.asia-northeast1.run.app")

        line_user_id = _owner_to_line_user_id(owner)
        if not line_user_id:
            print(f"[expiry-check] skipped unmapped owner: {owner}", flush=True)
            continue

        _send_line_push(line_user_id, "\n".join(lines))
        sent_count += 1

    return jsonify({"sent": True, "recipients_notified": sent_count}), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)
