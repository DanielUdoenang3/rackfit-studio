"""
Wakes the background worker.

The worker sleeps (and sends no database queries) while no try-on is running, so a serverless
database such as Neon can scale to zero. Starting a try-on wakes it.
"""
import asyncio
from typing import Optional

_event: Optional[asyncio.Event] = None


def _get() -> asyncio.Event:
    global _event
    if _event is None:
        _event = asyncio.Event()
    return _event


def wake() -> None:
    """Called when a try-on starts in this process."""
    _get().set()


async def wait() -> None:
    event = _get()
    await event.wait()
    event.clear()


def reset() -> None:
    """For tests."""
    global _event
    _event = None
