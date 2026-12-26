"""只保留进程内开关，工具调用不查询配置服务。"""
from typing import Any, Callable

try:
    # 镜像中的组件与流控同级，仅在缺少该模块时兼容开发环境安装的 wheel。
    try:
        import src.misaka_danmu_rust as _extension
    except ModuleNotFoundError as missing:
        if missing.name != 'src.misaka_danmu_rust':
            raise
        import misaka_danmu_rust as _extension
except (ImportError, OSError, RuntimeError) as exc:
    _extension = None
    _error = str(exc)
else:
    _error = ''

_enabled = False
_operations = ('generate_xml', 'parse_xml', 'normalize_batch', 'sample_indices',
               'format_output', 'repeat_indices', 'filter_literals', 'candidate_masks',
               'merge_order', 'adjust_times')


def configure(enabled: bool) -> None:
    """原子替换本进程的同步开关。"""
    global _enabled
    _enabled = enabled


def resolve(name: str) -> Callable[..., Any] | None:
    """仅分发接口版本兼容且已实现的已知函数。"""
    if not _enabled or name not in _operations or getattr(_extension, 'API_VERSION', None) != 1:
        return None
    func = getattr(_extension, name, None)
    return func if callable(func) else None


def status() -> dict[str, Any]:
    """区分配置意图、二进制可用性和实际生效状态。"""
    supported = [key for key in _operations if getattr(_extension, 'API_VERSION', None) == 1
                 and callable(getattr(_extension, key, None))]
    return dict(configured=_enabled, available=bool(supported), enabled=_enabled and bool(supported),
                api_version=getattr(_extension, 'API_VERSION', None),
                version=getattr(_extension, 'VERSION', None), capabilities=supported, import_error=_error)
