"""解析原生适配；兼容旧扩展，运行时开关仍是唯一分流依据。"""
import json
from typing import Any, Callable

from google.protobuf.descriptor_pb2 import FileDescriptorSet
from google.protobuf.message import Message
from pydantic_core import from_json

from src.utils.diagnostics.telemetry import download_timer
from src.utils.parsing import payload as tools
from . import runtime


@runtime.tracked('decompress')
def decompress(data: bytes, codec: str, *, source: str) -> bytes:
    """解压上限同样适用于 Python 回退，拒绝截断的压缩流。"""
    func = runtime.resolve('decompress', len(data))
    if func is not None:
        result = func(data, codec, tools.MAX_BYTES)
        if result is not None:
            return result
    return tools.decompress(data, codec)


def _full_json(data: bytes | str, path: list[str]) -> tuple[Any] | None:
    # 直接生成 Python 对象，避免先完整构造 serde 树再逐项复制。
    try:
        return (from_json(data, cache_strings='keys'),)
    except ValueError:
        return None


@runtime.tracked('decode_json')
def decode_json(data: bytes | str, path: list[str], *, source: str) -> Any:
    """原生路径不可用时按原始 JSON 语义解码。"""
    func = runtime.resolve('decode_json', len(data), implementation=None if path else _full_json)
    if func is not None:
        raw = data.encode('utf-8', 'surrogatepass') if path and isinstance(data, str) else data
        result = func(raw, path)
        if result is not None:
            return result[0]
    return tools.lookup(json.loads(data), path)


@runtime.tracked('parse_danmaku_xml')
def xml_comments(text: str, *, source: str, skip_admin: bool, precision: int, sort: bool,
                  on_records: Callable[[int, int], None] | None = None) -> list[dict]:
    """仅在协议一致时使用原生内核；参考路径保留来源标签与原始元数据。"""
    func = runtime.resolve('parse_danmaku_xml', len(text))
    if func is not None and precision == 2 and sort:
        with download_timer('parseMs'):
            rows = func(text, source, skip_admin)
        if rows is not None:
            return [{'p': p, 'm': message} for p, message in rows]
    return tools.xml_comments(text, source=source, skip_admin=skip_admin, precision=precision,
                              sort=sort, on_records=on_records)


def _descriptor(cls: type[Message]) -> bytes:
    """按依赖顺序传递描述，不缓存来源动态生成的消息类。"""
    files = FileDescriptorSet()
    seen = set()

    def add(file: Any) -> None:
        if file.name not in seen:
            seen.add(file.name)
            for dep in file.dependencies:
                add(dep)
            file.CopyToProto(files.file.add())

    add(cls.DESCRIPTOR.file)
    return files.SerializeToString()


def extract(data: bytes | str, kind: str, schema: dict, *, source: str, options: dict | None) -> list | None:
    """原生融合提取只返回目标字段；依赖关闭或协议不兼容时走完整参考链。"""
    name = 'extract_' + kind
    operation = 'convert_danmaku' if options is not None else name

    @runtime.tracked(operation)
    def run(*, source: str) -> list | None:
        if (runtime.is_disabled(name) or (kind in ('json', 'embedded_json') and runtime.is_disabled('decode_json'))
                or (kind == 'embedded_json' and runtime.is_disabled('extract_json'))):
            runtime.mark('component_disabled')
            return None
        func = runtime.resolve(operation, len(data))
        if func is None:
            return None
        descriptor, message = b'', ''
        if kind == 'protobuf':
            cls = schema.get('message')
            if not isinstance(data, bytes) or not isinstance(cls, type) or not issubclass(cls, Message):
                return None
            descriptor, message = _descriptor(cls), cls.DESCRIPTOR.full_name
        elif kind in ('html', 'embedded_json') and isinstance(data, bytes):
            # 字节响应依赖 BeautifulSoup 的编码探测，不假定 UTF-8。
            return None
        fields = schema['fields']
        if not all(isinstance(k, str) for k in fields):
            return None
        conversion = None if options is None else (source, options.get('time_unit') == 'ms',
                                                  options.get('precision', 2), options.get('sort', True))
        try:
            if kind == 'json' and conversion is None:
                decoded = _full_json(data, [])
                if decoded is None:
                    return None
                path = schema.get('path', '')
                rows = tools.lookup(decoded[0], path.split('.') if path else [])
                return func(rows, list(fields.items())) if type(rows) is list else None
            raw = data.encode() if isinstance(data, str) else data
            result = func(raw, kind, schema.get('path', ''), json.dumps(fields), schema.get('selector', ''),
                          descriptor, message, conversion)
        except (UnicodeError, TypeError, ValueError):
            return None
        if conversion is not None and result is not None:
            return [{'p': p, 'm': m} for p, m in result]
        return result

    return run(source=source)
