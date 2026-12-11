from __future__ import annotations

import logging
import os
import random
from datetime import datetime, timezone

from telegram import BotCommand, InlineKeyboardButton, InlineKeyboardMarkup, LabeledPrice, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, PreCheckoutQueryHandler, filters

from sqlalchemy import BigInteger, DateTime, Integer, String, create_engine, select
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("korgram-bot")

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./korgram-bot-demo.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace("postgresql://", "postgresql+psycopg://", 1)

engine = create_engine(
    DATABASE_URL,
    pool_pre_ping=True,
    connect_args={"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {},
)
Session = sessionmaker(bind=engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Player(Base):
    __tablename__ = "bot_demo_players"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True, index=True)
    username: Mapped[str | None] = mapped_column(String(64), nullable=True)
    balance: Mapped[int] = mapped_column(Integer, default=1000)


class Item(Base):
    __tablename__ = "bot_demo_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    player_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(80))
    rarity: Mapped[str] = mapped_column(String(24))
    value: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(16), default="inventory")


class GameLog(Base):
    __tablename__ = "bot_demo_history"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    player_id: Mapped[int] = mapped_column(Integer, index=True)
    action: Mapped[str] = mapped_column(String(24))
    details: Mapped[str] = mapped_column(String(240))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(timezone.utc))


Base.metadata.create_all(engine)

CASE_PRICE = 100
# Disabled by default; enable only with a Telegram TEST bot/token.
ENABLE_STARS_TEST = os.getenv("ENABLE_STARS_TEST", "false").lower() == "true"
STARS_TEST_AMOUNT = 1  # XTR; test invoice only, grants no game credits.
ITEMS = [
    ("Common Sticker", "Обычный", 35, 55),
    ("Rare Gift", "Редкий", 75, 28),
    ("Epic Collectible", "Эпический", 180, 13),
    ("Legendary Trophy", "Легендарный", 500, 4),
]
RARITY_ORDER = ["Обычный", "Редкий", "Эпический", "Легендарный"]


def get_player(tg_user):
    with Session.begin() as db:
        player = db.scalar(select(Player).where(Player.telegram_id == tg_user.id))
        if player is None:
            player = Player(telegram_id=tg_user.id, username=tg_user.username, balance=1000)
            db.add(player)
            db.flush()
        return player.id


def home_keyboard():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🎁 Открыть кейс — 100 demo-очков", callback_data="case")],
        [InlineKeyboardButton("⬆️ Апгрейд", callback_data="upgrade")],
        [InlineKeyboardButton("🎒 Инвентарь", callback_data="inventory"),
         InlineKeyboardButton("💰 Баланс", callback_data="balance")],
        [InlineKeyboardButton("⭐ Проверить оплату Stars (тест)", callback_data="stars_test")],
    ])


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    get_player(update.effective_user)
    await update.message.reply_text(
        "🎰 KorGram — тестовый игровой режим.\n"
        "На счёте 1 000 виртуальных demo-очков. Это не Stars, не деньги и не выводимый баланс.\n"
        "Платежи и реальные NFT пока отключены. Тестовый счёт Stars доступен только при отдельном включении.",
        reply_markup=home_keyboard(),
    )


async def balance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pid = get_player(update.effective_user)
    with Session() as db:
        player = db.get(Player, pid)
        value = player.balance
    await update.message.reply_text(f"💰 Баланс: {value} demo-очков", reply_markup=home_keyboard())


async def inventory(update: Update, context: ContextTypes.DEFAULT_TYPE):
    pid = get_player(update.effective_user)
    with Session() as db:
        items = db.scalars(select(Item).where(Item.player_id == pid, Item.state == "inventory").order_by(Item.id.desc())).all()
        lines = [f"• {x.name} — {x.rarity} ({x.value} demo)" for x in items]
    await update.message.reply_text("🎒 Инвентарь:\n" + ("\n".join(lines) if lines else "Пока пусто."), reply_markup=home_keyboard())



