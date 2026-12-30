"""单次选择或清理专用的文件身份索引，不持有数据库会话。"""
from os.path import normcase
from pathlib import Path

from .path_identity import identity, stored_path


class ReferenceIndex:
    """只保留规范路径和需要比较的文件身份，扫描结束后随操作释放。"""

    def __init__(self, episodes: dict[int, str], local: list[str], config: Path,
                 danmaku: Path, exclude: int | None = None) -> None:
        self.paths: set[str] = set()
        self.inodes: set[tuple[int, int]] = set()
        parents: dict[Path, Path] = {}
        seen: set[str] = set()

        def add(raw: str, owner: str) -> None:
            if raw in seen:
                return
            mapped = stored_path(raw, config, danmaku)
            if mapped is None:
                raise ValueError(f'{owner}路径无法解析，无法安全判断共享引用')
            path, root = mapped
            canonical, inode = identity(path, parents)
            if root is not None:
                if root not in parents:
                    parents[root] = root.resolve()
                if not canonical.is_relative_to(parents[root]):
                    raise ValueError(f'{owner}路径无法解析，无法安全判断共享引用')
            seen.add(raw)
            self.paths.add(normcase(canonical))
            if inode is not None:
                self.inodes.add(inode)

        for episode_id, raw in episodes.items():
            if episode_id != exclude:
                add(raw, f'分集 {episode_id} ')
        for raw in local:
            add(raw, '本地弹幕')

    def references(self, path: Path) -> bool:
        """缺失时仍比较规范路径；访问拒绝或挂载错误不能视为无引用。"""
        return self._contains(path.resolve())

    def _contains(self, canonical: Path) -> bool:
        if normcase(canonical) in self.paths:
            return True
        try:
            info = canonical.stat()
        except FileNotFoundError:
            return False
        return (info.st_dev, info.st_ino) in self.inodes

    def select(self, path: Path, episode_id: int) -> Path:
        """共享写入分离，候选路径不能占用已有目录项或其他缺失引用。"""
        path = path.resolve()
        if not self._contains(path):
            return path
        index = 0
        while True:
            suffix = f'_{index}' if index else ''
            candidate = path.with_name(f'{path.stem}_episode_{episode_id}{suffix}{path.suffix}')
            try:
                candidate.lstat()
            except FileNotFoundError:
                if normcase(candidate) not in self.paths:
                    return candidate
            index += 1
