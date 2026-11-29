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
