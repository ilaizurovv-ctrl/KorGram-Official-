from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qsl
from urllib.request import Request, urlopen

from fastapi import Depends, FastAPI, Header, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, create_engine, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./korgram.db")
MINI_APP_URL = os.getenv("TELEGRAM_MINI_APP_URL", "https://korgram-nft-api.onrender.com/miniapp/")
MENU_BUTTON_TEXT = os.getenv("TELEGRAM_MENU_BUTTON_TEXT", "Открыть KorGram")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, pool_pre_ping=True, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Player(Base):
    __tablename__ = "players"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    first_name: Mapped[str] = mapped_column(String(128), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class NFTAsset(Base):
    __tablename__ = "nft_assets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    collection: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(120))
    rarity: Mapped[str] = mapped_column(String(32))
    metadata_uri: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="inventory", index=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=True)


class UpgradeAttempt(Base):
    __tablename__ = "upgrade_attempts"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    source_asset_id: Mapped[int] = mapped_column(ForeignKey("nft_assets.id"))
    target_rarity: Mapped[str] = mapped_column(String(32))
    chance_bps: Mapped[int] = mapped_column(Integer)
    outcome: Mapped[str] = mapped_column(String(16))
    idempotency_key: Mapped[str] = mapped_column(String(96), unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PaymentRecord(Base):
    __tablename__ = "payment_records"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    player_id: Mapped[int] = mapped_column(ForeignKey("players.id"), index=True)
    telegram_payment_charge_id: Mapped[str] = mapped_column(String(160), unique=True)
    invoice_payload: Mapped[str] = mapped_column(String(200), unique=True)
    currency: Mapped[str] = mapped_column(String(8))
    total_amount: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="received")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


