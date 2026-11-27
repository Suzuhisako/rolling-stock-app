# 防災備蓄ストック管理 (Rolling Stock App)

A mobile-friendly disaster preparedness and household rolling-stock inventory web application built with **Flask**, **Gemini Multimodal AI**, **Cloud Firestore**, **Google Cloud Run**, **Identity-Aware Proxy (IAP)**, and **Cloud Scheduler**.

## Overview

Managing emergency food, drinking water, and daily supplies often fails because expiration dates are buried in pantries or forgotten until it is too late. **Rolling Stock App** lets users snap or upload a photo of a product package on their phone, automatically extracts item details with Gemini AI, tracks stock quantities in Firestore, and sends automated Gmail reminders on key expiration milestones.

## Key Features

- **Multimodal Photo Extraction (`/api/analyze`):** Captures photos via mobile camera or photo library and uses Gemini multimodal AI to extract:
  - `item_name` (product name from packaging)
  - `expiration_date` (normalized to `YYYY-MM-DD` or `YYYY-MM`)
  - `quantity` (defaults to `1` if unspecified)
  - `category` (`食料`, `水・飲料`, `生活用品`, `その他`)
- **Mobile-First Inventory Management:** Large, touch-friendly entry buttons, quick stock adjustments, and clear expiration tracking.
- **Smart Milestone Email Alerts (`/jobs/expiry-check`):** Automated daily checks via Cloud Scheduler (`09:00 JST`) that send Gmail notifications only when items reach **14, 7, 3, or 1 days** before expiration (plus expired/due-today items), preventing daily alert fatigue.
- **Dual-Layer Security:**
  - **Identity-Aware Proxy (IAP) with Custom OAuth** protects interactive web access so only authorized Google accounts can view or edit household inventory.
  - **OIDC Service Account Token + `X-Cron-Secret` Header** authenticates automated Cloud Scheduler runs securely without exposing public endpoints.

## Architecture

```text
[Mobile Browser (Authorized User)]
        │  (Google Sign-In via IAP / Custom OAuth)
        ▼
[Cloud Run: Flask Web App (asia-northeast1)]
   ├── POST /api/analyze ──► [Gemini Multimodal API] (Image → JSON extraction)
   ├── POST /items       ──► [Cloud Firestore]       (Inventory persistence)
   └── POST /jobs/expiry-check ──► [Gmail SMTP]      (14 / 7 / 3 / 1-day alerts)
        ▲
        │  (OIDC Token + X-Cron-Secret, Daily 09:00 JST)
[Cloud Scheduler: rolling-stock-expiry-daily]

Tech StackBackend: Python, Flask, GunicornAI / ML: Google GenAI SDK (google-genai) / Gemini Multimodal APIDatabase: Google Cloud FirestoreHosting & Automation: Google Cloud Run, Google Cloud SchedulerSecurity: Google Cloud Identity-Aware Proxy (IAP), IAM Service Accounts, OIDC TokensNotifications: Gmail SMTP (App Password)Environment Variables (Cloud Run)Configure the following environment variables on the Cloud Run service:VariableDescriptionGMAIL_SENDERGmail address used to send expiry alertsGMAIL_APP_PASSWORD16-character Google App PasswordALERT_RECIPIENTDestination email address for notificationsCRON_SECRETShared secret validated against the X-Cron-Secret headerDeployment & OperationsDeploy to Cloud RunBashgcloud run deploy rolling-stock-app \
  --source . \
  --region=asia-northeast1
Trigger Manual Expiry CheckBashgcloud scheduler jobs run rolling-stock-expiry-daily \
  --location=asia-northeast1
