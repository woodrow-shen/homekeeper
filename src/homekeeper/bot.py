"""Telegram wiring. Logic lives in core/messages/service/store; this file only glues them."""

import logging
from datetime import datetime, time
from zoneinfo import ZoneInfo

from telegram import (
    BotCommand,
    ForceReply,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
    Update,
    WebAppInfo,
)
from telegram.error import NetworkError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from homekeeper.config import Config
from homekeeper.messages import parse_callback, parse_record_marker
from homekeeper.service import (
    add_from_payload,
    add_record_details,
    delete_prompt,
    history_text,
    list_entries,
    record_done,
    report_km,
    send_due_reminders,
)
from homekeeper.store import Store

log = logging.getLogger(__name__)

COMMANDS = [
    BotCommand("list", "查看所有項目與到期狀態"),
    BotCommand("km", "回報里程：/km [車輛] 里程"),
    BotCommand("history", "保養紀錄：/history [名稱]"),
    BotCommand("start", "顯示「新增項目」按鈕"),
    BotCommand("help", "使用說明"),
]

HELP = (
    "新增項目：按下方「新增項目」按鈕\n"
    "/list：所有項目與到期狀態\n"
    "/km 車子 45230：回報目前里程（只有一台車時可省略車名）\n"
    "/km undo：刪除剛剛回報錯的里程\n"
    "/history [名稱]：最近 10 筆保養紀錄\n"
    "按「已更換」後回覆提示訊息，可補上里程、金額、備註。"
)


def done_button(item_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("已更換", callback_data=f"done:{item_id}")]])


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
            "homekeeper 已啟動。\n" + HELP, reply_markup=main_keyboard()
        )

    async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(HELP)

    async def cmd_list(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        entries = list_entries(store, update.effective_chat.id, today())
        if not entries:
            await update.effective_message.reply_text("目前沒有項目。按「新增項目」開始。")
            return
        for item_id, text in entries:
            buttons = InlineKeyboardMarkup([[
                InlineKeyboardButton("已更換", callback_data=f"done:{item_id}"),
                InlineKeyboardButton("刪除", callback_data=f"del:{item_id}"),
            ]])
            await update.effective_message.reply_text(text, reply_markup=buttons)

    async def cmd_km(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(report_km(store, update.effective_chat.id, ctx.args, today()))

    async def cmd_history(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        await update.effective_message.reply_text(history_text(store, update.effective_chat.id, ctx.args))

    async def on_webapp_data(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        await msg.reply_text(add_from_payload(store, update.effective_chat.id, msg.web_app_data.data, today()))

    async def on_reply(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        msg = update.effective_message
        parent = msg.reply_to_message
        # Only replies to the bot's own prompts carry a record id we trust.
        if parent is None or parent.from_user is None or parent.from_user.id != ctx.bot.id:
            return
        record_id = parse_record_marker(parent.text)
        if record_id is None:
            return
        await msg.reply_text(add_record_details(store, update.effective_chat.id, record_id, msg.text, today()))

    async def on_callback(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        await query.answer()
        parsed = parse_callback(query.data)
        if parsed is None:
            return
        action, item_id = parsed
        chat_id = update.effective_chat.id
        if action == "done":
            text, ask = record_done(store, chat_id, item_id, today())
            if not ask:
                await query.edit_message_text(text)
                return
            await query.edit_message_text((query.message.text or "") + "\n\n已標記為已更換")
            # ForceReply opens the reply box on the prompt, so the user's
            # answer arrives as a reply carrying the record id.
            await ctx.bot.send_message(chat_id, text, reply_markup=ForceReply(
                input_field_placeholder="里程 金額 備註（不填用 -）"))
        elif action == "del":
            prompt = delete_prompt(store, chat_id, item_id)
            if prompt is None:
                await query.edit_message_text("找不到此項目")
                return
            await query.edit_message_text(prompt, reply_markup=InlineKeyboardMarkup([[
                InlineKeyboardButton("確定刪除", callback_data=f"delok:{item_id}"),
                InlineKeyboardButton("取消", callback_data=f"cancel:{item_id}"),
            ]]))
        elif action == "delok":
            ok = store.delete_item(item_id, chat_id)
            await query.edit_message_text("已刪除" if ok else "找不到此項目")
        elif action == "cancel":
            await query.edit_message_text("已取消刪除")

    async def send_reminders(ctx: ContextTypes.DEFAULT_TYPE) -> None:
        async def send(chat_id, text, item_id):
            markup = done_button(item_id) if item_id is not None else None
            await ctx.bot.send_message(chat_id, text, reply_markup=markup)

        await send_due_reminders(store, cfg.allowed_chat_ids, today(), send)

    async def on_error(update: object, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        # Network blips (e.g. laptop sleep) are retried by the library; log
        # them as one line instead of a full traceback.
        if isinstance(ctx.error, NetworkError):
            log.warning("network error: %s", ctx.error)
        else:
            log.error("unhandled error", exc_info=ctx.error)

    async def post_init(app: Application) -> None:
        await app.bot.set_my_commands(COMMANDS)

    async def post_shutdown(app: Application) -> None:
        store.close()

    app = (Application.builder().token(cfg.token)
           .post_init(post_init).post_shutdown(post_shutdown).build())
    app.add_handler(CommandHandler("id", cmd_id))
    app.add_handler(CommandHandler("start", cmd_start, filters=allowed))
    app.add_handler(CommandHandler("help", cmd_help, filters=allowed))
    app.add_handler(CommandHandler("list", cmd_list, filters=allowed))
    app.add_handler(CommandHandler("km", cmd_km, filters=allowed))
    app.add_handler(CommandHandler("history", cmd_history, filters=allowed))
    app.add_handler(MessageHandler(filters.StatusUpdate.WEB_APP_DATA & allowed, on_webapp_data))
    app.add_handler(MessageHandler(filters.REPLY & filters.TEXT & ~filters.COMMAND & allowed, on_reply))
    app.add_handler(CallbackQueryHandler(on_callback))
    app.add_error_handler(on_error)

    # Daily check, plus one shortly after startup so a machine that was off
    # at reminder time catches up instead of skipping a day.
    app.job_queue.run_daily(send_reminders, time=time(hour=cfg.remind_hour, tzinfo=tz))
    app.job_queue.run_once(send_reminders, when=10)
    return app
