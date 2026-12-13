"""
单剧分集过滤工具 - 共享模块
从 search.py 提取，供 import_core / predownload / search 等多处复用
"""
import logging
import re
from typing import Dict, List, Optional

import regex

logger = logging.getLogger(__name__)

# 通用分集过滤规则（硬编码），用于前端"填充通用规则"按钮
# 覆盖各类非正片内容：花絮、预告、彩蛋、特典、访谈，以及压制信息残留
COMMON_EPISODE_BLACKLIST_REGEX = r'^(.*?)((.+?版)|(特(别|典))|((导|演)员|嘉宾|角色)访谈|福利|彩蛋|花絮|预告|特辑|专访|访谈|幕后|周边|资讯|看点|速看|回顾|盘点|合集|PV|MV|CM|OST|ED|OP|BD|特典|SP|NCOP|NCED|MENU|Web-DL|rip|x264|x265|aac|flac)(.*?)$'


def _parse_metadata_block(block: str) -> Dict[str, str]:
    """解析类似 {[rules=xxx;provider=xxx;mediaId=xxx]} 的配置块。"""
    text = block.strip()
    if not (text.startswith("{[") and text.endswith("]}")):
        return {}
    text = text[2:-2].strip()
    data: Dict[str, str] = {}
    for part in text.split(";"):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip()
        value = value.strip()
        if key:
            data[key] = value
    return data


