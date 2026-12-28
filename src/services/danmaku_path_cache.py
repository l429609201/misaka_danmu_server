"""弹幕路径引用缓存：把逐次保存的全库 Path.resolve()/stat 扫描降为增量缓存。

语义与原先逐条 ``resolve_fs_path`` + ``canonical_path`` + ``same_file_path`` 保持一致：
- 解析失败的引用按来源抛出原来的 ValueError（排除当前分集后仍检查其余引用）；
- 规范路径相等或已存在文件 inode 相同（硬链接/符号链接别名）都算冲突；
- 文件被本服务改写、删除、移动后主动失效对应缓存条目，下次检查重新解析/inode。
缓存只在内存中，不改变数据库结构，进程重启后自动重建。
"""

import os
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple


@dataclass(frozen=True)
class _ResolvedReference:
    """单条存储路径的解析缓存值；canonical 为 None 表示无法安全解析。"""

    canonical: Optional[Path]
    lexical: Optional[Path]
    inode: Optional[Tuple[int, int]]


@dataclass(frozen=True)
class PathReferenceSnapshot:
    """某一时刻全部引用的只读快照，查询不触碰文件系统之外的数据。"""

    entries: Tuple[Tuple[str, Any, Path], ...]
    failures: Tuple[Tuple[str, Any, str], ...]
    canonical_episode: Dict[Path, frozenset]
    canonical_local: frozenset
    inode_episode: Dict[Tuple[int, int], frozenset]
    inode_local: frozenset

    def validate(self, exclude_episode_id: Optional[int] = None) -> None:
        """按原顺序拒绝无法解析的引用；被排除分集的坏路径不阻塞自身保存。"""
        for kind, owner_id, _raw in self.failures:
            if kind == "episode":
                if owner_id == exclude_episode_id:
                    continue
                raise ValueError(f"分集 {owner_id} 路径无法解析，无法安全判断共享引用")
            raise ValueError("本地弹幕路径无法解析，无法安全判断共享引用")

    def canonical_paths(self, exclude_episode_id: Optional[int] = None) -> List[Path]:
        """兼容旧接口：返回排除指定分集后的规范路径列表。"""
        self.validate(exclude_episode_id)
        return [
            canonical for kind, owner_id, canonical in self.entries
            if not (kind == "episode" and owner_id == exclude_episode_id)
        ]

    def collides(self, canonical: Path, exclude_episode_id: Optional[int] = None) -> bool:
        """判断规范路径是否与任一未被排除的引用相同（含已存在文件的硬链接身份）。"""
        owners = self.canonical_episode.get(canonical)
        if owners and (
            exclude_episode_id is None
            or any(owner != exclude_episode_id for owner in owners)
        ):
            return True
        if canonical in self.canonical_local:
            return True
        try:
            info = os.stat(canonical)
        except FileNotFoundError:
            # 与原 same_file_path 一致：缺失文件只按规范路径判断。
            return False
        key = (info.st_dev, info.st_ino)
        owners = self.inode_episode.get(key)
        if owners and (
            exclude_episode_id is None
            or any(owner != exclude_episode_id for owner in owners)
        ):
            return True
        return key in self.inode_local


class DanmakuPathCache:
    """进程内原始路径 → (canonical, inode) 缓存；仅在变更锁或线程中更新。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._resolved: Dict[str, _ResolvedReference] = {}

    def invalidate_fs_path(self, path: Optional[Path]) -> None:
        """文件内容/目录项变化后移除指向同一规范路径的缓存条目。"""
        if path is None:
            return
        try:
            canonical = path.resolve()
        except (OSError, RuntimeError):
            canonical = None
        try:
            lexical = Path(os.path.abspath(path))
        except (OSError, ValueError):
            lexical = None
        if canonical is None and lexical is None:
            return
        with self._lock:
            stale = [
                raw for raw, item in self._resolved.items()
                if (canonical is not None and item.canonical == canonical)
                or (
                    lexical is not None
                    and (item.lexical == lexical or item.canonical == lexical)
                )
            ]
            for raw in stale:
                del self._resolved[raw]

    def build_snapshot(
        self,
        fs: Any,
        episodes: Sequence[Tuple[int, str]],
        local_paths: Sequence[str],
    ) -> PathReferenceSnapshot:
        """用当前数据库引用快照增量化缓存，并构建只读索引。"""
        active = {raw for _episode_id, raw in episodes} | set(local_paths)
        with self._lock:
            for raw in list(self._resolved):
                if raw not in active:
                    del self._resolved[raw]
            for raw in active:
                if raw in self._resolved:
                    continue
                self._resolved[raw] = self._resolve_one(fs, raw)
            entries: List[Tuple[str, Any, Path]] = []
            failures: List[Tuple[str, Any, str]] = []
            canonical_episode: Dict[Path, Set[int]] = {}
            canonical_local: Set[Path] = set()
            inode_episode: Dict[Tuple[int, int], Set[int]] = {}
            inode_local: Set[Tuple[int, int]] = set()
            for episode_id, raw in episodes:
                item = self._resolved[raw]
                if item.canonical is None:
                    failures.append(("episode", episode_id, raw))
                    continue
                entries.append(("episode", episode_id, item.canonical))
                canonical_episode.setdefault(item.canonical, set()).add(episode_id)
                if item.inode is not None:
                    inode_episode.setdefault(item.inode, set()).add(episode_id)
            for raw in local_paths:
                item = self._resolved[raw]
                if item.canonical is None:
                    failures.append(("local", None, raw))
                    continue
                entries.append(("local", None, item.canonical))
                canonical_local.add(item.canonical)
                if item.inode is not None:
                    inode_local.add(item.inode)
            return PathReferenceSnapshot(
                entries=tuple(entries),
                failures=tuple(failures),
                canonical_episode={
                    path: frozenset(ids) for path, ids in canonical_episode.items()
                },
                canonical_local=frozenset(canonical_local),
                inode_episode={
                    inode: frozenset(ids) for inode, ids in inode_episode.items()
                },
                inode_local=frozenset(inode_local),
            )

    @staticmethod
    def _resolve_one(fs: Any, raw: str) -> _ResolvedReference:
        """解析单条存储路径并记录 inode；仅在线程池中执行。"""
        path = fs.resolve_fs_path(raw)
        if path is None:
            return _ResolvedReference(None, None, None)
        canonical = fs.canonical_path(path)
        lexical = Path(os.path.abspath(path))
        inode = None
        try:
            info = os.stat(canonical)
            inode = (info.st_dev, info.st_ino)
        except OSError:
            # 缺失文件只参与规范路径比较；无法 stat 时不参与硬链接判断。
            inode = None
        return _ResolvedReference(canonical, lexical, inode)


_CACHE = DanmakuPathCache()


def build_path_snapshot(
    fs: Any,
    episodes: Sequence[Tuple[int, str]],
    local_paths: Sequence[str],
) -> PathReferenceSnapshot:
    """供编排层在线程池中调用的缓存快照构建入口。"""
    return _CACHE.build_snapshot(fs, episodes, local_paths)


def invalidate_path_cache(path: Optional[Path]) -> None:
    """供文件存储服务在写入/删除/移动完成后调用。"""
    _CACHE.invalidate_fs_path(path)
