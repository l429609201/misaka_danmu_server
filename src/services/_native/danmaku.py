"""显式批量调用，None 表示不支持本次输入，空列表表示成功。"""
from typing import Any

from .runtime import mark, resolve, supports_compact_xml


def generate_xml(comments: list[dict[str, Any]], episode_id: int, provider: str | None,
                 server: str | None, tag: str | None) -> str | None:
    """只传递计算需要的字段，不允许原生实现修改原始弹幕。"""
    func = resolve('generate_xml', len(comments) if isinstance(comments, list) else 0)
    if func is None or not provider or not server or type(episode_id) is not int or type(comments) is not list:
        return None
    try:
        # 新扩展按批读取字典，旧版仍使用原三元组协议。
        if supports_compact_xml():
            return func(comments, episode_id, provider, server, tag, compact=True)
        rows = [(c.get('p'), c.get('m', ''), str(c['cid']) if c.get('cid') is not None else None)
                for c in comments]
        return func(rows, episode_id, provider, server, tag)
    except (TypeError, OverflowError, UnicodeError):
        # 绑定不能表示的历史输入由原函数校验。
        return None


def parse_xml(content: str) -> list[dict[str, Any]] | None:
    """原生端只识别标准头的项目 XML，其他格式走原解析器。"""
    func = resolve('parse_xml', len(content))
    if func is None:
        return None
    try:
        if supports_compact_xml():
            return func(content, compact=True)
        rows = func(content)
    except (TypeError, UnicodeError):
        return None
    if rows is None:
        return None
    return [dict(p=p, m=m, t=t, cid=cid) for p, m, t, cid in rows]


def normalize_batch(comments: list[dict[str, Any]]) -> list[str] | None:
    """整批返回规范化属性，不跨语言逐条调用。"""
    func = resolve('normalize_batch', len(comments) if isinstance(comments, list) else 0)
    if func is None or type(comments) is not list:
        return None
    try:
        attrs = func([item.get('p', '') for item in comments])
    except (TypeError, UnicodeError):
        return None
    if attrs is not None and len(attrs) == len(comments):
        return attrs
    mark('invalid_output')
    return None
