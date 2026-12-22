"""`brainos` command-line interface."""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from collections.abc import Sequence
from pathlib import Path

from sqlalchemy import select

from brainos.config import get_settings
from brainos.db.models import User
from brainos.db.session import Database
from brainos.security import hash_password


def _migrate(_: argparse.Namespace) -> int:
    from brainos.db.migrate import upgrade

    upgrade()
    return 0


def _make_migration(args: argparse.Namespace) -> int:
    from brainos.db.migrate import make_migration

    make_migration(args.message)
    return 0


def _hash_password(_: argparse.Namespace) -> int:
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1
    # Single quotes keep the hash's $ signs literal in .env, for both python-dotenv and Docker
    # Compose (which would otherwise read $16384 as a variable).
    print(f"WEB_PASSWORD_HASH='{hash_password(password)}'")
    return 0


async def _create_user_async(email: str, name: str | None) -> int:
    settings = get_settings()
    db = Database.from_settings(settings)
    try:
        async with db.sessionmaker() as session:
            existing = await session.scalar(select(User).where(User.email == email))
            if existing is not None:
                print(f"User already exists: {existing.id}")
                return 0
            user = User(email=email, display_name=name, timezone=settings.timezone)
            session.add(user)
            await session.commit()
            print(f"Created user {user.id}")
            return 0
    finally:
        await db.dispose()


def _create_user(args: argparse.Namespace) -> int:
    return asyncio.run(_create_user_async(args.email, args.name))


async def _import_async(folder: Path, inline: bool) -> int:
    from brainos.ingest.vault import import_folder
    from brainos.memory.write import build_write_deps, get_owner

    settings = get_settings()
    db = Database.from_settings(settings)
    try:
        async with db.sessionmaker() as session:
            owner = await get_owner(session)
        if inline:
            report = await import_folder(
                db.sessionmaker, owner.id, folder, deps=build_write_deps(settings)
            )
        else:
            from brainos.jobs.app import queue
            from brainos.jobs.tasks import enqueue_process_item

            async with queue.open_async():
                report = await import_folder(
                    db.sessionmaker, owner.id, folder, deps=None, enqueue=enqueue_process_item
                )
    finally:
        await db.dispose()
    print(f"Found {report.found} notes: {report.captured} new, {report.duplicates} unchanged.")
    if inline:
        print(f"Processed {report.processed}, failed {len(report.failed)}.")
        if report.organised or report.organise_failed:
            print(f"Organised {report.organised}, failed {len(report.organise_failed)}.")
        for item_id, error in report.failed:
            print(f"  failed {item_id}: {error}", file=sys.stderr)
        return 1 if report.failed else 0
    print(f"Queued {report.captured} for processing. Run `uv run brainos worker` to process.")
    return 0


def _import(args: argparse.Namespace) -> int:
    folder = Path(args.folder).expanduser()
    if not folder.is_dir():
        print(f"Not a folder: {folder}", file=sys.stderr)
        return 2
    return asyncio.run(_import_async(folder, args.inline))


async def _worker_async() -> None:
    from brainos.jobs.app import AGENTS_QUEUE, INGEST_QUEUE, queue

    async with queue.open_async():
        # One ingest job at a time: concurrent jobs can't see each other's uncommitted notes,
        # so a link between two notes processed at the same moment would stay unresolved.
        # Scheduled briefs share the worker (and its single slot); its periodic deferrer runs
        # the 5-minute proactive tick.
        await queue.run_worker_async(queues=[INGEST_QUEUE, AGENTS_QUEUE], concurrency=1)


def _worker(_: argparse.Namespace) -> int:
    from brainos.logs import configure_logging

    # Without this the worker logs nothing below WARNING, and nothing it logs is redacted.
    settings = get_settings()
    configure_logging(settings.log_level, settings.secret_values())
    asyncio.run(_worker_async())
    return 0


async def _process_inbox_async() -> int:
    from brainos.db.enums import ItemStatus
    from brainos.db.models import Item
    from brainos.jobs.app import queue
    from brainos.jobs.tasks import enqueue_process_item

    db = Database.from_settings(get_settings())
    try:
        async with db.sessionmaker() as session:
            ids = list(
                await session.scalars(
                    select(Item.id).where(Item.status.in_([ItemStatus.INBOX, ItemStatus.FAILED]))
                )
            )
        async with queue.open_async():
            for item_id in ids:
                await enqueue_process_item(item_id)
    finally:
        await db.dispose()
    print(f"Queued {len(ids)} inbox/failed items.")
    return 0


def _process_inbox(_: argparse.Namespace) -> int:
    return asyncio.run(_process_inbox_async())


