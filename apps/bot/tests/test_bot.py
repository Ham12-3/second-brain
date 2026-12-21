from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from telegram.ext import CommandHandler, MessageHandler

from brainos_bot.api import Answer, ApiError, BrainOSClient, Source
from brainos_bot.config import BotSettings
from brainos_bot.handlers import (
    VOICE_REPLY,
    format_answer,
    handle_ask,
    handle_document,
    handle_text,
    split_message,
)
from brainos_bot.main import build_application

TOKEN = "service-token"


def client_with(handler: Any) -> BrainOSClient:
    return BrainOSClient("http://api.test", TOKEN, transport=httpx.MockTransport(handler))


def sse(*events: tuple[str, dict[str, Any]]) -> bytes:
    return "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode()


async def test_text_is_captured_with_telegram_reference_and_token() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={
                "item_id": "i1",
                "status": "inbox",
                "content_type": "text/markdown",
                "created": True,
            },
        )

    reply = await handle_text(client_with(handler), "Buy milk", chat_id=42, message_id=7)
    assert reply == "Saved."
    request = seen[0]
    assert request.url.path == "/capture/text"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert json.loads(request.content) == {
        "text": "Buy milk",
        "kind": "telegram",
        "external_ref": "telegram:42:7",
    }


@pytest.mark.parametrize(
    ("content_type", "created", "expected"),
    [
        ("text/uri-list", True, "Saved the link"),
        ("application/pdf", True, "Saved the PDF"),
        ("text/markdown", False, "Already saved."),
    ],
)
async def test_capture_replies(content_type: str, created: bool, expected: str) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            201,
            json={
                "item_id": "i",
                "status": "inbox",
                "content_type": content_type,
                "created": created,
            },
        )

    assert (await handle_text(client_with(handler), "x", 1, 1)).startswith(expected)


async def test_api_errors_are_relayed_politely() -> None:
    def rejects(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"detail": "Only http(s) links can be saved."})

    reply = await handle_text(client_with(rejects), "ftp://x", 1, 1)
    assert reply == "Couldn't save that: Only http(s) links can be saved."

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    assert "unreachable" in await handle_text(client_with(down), "hi", 1, 1)

    def unauthorised(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="nope")

    assert "SERVICE_TOKEN" in await handle_text(client_with(unauthorised), "hi", 1, 1)


async def test_documents_are_uploaded_raw_with_filename() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            201,
            json={
                "item_id": "i",
                "status": "inbox",
                "content_type": "application/pdf",
                "created": True,
            },
        )

    reply = await handle_document(client_with(handler), b"%PDF-1.4", "Report Q3.pdf", 8)
    assert reply.startswith("Saved the PDF")
    assert seen[0].url.params["filename"] == "Report Q3.pdf"
    assert seen[0].url.params["kind"] == "telegram"
    assert seen[0].content == b"%PDF-1.4"

    too_big = await handle_document(client_with(handler), None, "huge.pdf", 25_000_000)
    assert "20 MB" in too_big
    assert len(seen) == 1


async def test_ask_streams_answer_with_sources_and_keeps_conversation() -> None:
    bodies: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=sse(
                ("run", {"run_id": "r", "conversation_id": "c1"}),
                ("text", {"text": "You chose "}),
                (
                    "done",
                    {
                        "answer": "You chose Postgres.",
                        "conversation_id": "c1",
                        "sources": [
                            {"n": 1, "note_id": "n1", "title": "Atlas decisions", "cited_texts": []}
                        ],
                    },
                ),
            ),
        )

    replies, conversation = await handle_ask(
        client_with(handler), "Which DB?", None, "http://localhost:3000"
    )
    assert replies == [
        "You chose Postgres.\n\n<b>Sources</b>\n"
        '[1] <a href="http://localhost:3000/notes/n1">Atlas decisions</a>'
    ]
    assert conversation == "c1"
    await handle_ask(client_with(handler), "Why?", conversation, None)
    assert bodies[1] == {"message": "Why?", "conversation_id": "c1"}