def configure_telegram_menu_button() -> None:
    if not BOT_TOKEN:
        print("Telegram Mini App menu button skipped: TELEGRAM_BOT_TOKEN is not configured")
        return

    api_url = f"https://api.telegram.org/bot{BOT_TOKEN}/"
    payload = json.dumps({
        "menu_button": {
            "type": "web_app",
            "text": MENU_BUTTON_TEXT,
            "web_app": {"url": MINI_APP_URL},
        }
    }).encode("utf-8")
    request = Request(
        api_url + "setChatMenuButton",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=15) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not result.get("ok") or result.get("result") is not True:
            print("Telegram Mini App menu button setup failed: Telegram API returned an unsuccessful response")
            return

        verify_request = Request(api_url + "getChatMenuButton", method="GET")
        with urlopen(verify_request, timeout=15) as response:
            verification = json.loads(response.read().decode("utf-8"))
        button = verification.get("result", {})
        if (
            verification.get("ok")
            and button.get("type") == "web_app"
            and button.get("text") == MENU_BUTTON_TEXT
            and button.get("web_app", {}).get("url") == MINI_APP_URL
        ):
            print("Telegram Mini App menu button configured and verified")
        else:
            print("Telegram Mini App menu button setup returned success but verification did not match")
    except Exception as exc:
        # Never log the request URL: it contains the bot token.
        # Telegram's HTTP error body contains a safe diagnostic description, not the bot token.
        from urllib.error import HTTPError
        if isinstance(exc, HTTPError):
            try:
                error_body = json.loads(exc.read().decode("utf-8"))
                description = str(error_body.get("description", "no description"))[:300]
            except Exception:
                description = "unreadable Telegram error response"
            print(f"Telegram Mini App menu button setup failed: HTTP {exc.code}: {description}")
        else:
            print(f"Telegram Mini App menu button setup failed: {type(exc).__name__}: {str(exc)[:200]}")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def validate_telegram_init_data(raw: str, max_age_seconds: int = 86400) -> dict:
    if not BOT_TOKEN:
        raise HTTPException(status_code=503, detail="Telegram authentication is not configured")
    if not raw or len(raw) > 16_384:
        raise HTTPException(status_code=401, detail="Missing or invalid Telegram init data")

    try:
        pairs = parse_qsl(raw, keep_blank_values=True, strict_parsing=True)
    except ValueError:
        raise HTTPException(status_code=401, detail="Malformed Telegram init data")
    data = dict(pairs)
    if len(data) != len(pairs) or "hash" not in data:
        raise HTTPException(status_code=401, detail="Malformed Telegram init data")

    received_hash = data.pop("hash")
    check_string = "\n".join(f"{key}={value}" for key, value in sorted(data.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calculated_hash = hmac.new(secret_key, check_string.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calculated_hash, received_hash):
        raise HTTPException(status_code=401, detail="Telegram signature check failed")

    try:
        auth_date = int(data["auth_date"])
        telegram_user = json.loads(data["user"])
        telegram_id = int(telegram_user["id"])
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        raise HTTPException(status_code=401, detail="Telegram user data is incomplete")

    now = int(time.time())
    if auth_date > now + 60 or now - auth_date > max_age_seconds:
        raise HTTPException(status_code=401, detail="Telegram init data has expired")
    return {"id": telegram_id, "username": telegram_user.get("username"), "first_name": telegram_user.get("first_name", "")}


def current_player(
    x_telegram_init_data: str | None = Header(default=None, alias="X-Telegram-Init-Data"),
    db: Session = Depends(get_db),
) -> Player:
    if not x_telegram_init_data:
        raise HTTPException(status_code=401, detail="Open this app inside Telegram")
    identity = validate_telegram_init_data(x_telegram_init_data)
    player = db.scalar(select(Player).where(Player.telegram_id == identity["id"]))
    if player is None:
        player = Player(telegram_id=identity["id"], username=identity["username"], first_name=identity["first_name"])
        db.add(player)
        db.commit()
        db.refresh(player)
    else:
        player.username = identity["username"]
        player.first_name = identity["first_name"]
        db.commit()
    return player


app = FastAPI(title="KorGram API", version="0.1.0", docs_url="/api/docs")
allowed_origins = [x.strip() for x in os.getenv("CORS_ORIGINS", "").split(",") if x.strip()]
if allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Content-Type", "X-Telegram-Init-Data"],
    )


@app.on_event("startup")
def startup() -> None:
    Base.metadata.create_all(bind=engine)
    configure_telegram_menu_button()


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "korgram-api", "gameplay_enabled": False}


@app.get("/api/me")
def me(player: Player = Depends(current_player)):
    return {"id": player.telegram_id, "username": player.username, "first_name": player.first_name}


@app.get("/api/inventory")
def inventory(player: Player = Depends(current_player), db: Session = Depends(get_db)):
    assets = db.scalars(
        select(NFTAsset).where(NFTAsset.owner_id == player.id, NFTAsset.status == "inventory")
    ).all()
    return {"items": [
        {"id": item.id, "collection": item.collection, "name": item.name, "rarity": item.rarity, "demo": item.is_demo}
        for item in assets
    ]}


@app.get("/api/upgrade/status")
def upgrade_status():
    return {
        "enabled": False,
        "message": "Игровые операции пока отключены. Никакие NFT или Stars не списываются.",
    }


class UpgradeRequest(BaseModel):
    source_asset_id: int
    target_rarity: str
    idempotency_key: str


@app.post("/api/upgrade/attempt", status_code=status.HTTP_503_SERVICE_UNAVAILABLE)
def upgrade_attempt(payload: UpgradeRequest, player: Player = Depends(current_player)):
    # Deliberately fail closed until the rules, custody model, and legal review are complete.
    raise HTTPException(
        status_code=503,
        detail="Upgrade is in preview mode. Live attempts are disabled.",
    )


# The API can serve the Mini App from the same origin when deployed from the repository root.
miniapp_dir = Path(__file__).resolve().parents[2] / "miniapp"
if miniapp_dir.is_dir():
    app.mount("/miniapp", StaticFiles(directory=str(miniapp_dir), html=True), name="miniapp")
