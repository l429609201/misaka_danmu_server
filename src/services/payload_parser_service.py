"""校验来源解析声明，按真正执行的操作分配进度。"""
import logging
import re
from typing import Any, Callable

from bs4 import BeautifulSoup
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import Message

from src.services._native import payload as native
from src.services._native.runtime import external_decode
from src.utils.parsing import payload as tools
from src.utils.parsing.scraper_xml import parse_scraper_xml

_LOG = logging.getLogger(__name__)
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


def parse_payload(data: bytes | str, *, source: str, format: str, operation: str = 'decode',
                  compression: str | None = None, schema: dict | None = None,
                  options: dict | None = None, on_records: Callable[[int, int], None] | None = None) -> Any:
    """根据格式、操作和来源声明执行解压、解码、字段提取或弹幕转换。"""
    schema = {} if schema is None else schema
    options = {} if options is None else options
    keys = _TOOLS.get((format, operation))
    if keys is None or not isinstance(schema, dict) or schema.keys() - keys:
        raise ValueError('不支持的格式、操作或字段规则')
    if not isinstance(source, str) or not re.fullmatch(r'[\w.-]{1,80}', source):
        raise ValueError('来源标识无效')
    if not isinstance(data, (bytes, str)) or len(data) > tools.MAX_BYTES:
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
    # 一次性解码无法测量内部数量；有记录时按提取和转换分配剩余区间。
    stage = getattr(on_records, 'stage', None)
    if compression:
        if stage:
            stage(f'解压 {compression} 数据', 0, 15)
        data = native.decompress(data, compression, source=source)
    if stage and format != 'bytes':
        stage(f'解析 {format.upper()} 数据', 15 if compression else 0, 100 if protocol else 30)
    parts = path.split('.') if path else []
    if format == 'bytes':
        if not isinstance(data, bytes):
            raise ValueError('需要字节输入')
        return data
    # decode 需要返回可继续操作的原库对象，不做两次 DOM/消息构造。
    if fields and not protocol and operation != 'decode' and (format != 'xml' or path):
        kind = 'embedded_json' if operation == 'embedded_json' else format
        if stage:
            stage(f'解析并提取 {format.upper()} 记录', 15 if compression else 0, 100)
        result = native.extract(data, kind, schema, source=source, options=options if operation == 'danmaku' else None)
        if result is not None:
            return result
        if stage:
            stage(f'兼容解析 {format.upper()} 数据', 15 if compression else 0, 30)
    if format == 'html':
        with external_decode('BeautifulSoup / lxml', source):
            tree = BeautifulSoup(data, 'lxml')
        if operation == 'decode':
            return tree
        if operation == 'extract':
            if stage:
                stage('提取 HTML 节点', 30, 100)
            return tools.records(tree.select(schema['selector'], limit=tools.MAX_RECORDS + 1), fields, format, on_records)
        node = tree.select_one(schema['selector'])
        if node is None:
            return None
        data = node.string or ''
    if format in ('json', 'html'):
        value = native.decode_json(data, parts, source=source)
    elif format == 'protobuf':
        cls = schema.get('message')
        if not isinstance(cls, type) or not issubclass(cls, Message) or not isinstance(data, bytes):
            raise ValueError('需要 Protobuf 消息类和字节输入')
        message = cls()
        # 具体实现由 Google Protobuf 运行环境决定，不假定 upb，也不算作 Rust 字段提取。
        with external_decode('Google Protobuf', source):
            message.ParseFromString(data)
        if operation == 'decode':
            return message
        value = tools.lookup(MessageToDict(message, preserving_proto_field_name=True), parts)
    else:
        text = data.decode('utf-8-sig') if isinstance(data, bytes) else data
        if protocol:
            return native.xml_comments(text, source=source, skip_admin=options.get('skip_admin', False),
                                 precision=precision, sort=options.get('sort', True), on_records=on_records)
        with external_decode('ElementTree', source):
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
    if stage:
        stage('提取字段', 30, 60 if operation == 'danmaku' else 100)
    rows = tools.records(value, fields, 'json' if operation == 'embedded_json' else format, on_records)
    if stage and operation == 'danmaku':
        stage('转换弹幕', 60, 100)
    return tools.comments(rows, source, options, on_records) if operation == 'danmaku' else rows
