"""What the bot says and does, independent of Telegram objects (so it is easy to test)."""

from __future__ import annotations

import html
import re
from typing import Any

from brainos_bot.api import PDF_TYPE, URL_TYPE, Answer, ApiError, BrainOSClient, Source

TELEGRAM_MAX_TEXT = 4096
TELEGRAM_MAX_DOWNLOAD = 20_000_000  # bots can't download larger files

HELP = (
    "Send me anything to save it:\n"
    "• text: saved as a note\n"
    "• a link: I fetch the page and save it\n"
    "• a PDF, .md or .txt file: saved and read\n\n"
    "Ask your notes with /ask <question>. Follow-up /ask messages continue the same "
    "conversation; /new starts a fresh one."
)
VOICE_REPLY = "Voice notes aren't supported yet. Please send it as text instead."
UNSUPPORTED_REPLY = (
    "I can save text, links, PDFs and .md/.txt files. That type isn't supported yet."
)


def capture_reply(content_type: str, created: bool) -> str:
    if not created:
        return "Already saved."
    if content_type == URL_TYPE:
        return "Saved the link. I'll fetch the page and file it shortly."
    if content_type == PDF_TYPE:
        return "Saved the PDF. I'll read it and file it shortly."
    return "Saved."


async def handle_text(client: BrainOSClient, text: str, chat_id: int, message_id: int) -> str:
    try:
        captured = await client.capture_text(text, external_ref=f"telegram:{chat_id}:{message_id}")
    except ApiError as exc:
        return f"Couldn't save that: {exc}"
    return capture_reply(captured.content_type, captured.created)


async def handle_document(
    client: BrainOSClient, data: bytes | None, filename: str | None, size: int | None
) -> str:
    if size is not None and size > TELEGRAM_MAX_DOWNLOAD:
        return "That file is over 20 MB, which is the most a Telegram bot can download."
    if data is None:
        return UNSUPPORTED_REPLY
    try:
        captured = await client.capture_file(data, filename or "upload")
    except ApiError as exc:
        return f"Couldn't save that file: {exc}"
    return capture_reply(captured.content_type, captured.created)


def to_telegram_html(markdown: str) -> str:
    """Escape for Telegram's HTML parse mode, keeping **bold**, *italic* and `code`."""
    text = html.escape(markdown, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text, flags=re.S)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", text)
    return re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)


def format_answer(answer: Answer, web_url: str | None) -> str:
    """The answer as Telegram HTML, with a numbered source list."""
    text = to_telegram_html(answer.text.strip() or "I couldn't produce an answer.")
    if answer.sources:
        lines = []
        for source in answer.sources:
            title = html.escape(source.title, quote=False)
            if web_url:
                href = html.escape(f"{web_url.rstrip('/')}/notes/{source.note_id}")
                title = f'<a href="{href}">{title}</a>'
            lines.append(f"[{source.n}] {title}")
        text += "\n\n<b>Sources</b>\n" + "\n".join(lines)
    return text


def format_brief(brief: dict[str, Any], web_url: str | None) -> str:
    """A brief as Telegram HTML: bold title, the text, then its sources."""
    answer = Answer(
        text=str(brief.get("body") or ""),
        conversation_id=brief.get("conversation_id"),
        sources=[Source(s["n"], s["note_id"], s["title"]) for s in brief.get("sources") or []],
    )
    title = html.escape(str(brief.get("title") or "Brief"), quote=False)
    text = f"<b>{title}</b>\n\n{format_answer(answer, web_url)}"
    if brief.get("conversation_id"):
        text += "\n\n<i>Reply with /ask to ask about this.</i>"
    return text


def split_message(text: str, limit: int = TELEGRAM_MAX_TEXT) -> list[str]:
    """Split on paragraph, then line, then hard boundaries to fit Telegram's limit."""
    parts: list[str] = []
    remaining = text
    while len(remaining) > limit:
        cut = remaining.rfind("\n\n", 0, limit)
        if cut <= 0:
            cut = remaining.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        parts.append(remaining[:cut].rstrip())
        remaining = remaining[cut:].lstrip("\n")
    if remaining.strip():
        parts.append(remaining)
    return parts


async def handle_ask(
    client: BrainOSClient, question: str, conversation_id: str | None, web_url: str | None
) -> tuple[list[str], str | None]:
    """Returns (messages to send, conversation id to keep for follow-ups)."""
    question = question.strip()
    if not question:
        return ["Usage: /ask <question>"], conversation_id
    try:
        answer = await client.ask(question, conversation_id)
    except ApiError as exc:
        return [f"Sorry: {exc}"], conversation_id
    return split_message(format_answer(answer, web_url)), answer.conversation_id


APPROVE_PREFIX = "ap:"
REJECT_PREFIX = "rj:"
MAX_PREVIEW = 3000


def tool_label(name: str) -> str:
    server, _, tool = name.partition("__")
    if not tool:
        return name.replace("_", " ")
    return f"{server.capitalize()} · {tool.replace('_', ' ')}"


def format_approval(approval: dict[str, Any]) -> str:
    """Telegram HTML for an approval request: what will happen, exactly."""
    preview = approval["preview"]
    if len(preview) > MAX_PREVIEW:
        preview = preview[:MAX_PREVIEW] + "… (see the web app for the rest)"
    return (
        f"<b>Approval needed: {html.escape(tool_label(approval['tool_name']))}</b>\n\n"
        f"<pre>{html.escape(preview)}</pre>\n"
        "Nothing happens unless you approve."
    )


def parse_decision(data: str | None) -> tuple[str, bool] | None:
    if not data:
        return None
    if data.startswith(APPROVE_PREFIX):
        return data[len(APPROVE_PREFIX) :], True
    if data.startswith(REJECT_PREFIX):
        return data[len(REJECT_PREFIX) :], False
    return None


async def handle_decision(client: BrainOSClient, approval_id: str, approve: bool) -> str:
    """Decide via the API and describe the outcome (plain text)."""
    try:
        result = await client.decide(approval_id, approve)
    except ApiError as exc:
        return f"Couldn't do that: {exc}"
    status = result.get("status")
    audit = result.get("audit") or {}
    if status == "rejected":
        return "Rejected. Nothing was done."
    if status == "executed":
        summary = (audit.get("result_summary") or "done").strip()
        return f"Approved and done: {summary[:500]}"
    if status == "failed":
        return f"Approved, but it failed: {(audit.get('error') or 'unknown error')[:500]}"
    return f"Status: {status}"
