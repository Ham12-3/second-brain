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

API_DIR = Path(__file__).resolve().parents[1]


def _migrate(_: argparse.Namespace) -> int:
    from alembic import command
    from alembic.config import Config

    command.upgrade(Config(str(API_DIR / "alembic.ini")), "head")
    return 0


def _hash_password(_: argparse.Namespace) -> int:
    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat: "):
        print("Passwords do not match.", file=sys.stderr)
        return 1
    print(hash_password(password))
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="brainos", description=f"{get_settings().app_name} CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("migrate", help="Apply database migrations").set_defaults(func=_migrate)
    sub.add_parser("hash-password", help="Hash the web password for .env").set_defaults(
        func=_hash_password
    )
    p = sub.add_parser("create-user", help="Create the (single) user account")
    p.add_argument("--email", required=True)
    p.add_argument("--name")
    p.set_defaults(func=_create_user)

    args = parser.parse_args(argv)
    result: int = args.func(args)
    return result


if __name__ == "__main__":
    raise SystemExit(main())
