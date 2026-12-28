"""批量手动导入单条业务，重试与进度由任务入口管理。"""
from typing import Any, Optional, Tuple

from src.schemas import BatchManualImportItem
from src.schemas.import_schemas import DanmakuEpisodeCreate
from src.utils import clean_xml_string
from src.utils.danmaku.custom_xml import convert_text_danmaku_to_xml, parse_xml_content
from src.utils.danmaku.progress import Progress, progress_range
from src.workflows.danmaku_import import save_danmaku_for_episode


async def import_manual_item(
    source_id: int, anime_id: int, provider: str, item: BatchManualImportItem,
    title: str, manager: Any, rate_limiter: Any, scraper_provider: Optional[str],
    *, progress_callback: Progress | None = None,
) -> Tuple[int, bool, bool]:
    """返回新增数量、是否已存在及是否无弹幕，不吞掉下载或保存异常。"""
    # 批次入口已预检，实际写入仍由统一保存事务重新检查。
    # 批量 URL 每条可能来自不同平台，优先使用条目平台，再兼容合集任务的统一平台。
    scraper_provider = item.urlProvider or scraper_provider
    content = item.content if item.content is not None else item.url
    if not content:
        raise ValueError("必须提供分集 URL 或弹幕内容")
    if provider == "custom" and not scraper_provider:
        if content.strip().lower().startswith(("http://", "https://")):
            raise ValueError("自定义源 URL 导入缺少真实平台 urlProvider，不能作为 XML 解析")
        text = content.strip()
        if not text.startswith("<"):
            text = convert_text_danmaku_to_xml(text)
        comments = parse_xml_content(clean_xml_string(text))
        source_url = "from_xml_batch"
        # XML 没有源站 ID，按集号生成稳定标识，避免整批被判为同一分集。
        episode_id = f"custom_xml_{item.episodeIndex}"
    else:
        effective_provider = scraper_provider if provider == "custom" and scraper_provider else provider
        scraper = manager.get_scraper(effective_provider)
        provider_id = await scraper.get_id_from_url(content)
        if not provider_id:
            raise ValueError("无法解析ID")
        episode_id = scraper.format_episode_id_for_comments(provider_id)
        await rate_limiter.check(effective_provider)
        download = progress_range(progress_callback, 0, 89) if progress_callback else None
        comments = await scraper.get_comments(episode_id, progress_callback=download)
        source_url = content
    if not comments:
        return 0, False, True
    # 查重与写入共用保存层的锁，避免预查询后的并发重复建集。
    if progress_callback:
        await progress_callback(90, '正在保存弹幕')
    added = await save_danmaku_for_episode(
        None, comments, fire_threshold=10, force=True,
        progress_callback=progress_callback,
        create_episode=DanmakuEpisodeCreate(
            anime_id=anime_id, source_id=source_id, episode_index=item.episodeIndex,
            title=title, url=source_url, provider_episode_id=episode_id,
            skip_existing=provider == "custom",
        ),
    )
    return added, added == 0 and provider == "custom", False
