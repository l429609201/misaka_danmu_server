"""整集与分段下载共用的有界并发工具，不参与下载许可或配额计算。"""
import asyncio
from collections import deque
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar, copy_context
from functools import partial
from sys import getsizeof
from typing import Any, TypeVar
from weakref import WeakValueDictionary

from src.utils.diagnostics import telemetry

DOWNLOAD_CONCURRENCY = 5
_K = TypeVar('_K')
_V = TypeVar('_V')


@contextmanager
def share_segment_pool() -> Iterator[None]:
    """同一批分集共享五个分段名额，不在整集外层重复持有这些名额。"""
    token = _pool.set(_pool.get() or _Pipeline())
    try:
        yield
    finally:
        _pool.reset(token)


PARSE_CONCURRENCY = 2
WINDOW = DOWNLOAD_CONCURRENCY * 2
BUFFER_BUDGET = 16 * 1024 * 1024
# 限制所有任务的来源后处理；不挤占 DNS、文件写入和 Telegram 使用的默认执行器。
_BATCH_POOL = ThreadPoolExecutor(max_workers=PARSE_CONCURRENCY, thread_name_prefix='danmaku-format')
_SHARD_ROWS = 12000
# 每个事件循环独立限流；空闲时不切片，饱和时按片释放名额。
_batch_slots: WeakValueDictionary = WeakValueDictionary()


class _Pipeline:
    """同一批分集共享网络、等待解析的响应和解析并发预算。"""

    def __init__(self) -> None:
        self.network = asyncio.Semaphore(DOWNLOAD_CONCURRENCY)
        self.waiting = asyncio.Semaphore(DOWNLOAD_CONCURRENCY)
        self.parsers = asyncio.Semaphore(PARSE_CONCURRENCY)
        self.buffered = 0
        self.space = asyncio.Event()

    async def reserve(self, size: int) -> None:
        # 对超大单包允许独占，不能因单包超过队列预算永久等待。
        while self.buffered and self.buffered + size > BUFFER_BUDGET:
            self.space.clear()
            await self.space.wait()
        self.buffered += size


class _Lease:
    """分段进入解析器后可以归还网络名额；重试前重新获取。"""

    def __init__(self, pipeline: _Pipeline) -> None:
        self.pipeline = pipeline
        self.held = False

    async def acquire(self) -> None:
        await self.pipeline.network.acquire()
        self.held = True

    def release(self) -> None:
        if self.held:
            self.pipeline.network.release()
            self.held = False


_pool: ContextVar[_Pipeline | None] = ContextVar('comment_segment_pool', default=None)
_lease: ContextVar[_Lease | None] = ContextVar('segment_lease', default=None)


async def wait_shared_segment(pending: asyncio.Future[_V]) -> _V:
    """等待相同分片时归还网络槽，避免发起者解析完毕后无法重新取得名额。"""
    lease = _lease.get()
    if lease is None or not lease.held:
        return await asyncio.shield(pending)
    lease.release()
    try:
        return await asyncio.shield(pending)
    finally:
        if not asyncio.current_task().cancelling():
            await lease.acquire()


@asynccontextmanager
async def parsing_payload(data: Any) -> AsyncIterator[None]:
    """响应就绪后才交接。解析队列满时保留网络槽，向上游施加背压。"""
    lease = _lease.get()
    if lease is None or not lease.held:
        yield
        return
    pipe = lease.pipeline
    size = getsizeof(data)
    try:
        async with pipe.waiting:
            await pipe.reserve(size)
            lease.release()
            try:
                async with pipe.parsers:
                    yield
            finally:
                pipe.buffered -= size
                pipe.space.set()
    finally:
        # 解析后仍可能重试网络操作，须重新获取名额；取消时不再等待。
        if not lease.held and not asyncio.current_task().cancelling():
            await lease.acquire()


