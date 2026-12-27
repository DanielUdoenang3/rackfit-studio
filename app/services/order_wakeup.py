"""Tells the order worker that an order was placed, so it can sleep (and let the database sleep) until then."""
import asyncio
from typing import Optional

_event: Optional[asyncio.Event] = None


def _get() -> asyncio.Event:
    global _event
    if _event is None:
        _event = asyncio.Event()
    return _event


def wake() -> None:
    _get().set()


async def wait(seconds: Optional[float]) -> None:
    """Until an order is placed, or `seconds` pass. None waits for an order, however long."""
    event = _get()
    try:
        await asyncio.wait_for(event.wait(), seconds)
    except asyncio.TimeoutError:
        pass
    event.clear()


def reset() -> None:
    """For tests."""
    global _event
    _event = None
