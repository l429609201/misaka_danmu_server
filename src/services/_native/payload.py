"""来源共用的格式分发与兼容处理，所有工具均为显式登记的本地解析器。"""
import gzip
import io
import json
import logging
import math
import re
import zlib
from typing import Any
from xml.etree import ElementTree as ET

import brotli
from bs4 import BeautifulSoup
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import Message
from pydantic_core import from_json

from src.utils.danmaku.p_fields import normalize_p_attr
from src.utils.diagnostics.telemetry import download_timer
from src.utils.parsing.scraper_xml import parse_scraper_xml
from . import runtime

_LOG = logging.getLogger(__name__)
_MAX_BYTES = 64 * 1024 * 1024
_MAX_RECORDS = 500_000
# 每种组合只接受约定的 schema 键，禁止按传入名称反射调用。
_TOOLS = {
    ('bytes', 'decode'): set(), ('json', 'decode'): set(), ('xml', 'decode'): set(),
    ('html', 'decode'): set(), ('protobuf', 'decode'): {'message'},
    ('json', 'extract'): {'path', 'fields'}, ('xml', 'extract'): {'path', 'fields'},
    ('html', 'extract'): {'selector', 'fields'}, ('html', 'embedded_json'): {'selector', 'path', 'fields'},
    ('protobuf', 'extract'): {'message', 'path', 'fields'},
    ('json', 'danmaku'): {'path', 'fields'}, ('xml', 'danmaku'): {'protocol', 'path', 'fields'},
    ('protobuf', 'danmaku'): {'message', 'path', 'fields'},
}


@runtime.tracked('decompress')
def _decompress(data: bytes, codec: str, *, source: str) -> bytes:
    """解压上限同样适用于 Python 回退，拒绝截断的压缩流。"""
    func = runtime.resolve('decompress', len(data))
    if func is not None:
        result = func(data, codec, _MAX_BYTES)
        if result is not None:
            return result
    if codec == 'gzip':
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            result = stream.read(_MAX_BYTES + 1)
    elif codec == 'brotli':
        decoder = brotli.Decompressor()
        if hasattr(decoder, 'can_accept_more_data'):
            chunks = decoder.process(data, output_buffer_limit=_MAX_BYTES + 1)
            if len(chunks) > _MAX_BYTES or not decoder.can_accept_more_data():
                raise ValueError('解压结果过大')
        else:
            chunks = bytearray()
            for start in range(0, len(data), 4096):
                chunks.extend(decoder.process(data[start:start + 4096]))
                if len(chunks) > _MAX_BYTES:
                    raise ValueError('解压结果过大')
        if not decoder.is_finished():
            raise brotli.error('压缩流不完整')
        result = bytes(chunks)
    else:
        decoder = zlib.decompressobj(15 if codec == 'zlib' else -15)
        result = decoder.decompress(data, _MAX_BYTES + 1)
        if not decoder.eof and len(result) <= _MAX_BYTES:
            raise zlib.error('压缩流不完整')
    if len(result) > _MAX_BYTES:
        raise ValueError('解压结果过大')
    return result


def _lookup(value: Any, parts: list[str]) -> Any:
    for key in parts:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def _full_json(data: bytes | str, path: list[str]) -> tuple[Any] | None:
    # 直接生成 Python 对象，避免先完整构造 serde 树再逐项复制。
    try:
        return (from_json(data, cache_strings='keys'),)
    except ValueError:
        return None


@runtime.tracked('decode_json')
def _json(data: bytes | str, path: list[str], *, source: str) -> Any:
    func = runtime.resolve('decode_json', len(data), implementation=None if path else _full_json)
    if func is not None:
        raw = data.encode('utf-8', 'surrogatepass') if path and isinstance(data, str) else data
        result = func(raw, path)
        if result is not None:
            return result[0]
    return _lookup(json.loads(data), path)


