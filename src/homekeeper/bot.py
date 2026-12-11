"""Telegram wiring. Logic lives in core/messages/store; this file only glues them."""

from datetime import datetime, time
from zoneinfo import ZoneInfo

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
    WebAppInfo,
)
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from homekeeper.config import Config
from homekeeper.messages import format_status, parse_callback
from homekeeper.service import add_from_payload, send_due_reminders
from homekeeper.store import Store


def build_app(cfg: Config) -> Application:
    tz = ZoneInfo(cfg.timezone)
    store = Store(cfg.db_path)
    allowed = filters.Chat(chat_id=list(cfg.allowed_chat_ids))

    def today():
        return datetime.now(tz).date()

    def main_keyboard() -> ReplyKeyboardMarkup:
        # sendData from the Mini App only works when it is opened from a
        # reply-keyboard button (not inline/menu buttons), in a private chat.
        return ReplyKeyboardMarkup(
            [[KeyboardButton("新增項目", web_app=WebAppInfo(url=cfg.webapp_url))]],
            resize_keyboard=True,
        )

    async def cmd_id(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        # Unrestricted on purpose: needed to fill ALLOWED_CHAT_IDS during setup.
        await update.effective_message.reply_text(f"chat id: {update.effective_chat.id}")

    async def cmd_start(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(
            "homekeeper 已啟動。\n按下方「新增項目」登錄要追蹤的耗材，/list 查看狀態。",
            reply_markup=main_keyboard(),
        )

    async def cmd_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        items = store.list_items(update.effective_chat.id)
        if not items:
            await update.effective_message.reply_text("目前沒有項目。按「新增項目」開始。")
            return
        t = today()
        for item in items:
            buttons = InlineKeyboardMarkup([[
                InlineKeyboardButton("已更換", callback_data=f"done:{item.id}"),
                InlineKeyboardButton("刪除", callback_data=f"del:{item.id}"),
            ]])
            await update.effective_message.reply_text(format_status(item, t), reply_markup=buttons)

    async def on_webapp_data(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        await msg.reply_text(add_from_payload(store, update.effective_chat.id, msg.web_app_data.data, today()))

    async def on_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        parsed = parse_callback(query.data)
        if parsed is None:
            return
        action, item_id = parsed
        chat_id = update.effective_chat.id
        if action == "done":
            item = store.mark_replaced(item_id, chat_id, today())
            text = f"已記錄更換\n{format_status(item, today())}" if item else "找不到此項目"
        else:
            text = "已刪除" if store.delete_item(item_id, chat_id) else "找不到此項目"
        await query.edit_message_text(text)

    async def send_reminders(ctx: ContextTypes.DEFAULT_TYPE) -> None:
        async def send(item, text):
            button = InlineKeyboardMarkup(
                [[InlineKeyboardButton("已更換", callback_data=f"done:{item.id}")]]
            )
            await ctx.bot.send_message(item.chat_id, text, reply_markup=button)

        await send_due_reminders(store, cfg.allowed_chat_ids, today(), send)

    async def post_shutdown(app: Application) -> None:
        store.close()

    app = Application.builder().token(cfg.token).post_shutdown(post_shutdown).build()
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("start", cmd_start, filters=allowed))
    app.add_handler(CommandHandler("list", cmd_list, filters=allowed))
    app.add_handler(MessageHandler(filters.StatusUpdate.WEB_APP_DATA & allowed, on_webapp_data))
    app.add_handler(CallbackQueryHandler(on_callback))

    # Daily check, plus one shortly after startup so a machine that was off
    # at reminder time catches up instead of skipping a day.
    app.job_queue.run_daily(send_reminders, time=time(hour=cfg.remind_hour, tzinfo=tz))
    app.job_queue.run_once(send_reminders, when=10)
    return app