def _compute_slots() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    slots = _batch_slots.get(id(loop))
    if slots is None:
        slots = _batch_slots[id(loop)] = asyncio.Semaphore(PARSE_CONCURRENCY)
    return slots


async def run_compute(fn: Callable[..., _V], /, *args: Any, **kwargs: Any) -> _V:
    """来源解析、播放及其 Python 回退共用计算线程；取消等待不提前释放执行名额。"""
    loop = asyncio.get_running_loop()
    slots = _compute_slots()
    await slots.acquire()
    try:
        future = _BATCH_POOL.submit(copy_context().run, partial(fn, *args, **kwargs))
    except BaseException:
        slots.release()
        raise

    def finished(_: Any) -> None:
        # 等待方可能已取消并关闭循环，线程完成后不再向已关闭的循环投递。
        if not loop.is_closed():
            try:
                loop.call_soon_threadsafe(slots.release)
            except RuntimeError:
                if not loop.is_closed():
                    raise

    future.add_done_callback(finished)
    return await asyncio.wrap_future(future, loop=loop)


async def process_comment_batch(rows: Any, transform: Callable, *, independent: bool = False) -> Any:
    """全局去重或排序只做一次；有竞争时独立大列表按连续三片处理。"""
    slots = _compute_slots()

    async with parsing_payload(rows):
        if not independent or not isinstance(rows, list) or len(rows) < _SHARD_ROWS or not slots.locked():
            return await run_compute(transform, rows)
        # Python 纯计算受 GIL 限制，分片是为了避免某一集独占执行器，不并发复制三份输入。
        result = []
        for i in range(3):
            part = rows[len(rows) * i // 3:len(rows) * (i + 1) // 3]
            result.extend(await run_compute(transform, part))
        return result


async def iter_comment_segments(
    indices: Iterable[_K], fetch: Callable[[_K], Awaitable[_V]], *, interval: float = 0,
    window_size: int = WINDOW,
) -> AsyncIterator[tuple[_K, _V | Exception]]:
    """有界滑窗并发，按输入顺序交付。提前退出时由调用方用 aclosing 回收。"""
    if not 1 <= window_size <= WINDOW:
        raise ValueError('分段预取窗口超出限制')
    pending = iter(indices)
    pipe = _pool.get() or _Pipeline()
    loop = asyncio.get_running_loop()
    gate = asyncio.Lock()
    next_start = 0.0

    async def one(index: _K) -> _V | Exception:
        nonlocal next_start
        lease = _Lease(pipe)
        token = _lease.set(lease)
        try:
            if interval > 0:
                # 限速等待不占共享下载名额，获得名额后再记录实际启动时间。
                async with gate:
                    delay = next_start - loop.time()
                    if delay > 0:
                        with telemetry.download_timer('intervalWaitMs'):
                            await asyncio.sleep(delay)
                    await lease.acquire()
                    next_start = loop.time() + interval
            else:
                await lease.acquire()
            with telemetry.in_flight() as outcome:
                result = await fetch(index)
                if type(result) is dict and result.get('success') is False:
                    outcome['error'] = 'failed'
                return result
        except Exception as exc:
            return exc
        finally:
            lease.release()
            _lease.reset(token)

    # 不跨 yield 持有 TaskGroup，避免提前关闭生成器将 GeneratorExit 包成异常组。
    window: deque[tuple[_K, asyncio.Task]] = deque()
    try:
        while True:
            while len(window) < window_size:
                try:
                    index = next(pending)
                except StopIteration:
                    break
                telemetry.schedule_segments(1, DOWNLOAD_CONCURRENCY)
                window.append((index, loop.create_task(one(index), name='danmaku-segment')))
            if not window:
                break
            key, task = window[0]
            result = await task
            window.popleft()
            telemetry.consume_segment()
            yield key, result
            del task, result
    finally:
        for _, task in window:
            task.cancel()
        if window:
            await asyncio.gather(*(task for _, task in window), return_exceptions=True)
