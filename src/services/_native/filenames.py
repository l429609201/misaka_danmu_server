"""本地弹幕库文件名批处理；不支持的单项保留 Python 完整数字语义。"""
from src.utils.parsing.filename_parser import extract_season_episode

from .runtime import resolve


def extract_season_episode_batch(names: list[str]) -> list[tuple[int | None, int | None]]:
    """按输入顺序返回季集坐标，无匹配时返回 (None, None)。"""
    func = resolve('extract_season_episode_batch', len(names))
    rows = func(names) if func is not None else None
    if isinstance(rows, list) and len(rows) == len(names):
        # 无匹配是有效结果，只有外层 None 才需重新解析该项。
        return [row if row is not None else extract_season_episode(name)
                for name, row in zip(names, rows)]
    return [extract_season_episode(name) for name in names]