def parse_single_episode_filter_rules(content: str) -> List[Dict[str, str]]:
    """解析单剧过滤文本配置。格式：作品匹配词 => {[rules=正则;provider=可选;mediaId=可选]}"""
    rules: List[Dict[str, str]] = []
    if not content:
        return rules
    for line_num, raw_line in enumerate(content.splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if " => " not in line:
            logger.warning(f"单剧过滤配置第{line_num}行缺少 =>，已跳过: {line}")
            continue
        title_pattern, block = line.split(" => ", 1)
        title_pattern = title_pattern.strip()
        meta = _parse_metadata_block(block)
        rule_pattern = meta.get("rules", "").strip()
        if not title_pattern or not rule_pattern:
            logger.warning(f"单剧过滤配置第{line_num}行缺少作品匹配词或 rules，已跳过: {line}")
            continue
        rules.append({
            "title": title_pattern,
            "rules": rule_pattern,
            "provider": meta.get("provider", "").strip(),
            "mediaId": meta.get("mediaId", "").strip(),
        })
    return rules


def apply_single_episode_filter(
    episodes,
    rules: List[Dict[str, str]],
    title: Optional[str],
    provider: str,
    media_id: str,
    return_filtered: bool = False,
    extra_titles: Optional[List[str]] = None,
):
    """根据单剧过滤规则过滤分集列表。

    Args:
        episodes: 分集列表 (List[ProviderEpisodeInfo])
        rules: 解析后的规则列表
        title: 当前作品标题
        provider: 数据源名称
        media_id: 媒体ID
        extra_titles: 额外的作品标题候选（如识别词转换后的入库名）。
            规则匹配词只要命中 title 或任一 extra_titles 即生效。
            why: 用户可能按识别词转换后的"入库名"配置过滤规则，而 title 传入的是
            源站原名（或反之），需用多候选匹配以适配识别词场景。

    Returns:
        过滤后的分集列表
    """
    if not rules or not title:
        return (episodes, []) if return_filtered else episodes
    # 构建标题候选集（去重、去空），规则匹配词命中任一候选即视为该规则适用
    title_candidates = [t for t in ([title] + list(extra_titles or [])) if t]
    lowered_candidates = [t.lower() for t in title_candidates]
    filtered = episodes
    filtered_out = []
    for rule in rules:
        rule_title = rule["title"].lower()
        if not any(rule_title in cand for cand in lowered_candidates):
            continue
        if rule.get("provider") and rule["provider"] != provider:
            continue
        if rule.get("mediaId") and rule["mediaId"] != media_id:
            continue
        pattern = rule["rules"]
        before_count = len(filtered)
        kept = []
        removed_titles = []
        for episode in filtered:
            episode_title = episode.title or ""
            try:
                matched = re.search(pattern, episode_title, re.IGNORECASE) is not None
            except re.error as e:
                logger.warning(f"单剧过滤规则正则无效，已跳过: {pattern} ({e})")
                matched = False
            if matched:
                removed_titles.append(episode_title)
                filtered_out.append((episode, f"单剧过滤：{pattern}"))
            else:
                kept.append(episode)
        if removed_titles:
            logger.info(
                f"单剧过滤命中: title={title}, provider={provider}, mediaId={media_id}, "
                f"rule={rule['title']}，过滤 {len(removed_titles)}/{before_count} 集: {removed_titles[:20]}"
            )
        filtered = kept

    # 增量获取可能只返回第 20 集；没有实际删除分集时必须保留源站集号。
    if filtered_out:
        for i, episode in enumerate(filtered, start=1):
            episode.episodeIndex = i

    return (filtered, filtered_out) if return_filtered else filtered


async def get_and_apply_single_episode_filter(
    episodes,
    config_service,
    title: Optional[str],
    provider: str,
    media_id: str,
    extra_titles: Optional[List[str]] = None,
):
    """从配置中读取单剧过滤规则并应用。便捷函数。

    Args:
        episodes: 分集列表
        config_service: 配置服务
        title: 当前作品标题
        provider: 数据源名称
        media_id: 媒体ID
        extra_titles: 额外标题候选（如识别词转换后的入库名），用于适配识别词场景

    Returns:
        过滤后的分集列表
    """
    if not episodes or not title:
        return episodes
    filter_content = await config_service.get("singleEpisodeFilterRules", "")
    if not filter_content:
        return episodes
    rules = parse_single_episode_filter_rules(filter_content)
    if not rules:
        return episodes
    return apply_single_episode_filter(
        episodes, rules, title, provider, media_id, extra_titles=extra_titles
    )


async def apply_global_episode_title_filter(
    episodes,
    config_service,
    provider: str = "",
    media_id: str = "",
    return_filtered: bool = False,
):
    """兜底全局分集标题过滤（不依赖作品标题，按全局正则过滤分集标题）。

    读取配置：
        - globalEpisodeTitleFilterEnabled: 开关（"true" 才生效）
        - globalEpisodeTitleFilterRegex: 全局过滤正则

    与单剧过滤的区别：单剧过滤需匹配作品标题/源/mediaId 后再过滤；
    本函数是全局兜底，只要开关开启就对所有分集标题应用同一条正则。
    正则无效时保留该分集（不误删）。

    Args:
        episodes: 分集列表 (List[ProviderEpisodeInfo])
        config_service: 配置服务
        provider: 数据源名称（仅用于日志）
        media_id: 媒体ID（仅用于日志）

    Returns:
        过滤后的分集列表
    """
    if not episodes:
        return (episodes, []) if return_filtered else episodes
    enabled = await config_service.get("globalEpisodeTitleFilterEnabled", "false")
    if str(enabled).lower() != "true":
        return (episodes, []) if return_filtered else episodes
    pattern = (await config_service.get("globalEpisodeTitleFilterRegex", "") or "").strip()
    if not pattern:
        return (episodes, []) if return_filtered else episodes

    # 默认规则包含变长后行断言，必须与设置页测试使用同一 regex 引擎。
    try:
        compiled_pattern = regex.compile(pattern, regex.IGNORECASE)
    except regex.error as error:
        position = error.pos
        fragment = pattern[max(0, position - 30):position + 30] if position is not None else pattern
        logger.warning(
            "兜底全局分集标题过滤正则无效，已跳过过滤: provider=%s, mediaId=%s, "
            "错误=%s, 位置=%s（从0开始）, 附近片段=%r, 完整正则=%r",
            provider, media_id, error, position, fragment, pattern,
        )
        return (episodes, []) if return_filtered else episodes

    before_count = len(episodes)
    kept = []
    filtered_out = []
    for ep in episodes:
        ep_title = getattr(ep, "title", "") or ""
        if compiled_pattern.search(ep_title):
            filtered_out.append((ep, f"全局过滤：{pattern}"))
            continue  # 命中过滤规则，丢弃
        kept.append(ep)

    removed = before_count - len(kept)
    if removed > 0:
        logger.info(
            f"兜底全局分集标题过滤: provider={provider}, mediaId={media_id}, "
            f"过滤 {removed}/{before_count} 集"
        )
    return (kept, filtered_out) if return_filtered else kept
