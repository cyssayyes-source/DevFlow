"""Wait for synchronous operations to finish before releasing lifecycle resources."""

import asyncio
from collections.abc import Callable


async def run_joined_worker[T](work: Callable[[], T]) -> T:
    """Keep the caller's lifecycle operation open until the original thread exits."""
    task = asyncio.create_task(asyncio.to_thread(work))
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            cancelled = True
        except Exception:
            break
    result = task.result()
    if cancelled:
        raise asyncio.CancelledError
    return result