async def test_ask_handles_errors_and_empty_questions() -> None:
    def errors(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse(("error", {"message": "No model credentials."})))

    replies, conversation = await handle_ask(client_with(errors), "hi", "c9", None)
    assert replies == ["Sorry: No model credentials."]
    assert conversation == "c9"
    assert (await handle_ask(client_with(errors), "  ", None, None))[0] == [
        "Usage: /ask <question>"
    ]

    def cut_off(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse(("text", {"text": "partial"})))

    with pytest.raises(ApiError, match="ended early"):
        await client_with(cut_off).ask("hi")


def test_format_answer_without_web_url_and_without_sources() -> None:
    answer = Answer("Not in your notes.", "c", [])
    assert format_answer(answer, "http://x") == "Not in your notes."
    with_source = Answer("Yes.", "c", [Source(1, "n1", "Q&A <draft>")])
    assert format_answer(with_source, None) == "Yes.\n\n<b>Sources</b>\n[1] Q&amp;A &lt;draft&gt;"


def test_telegram_html_keeps_simple_markdown_and_escapes_the_rest() -> None:
    from brainos_bot.handlers import to_telegram_html

    assert to_telegram_html("You harvested **14 kg** of *tomatoes*") == (
        "You harvested <b>14 kg</b> of <i>tomatoes</i>"
    )
    assert to_telegram_html("a < b & `x<y`") == "a &lt; b &amp; <code>x&lt;y</code>"
    assert to_telegram_html("2 * 3 * 4") == "2 * 3 * 4"


def test_split_message_respects_the_limit_and_paragraphs() -> None:
    text = "\n\n".join(["a" * 30] * 5)
    parts = split_message(text, limit=70)
    assert all(len(p) <= 70 for p in parts)
    assert "".join(parts).replace("\n", "") == "a" * 150
    assert split_message("b" * 150, limit=70) == ["b" * 70, "b" * 70, "b" * 10]


def settings(allowed: int | None) -> BotSettings:
    return BotSettings(
        _env_file=None,  # type: ignore[call-arg]
        telegram_bot_token=SecretStr("123456:TEST-TOKEN"),
        telegram_allowed_chat_id=allowed,
        service_token=SecretStr(TOKEN),
    )


def test_without_an_allowed_chat_only_start_is_registered() -> None:
    app = build_application(settings(None), client_with(lambda r: httpx.Response(500)))
    handlers = app.handlers[0]
    assert len(handlers) == 1 and isinstance(handlers[0], CommandHandler)


def test_owner_handlers_are_restricted_to_the_allowed_chat() -> None:
    app = build_application(settings(4242), client_with(lambda r: httpx.Response(500)))
    handlers = app.handlers[0]
    assert any(isinstance(h, MessageHandler) for h in handlers)
    # Button presses (CallbackQueryHandler) check the chat id inside the handler instead.
    restricted = [h for h in handlers[1:] if isinstance(h, (MessageHandler, CommandHandler))]
    assert all("4242" in repr(h.filters) for h in restricted)


def test_voice_reply_is_explicit() -> None:
    assert "aren't supported yet" in VOICE_REPLY


# --- approvals ---------------------------------------------------------------------------------

APPROVAL = {
    "id": "11111111-1111-1111-1111-111111111111",
    "tool_name": "gmail__create_draft",
    "preview": "Create a Gmail draft (not sent) to <priya@example.com>: 'Status'",
    "notified_at": None,
}


def test_format_approval_escapes_and_explains() -> None:
    from brainos_bot.handlers import format_approval

    text = format_approval(APPROVAL)
    assert text.startswith("<b>Approval needed: Gmail · create draft</b>")
    assert "&lt;priya@example.com&gt;" in text
    assert "Nothing happens unless you approve." in text
    long = format_approval({**APPROVAL, "preview": "x" * 5000})
    assert len(long) < 3300 and "see the web app" in long


def test_parse_decision() -> None:
    from brainos_bot.handlers import parse_decision

    assert parse_decision("ap:abc") == ("abc", True)
    assert parse_decision("rj:abc") == ("abc", False)
    assert parse_decision("zz:abc") is None and parse_decision(None) is None


