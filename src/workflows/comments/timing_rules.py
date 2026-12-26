"""播放时校时：按库内分集和弹幕来源选择一条规则，仅改变本次响应。"""

import json
from dataclasses import dataclass
from math import isfinite
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from src.schemas.dandan import CommentResponse
from src.services.config_service import get_config_service
from src.services.rust_acceleration_service import get_rust_acceleration_service
from src.services.service_container import get_database_service
from src.utils.danmaku.p_fields import comment_source
from src.utils.diagnostics import telemetry

Mode = Literal['fixed', 'scale']
Correction = tuple[float, tuple[float, float] | None] | None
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


class PlaybackTimingError(ValueError):
    """播放器显式校时参数导致的错误，区别于普通输出配置错误。"""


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


async def _apply_batch(
    result: CommentResponse, corrections: list[tuple[float, tuple[float, float] | None] | None], strict: bool,
) -> CommentResponse:
    # 播放规则仅更改时间，不对不同标签的弹幕重新排序、去重或额外取源。
    attrs = await get_rust_acceleration_service().execute_async(
        'danmaku.playback_timing', [c.p for c in result.comments], corrections, strict,
    )
    comments = [c if c.p == p else c.model_copy(update={'p': p})
                for c, p in zip(result.comments, attrs, strict=True)]
    return result.model_copy(update={'comments': comments})


async def apply_playback_timing_rules(
    result: CommentResponse, episode_id: int, *, mode: Mode | None = None,
    offset_seconds: float | None = None, source_duration_seconds: float | None = None,
    snapshot: dict | None = None,
) -> CommentResponse:
    """有单次偏移则覆盖配置；否则按本地分集匹配。均摊以原片长加偏移作为目标片长。"""
    if offset_seconds is not None:
        durations = _durations(mode or 'fixed', offset_seconds, source_duration_seconds)
        if not offset_seconds or not result.comments:
            return result
        return await _apply_batch(result, [(offset_seconds, durations)] * len(result.comments), True)
    if mode is not None:
        raise ValueError('指定校时模式时必须提供偏移秒数')
    if not result.comments:
        return result
    rules = parse_timing_rules(await get_config_service().get('danmakuTimingRules', '[]'))
    if not rules:
        return result
    if snapshot is None:
        db = get_database_service()
        async with db.transaction():
            rows = await db.episode.list_playback_sources(episode_id, related=False)
        if not rows:
            return result
        snapshot = rows[0]

    corrections = _select_corrections([c.p for c in result.comments], rules, snapshot, source_duration_seconds)
    return await _apply_batch(result, corrections, False)


def _select_corrections(attrs: list[str], rules: list[TimingRule], snapshot: dict,
                        source_duration_seconds: float | None = None) -> list[Correction]:
    # 同一来源只选一次规则；有来源标签时不能误套主源规则。
    selected: dict[str | None, Correction] = {}
    corrections = []
    for attr in attrs:
        source = comment_source(attr)
        # 旧 XML 没有来源时解析器会填入 [xml]，它并非平台名；仍按分集主源匹配。
        if source is None or source.casefold() == 'xml':
            source = snapshot['providerName'] or source
        if source not in selected:
            selected[source] = None
            rule = match_timing_rule(rules, snapshot['animeTitle'], snapshot['season'], snapshot['episodeIndex'], source)
            if rule:
                duration = source_duration_seconds if source_duration_seconds is not None else rule.sourceDurationSeconds
                try:
                    selected[source] = (rule.offsetSeconds, _durations(rule.mode, rule.offsetSeconds, duration))
                except ValueError:
                    # 没有可信时长或目标时长不合法：保留原轴，不推断片尾、不叠加次选规则。
                    pass
        corrections.append(selected[source])
    return corrections


@dataclass(frozen=True)
class PlaybackTiming:
    """一次请求的显式校时参数；单源在输出后校时，多源在去重前校时。"""

    mode: Mode | None = None
    offset: float | None = None
    source: float | None = None
    target: float | None = None

    async def apply_response(self, result: CommentResponse, episode_id: int, snapshot: dict | None = None) -> CommentResponse:
        """保留单源及后备响应的原校时顺序和异步任务字段。"""
        if self.target is None:
            try:
                return await apply_playback_timing_rules(result, episode_id, mode=self.mode, snapshot=snapshot,
                                                         offset_seconds=self.offset, source_duration_seconds=self.source)
            except ValueError as exc:
                raise PlaybackTimingError(str(exc)) from exc
        if self.source == self.target:
            return result
        response = CommentResponse.model_validate(result, from_attributes=True)
        attrs = await self._scale([c.p for c in response.comments])
        return response.model_copy(update={'comments': [c.model_copy(update={'p': p})
                                   for c, p in zip(response.comments, attrs, strict=True)]})

    async def _scale(self, attrs: list[str]) -> list[str]:
        # 直接使用双时长，避免由差值反推目标时长产生精度损失。
        try:
            shifted = await get_rust_acceleration_service().execute_async(
                'danmaku.adjust_times', [float(p.partition(',')[0]) for p in attrs], scale=(self.source, self.target),
            )
        except ValueError as exc:
            raise PlaybackTimingError(str(exc)) from exc
        output = []
        for p, t in zip(attrs, shifted, strict=True):
            _, sep, suffix = p.partition(',')
            output.append(f'{t:.3f}{sep}{suffix}')
        return output

    async def apply_sources(self, groups: list[tuple[dict, list[dict]]]) -> list[dict]:
        """按各自文件的主源回退匹配规则，同步时间字段后按手动合并口径去重。"""
        service = get_rust_acceleration_service()
        rules = []
        if self.offset is None and self.target is None:
            rules = parse_timing_rules(await get_config_service().get('danmakuTimingRules', '[]'))
        sources = []
        for row, items in groups:
            # 旧 XML 可被解析为 NaN/Inf；单条坏时间不能阻断其他来源合并。
            items = [c for c in items if isfinite(float(c['p'].partition(',')[0]))]
            attrs = [c['p'] for c in items]
            if self.target is not None:
                if self.source != self.target:
                    attrs = await self._scale(attrs)
            elif self.offset is not None or rules:
                if self.offset is not None:
                    durations = _durations(self.mode or 'fixed', self.offset, self.source)
                    corrections = [(self.offset, durations)] * len(items)
                else:
                    corrections = _select_corrections(attrs, rules, row)
                try:
                    attrs = await service.execute_async('danmaku.playback_timing', attrs, corrections, self.offset is not None)
                except ValueError as exc:
                    raise PlaybackTimingError(str(exc)) from exc
            # 缓存只读；合并按 t 判重，采样按 p 取时，必须使用同一时间轴。
            corrected = []
            for comment, attr in zip(items, attrs, strict=True):
                seconds = float(attr.partition(',')[0])
                if comment.get('t') == seconds and attr == comment['p']:
                    corrected.append(comment)
                else:
                    corrected.append(dict(comment, p=attr, t=seconds))
            sources.append((corrected, 0.0))
        # 仅计多源合并，不含前面的校时和读取。
        with telemetry.measure('playback', 'mergeMs'):
            return await service.execute_async('danmaku.merge_sources', sources, deduplicate=True)
