"""Warm connections for drivers that block, each at work for one task at a time.

The work runs in a thread. When the task that waits for it is cancelled or runs out of time,
the engine is told to stop as well, so that no query keeps running for nobody.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Generic, TypeVar

C = TypeVar("C")
T = TypeVar("T")

STOPPING = 5.0      # seconds to wait for an engine that was told to stop


class Sessions(Generic[C]):
    """`stop` is called from another thread while `work` runs. `lost` says whether an error means that the connection is gone.

    `spent` says whether a connection can't be used again even though its work went well.
    """

    def __init__(self, connect: Callable[[], C], *, size: int, stop: Callable[[C], None], close: Callable[[C], None],
                 lost: Callable[[Exception], bool] = lambda exc: False, spent: Callable[[C], bool] = lambda conn: False) -> None:
        self._connect, self._stop, self._close, self._lost, self._spent = connect, stop, close, lost, spent
        self._idle: list[C] = []
        self._free = asyncio.Semaphore(size)
        self._threads = ThreadPoolExecutor(size + 2, thread_name_prefix="querion-source")

    async def warm(self) -> None:
        """Open the first connection, so that a wrong address shows at once and the first question doesn't wait."""
        async with self._free:
            if not self._idle:
                self._idle.append(await self._thread(self._connect))

    async def run(self, work: Callable[[C], T]) -> T:
        async with self._free:
            while True:
                reused = bool(self._idle)
                conn = self._idle.pop() if reused else await self._thread(self._connect)
                try:
                    result = await self._watch(conn, work)
                except Exception as exc:
                    if not self._lost(exc):
                        self._idle.append(conn)
                        raise
                    await self._let_go(conn)
                    if not reused:
                        raise
                    continue                    # it had gone stale while idle; a read is safe to repeat
                if self._spent(conn):
                    self._thread(functools.partial(self._quietly, conn))
                else:
                    self._idle.append(conn)
                return result

    async def close(self) -> None:
        while self._idle:
            await self._let_go(self._idle.pop())
        self._threads.shutdown(wait=False)

    async def _watch(self, conn: C, work: Callable[[C], T]) -> T:
        task = asyncio.ensure_future(self._thread(functools.partial(work, conn)))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            task.add_done_callback(lambda done: done.cancelled() or done.exception())
            await asyncio.shield(asyncio.ensure_future(self._halt(conn, task)))
            raise

    async def _halt(self, conn: C, task: asyncio.Future[Any]) -> None:
        with contextlib.suppress(Exception):
            await asyncio.wait_for(self._thread(functools.partial(self._stop, conn)), STOPPING)
        done, _ = await asyncio.wait({task}, timeout=STOPPING)
        if done:
            await self._let_go(conn)
        else:
            task.add_done_callback(lambda _: self._threads.submit(self._quietly, conn))

    async def _let_go(self, conn: C) -> None:
        await self._thread(functools.partial(self._quietly, conn))

    def _quietly(self, conn: C) -> None:
        with contextlib.suppress(Exception):
            self._close(conn)

    def _thread(self, work: Callable[[], Any]) -> asyncio.Future[Any]:
        return asyncio.get_running_loop().run_in_executor(self._threads, work)