@pytest.mark.parametrize(
    ("status_code", "body", "expected"),
    [
        (
            200,
            {"status": "executed", "audit": {"result_summary": "Draft created: r-1"}},
            "Approved and done: Draft created: r-1",
        ),
        (
            200,
            {"status": "failed", "audit": {"error": "403 from Google"}},
            "Approved, but it failed: 403 from Google",
        ),
        (200, {"status": "rejected", "audit": None}, "Rejected. Nothing was done."),
        (
            409,
            {"detail": "This request is already expired."},
            "Couldn't do that: This request is already expired.",
        ),
    ],
)
async def test_handle_decision_reports_the_outcome(
    status_code: int, body: dict[str, Any], expected: str
) -> None:
    from brainos_bot.handlers import handle_decision

    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status_code, json=body)

    approve = body.get("status") != "rejected"
    assert await handle_decision(client_with(handler), "abc", approve) == expected
    assert seen[0].url.path == f"/approvals/abc/{'approve' if approve else 'reject'}"
    assert json.loads(seen[0].content) == {"via": "telegram"}


async def test_each_pending_approval_is_announced_once() -> None:
    from brainos_bot.main import announce_approvals

    notified: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200, json=[APPROVAL, {**APPROVAL, "id": "already", "notified_at": "2026-12-21"}]
            )
        notified.append(request.url.path)
        return httpx.Response(200, json={})

    class FakeBot:
        def __init__(self) -> None:
            self.sent: list[dict[str, Any]] = []

        async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> None:
            self.sent.append({"chat_id": chat_id, "text": text, **kwargs})

    bot = FakeBot()
    count = await announce_approvals(bot, client_with(handler), 4242)  # type: ignore[arg-type]
    assert count == 1
    assert bot.sent[0]["chat_id"] == 4242
    buttons = bot.sent[0]["reply_markup"].inline_keyboard[0]
    assert [b.callback_data for b in buttons] == [f"ap:{APPROVAL['id']}", f"rj:{APPROVAL['id']}"]
    assert notified == [f"/approvals/{APPROVAL['id']}/notified"]


def test_decision_buttons_are_registered_for_the_owner() -> None:
    from telegram.ext import CallbackQueryHandler

    app = build_application(settings(4242), client_with(lambda r: httpx.Response(500)))
    assert any(isinstance(h, CallbackQueryHandler) for h in app.handlers[0])


BRIEF = {
    "id": "b1",
    "kind": "morning_brief",
    "title": "Morning brief · Mon 21 Dec",
    "body": "Promises:\n- Send Priya the DPIA <summary>",
    "sources": [{"n": 1, "note_id": "n1", "title": "Atlas & steering", "cited_texts": []}],
    "conversation_id": "conv-1",
}


def test_format_brief_has_title_escaped_text_sources_and_follow_up_hint() -> None:
    from brainos_bot.handlers import format_brief

    text = format_brief(BRIEF, "https://brain.test")
    assert text.startswith("<b>Morning brief · Mon 21 Dec</b>\n\nPromises:")
    assert "DPIA &lt;summary&gt;" in text
    assert '<a href="https://brain.test/notes/n1">Atlas &amp; steering</a>' in text
    assert "/ask" in text
    alert = format_brief({**BRIEF, "conversation_id": None, "sources": []}, None)
    assert "/ask" not in alert and "Sources" not in alert


async def test_new_briefs_are_sent_oldest_first_once_and_become_the_conversation() -> None:
    from brainos_bot.main import CONVERSATION_KEY, deliver_briefs

    delivered: list[str] = []
    second = {**BRIEF, "id": "b2", "title": "Promise check", "conversation_id": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            assert request.url.params["undelivered"] == "true"
            return httpx.Response(200, json=[second, BRIEF])  # API lists newest first
        delivered.append(request.url.path)
        return httpx.Response(204)

    class FakeBot:
        def __init__(self) -> None:
            self.sent: list[str] = []

        async def send_message(self, chat_id: int, text: str, **kwargs: Any) -> None:
            assert kwargs["parse_mode"] == "HTML"
            self.sent.append(text)

    bot = FakeBot()
    chat_data: dict[str, Any] = {}
    count = await deliver_briefs(bot, client_with(handler), 4242, chat_data, None)  # type: ignore[arg-type]
    assert count == 2
    assert "Morning brief" in bot.sent[0] and "Promise check" in bot.sent[1]
    assert delivered == ["/briefs/b1/delivered", "/briefs/b2/delivered"]
    assert chat_data[CONVERSATION_KEY] == "conv-1"  # /ask follows up on the brief
