# 防災備蓄ストック管理（Rolling Stock App）

非常食や飲料水、防災用品の「ローリングストック（日常的に消費しながら買い足す備蓄管理）」を無理なく続けるための、スマートフォン向け在庫・賞味期限管理 Web アプリケーションです。

## 主な機能

* **スマホで「撮るだけ」簡単登録（Gemini マルチモーダル AI）**
  * 「📷 カメラで撮影」「🖼️ 写真から選ぶ」からパッケージ画像を送ると、**Gemini 2.5 Flash** が商品名・数量・カテゴリ・賞味期限を自動抽出して入力フォームへ反映します。
  * ドット区切り（例：`2031.11`）や年月のみの表記も自動で日付形式に正規化されます。
* **4つのカテゴリ別在庫管理**
  * **食料** / **水・飲料** / **生活用品** / **その他** の4カテゴリで備蓄品を整理し、消費・補充時の数量更新もワンタップで行えます。
* **必要な節目だけに届く Gmail アラート**
  * 毎朝 9:00（JST）の定期チェックにより、残り **14日・7日・3日・1日**（および期限当日・期限切れ）の節目を迎えた品目があるときだけ Gmail で通知します。

## システム構成・使用技術

| 役割 | 技術・サービス |
| :--- | :--- |
| **AI / 画像解析** | Gemini API（`gemini-2.5-flash`） |
| **バックエンド** | Python / Flask / Gunicorn |
| **ホスティング** | Google Cloud Run（`asia-northeast1`） |
| **データベース** | Google Cloud Firestore |
| **定期実行 / 通知** | Google Cloud Scheduler（`Asia/Tokyo`） / Gmail SMTP |
| **セキュリティ・認証** | Identity-Aware Proxy（IAP・カスタム OAuth） / OIDC トークン認証 |

## ディレクトリ構成

```text
rolling-stock-app/
├── main.py              # Flask アプリ本体（UI・Firestore連携・Gemini画像解析・通知エンドポイント）
├── requirements.txt     # Python 依存パッケージ一覧
├── Dockerfile           # Cloud Run デプロイ用コンテナ定義
└── README.md            # 本ドキュメント

```
## 環境変数
## 本番環境（Google Cloud Run）では、以下の環境変数を設定して動作します。

 - GOOGLE_CLOUD_PROJECT：Google Cloud プロジェクト ID

 - GOOGLE_CLOUD_LOCATION：Vertex AI / Gemini のリージョン（例：us-central1 または asia-northeast1）

 - FIRESTORE_DATABASE：Firestore データベース名（デフォルト：(default)）

 - INVENTORY_COLLECTION：在庫データを保存するコレクション名（デフォルト：rolling_stock）

 - GMAIL_USER / GMAIL_APP_PASSWORD / ALERT_TO_EMAIL：賞味期限アラート送信用の Gmail 設定（Secret Manager / 環境変数で管理）

セットアップ（ローカル実行）
仮想環境の作成と依存パッケージのインストール

PowerShell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
アプリの起動

PowerShell
python main.py
ブラウザで http://localhost:8080 にアクセスして動作確認を行います。


---

GitHub のリポジトリページで `README.md` を開き、右上の鉛筆アイコン（Edit this file）から内容を

##  ライセンス 

- **このプロジェクトはオープンソースであり、MITライセンスの下で公開されています。**
