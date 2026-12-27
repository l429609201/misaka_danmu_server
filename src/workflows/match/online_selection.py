"""文件名匹配后备的在线候选约束，不修改共享搜索结果。"""

from typing import Any, Optional

from src.schemas.media_types import is_movie_type, is_series_type
from src.services.rust_acceleration_service import get_rust_acceleration_service
from src.utils.parsing.filename_parser import is_movie_by_title


def online_type_matches(media_type: Optional[str], is_movie: bool) -> bool:
    """按电影或剧集形态验证，不覆盖综艺、短剧等具体类型。"""
    return is_movie_type(media_type) if is_movie else is_series_type(media_type)


def score_online_candidates(
    results: list[Any], *, title: str, is_movie: bool, year: int | str | None, season: int | None,
) -> dict[int, int]:
    """按候选对象缓存后备匹配分数，供排序、日志和传统匹配复用。"""
    rows = []
    titles = []
    for result in results:
        # 保留严格字符串相似度，不用会忽略额外词的 token_set_ratio。
        year_match = str(result.year) == str(year) if year and result.year else None
        season_match = None
        if not is_movie and season is not None and getattr(result, 'season', None) is not None:
            season_match = result.season == season
        titles.append(result.title)
        rows.append((0, online_type_matches(result.type, is_movie),
                     year_match, season_match))
    scores = get_rust_acceleration_service().fallback_match_scores(rows, title, titles)
    return {id(result): score for result, score in zip(results, scores, strict=True)}


def mapped_source_episode(
    candidate_season: Optional[int], season: int, episode: int, equivalence: Optional[dict],
) -> Optional[int]:
    """返回同季或有双向等价证据的源集号；明确不同季且无依据时拒绝。"""
    if candidate_season in (None, season):
        return episode
    if equivalence:
        for source, target in (("custom", "tmdb"), ("tmdb", "custom")):
            if (
                (equivalence.get(f"{source}_season"), equivalence.get(f"{source}_episode")) == (season, episode)
                and equivalence.get(f"{target}_season") == candidate_season
            ):
                return equivalence.get(f"{target}_episode")
    return None


def filter_online_series_candidates(
    results: list[Any], *, season: int, episode: int, before_mapping: bool = False,
    equivalence: Optional[dict] = None,
) -> list[Any]:
    """前置剔除电影；映射后再次校验类型和季度，所有选择分支共享同一候选集。"""
    kept = []
    for item in results:
        if is_movie_type(getattr(item, 'sourceType', None)) or is_movie_by_title(item.title):
            continue
        if before_mapping and item.type is None:
            kept.append(item)  # 未分类来源可由 AI 判型，但不能直接用于匹配。
        elif is_series_type(item.type) and (
            before_mapping or mapped_source_episode(item.season, season, episode, equivalence) is not None
        ):
            kept.append(item)
    return kept
