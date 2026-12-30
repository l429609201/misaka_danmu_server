"""
匹配相关辅助函数

包含：
- _build_match_info_from_row: 从查询结果构建 DandanMatchInfo
- _matched_response_from_row: 构建已匹配的响应
- parse_filename_for_match: 从文件名解析番剧信息
"""

import logging
from dataclasses import asdict
from typing import Dict, Any, Optional

from thefuzz import fuzz

from src.schemas.media_types import is_movie_type
from src.schemas.dandan import DandanMatchInfo, DandanMatchResponse
from src.schemas.dandan.constants import DANDAN_TYPE_MAPPING, DANDAN_TYPE_DESC_MAPPING
from src.services.rust_acceleration_service import get_rust_acceleration_service

logger = logging.getLogger(__name__)


def _build_match_info_from_row(res: Dict[str, Any]) -> DandanMatchInfo:
    """从库内查询结果行(dict)构建单条 DandanMatchInfo。

    统一收口"库内/TMDB映射"等场景里重复的 DandanMatchInfo 构造逻辑，
    避免多处复制粘贴 DANDAN_TYPE_MAPPING 转换 + 字段赋值。
    """
    return DandanMatchInfo(
        episodeId=res['episodeId'],
        animeId=res['animeId'],
        animeTitle=res['animeTitle'],
        episodeTitle=res['episodeTitle'],
        type=DANDAN_TYPE_MAPPING.get(res.get('type'), "other"),
        typeDescription=DANDAN_TYPE_DESC_MAPPING.get(res.get('type'), "其他"),
        imageUrl=res.get('imageUrl'),
    )


def _matched_response_from_row(res: Dict[str, Any], log_label: str) -> DandanMatchResponse:
    """从库内结果行构建"已匹配(isMatched=True)"的 DandanMatchResponse。"""
    response = DandanMatchResponse(isMatched=True, matches=[_build_match_info_from_row(res)])
    logger.info(f"发送匹配响应 ({log_label}): {response.model_dump_json(indent=2)}")
    return response


def library_match_response(
    rows: list[Dict[str, Any]], title: str, episodic_intent: bool, *, mapped: bool,
) -> Optional[DandanMatchResponse]:
    """按标题、别名与收藏排序；多作品只给出候选，不把收藏源当成作品身份。"""
    def normalize(value: str) -> str:
        return ''.join(value.casefold().replace('：', ':').split())

    target = normalize(title)
    ranked = []
    seen = set()
    for row in rows:
        if episodic_intent and is_movie_type(row.get('type')):
            continue
        if row['episodeId'] in seen:
            continue
        names = [normalize(row[key]) for key in (
            'animeTitle', 'nameEn', 'nameJp', 'nameRomaji', 'aliasCn1', 'aliasCn2', 'aliasCn3',
        ) if row.get(key)]
        # TMDB 映射本身提供作品关联，不要求库内译名也与文件名雷同。
        if not mapped and not any(fuzz.partial_ratio(name, target) > 85 for name in names):
            continue
        seen.add(row['episodeId'])
        score = (normalize(row['animeTitle']) == target, target in names,
                 max((fuzz.ratio(name, target) for name in names), default=0),
                 bool(row.get('isFavorited')))
        ranked.append((score, row))
    if not ranked:
        return None
    ranked.sort(key=lambda entry: entry[0], reverse=True)
    ordered = [row for _, row in ranked]
    if len({row['animeId'] for row in ordered}) == 1:
        return _matched_response_from_row(ordered[0], 'TMDB 映射匹配' if mapped else '单一作品匹配')
    return DandanMatchResponse(isMatched=False, matches=[_build_match_info_from_row(row) for row in ordered])


def parse_filename_for_match(filename: str) -> Optional[Dict[str, Any]]:
    """
    从文件名中解析出番剧标题和集数。
    委托给统一模块 parse_filename()，并转换为 dict 格式以保持向后兼容。
    """
    result = get_rust_acceleration_service().parse_filename(filename)
    if result is None:
        return None

    # 保留核心识别出的全部字段，避免日志和匹配调用方看到不同的结果。
    return asdict(result)
