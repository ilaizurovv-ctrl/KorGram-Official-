# KorGram API (preview)

FastAPI backend for the KorGram Telegram Mini App.

## Local run

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set TELEGRAM_BOT_TOKEN in your local environment.
uvicorn app.main:app --reload
```

API health: `/api/health`  
OpenAPI docs: `/api/docs`  
Mini App (same origin): `/miniapp/`

## Security

- Every account/inventory request requires the raw `Telegram.WebApp.initData` in `X-Telegram-Init-Data`.
- The backend verifies Telegram's HMAC signature and rejects stale init data.
- Never trust `initDataUnsafe` or a Telegram user ID supplied by the browser.
- Database tables are prepared for players, NFT inventory, upgrade attempts, and payment records.
- Live Upgrade attempts deliberately return HTTP 503. No NFT is locked, burned, transferred, or awarded.
- Stars payment processing and NFT custody are not active in this preview.

## Before production

Configure a bot token and PostgreSQL; add rate limiting, audit logs, migrations, monitoring, webhook/payment handlers, and a reviewed NFT custody/transfer integration. Do not enable chance-based NFT wagering until legal review for every target jurisdiction and published game rules are complete.
