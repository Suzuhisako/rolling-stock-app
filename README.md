# ローリングストック管理アプリ (PWA)

家庭内の非常食・日用品・防災備蓄品を「ローリングストック（日常使いしながら買い足す備蓄法）」で無理なく管理する Web アプリケーションです。賞味期限・消費期限の可視化、**期限・在庫不足を知らせる通知アラート**、在庫数の増減管理、AI による商品・レシート読み取りを通じて、期限切れや買い忘れを防ぎます。

---

## 主な機能 (Features)

* **通知アラート機能（賞味期限・在庫不足アラート）**
  * 賞味期限・消費期限が近づいているアイテムや期限切れアイテムを自動検知し、画面上のアラートバナー／通知で優先表示して消費・入れ替え（ローリング）を促します。
  * 基準数量を下回った在庫不足アイテムもアラートで可視化し、買い足しリストへの反映や補充漏れ防止に役立ちます。
* **備蓄在庫・賞味期限の一元管理**
  * 品名・カテゴリ・数量・保管場所・賞味期限（消費期限）を登録し、期限順・カテゴリ別で一覧管理できます。
  * 日常消費や補充にあわせてワンクリックで在庫数量を更新できます。
* **AI 商品・レシート読み取り登録 (Gemini Multimodal)**
  * 商品パッケージや購入レシートの画像から品名・数量・期限情報を自動抽出し、手入力の手間を削減します。
* **カテゴリ別フィルタ・キーワード検索**
  * 食料品・飲料水・衛生用品・防災グッズなどのカテゴリ絞り込みやキーワード検索で、家庭内のストック状況を素早く把握できます。

---

## システム構成 (Architecture)

* **Backend:** Python / Flask (`app.py`)
* **Frontend:** HTML / Tailwind CSS / Vanilla JavaScript (`templates/index.html`)
* **AI Model:** Google Gemini API (`google-genai`)
* **Database:** Google Cloud Firestore (`rolling_stock` コレクション)
* **Hosting & Security:** Google Cloud Run (`asia-northeast1`) + Identity-Aware Proxy (IAP) による認証保護

---

## Firestore データ構造 (`rolling_stock` コレクション)

| フィールド名 | 型 | 説明 |
| :--- | :--- | :--- |
| `name` | `string` | 品名・商品名 |
| `category` | `string` | カテゴリ（飲料水・主食・副菜・衛生用品・防災用品など） |
| `quantity` | `number` | 現在の在庫数量 |
| `min_quantity` | `number` | 補充アラート基準数量（任意） |
| `unit` | `string` | 単位（本・缶・個・袋など） |
| `expiry_date` | `string` | 賞味期限・消費期限 (`YYYY-MM-DD`) |
| `location` | `string` | 保管場所（キッチン・パントリー・防災リュックなど） |
| `updated_at` | `timestamp` | 最終更新日時 (`SERVER_TIMESTAMP`) |

> **メンテナンスノート:** 旧バージョンの `stock_items` コレクションが Firestore 上に残存している場合は、現行の `rolling_stock` コレクションへの移行・整合性確認後に整理します。

---

## ローカル実行・デプロイ手順

### 1. ローカル開発環境での起動

```bash
pip install -r requirements.txt
python app.py

```
##  ライセンス 

- **このプロジェクトはオープンソースであり、MITライセンスの下で公開されています。**