@runtime.tracked('parse_danmaku_xml')
def _xml_comments(text: str, *, source: str, skip_admin: bool, precision: int, sort: bool) -> list[dict]:
    """仅在协议一致时使用原生内核；参考路径保留来源标签与原始元数据。"""
    func = runtime.resolve('parse_danmaku_xml', len(text))
    if func is not None and precision == 2 and sort:
        with download_timer('parseMs'):
            rows = func(text, source, skip_admin)
        if rows is not None:
            return [{'p': p, 'm': message} for p, message in rows]
    try:
        root = parse_scraper_xml(text, _LOG)
    except ET.ParseError:
        _LOG.warning('%s 弹幕 XML 解析失败', source)
        return []
    result = []
    for node in root.iterfind('.//d'):
        attr, message = node.get('p', ''), (node.text or '').strip()
        parts = attr.split(',')
        if len(parts) < 4 or not message or (skip_admin and 'admins' in attr):
            continue
        try:
            parts[0] = str(round(float(parts[0]), precision))
            int(parts[1])
            int(parts[3])
        except ValueError:
            continue
        fields = normalize_p_attr(','.join(parts), source, input_format='bilibili').split(',')
        fields[6] = f'[{source}]'
        result.append({'p': ','.join(fields), 'm': message})
    if sort:
        result.sort(key=lambda c: float(c['p'].partition(',')[0]))
    return result


def _records(value: Any, fields: dict, fmt: str) -> list[dict]:
    """按字段映射提取，不执行脚本、表达式或外部请求。"""
    if not isinstance(value, list) or len(value) > _MAX_RECORDS:
        raise ValueError('预期记录数组或记录数超过限制')
    rows = []
    for item in value:
        row = {}
        for key, spec in fields.items():
            if fmt == 'html':
                target = item.select_one(spec['selector']) if spec.get('selector') else item
                row[key] = None if target is None else (target.get(spec['attr']) if 'attr' in spec else target.get_text(strip=True))
            elif fmt == 'xml':
                row[key] = item.get(spec[1:]) if spec.startswith('@') else item.findtext(spec)
            else:
                row[key] = _lookup(item, spec.split('.'))
        rows.append(row)
    return rows


