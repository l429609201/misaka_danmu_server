"""下载阶段进度映射；每个任务持有自己的回调，不共享来源实例状态。"""
import asyncio
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar, copy_context
from time import monotonic
from typing import Any

Progress = Callable[[float, str], Awaitable[None]]


def progress_range(callback: Progress, start: float, end: float, prefix: str = '') -> Progress:
    """将源内百分比限制到当前阶段，重试不回退，保留保存阶段的空间。"""
    last = start

    async def report(percent: float, message: str) -> None:
        nonlocal last
        last = max(last, start + (end - start) * min(100, max(0, percent)) / 100)
        await callback(int(last), prefix + message)

    return report


class BatchProgress:
    """按条目累计进度，串行回传，避免并发完成或重试导致进度跳变。"""

    def __init__(self, callback: Progress, total: int, start: int, end: int) -> None:
        self._callback = callback
        self._values = [0.] * total
        self._lock = asyncio.Lock()
        self._done = 0.
        self._start = start
        self._span = end - start
        self.current = start

    async def report(self, index: int, percent: float, message: str) -> None:
        """只累计本条目的新增进度；相同百分比仍允许更新阶段说明。"""
        async with self._lock:
            value = max(self._values[index], min(100., percent))
            self._done += value - self._values[index]
            self._values[index] = value
            total = len(self._values)
            self.current = self._start + int(self._done * self._span / (100 * total))
            await self._callback(self.current, f'[{index + 1}/{total}] {message}')

    def item(self, index: int, label: str) -> Progress:
        """固定条目编号，避免并发回调误用循环变量。"""
        async def report(percent: float, message: str) -> None:
            await self.report(index, percent, f'{label}：{message}')

        return report


class WorkProgress:
    """工作线程发布不可变快照，事件循环低频读取；原生回退时切换到新阶段。"""

    def __init__(self, label: str) -> None:
        self._state = (label, 0, 100, 0, 0, None)

    def stage(self, label: str, start: int, end: int) -> None:
        """没有总量的操作只展示真实阶段。"""
        self._state = (label, start, end, 0, 0, None)

    def __call__(self, done: int, total: int) -> None:
        self._state = (*self._state[:3], done, total, None)

    def watch(self, counter: Any, unit: str) -> None:
        """不跨语言逐条调用；计量单位由原生操作决定。"""
        self._state = (*self._state[:3], 0, 0, (counter, unit))

    def snapshot(self, span: int) -> tuple[int, str]:
        """保留最终成功事件的进度，不将扫描结束视为已完成。"""
        label, start, end, done, total, native = self._state
        unit = '条'
        if native:
            counter, unit = native
            done, total = counter.snapshot()
        ratio = start
        if total:
            ratio += (end - start) * min(done, total) / total
            label += f' ({done}/{total} {unit})'
        return int(span * ratio / 100), label


_work: ContextVar[WorkProgress | None] = ContextVar('batch_work', default=None)


def current_work() -> WorkProgress | None:
    """仅在显式请求进度的工作线程中提供计数器。"""
    return _work.get()


def counted(rows: list, report: Callable | None = None) -> Iterator:
    """无进度时直接迭代，批量转换只更新约二十次。"""
    report = report or current_work()
    if report is None:
        return iter(rows)

    def iterate() -> Iterator:
        total = len(rows)
        step = max(1, total // 20)
        for i, row in enumerate(rows, 1):
            yield row
            if i % step == 0 or i == total:
                report(i, total)
    return iterate()


async def run_with_progress(func: Callable, callback: Progress, start: int, end: int, label: str,
                            *, sample: bool = True) -> Any:
    """串行采样同步计算，取消或异常时绝不发送成功进度。"""
    if not 0 <= start < end <= 100:
        raise ValueError('进度区间无效')
    await callback(start, label)
    # 一次性解码没有可轮询的内部数据，不为它分配计数器和定时器。
    if not sample:
        result = await asyncio.to_thread(func, None)
        await callback(end, f'{label}结束')
        return result
    work = WorkProgress(label)
    context = copy_context()
    context.run(_work.set, work)
    future = asyncio.get_running_loop().run_in_executor(None, context.run, func, work)
    sent = (start, label)
    try:
        while not future.done():
            completed, _ = await asyncio.wait({future}, timeout=0.5)
            if completed:
                break
            offset, message = work.snapshot(end - start - 1)
            snapshot = (max(sent[0], start + offset), message)
            if snapshot != sent:
                await callback(*snapshot)
                sent = snapshot
        result = future.result()
    finally:
        future.cancel()
    await callback(end, f'{label}结束' + (f'，共 {len(result)} 条' if isinstance(result, list) else ''))
    return result


class DownloadProgress:
    """来源负责分段比例；并发子解析只补充阶段，不争用分集百分比。"""

    def __init__(self, callback: Progress) -> None:
        self.callback = callback
        self.lock = asyncio.Lock()
        self.percent = 0
        self.last = 0.
        self.active = True

    async def report(self, percent: float, message: str) -> None:
        """整集真正返回前预留最后一个百分点，重试不回退。"""
        async with self.lock:
            if self.active:
                self.percent = max(self.percent, min(percent, 99))
                self.last = monotonic()
                await self.callback(self.percent, message)

    async def detail(self, _: float, message: str) -> None:
        """高并发时合并短暂的子阶段，避免每段都触发持久化。"""
        async with self.lock:
            if self.active and monotonic() - self.last >= 0.5:
                self.last = monotonic()
                await self.callback(self.percent, message)


_download: ContextVar[DownloadProgress | None] = ContextVar('source_progress', default=None)


@contextmanager
def download_progress(callback: Progress | None) -> Iterator[Progress | None]:
    """仅当前下载及其分段继承进度，退出时解除作用域。"""
    scope = DownloadProgress(callback) if callback else None
    token = _download.set(scope)
    try:
        yield scope.report if scope else None
    finally:
        if scope:
            scope.active = False
        _download.reset(token)


def parser_progress() -> Progress | None:
    """显式区间优先；未指明区间时只更新描述。"""
    scope = _download.get()
    return scope.detail if scope and scope.active else None
