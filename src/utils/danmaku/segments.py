"""整集与分段下载共用的有界并发工具，不参与下载许可或配额计算。"""
import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from itertools import islice
from typing import TypeVar

from src.utils.diagnostics import telemetry

DOWNLOAD_CONCURRENCY = 5
_pool: ContextVar[asyncio.Semaphore | None] = ContextVar('comment_segment_pool', default=None)
_K = TypeVar('_K')
_V = TypeVar('_V')


@contextmanager
def share_segment_pool() -> Iterator[None]:
    """同一批分集共享五个分段名额，不在整集外层重复持有这些名额。"""
    token = _pool.set(_pool.get() or asyncio.Semaphore(DOWNLOAD_CONCURRENCY))
    try:
        yield
    finally:
        _pool.reset(token)


async def iter_comment_segments(
    indices: Iterable[_K], fetch: Callable[[_K], Awaitable[_V]], *, interval: float = 0,
) -> AsyncIterator[tuple[_K, _V | Exception]]:
    """每次最多预取五段，按输入顺序交付；退出后不再探测下一批。"""
    pending = iter(indices)
    pool = _pool.get() or asyncio.Semaphore(DOWNLOAD_CONCURRENCY)
    loop = asyncio.get_running_loop()
    gate = asyncio.Lock()
    next_start = 0.0

    async def one(index: _K) -> _V | Exception:
        nonlocal next_start
        async with pool:
            if interval > 0:
                # 只串行安排启动时间；网络等待可重叠。
                async with gate:
                    delay = next_start - loop.time()
                    if delay > 0:
                        with telemetry.download_timer('intervalWaitMs'):
                            await asyncio.sleep(delay)
                    next_start = loop.time() + interval
            try:
                # 在间隔等待后才算工作单元，网络并发由客户端独立测量。
                with telemetry.in_flight() as outcome:
                    result = await fetch(index)
                    # 某些来源以显式失败标记返回，而非向外抛异常。
                    if type(result) is dict and result.get('success') is False:
                        outcome['error'] = 'failed'
                    return result
            except Exception as exc:
                return exc

    while batch := list(islice(pending, DOWNLOAD_CONCURRENCY)):
        telemetry.schedule_segments(len(batch), DOWNLOAD_CONCURRENCY)
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(one(index)) for index in batch]
        for index, task in zip(batch, tasks, strict=True):
            telemetry.consume_segment()
            yield index, task.result()
        del tasks
