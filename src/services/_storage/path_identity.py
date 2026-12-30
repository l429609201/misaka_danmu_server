"""仅在一次文件检查中复用父目录解析；不跨写入复用文件身份。"""
import os
import stat
from pathlib import Path


def stored_path(raw: str, config: Path, danmaku: Path) -> tuple[Path, Path | None] | None:
    """映射历史存储格式，返回词法路径及必须校验的根目录。"""
    if not raw or '..' in raw or '\x00' in raw:
        return None
    for prefix, root in (('/app/config/', config), ('/data/images/', config / 'image')):
        if raw.startswith(prefix):
            part = raw[len(prefix):]
            if part.startswith('/') or (not part and prefix == '/data/images/'):
                return None
            return root / part, root
    if raw.startswith('/app/'):
        return Path(raw[5:]), None
    if os.name != 'nt' and len(raw) >= 3 and raw[1] == ':' and raw[2] in '/\\':
        _, sep, part = raw.replace('\\', '/').partition('/config/')
        if sep:
            return config / part, config
    if raw.startswith('/') or raw[1:2] == ':':
        return Path(raw), None
    for sep in ('/danmaku/', '\\danmaku\\'):
        if sep in raw:
            return danmaku / raw.split(sep, 1)[1], None
    if '/custom_danmaku/' in raw:
        return Path(raw.split('/custom_danmaku/', 1)[1]), None
    return None


def identity(path: Path, parents: dict[Path, Path]) -> tuple[Path, tuple[int, int] | None]:
    """普通文件只做一次 lstat；链接使用真实目标，缺失文件仍保留路径。"""
    parent = path.parent
    if parent not in parents:
        parents[parent] = parent.resolve()
    canonical = parents[parent] / path.name
    try:
        info = canonical.lstat()
        if stat.S_ISLNK(info.st_mode) or os.name == 'nt':
            canonical = path.resolve()
            info = canonical.stat()
        return canonical, (info.st_dev, info.st_ino)
    except FileNotFoundError:
        return canonical, None
