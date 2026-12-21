"""Telegram wiring. Runs with long polling, so no public URL is needed."""

from __future__ import annotations

import logging

from telegram import Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from brainos_bot.api import BrainOSClient
from brainos_bot.config import BotSettings
from brainos_bot.handlers import (
    HELP,
    UNSUPPORTED_REPLY,
    VOICE_REPLY,
    handle_ask,
    handle_document,
    handle_text,
)

log = logging.getLogger("brainos_bot")
CONVERSATION_KEY = "conversation_id"


def build_application(settings: BotSettings, client: BrainOSClient) -> Application:  # type: ignore[type-arg]
    app = ApplicationBuilder().token(settings.telegram_bot_token.get_secret_value()).build()
    web_url = settings.brainos_web_url

    async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        chat = update.effective_chat
        message = update.effective_message
        if chat is None or message is None:
            return
        if settings.telegram_allowed_chat_id is None:
            await message.reply_text(
                f"Your chat ID is {chat.id}. Set TELEGRAM_ALLOWED_CHAT_ID={chat.id} in .env "
                "and restart the bot. Until then I won't save anything."
            )
            return
        if chat.id == settings.telegram_allowed_chat_id:
            await message.reply_text(HELP)

    async def text(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if message is None or message.text is None:
            return
        await message.reply_text(
            await handle_text(client, message.text, message.chat_id, message.message_id)
        )

    async def document(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if message is None or message.document is None:
            return
        doc = message.document
        data: bytes | None = None
        if doc.file_size is None or doc.file_size <= 20_000_000:
            file = await context.bot.get_file(doc.file_id)
            data = bytes(await file.download_as_bytearray())
        await message.reply_text(await handle_document(client, data, doc.file_name, doc.file_size))

    async def voice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if update.effective_message:
            await update.effective_message.reply_text(VOICE_REPLY)

    async def unsupported(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if update.effective_message:
            await update.effective_message.reply_text(UNSUPPORTED_REPLY)

    async def ask(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        message = update.effective_message
        if message is None:
            return
        chat_data = context.chat_data if context.chat_data is not None else {}
        await message.chat.send_action("typing")
        replies, conversation_id = await handle_ask(
            client, " ".join(context.args or []), chat_data.get(CONVERSATION_KEY), web_url
        )
        chat_data[CONVERSATION_KEY] = conversation_id
        for reply in replies:
            await message.reply_text(
                reply, parse_mode=ParseMode.HTML, disable_web_page_preview=True
            )

    async def new(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        if context.chat_data is not None:
            context.chat_data.pop(CONVERSATION_KEY, None)
        if update.effective_message:
            await update.effective_message.reply_text("Started a new conversation.")

    async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
        log.error("bot error: %s", type(context.error).__name__)

    app.add_handler(CommandHandler(["start", "help"], start))
    if settings.telegram_allowed_chat_id is not None:
        # Everything below only runs for the owner's chat; other chats are ignored.
        owner = filters.Chat(chat_id=settings.telegram_allowed_chat_id)
        app.add_handler(CommandHandler("ask", ask, filters=owner))
        app.add_handler(CommandHandler("new", new, filters=owner))
        app.add_handler(MessageHandler(owner & filters.TEXT & ~filters.COMMAND, text))
        app.add_handler(MessageHandler(owner & filters.Document.ALL, document))
        app.add_handler(MessageHandler(owner & (filters.VOICE | filters.AUDIO), voice))
        app.add_handler(MessageHandler(owner & filters.ATTACHMENT, unsupported))
    app.add_error_handler(on_error)
    return app


def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    # httpx logs full request URLs, which include the bot token.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    settings = BotSettings()
    client = BrainOSClient(settings.brainos_api_url, settings.service_token.get_secret_value())
    app = build_application(settings, client)
    log.info(
        "BrainOS bot starting (allowed chat: %s)",
        settings.telegram_allowed_chat_id or "not set; /start will show your chat ID",
    )
    app.run_polling(allowed_updates=Update.ALL_TYPES)
