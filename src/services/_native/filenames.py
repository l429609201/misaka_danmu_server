"""文件名原生解析；不支持的格式交由统一 Python 解析器。"""
from src.utils.parsing.filename_parser import (
    ParseResult, extract_season_episode, parse_filename as python_parse_filename,
)

from .runtime import mark, resolve


def parse_filename(filename: str) -> ParseResult | None:
    """将原生结果还原为完整的解析对象，保留独立的强制元数据字典。"""
    func = resolve('parse_filename', len(filename))
    row = func(filename) if func is not None else None
    if isinstance(row, dict) and row.get('title'):
        return ParseResult(**row)
    mark('invalid_output')
    return python_parse_filename(filename)


def extract_season_episode_batch(names: list[str]) -> list[tuple[int | None, int | None]]:
    """按输入顺序返回季集坐标，无匹配时返回 (None, None)。"""
    func = resolve('extract_season_episode_batch', len(names))
    rows = func(names) if func is not None else None
    if isinstance(rows, list) and len(rows) == len(names):
        # 无匹配是有效结果，只有外层 None 才需重新解析该项。
        if None not in rows:
            return rows
        mark('partial_fallback')
        return [row if row is not None else extract_season_episode(name)
                for name, row in zip(names, rows)]
    mark('invalid_output')
    return [extract_season_episode(name) for name in names]
