"""分片缓存的任务级刷新范围及内存预算，不访问外部存储。"""
import json
import time
from collections import OrderedDict
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

_bypass = ContextVar('bypass_segment_cache', default=False)


@contextmanager
def bypass_segment_cache() -> Iterator[None]:
    """强制刷新仅影响当前调用链及其子任务。"""
    token = _bypass.set(True)
    try:
        yield
    finally:
        _bypass.reset(token)


def segment_cache_bypassed() -> bool:
    """是否要求跳过已完成的弹幕窗口。"""
    return _bypass.get()


def encode_segment(value: Any) -> bytes | None:
    """保留原始二进制，JSON 仅接受可无损还原的来源快照。"""
    if isinstance(value, bytes):
        return b'B' + value
    try:
        raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode()
        return b'J' + raw if json.loads(raw) == value else None
    except (ValueError, TypeError, RecursionError, OverflowError):
        return None


def decode_segment(raw: bytes) -> Any:
    """各调用方单独还原结果，不共享可变弹幕对象。"""
    return raw[1:] if raw.startswith(b'B') else json.loads(raw[1:])


class SegmentCache:
    """由 CacheService 持有，各来源共用进程内 LRU；仅在事件循环内修改。"""

    def __init__(self) -> None:
        self.limit = 2000
        self.max_bytes = 16 * 1024 * 1024
        self.entries: OrderedDict[tuple, tuple[float, bytes]] = OrderedDict()
        self.size = 0
        self.writers: dict[tuple, object] = {}

    def pop(self, key: tuple) -> None:
        """失效时一并禁止旧请求回填。"""
        self.writers.pop(key, None)
        entry = self.entries.pop(key, None)
        if entry:
            self.size -= len(entry[1])

    def get(self, key: tuple) -> bytes | None:
        """更新访问顺序，不续期。"""
        entry = self.entries.get(key)
        if entry is not None:
            if time.monotonic() < entry[0]:
                self.entries.move_to_end(key)
                return entry[1]
            self.pop(key)
        return None

    def put(self, key: tuple, raw: bytes) -> None:
        """同时限制总窗口数和序列化字节数，超大单片不驱逐其他窗口。"""
        self.pop(key)
        if len(raw) > self.max_bytes:
            return
        while len(self.entries) >= self.limit or self.size + len(raw) > self.max_bytes:
            self.pop(next(iter(self.entries)))
        self.entries[key] = (time.monotonic() + 180, raw)
        self.size += len(raw)

    def clear(self, owner: object | None = None) -> None:
        """按来源实例释放，或在服务关闭时清空。"""
        for key in (*self.entries, *self.writers):
            if owner is None or key[0] is owner:
                self.pop(key)
