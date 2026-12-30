"""来源解析的纯 Python 参考工具，不依赖服务或原生组件。"""
import gzip
import io
import logging
import math
import zlib
from typing import Any, Callable
from xml.etree import ElementTree as ET

import brotli

from src.utils.danmaku.p_fields import normalize_p_attr
from src.utils.danmaku.progress import counted
from src.utils.parsing.scraper_xml import parse_scraper_xml

_LOG = logging.getLogger(__name__)
MAX_BYTES = 64 * 1024 * 1024
MAX_RECORDS = 500_000


def decompress(data: bytes, codec: str) -> bytes:
    """受限解压，拒绝截断数据。"""
    if codec == 'gzip':
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            result = stream.read(MAX_BYTES + 1)
    elif codec == 'brotli':
        decoder = brotli.Decompressor()
        if hasattr(decoder, 'can_accept_more_data'):
            chunks = decoder.process(data, output_buffer_limit=MAX_BYTES + 1)
            if len(chunks) > MAX_BYTES or not decoder.can_accept_more_data():
                raise ValueError('解压结果过大')
        else:
            chunks = bytearray()
            for start in range(0, len(data), 4096):
                chunks.extend(decoder.process(data[start:start + 4096]))
                if len(chunks) > MAX_BYTES:
                    raise ValueError('解压结果过大')
        if not decoder.is_finished():
            raise brotli.error('压缩流不完整')
        result = bytes(chunks)
    else:
        decoder = zlib.decompressobj(15 if codec == 'zlib' else -15)
        result = decoder.decompress(data, MAX_BYTES + 1)
        if not decoder.eof and len(result) <= MAX_BYTES:
            raise zlib.error('压缩流不完整')
    if len(result) > MAX_BYTES:
        raise ValueError('解压结果过大')
    return result


def lookup(value: Any, parts: list[str]) -> Any:
    """逐级读取已校验的对象路径。"""
    for key in parts:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def xml_comments(text: str, *, source: str, skip_admin: bool, precision: int, sort: bool,
                 on_records: Callable | None = None) -> list[dict]:
    """解析标准弹幕节点并保留原始标签。"""
    try:
        root = parse_scraper_xml(text, _LOG)
    except ET.ParseError:
        _LOG.warning('%s 弹幕 XML 解析失败', source)
        return []
    result = []
    # 只有请求进度时才计数；不另建节点列表，也不逐条调用异步回调。
    total = sum(1 for _ in root.iterfind('.//d')) if on_records else 0
    interval = max(1, total // 20)
    for index, node in enumerate(root.iterfind('.//d')):
        if on_records and index and index % interval == 0:
            on_records(index, total)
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


def records(value: Any, fields: dict, fmt: str, report: Callable | None = None) -> list[dict]:
    """按字段映射提取，不执行脚本、表达式或外部请求。"""
    if not isinstance(value, list) or len(value) > MAX_RECORDS:
        raise ValueError('预期记录数组或记录数超过限制')
    rows = []
    for item in counted(value, report):
        row = {}
        for key, spec in fields.items():
            if fmt == 'html':
                target = item.select_one(spec['selector']) if spec.get('selector') else item
                row[key] = None if target is None else (target.get(spec['attr']) if 'attr' in spec else target.get_text(strip=True))
            elif fmt == 'xml':
                row[key] = item.get(spec[1:]) if spec.startswith('@') else item.findtext(spec)
            else:
                row[key] = lookup(item, spec.split('.'))
        rows.append(row)
    return rows


def _integer(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def comments(rows: list[dict], source: str, options: dict, report: Callable | None = None) -> list[dict]:
    """将声明式记录转换为九段属性；时间单位由源显式指定。"""
    result = []
    divisor = 1000 if options.get('time_unit') == 'ms' else 1
    for row in counted(rows, report):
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
