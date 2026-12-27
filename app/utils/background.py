"""
Work that should not keep the shopper waiting, such as sending an email.

Tasks are kept in a set (asyncio only holds weak references, so an unkept task can disappear
half way) and main.py waits for them at shutdown.
"""
import asyncio
import logging
from typing import Coroutine, Set

log = logging.getLogger(__name__)

_tasks: Set[asyncio.Task] = set()


def _done(task: asyncio.Task) -> None:
    _tasks.discard(task)
    if not task.cancelled() and task.exception():
        log.error("background task failed", exc_info=task.exception())


def run_soon(work: Coroutine) -> None:
    task = asyncio.create_task(work)
    _tasks.add(task)
    task.add_done_callback(_done)


async def finish_background(timeout: float = 15.0) -> None:
    if _tasks:
        await asyncio.wait(list(_tasks), timeout=timeout)