async def _organise_async(all_notes: bool) -> int:
    from sqlalchemy import func

    from brainos.db.models import Note
    from brainos.memory.organise import organise_note
    from brainos.memory.write import build_write_deps, get_owner

    settings = get_settings()
    deps = build_write_deps(settings)
    if deps.organiser is None:
        print("Organising needs FAST_MODEL (or ORGANISER_MODEL) and ORGANISE_ON_INGEST=true.")
        return 2
    db = Database.from_settings(settings)
    done = failed = 0
    try:
        async with db.sessionmaker() as session:
            owner = await get_owner(session)
            query = select(Note.id).where(Note.user_id == owner.id, Note.deleted_at.is_(None))
            if not all_notes:
                query = query.where(Note.organised_at.is_(None))
            ids = list(
                await session.scalars(
                    query.order_by(func.coalesce(Note.occurred_at, Note.created_at), Note.id)
                )
            )
        print(f"Organising {len(ids)} notes…")
        for note_id in ids:
            async with db.sessionmaker() as session:
                try:
                    report = await organise_note(session, note_id, deps.organiser)
                    await session.commit()
                    done += 1
                    if report and report.skipped:
                        print(f"  {note_id}: skipped {len(report.skipped)} item(s)")
                except Exception as exc:
                    await session.rollback()
                    failed += 1
                    print(f"  failed {note_id}: {type(exc).__name__}: {exc}", file=sys.stderr)
    finally:
        await db.dispose()
    print(f"Organised {done}, failed {failed}.")
    return 1 if failed else 0


def _organise(args: argparse.Namespace) -> int:
    return asyncio.run(_organise_async(args.all))


BRIEF_KINDS = {
    "morning": "morning_brief",
    "weekly": "weekly_review",
    "commitments": "commitment_alert",
}


async def _brief_async(which: str) -> int:
    from datetime import UTC, datetime

    from brainos.db.enums import BriefKind, BriefStatus
    from brainos.integrations.tool_source import build_tool_source
    from brainos.logs import configure_logging
    from brainos.memory.write import get_owner
    from brainos.proactive.runner import run_brief
    from brainos.proactive.schedule import manual_run

    settings = get_settings()
    configure_logging(settings.log_level, settings.secret_values())
    db = Database.from_settings(settings)
    now = datetime.now(UTC)
    run = manual_run(BriefKind(BRIEF_KINDS[which]), now, settings.timezone)
    try:
        async with db.sessionmaker() as session:
            owner = await get_owner(session)
        brief = await run_brief(
            db.sessionmaker,
            settings,
            build_tool_source(settings),
            user_id=owner.id,
            run=run,
            now=now,
            force=True,
        )
    finally:
        await db.dispose()
    if brief is None:
        print("Nothing to say: no promises are due soon or overdue.")
        return 0
    print(f"{brief.title}\n")
    if brief.status is BriefStatus.FAILED:
        print(f"Failed: {brief.error}", file=sys.stderr)
        return 1
    print(brief.body)
    for source in brief.sources:
        print(f"[{source['n']}] {source['title']}")
    print(f"\n(cost ${brief.cost_usd:.4f}; Telegram will deliver it if the bot is running)")
    return 0


def _brief(args: argparse.Namespace) -> int:
    return asyncio.run(_brief_async(args.which))


async def _export_async(folder: Path) -> int:
    from brainos.export import ExportError, export_markdown
    from brainos.memory.write import get_owner

    db = Database.from_settings(get_settings())
    try:
        async with db.sessionmaker() as session:
            owner = await get_owner(session)
            try:
                report = await export_markdown(session, owner.id, folder)
            except ExportError as exc:
                print(exc, file=sys.stderr)
                return 2
    finally:
        await db.dispose()
    print(
        f"Exported {report.written} notes to {report.root}"
        + (f" (replaced {report.removed} from the last export)" if report.removed else "")
    )
    return 0


def _export(args: argparse.Namespace) -> int:
    return asyncio.run(_export_async(Path(args.folder)))


def _connect_google(_: argparse.Namespace) -> int:
    import webbrowser

    from brainos.config import REPO_ROOT
    from brainos.integrations.google import GoogleAuthError, run_consent_flow, set_env_value

    settings = get_settings()
    if not (settings.google_oauth_client_id and settings.google_oauth_client_secret):
        print(
            "Set GOOGLE_OAUTH_CLIENT_ID and GOOGLE_OAUTH_CLIENT_SECRET in .env first "
            "(see README: Google setup).",
            file=sys.stderr,
        )
        return 2

    def show(url: str) -> None:
        print("Opening Google sign-in in your browser. If it doesn't open, visit:\n")
        print(url, "\n")
        webbrowser.open(url)

    try:
        token = run_consent_flow(
            settings.google_oauth_client_id,
            settings.google_oauth_client_secret.get_secret_value(),
            show_url=show,
        )
    except GoogleAuthError as exc:
        print(exc, file=sys.stderr)
        return 1
    set_env_value(REPO_ROOT / ".env", "GOOGLE_REFRESH_TOKEN", token)
    print("Connected. Saved GOOGLE_REFRESH_TOKEN to .env. Restart the API to pick it up.")
    return 0