async def buy_stars_test(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Send a one-Star test invoice; deliberately grants no game credits."""
    if not ENABLE_STARS_TEST:
        await update.effective_message.reply_text("Тестовые платежи Stars сейчас выключены.")
        return
    await context.bot.send_invoice(
        chat_id=update.effective_chat.id,
        title="KorGram — проверка Stars",
        description="Тестовый платёж для проверки выставления счёта и подтверждения. Игровые очки не начисляются.",
        payload=f"korgram-stars-test:{update.effective_user.id}",
        provider_token="",
        currency="XTR",
        prices=[LabeledPrice("Тестовый платёж", STARS_TEST_AMOUNT)],
    )


async def precheckout(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.pre_checkout_query
    expected = f"korgram-stars-test:{query.from_user.id}"
    if not ENABLE_STARS_TEST or query.invoice_payload != expected or query.currency != "XTR" or query.total_amount != STARS_TEST_AMOUNT:
        await query.answer(ok=False, error_message="Счёт недействителен. Запроси новый тестовый счёт у бота.")
        return
    await query.answer(ok=True)


async def successful_payment(update: Update, context: ContextTypes.DEFAULT_TYPE):
    payment = update.effective_message.successful_payment
    log.info("Stars test payment confirmed: user_id=%s currency=%s amount=%s",
             update.effective_user.id, payment.currency, payment.total_amount)
    await update.effective_message.reply_text(
        "✅ Telegram подтвердил тестовый платёж Stars.\n"
        "Игровые очки не начислены, кейсы за этот платёж не открываются."
    )


async def buttons(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    pid = get_player(query.from_user)

    if query.data == "balance":
        with Session() as db:
            player = db.get(Player, pid)
            message = f"💰 Баланс: {player.balance} demo-очков"
    elif query.data == "inventory":
        with Session() as db:
            items = db.scalars(select(Item).where(Item.player_id == pid, Item.state == "inventory").order_by(Item.id.desc())).all()
            message = "🎒 Инвентарь:\n" + ("\n".join(f"• {x.name} — {x.rarity} ({x.value} demo)" for x in items) if items else "Пока пусто.")
    elif query.data == "stars_test":
        if not ENABLE_STARS_TEST:
            message = "Тестовая оплата Stars выключена."
        else:
            await query.edit_message_text("Отправляю тестовый счёт Stars…")
            await buy_stars_test(update, context)
            return
    elif query.data == "case":
        with Session.begin() as db:
            player = db.scalar(select(Player).where(Player.id == pid))
            if player.balance < CASE_PRICE:
                message = "Недостаточно demo-очков для кейса."
            else:
                player.balance -= CASE_PRICE
                name, rarity, value, weight = random.choices(ITEMS, weights=[x[3] for x in ITEMS], k=1)[0]
                db.add(Item(player_id=pid, name=name, rarity=rarity, value=value))
                db.add(GameLog(player_id=pid, action="case", details=f"{name}; cost={CASE_PRICE}; value={value}"))
                message = f"🎉 Выпало: {name}\nРедкость: {rarity}\nDemo-ценность: {value}\nСписано: {CASE_PRICE} demo-очков"
    elif query.data == "upgrade":
        with Session() as db:
            items = db.scalars(select(Item).where(Item.player_id == pid, Item.state == "inventory").order_by(Item.id.asc())).all()
            if not items:
                message = "Для апгрейда сначала открой кейс."
            else:
                item = items[0]
                idx = RARITY_ORDER.index(item.rarity)
                if idx >= len(RARITY_ORDER) - 1:
                    message = f"{item.name} уже максимальной редкости."
                else:
                    next_rarity = RARITY_ORDER[idx + 1]
                    chance = 35
                    message = f"Пробуем улучшить {item.name} → {next_rarity}.\nШанс: {chance}%\n"
                    context.user_data["upgrade_item_id"] = item.id
                    await query.edit_message_text(message, reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("Подтвердить апгрейд", callback_data="upgrade_confirm")],
                        [InlineKeyboardButton("Отмена", callback_data="menu")],
                    ]))
                    return
    elif query.data == "upgrade_confirm":
        item_id = context.user_data.pop("upgrade_item_id", None)
        with Session.begin() as db:
            item = db.scalar(select(Item).where(Item.id == item_id, Item.player_id == pid, Item.state == "inventory")) if item_id else None
            if item is None:
                message = "Предмет не найден. Открой инвентарь и попробуй снова."
            else:
                idx = RARITY_ORDER.index(item.rarity)
                if idx >= len(RARITY_ORDER) - 1:
                    message = "У предмета уже максимальная редкость."
                elif random.random() < 0.35:
                    old = item.rarity
                    item.rarity = RARITY_ORDER[idx + 1]
                    item.value *= 2
                    db.add(GameLog(player_id=pid, action="upgrade_win", details=f"{item.name}: {old}->{item.rarity}"))
                    message = f"✨ Успех! {item.name} теперь {item.rarity}."
                else:
                    item.state = "burned"
                    db.add(GameLog(player_id=pid, action="upgrade_loss", details=f"{item.name} lost"))
                    message = f"💥 Неудача. {item.name} потерян в тестовой игре."
    else:
        message = "Главное меню"

    await query.edit_message_text(message, reply_markup=home_keyboard())


async def post_init(application: Application):
    await application.bot.set_my_commands([
        BotCommand("start", "Открыть KorGram"),
        BotCommand("balance", "Проверить demo-баланс"),
        BotCommand("inventory", "Посмотреть инвентарь"),
    ])


def main():
    if not TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN is not configured")
    app = Application.builder().token(TOKEN).post_init(post_init).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("balance", balance))
    app.add_handler(CommandHandler("inventory", inventory))
    app.add_handler(CommandHandler("buytest", buy_stars_test))
    app.add_handler(PreCheckoutQueryHandler(precheckout))
    app.add_handler(MessageHandler(filters.SUCCESSFUL_PAYMENT, successful_payment))
    app.add_handler(CallbackQueryHandler(buttons))
    log.info("Starting KorGram demo bot polling")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
