from datetime import datetime
import os
from typing import Any, Literal

from google.adk.agents import LlmAgent
from google.cloud import firestore
import vertexai
from vertexai import agent_engines
from vertexai.agent_engines import AdkApp

PROJECT_ID = os.environ.get("GOOGLE_CLOUD_PROJECT", "commanding-fact-481507-n7")
DATABASE_ID = os.environ.get("FIRESTORE_DATABASE", "(default)")
COLLECTION_NAME = os.environ.get("INVENTORY_COLLECTION", "rolling_stock")

VALID_CATEGORIES = Literal["食料", "水", "生活用品", "その他"]

_db_client: firestore.Client | None = None

vertexai.init(
    project=os.environ.get("GOOGLE_CLOUD_PROJECT", "commanding-fact-481507-n7"),
    location=os.environ.get("GOOGLE_CLOUD_LOCATION", "us-central1"),
    staging_bucket=os.environ.get(
        "STAGING_BUCKET",
        "gs://rolling-stock-agent-staging-1040851497776t",
    ),
)

def _get_db() -> firestore.Client:
    """Firestore クライアントを遅延初期化します。"""
    global _db_client
    if _db_client is None:
        _db_client = firestore.Client(project=PROJECT_ID, database=DATABASE_ID)
    return _db_client


def _normalize_date_str(raw_date: str | None) -> str:
    """日付文字列を YYYY-MM-DD 形式に整えます。"""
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
    return raw_date.strip()


def _normalize_category(raw_category: str | None) -> str:
    """カテゴリを app.py と同じ 4 区分に整えます。"""
    if raw_category in ("食料", "水", "生活用品", "その他"):
        return raw_category
    return "食料"


def list_rolling_stock(limit: int = 100) -> dict[str, Any]:
    """Firestore の備蓄品一覧を取得します。"""
    docs = _get_db().collection(COLLECTION_NAME).limit(limit).stream()
    items: list[dict[str, Any]] = []
    for doc in docs:
        data = doc.to_dict() or {}
        items.append(
            {
                "id": doc.id,
                "item_name": data.get("item_name", ""),
                "expiration_date": data.get("expiration_date", ""),
                "quantity": int(data.get("quantity", 1)),
                "category": data.get("category", "食料"),
            }
        )
    return {"count": len(items), "items": items}


def adjust_rolling_stock(item_name: str, delta: int = -1) -> dict[str, Any]:
    """指定した item_name の備蓄品数量を delta（例: -1 や +1）だけ増減します。"""
    target_name = item_name.strip()
    if not target_name:
        return {"ok": False, "error": "item_name が指定されていません。"}

    db = _get_db()
    docs = list(
        db.collection(COLLECTION_NAME)
        .where("item_name", "==", target_name)
        .limit(1)
        .stream()
    )

    if not docs:
        return {"ok": False, "error": f"備蓄品 '{target_name}' が見つかりませんでした。"}

    doc_snap = docs[0]
    data = doc_snap.to_dict() or {}
    current_qty = int(data.get("quantity", 1))
    new_qty = current_qty + int(delta)

    if new_qty <= 0:
        doc_snap.reference.delete()
        return {
            "ok": True,
            "action": "deleted",
            "id": doc_snap.id,
            "item_name": target_name,
            "previous_quantity": current_qty,
            "new_quantity": 0,
        }

    doc_snap.reference.update({"quantity": new_qty})
    return {
        "ok": True,
        "action": "updated",
        "id": doc_snap.id,
        "item_name": target_name,
        "previous_quantity": current_qty,
        "new_quantity": new_qty,
    }


def upsert_rolling_stock(
    item_name: str,
    quantity: int = 1,
    expiration_date: str = "",
    category: str = "食料",
) -> dict[str, Any]:
    """備蓄品（item_name, expiration_date, quantity, category）を登録または更新します。"""
    clean_name = item_name.strip()
    if not clean_name:
        return {"ok": False, "error": "item_name が指定されていません。"}

    payload = {
        "item_name": clean_name,
        "expiration_date": _normalize_date_str(expiration_date),
        "quantity": max(1, int(quantity)),
        "category": _normalize_category(category),
    }

    db = _get_db()
    docs = list(
        db.collection(COLLECTION_NAME)
        .where("item_name", "==", clean_name)
        .limit(1)
        .stream()
    )

    if docs:
        doc_ref = docs[0].reference
        doc_ref.update(payload)
        return {"ok": True, "action": "updated", "id": doc_ref.id, "item": payload}

    payload["created_at"] = firestore.SERVER_TIMESTAMP
    _, doc_ref = db.collection(COLLECTION_NAME).add(payload)
    return {"ok": True, "action": "created", "id": doc_ref.id, "item": payload}


root_agent = LlmAgent(
    name="rolling_stock_agent",
    model="gemini-3.5-flash-lite",
    description="防災備蓄品（item_name, expiration_date, quantity, category）の照会・数量増減・登録・画像読み取りを支援するエージェント",
    instruction=(
        "あなたは防災備蓄品の在庫管理を支援するアシスタントです。"
        "Firestore コレクションの項目は item_name, expiration_date（YYYY-MM-DD形式、不明時は空文字）, "
        "quantity（整数）, category（食料 / 水 / 生活用品 / その他）を使います。\n"
        "- 在庫一覧や期限の確認を求められたら list_rolling_stock を使ってください。\n"
        "- 数量の増減や消費（例：1つ使った、-1、追加した）を求められたら adjust_rolling_stock を使ってください。\n"
        "- 品目の追加や更新を求められたら upsert_rolling_stock を使ってください。\n"
        "- 画像や Base64 データから読み取りを求められた場合は、item_name, expiration_date, quantity, category "
        "を読み取り、指示された形式（JSON 指定があれば JSON のみ）で分かりやすく返してください。\n"
        "Package stamps often appear as 賞味期限2031.11 or 2029.4.23 (dot/slash/year-month formats), and to extract the date rather than returning "" whenever a date stamp is visible"
    ),
    tools=[list_rolling_stock, adjust_rolling_stock, upsert_rolling_stock],
)
