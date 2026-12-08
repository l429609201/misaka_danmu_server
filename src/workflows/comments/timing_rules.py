"""播放时校时：按库内分集和弹幕来源选择一条规则，仅改变本次响应。"""

import json
from math import isfinite
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from src.schemas.comments import Comment
from src.schemas.dandan import CommentResponse
from src.services.config_service import get_config_service
from src.services.service_container import get_database_service
from src.utils.danmaku.p_fields import comment_source
from src.utils.danmaku.timing import scale_timestamp

Mode = Literal['fixed', 'scale']
_Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class TimingRule(BaseModel):
    """限制配置类型，避免错误的筛选条件被忽略后扩大作用范围。"""

    model_config = ConfigDict(strict=True, extra='forbid', frozen=True, allow_inf_nan=False)
    title: _Name
    season: int | None = Field(None, ge=0)
    episode: int | None = Field(None, ge=0)
    source: _Name | None = None
    mode: Mode
    offsetSeconds: float
    sourceDurationSeconds: float | None = Field(None, gt=0)


def parse_timing_rules(raw: str) -> list[TimingRule]:
    """读取 JSON 数组；单项非法不应阻断其他分集的播放。"""
    if not isinstance(raw, str):
        return []
    try:
        items = json.loads(raw)
    except (ValueError, RecursionError):
        return []
    rules = []
    if isinstance(items, list):
        for item in items:
            try:
                rules.append(TimingRule.model_validate(item))
            except (ValidationError, OverflowError):
                continue
    return rules


def match_timing_rule(rules: list[TimingRule], title: str, season: int | None,
                      episode: int | None, source: str | None) -> TimingRule | None:
    """按精确标题及可选限定项匹配；限定项多者优先，同级取配置靠前者。"""
    candidates = (r for r in rules if r.title.casefold() == title.strip().casefold()
                  and (r.season is None or r.season == season)
                  and (r.episode is None or r.episode == episode)
                  and (r.source is None or r.source.casefold() == (source or '').strip().casefold()))
    return max(candidates, key=lambda r: sum(x is not None for x in (r.season, r.episode, r.source)), default=None)


def _durations(mode: Mode, offset: float, duration: float | None) -> tuple[float, float] | None:
    if not isfinite(offset):
        raise ValueError('偏移秒数必须为有限值')
    if mode == 'fixed':
        return None
    if mode != 'scale' or duration is None or not isfinite(duration) or duration <= 0:
        raise ValueError('比例校时需要可信的正数原片长（秒）')
    target = duration + offset
    if not isfinite(target) or target <= 0:
        raise ValueError('均摊后的片长必须为正有限值')
    return duration, target


def _adjust(comment: Comment, offset: float, durations: tuple[float, float] | None) -> Comment:
    if not offset:
        return comment
    timestamp, sep, suffix = comment.p.partition(',')
    try:
        seconds = float(timestamp)
    except ValueError:
        return comment
    if not sep or not isfinite(seconds) or seconds < 0:
        return comment
    adjusted = scale_timestamp(seconds, *durations) if durations else max(0., seconds + offset)
    if not isfinite(adjusted):
        raise ValueError('校时后的弹幕时间超出范围')
    return comment.model_copy(update={'p': f'{adjusted:.3f}{sep}{suffix}'})


async def apply_playback_timing_rules(
    result: CommentResponse, episode_id: int, *, mode: Mode | None = None,
    offset_seconds: float | None = None, source_duration_seconds: float | None = None,
) -> CommentResponse:
    """有单次偏移则覆盖配置；否则按本地分集匹配。均摊以原片长加偏移作为目标片长。"""
    if offset_seconds is not None:
        durations = _durations(mode or 'fixed', offset_seconds, source_duration_seconds)
        if not offset_seconds or not result.comments:
            return result
        return result.model_copy(update={'comments': [_adjust(c, offset_seconds, durations) for c in result.comments]})
    if mode is not None:
        raise ValueError('指定校时模式时必须提供偏移秒数')
    if not result.comments:
        return result
    rules = parse_timing_rules(await get_config_service().get('danmakuTimingRules', '[]'))
    if not rules:
        return result
    db = get_database_service()
    async with db.transaction():
        episode = await db.episode.get_by_id_with_relations(episode_id)
        if not episode or not episode.source or not episode.source.anime:
            return result
        anime = episode.source.anime
        title, season, index, provider = anime.title, anime.season, episode.episodeIndex, episode.source.providerName

    # 同一来源只选一次规则；有来源标签时不能误套主源规则。
    selected: dict[str | None, tuple[float, tuple[float, float] | None] | None] = {}
    comments = []
    for comment in result.comments:
        source = comment_source(comment.p)
        # 旧 XML 没有来源时解析器会填入 [xml]，它并非平台名；仍按分集主源匹配。
        if source is None or source.casefold() == 'xml':
            source = provider or source
        if source not in selected:
            selected[source] = None
            rule = match_timing_rule(rules, title, season, index, source)
            if rule:
                duration = source_duration_seconds if source_duration_seconds is not None else rule.sourceDurationSeconds
                try:
                    selected[source] = (rule.offsetSeconds, _durations(rule.mode, rule.offsetSeconds, duration))
                except ValueError:
                    # 没有可信时长或目标时长不合法：保留原轴，不推断片尾、不叠加次选规则。
                    pass
        correction = selected[source]
        try:
            comments.append(_adjust(comment, *correction) if correction else comment)
        except ValueError:
            # 后台规则不得因单条旧数据超出数值范围而中断播放。
            comments.append(comment)
    return result.model_copy(update={'comments': comments})