async def _mcp_tools_async() -> int:
    from brainos.integrations.tool_source import build_tool_source

    settings = get_settings()
    source = build_tool_source(settings)
    if not source.servers:
        print("No MCP servers are configured with their secrets yet (see config/mcp_servers.yaml).")
        return 0
    print("Configured:", ", ".join(source.servers))
    tools = await source.tools(refresh=True)
    if not tools:
        print("No tools available.")
        for name, reason in source.errors.items():
            print(f"  {name}: {reason}")
        return 1
    for tool in sorted(tools, key=lambda t: t.name):
        print(f"  {tool.name:<32} {tool.risk.value:<15} {tool.description[:60]}")
    reached = {t.name.split("__", 1)[0] for t in tools}
    for name in source.servers:
        if name not in reached:
            reason = source.errors.get(name, "none of its allowed tools exist on the server")
            print(f"  ({name}: {reason})")
    return 0


def _mcp_tools(_: argparse.Namespace) -> int:
    return asyncio.run(_mcp_tools_async())


def _eval(args: argparse.Namespace) -> int:
    from brainos.evals.runner import run_eval

    report, path = asyncio.run(
        run_eval(
            get_settings(),
            answers=args.answers,
            embedder_name=args.embedder,
            enrich=not args.no_enrich,
            organise=args.organise,
            only=args.only.split(",") if args.only else None,
            briefs=args.briefs,
        )
    )
    print(report)
    print(f"\nSaved {path}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="brainos", description=f"{get_settings().app_name} CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="Apply database migrations").set_defaults(func=_migrate)
    p = sub.add_parser("make-migration", help="Autogenerate a migration on the brainos branch")
    p.add_argument("message")
    p.set_defaults(func=_make_migration)
    sub.add_parser("hash-password", help="Hash the web password for .env").set_defaults(
        func=_hash_password
    )
    p = sub.add_parser("create-user", help="Create the (single) user account")
    p.add_argument("--email", required=True)
    p.add_argument("--name")
    p.set_defaults(func=_create_user)

    p = sub.add_parser("import", help="Import a folder of markdown notes")
    p.add_argument("folder")
    p.add_argument(
        "--inline",
        action="store_true",
        help="Process now in this process instead of queueing for the worker",
    )
    p.set_defaults(func=_import)
    sub.add_parser("worker", help="Run the background worker").set_defaults(func=_worker)
    sub.add_parser("process-inbox", help="Re-queue inbox and failed items").set_defaults(
        func=_process_inbox
    )

    p = sub.add_parser("organise", help="Organise notes into PARA and the knowledge graph")
    p.add_argument("--all", action="store_true", help="Re-organise every note, not just new ones")
    p.set_defaults(func=_organise)

    p = sub.add_parser("brief", help="Write a brief now (remakes today's if there is one)")
    p.add_argument("which", choices=sorted(BRIEF_KINDS))
    p.set_defaults(func=_brief)

    p = sub.add_parser("export", help="Export all notes as markdown files in PARA folders")
    p.add_argument("folder", help="An empty folder, or one a previous export created")
    p.set_defaults(func=_export)

    sub.add_parser(
        "connect-google", help="Sign in to Google for Gmail drafts and Calendar"
    ).set_defaults(func=_connect_google)
    sub.add_parser("mcp-tools", help="List the external MCP tools the agent can use").set_defaults(
        func=_mcp_tools
    )

    p = sub.add_parser("eval", help="Run retrieval (and with --answers, answer) evals")
    p.add_argument(
        "--answers",
        action="store_true",
        help="Also run the agent and an LLM judge on every question (calls the API; costs money)",
    )
    p.add_argument("--embedder", choices=["none", "fake"], help="Override EMBEDDING_PROVIDER")
    p.add_argument(
        "--no-enrich",
        action="store_true",
        help="Import the fixture vault without Claude chunk enrichment (for comparison)",
    )
    p.add_argument("--only", help="Comma-separated question ids, e.g. q01,q02")
    p.add_argument(
        "--organise",
        action="store_true",
        help="Organise the fixture vault on import and score the organiser (a few cents)",
    )
    p.add_argument(
        "--briefs",
        action="store_true",
        help="Organise, then write and judge a morning brief and weekly review (about 15p)",
    )
    p.set_defaults(func=_eval)

    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
