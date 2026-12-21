"""Telegram wiring. Runs with long polling, so no public URL is needed."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from telegram import Bot, InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from brainos_bot.api import BrainOSClient
from brainos_bot.config import BotSettings
from brainos_bot.handlers import (
    APPROVE_PREFIX,
    HELP,
    REJECT_PREFIX,
    UNSUPPORTED_REPLY,
    VOICE_REPLY,
    format_approval,
    format_brief,
    handle_ask,
    handle_decision,
    handle_document,
    handle_text,
    parse_decision,
    split_message,
)

log = logging.getLogger("brainos_bot")
CONVERSATION_KEY = "conversation_id"


APPROVAL_POLL_SECONDS = 10


async def announce_approvals(bot: Bot, client: BrainOSClient, chat_id: int) -> int:
    """Send each new pending approval once, with Approve/Reject buttons. Returns how many."""
    sent = 0
    for approval in await client.pending_approvals():
        if approval.get("notified_at"):
            continue
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("Approve", callback_data=APPROVE_PREFIX + approval["id"]),
                    InlineKeyboardButton("Reject", callback_data=REJECT_PREFIX + approval["id"]),
                ]
            ]
        )
        await bot.send_message(
            chat_id, format_approval(approval), parse_mode=ParseMode.HTML, reply_markup=keyboard
        )
        await client.mark_notified(approval["id"])
        sent += 1
    return sent


async def deliver_briefs(
    bot: Bot,
    client: BrainOSClient,
    chat_id: int,
    chat_data: dict[str, Any],
    web_url: str | None,
) -> int:
    """Send each new brief once. Its conversation becomes the chat's current one, so /ask
    follows up on it. Returns how many were sent."""
    sent = 0
    for brief in reversed(await client.undelivered_briefs()):  # oldest first
        for part in split_message(format_brief(brief, web_url)):
            await bot.send_message(chat_id, part, parse_mode=ParseMode.HTML)
        await client.mark_brief_delivered(brief["id"])
        if brief.get("conversation_id"):
            chat_data[CONVERSATION_KEY] = brief["conversation_id"]
        sent += 1
    return sent


def build_application(settings: BotSettings, client: BrainOSClient) -> Application:  # type: ignore[type-arg]
    builder = ApplicationBuilder().token(settings.telegram_bot_token.get_secret_value())
    owner_chat = settings.telegram_allowed_chat_id

    async def poll_approvals(application: Application) -> None:  # type: ignore[type-arg]
        while True:
            try:
                if owner_chat is not None:
                    await announce_approvals(application.bot, client, owner_chat)
                    await deliver_briefs(
                        application.bot,
                        client,
                        owner_chat,
                        application.chat_data[owner_chat],
                        settings.brainos_web_url,
                    )
            except Exception as exc:  # keep polling; the API may be restarting
                log.warning("approval/brief poll failed: %s", type(exc).__name__)
            await asyncio.sleep(APPROVAL_POLL_SECONDS)

    async def post_init(application: Application) -> None:  # type: ignore[type-arg]
        application.bot_data["poller"] = asyncio.create_task(poll_approvals(application))

    async def post_shutdown(application: Application) -> None:  # type: ignore[type-arg]
        task = application.bot_data.get("poller")
        if task is not None:
            task.cancel()

    app = builder.post_init(post_init).post_shutdown(post_shutdown).build()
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

    async def decision(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        query = update.callback_query
        if query is None or update.effective_chat is None:
            return
        if update.effective_chat.id != owner_chat:
            await query.answer("Not allowed.")
            return
        parsed = parse_decision(query.data)
        if parsed is None:
            await query.answer()
            return
        approval_id, approve = parsed
        await query.answer("Working…")
        outcome = await handle_decision(client, approval_id, approve)
        original = query.message.text if query.message and hasattr(query.message, "text") else ""
        await query.edit_message_text(f"{original}\n\n{outcome}"[:4000])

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
        app.add_handler(CallbackQueryHandler(decision))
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