def _integer(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _comments(rows: list[dict], source: str, options: dict) -> list[dict]:
    """将声明式记录转换为九段属性；时间单位由源显式指定。"""
    result = []
    divisor = 1000 if options.get('time_unit') == 'ms' else 1
    for row in rows:
        if not row.get('text') or row.get('time') is None:
            continue
        try:
            stamp = round(float(row['time']) / divisor, options.get('precision', 2))
        except (ValueError, TypeError, OverflowError):
            continue
        if not math.isfinite(stamp):
            continue
        mode = _integer(row.get('mode'), 1)
        size = _integer(row.get('size'), 25)
        color = _integer(row.get('color'), 16777215)
        attr = normalize_p_attr(
            f'{stamp},{mode},{size},{color},0,0,0,0,0',
            source, input_format='bilibili', comment_id=row.get('id'),
        )
        result.append({'p': attr, 'm': str(row['text'])})
    if options.get('sort', True):
        result.sort(key=lambda c: float(c['p'].partition(',')[0]))
    return result


def parse_payload(data: bytes | str, *, source: str, format: str, operation: str = 'decode',
                  compression: str | None = None, schema: dict | None = None,
                  options: dict | None = None) -> Any:
    """根据格式、操作和来源声明执行解压、解码、字段提取或弹幕转换。"""
    schema = {} if schema is None else schema
    options = {} if options is None else options
    keys = _TOOLS.get((format, operation))
    if keys is None or not isinstance(schema, dict) or schema.keys() - keys:
        raise ValueError('不支持的格式、操作或字段规则')
    if not isinstance(source, str) or not re.fullmatch(r'[\w.-]{1,80}', source):
        raise ValueError('来源标识无效')
    if not isinstance(data, (bytes, str)) or len(data) > _MAX_BYTES:
        raise ValueError('响应类型无效或超出大小限制')
    if compression not in (None, 'gzip', 'deflate', 'zlib', 'brotli') or (compression and not isinstance(data, bytes)):
        raise ValueError('压缩格式无效或输入不是字节')
    protocol = schema.get('protocol')
    fields = schema.get('fields', {})
    path = schema.get('path', '')
    if not isinstance(path, str) or len(path) > 1024 or not isinstance(fields, dict) or len(fields) > 128:
        raise ValueError('路径或字段映射无效')
    if protocol is not None and (protocol != 'bilibili' or set(schema) != {'protocol'}):
        raise ValueError('不支持的弹幕协议或混用字段规则')
    if operation == 'danmaku' and not protocol and not {'time', 'text'} <= fields.keys():
        raise ValueError('弹幕记录必须声明 time 和 text')
    allowed = {'sort', 'precision', 'skip_admin' if protocol else 'time_unit'} if operation == 'danmaku' else set()
    if not isinstance(options, dict) or options.keys() - allowed or any(
            type(options.get(k, False)) is not bool for k in ('sort', 'skip_admin')):
        raise ValueError('解析选项无效')
    precision = options.get('precision', 2)
    if type(precision) is not int or not 0 <= precision <= 9 or options.get('time_unit', 's') not in ('ms', 's'):
        raise ValueError('时间精度或单位无效')
    if format == 'html' and operation != 'decode':
        if not isinstance(schema.get('selector'), str) or not schema['selector']:
            raise ValueError('缺少 HTML 选择器')
    if format == 'html' and operation == 'extract':
        if not fields or any(not isinstance(v, dict) or v.keys() - {'selector', 'attr', 'text'} for v in fields.values()):
            raise ValueError('HTML 字段选择器无效')
    elif any(not isinstance(v, str) or not v for v in fields.values()):
        raise ValueError('字段路径无效')
    if compression:
        data = _decompress(data, compression, source=source)
    parts = path.split('.') if path else []
    if format == 'bytes':
        if not isinstance(data, bytes):
            raise ValueError('需要字节输入')
        return data
    if format == 'html':
        tree = BeautifulSoup(data, 'lxml')
        if operation == 'decode':
            return tree
        if operation == 'extract':
            return _records(tree.select(schema['selector'], limit=_MAX_RECORDS + 1), fields, format)
        node = tree.select_one(schema['selector'])
        if node is None:
            return None
        data = node.string or ''
    if format in ('json', 'html'):
        value = _json(data, parts, source=source)
    elif format == 'protobuf':
        cls = schema.get('message')
        if not isinstance(cls, type) or not issubclass(cls, Message) or not isinstance(data, bytes):
            raise ValueError('需要 Protobuf 消息类和字节输入')
        message = cls()
        message.ParseFromString(data)
        if operation == 'decode':
            return message
        value = _lookup(MessageToDict(message, preserving_proto_field_name=True), parts)
    else:
        text = data.decode('utf-8-sig') if isinstance(data, bytes) else data
        if protocol:
            return _xml_comments(text, source=source, skip_admin=options.get('skip_admin', False),
                                 precision=precision, sort=options.get('sort', True))
        root = parse_scraper_xml(text, _LOG)
        if operation == 'decode':
            return root
        if not path or not fields:
            raise ValueError('XML 提取需要路径与字段映射')
        relative = path.lstrip('/').removeprefix(root.tag + '/')
        if not re.fullmatch(r'(?:[\w.-]+/)*[\w.-]+', relative) or '..' in relative:
            raise ValueError('XML 只支持子节点路径')
        value = root.findall(relative)
    if not fields or value is None:
        return value
    rows = _records(value, fields, 'json' if operation == 'embedded_json' else format)
    return _comments(rows, source, options) if operation == 'danmaku' else rows
