"""Background tasks."""

from __future__ import annotations

import uuid
from functools import cache

import anthropic
import procrastinate
import sqlalchemy.exc

from brainos.config import get_settings
from brainos.db.session import Database
from brainos.ingest.vault import process_one
from brainos.jobs.app import INGEST_QUEUE, queue
from brainos.memory.write import WriteDeps, build_write_deps


@cache
def _db() -> Database:
    return Database.from_settings(get_settings())


@cache
def _deps() -> WriteDeps:
    return build_write_deps(get_settings())


# Only transient failures are retried. Bad input (a blocked link, a non-PDF, a page with no
# text) raises ExtractionError/CaptureError and fails at once; the user can retry from the inbox.
TRANSIENT_ERRORS: list[type[Exception]] = [
    anthropic.APIConnectionError,  # includes timeouts
    anthropic.RateLimitError,
    anthropic.InternalServerError,
    sqlalchemy.exc.OperationalError,
    OSError,
]


@queue.task(
    name="process_item",
    queue=INGEST_QUEUE,
    retry=procrastinate.RetryStrategy(
        max_attempts=3, exponential_wait=5, retry_exceptions=TRANSIENT_ERRORS
    ),
)
async def process_item_task(item_id: str) -> None:
    """Run the write path for one inbox item. Failures are recorded on the item, then retried."""
    await process_one(_db().sessionmaker, uuid.UUID(item_id), _deps())


async def enqueue_process_item(item_id: uuid.UUID) -> None:
    await process_item_task.defer_async(item_id=str(item_id))
