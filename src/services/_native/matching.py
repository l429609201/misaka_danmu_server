"""搜索及后备匹配批量适配，业务词典和 Unicode 规则由 Python 保持。"""
import re

from thefuzz import fuzz

from src.utils.misc.converter import convert_title_t2s

from . import runtime

_BRACKETS = re.compile(r'[【】\[\]（）()]')


def normalize_search_titles(titles: list[str]) -> list[str]:
    """保留括号内容，按去括号、繁转简、转小写、统一空格及冒号的顺序处理。"""
    func = runtime.resolve('normalize_search_titles', len(titles))
    cleaned = func(titles) if func is not None else None
    if cleaned is None:
        cleaned = [_BRACKETS.sub('', title).strip() if title else '' for title in titles]

    # 多个来源常返回相同标题，整批内只转换一次；避免在 OpenCC 前删除分词空格。
    normalized = {
        title: (title if title.isascii() else convert_title_t2s(title)).lower().replace(' ', '').replace('：', ':').strip()
        for title in dict.fromkeys(cleaned)
    }
    return [normalized[title] for title in cleaned]


def fallback_match_scores(rows: list[tuple[int, bool, bool | None, bool | None]],
                          query: str | None = None, titles: list[str] | None = None) -> list[int]:
    """合并严格标题相似度、类型、年份和季度得分；None 表示不参与比较。"""
    func = runtime.resolve('fallback_match_scores', len(rows))
    if (query is None) != (titles is None):
        raise ValueError('查询标题和候选标题必须同时提供')
    if query is not None and titles is not None:
        if len(titles) != len(rows):
            raise ValueError('标题与评分行数不一致')
        if func is not None and runtime.supports_title_ratio():
            scores = func(rows, query, titles)
            if scores is not None:
                return scores
            func = None
        # 旧扩展仍接收预计算相似度；同名跨源只计算一次。
        ratios = {name: fuzz.ratio(query, name) for name in dict.fromkeys(titles)}
        rows = [(ratios[name], *row[1:]) for name, row in zip(titles, rows, strict=True)]
    scores = func(rows) if func is not None else None
    if scores is not None:
        return scores
    return [
        ratio + (1000 if kind else 0)
        + (0 if year is None else 50 if year else -200)
        + (0 if season is None else 500 if season else -500)
        for ratio, kind, year, season in rows
    ]
