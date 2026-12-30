"""任务结果到用户通知事件的业务映射及作品信息补全。"""

import datetime
import logging
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit
from typing import Any, Dict, Optional, Tuple

from src.utils.parsing.filename_parser import format_episode_ranges
from src.utils.diagnostics import telemetry
from src.services.task_manager import Task
from src.services.file_storage_service import CONFIG_DIR, get_file_storage_service

logger = logging.getLogger(__name__)


def is_fallback_download(kind: Optional[str], key: str) -> bool:
    """按任务类型或历史去重键识别下载，不把纯搜索、匹配归入入库。"""
    return kind in ("match_fallback_download", "download_comments", "predownload", "download_fallback") or key.startswith((
        "match_fallback_comments_", "fallback_comments_", "fallback-download:", "predownload-",
    ))


def is_skipped_import(result: Dict[str, Any]) -> bool:
    """只认明确的跳过或零写入结果；覆盖写入的净增长可以为零。"""
    return (
        result.get("skipped") is True
        or result.get("success_count") == 0
        or result.get("comment_count") == 0
        or (result.get("episode_range") == "" and not result.get("success_count"))
    )


def _select_poster(local_path: Optional[str], remote_url: Optional[str]) -> str:
    """只选真实存在的缓存海报，失效缓存不能遮蔽可用原始 URL。"""
    for candidate in (local_path, remote_url):
        if not isinstance(candidate, str) or not candidate.strip():
            continue
        candidate = candidate.strip()
        if candidate.startswith("//"):
            return "https:" + candidate
        parsed = urlsplit(candidate)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            return candidate
        storage = get_file_storage_service()
        if parsed.path.startswith("/data/images/"):
            path = CONFIG_DIR / "image" / Path(unquote(parsed.path)).name
            if storage.exists(path):
                return "/data/images/" + path.name
        elif parsed.scheme == "file":
            path = Path(unquote(parsed.path))
            if path.is_absolute() and storage.exists(path):
                return path.as_uri()
        elif not parsed.scheme:
            # 兼容历史缓存的裸文件名或相对目录；不把本机路径当 Telegram file_id。
            path = Path(unquote(parsed.path))
            candidates = (path,) if path.is_absolute() else (CONFIG_DIR / path, CONFIG_DIR / "image" / path.name)
            for cached in candidates:
                if storage.exists(cached):
                    return cached.resolve().as_uri()
    return ""


def _parse_import_unique_key(key: str) -> Optional[Tuple[str, str, Optional[int]]]:
    """从导入类 unique_key 解析出 (provider, media_id, season)。

    支持的格式：
      - import-{provider}-{mediaId}-S{season}-ep{ep}
      - import-{provider}-{mediaId}-{8位hash}
      - ui-import-{provider}-{mediaId}-season-{s}-episode-{e}-{type}
      - url-import-{provider}-{mediaId}-{type}-season-{s} / url-import-{provider}-{mediaId}-{type}

    why：mediaId 可能含连字符，故不能简单 split。先剥离已知前缀，再从尾部
    剥离已知后缀标记（-S{n}-ep{m} / -season-{n}[-...] / 末尾8位hash），
    剩余部分首段为 provider、其余为 mediaId。解析失败返回 None（调用方静默跳过）。
    """
    if not key:
        return None
    # 剥离前缀
    prefix = None
    for p in ("ui-import-", "url-import-", "import-"):
        if key.startswith(p):
            prefix = p
            break
    if prefix is None:
        return None
    body = key[len(prefix):]

    season: Optional[int] = None
    # 剥离 -S{season}-ep{ep} 尾部（webhook 导入）
    m = re.search(r"-S(\d+)-ep\d*$", body)
    if m:
        season = int(m.group(1))
        body = body[:m.start()]
    else:
        # 剥离 -season-{s}[-episode-{e}][-{type}] 尾部（ui-import / url-import）
        m2 = re.search(r"-season-(\d+)(?:-.*)?$", body)
        if m2:
            season = int(m2.group(1))
            body = body[:m2.start()]
        else:
            # 剥离末尾 8 位 hash（编辑导入 import-{provider}-{mediaId}-{hash}）
            m3 = re.search(r"-[0-9a-f]{8}$", body)
            if m3:
                body = body[:m3.start()]
            else:
                # url-import-{provider}-{mediaId}-{type}：剥离末尾已知类型
                m4 = re.search(r"-(movie|tv_series|tv|other)$", body)
                if m4:
                    body = body[:m4.start()]

    parts = body.split("-", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    provider, media_id = parts[0], parts[1]
    return provider, media_id, season


class TaskNotificationWorkflow:
    """识别任务业务事件并通过通知流程发送。"""

    def __init__(self, database_service, notifications) -> None:
        self._db = database_service
        self.notifications = notifications
        self.logger = logger

    async def emit_progress(self, task: Task, progress: int, description: str) -> None:
        """保持内部健康任务静默，普通任务按渠道编辑能力输出进度。"""
        event_type = self.determine_event_type(task, True)
        if event_type is None and (task.task_parameters or {}).get("notification_event") == "auto_import_dispatch":
            # TG 菜单的提交回执可继续编辑；不向其他渠道广播派发父任务。
            event_type = "auto_import_dispatch"
        if event_type is not None:
            await self.notifications.emit_task_progress(
                task.task_id, task.title, progress, description, event_type=event_type,
            )

    def determine_event_type(self, task: Task, is_success: bool) -> Optional[str]:
        """按提交时记录的业务事件分类；旧任务仅使用类型和稳定键回退。"""
        key = task.unique_key or ""
        kind = task.task_type
        params = task.task_parameters or {}
        if kind == "search_health_update" or key.startswith((
            "delete-source-", "delete-bulk-sources-", "delete-anime-", "delete-episode-",
            "delete-bulk-episodes-", "modify-episodes-",
        )):
            return None

        event = params.get("notification_event")
        # 旧快照可能显式记录了父任务的后备事件，不能仅在事件缺省时纠正。
        if event in ("download_fallback", "predownload") or (
            event in (None, "match_fallback", "fallback_search") and is_fallback_download(kind, key)
        ):
            event = "import"
        if event is None:
            # media_server 是手动导入复用搜索处理器的旧标记，不是真正的 Webhook。
            source = params.get("webhookSource")
            if kind == "webhook_search" or key.startswith("webhook-search-"):
                event = "import_dispatch" if source == "media_server" else "webhook_import_dispatch"
            elif source:
                event = "import" if source == "media_server" else "webhook_import"
            elif kind == "auto_import" or key.startswith(("calendar-subscribe-", "auto-import-")):
                event = "auto_import_dispatch"
            elif kind in ("import_media_items", "import_all_unimported") or key.startswith("media-import-"):
                event = "import_dispatch"
            elif kind == "incremental_refresh" or key.startswith("incremental-refresh:"):
                event = "incremental_refresh"
            elif kind == "match_fallback" or key.startswith("recent_fallback_"):
                event = "match_fallback"
            elif kind == "fallback_search" or key.startswith("fallback-search:"):
                event = "fallback_search"
            elif kind in ("tg_refresh", "refresh_episode", "full_refresh", "fill_missing") or key.startswith((
                "refresh-episode-", "full-refresh-", "bulk-refresh-", "refresh-latest-", "fill-missing-",
            )):
                event = "refresh"
            elif kind == "media_scan" or key.startswith("scan-media-server-"):
                event = "media_scan"
            elif kind in ("generic_import", "manual_import", "batch_manual_import", "edited_import", "local_danmaku_import") or key.startswith((
                "ui-import-", "url-import-", "manual-import-", "batch-manual-import-", "import-", "scan-import-",
            )):
                event = "import"
            elif task.scheduled_task_id:
                event = "scheduled_task"

        # 派发成功不是入库成功。父任务只报告失败，子任务负责进度和真正的终态。
        if event in ("auto_import_dispatch", "import_dispatch", "webhook_import_dispatch"):
            return None if is_success else event.removesuffix("_dispatch") + "_failed"
        if event in ("media_scan", "scheduled_task"):
            return event + ("_complete" if is_success else "_failed")
        if event in ("import", "auto_import", "webhook_import", "refresh", "incremental_refresh",
                     "fallback_search", "match_fallback"):
            result = getattr(task, "completion_result", {}) or {}
            if is_success and event in ("import", "auto_import", "webhook_import") and is_skipped_import(result):
                return None
            # 缺少计数不能推定为零；异常也不能冒充“暂无更新”。
            added = result.get("added_count")
            if (event == "incremental_refresh" and is_success and type(added) is int
                    and added == 0 and not result.get("failed_count")):
                return "incremental_refresh_no_change"
            return event + ("_success" if is_success else "_failed")
        return None

    async def emit_task_event(self, task: Task, is_success: bool, message: str = ""):
        """发射任务完成/失败的通知事件"""
        if not self.notifications:
            telemetry.record('notification', sendOutcome='skipped', skipReason='disabled')
            return
        event_type = self.determine_event_type(task, is_success)
        if not event_type:
            # 未映射的任务或无实际写入的导入，不应被诊断为投递失败。
            result = getattr(task, 'completion_result', None)
            skipped = is_success and isinstance(result, dict) and is_skipped_import(result)
            telemetry.record('notification', sendOutcome='skipped', skipReason='no_write' if skipped else 'no_event')
            try:
                if (is_success and (task.task_parameters or {}).get("notification_event") == "auto_import_dispatch"
                        and self.notifications.state.get_progress_messages(task.task_id)):
                    # 仅用父任务的真实结果收尾，不套用子任务的“导入成功”模板。
                    await self.notifications.emit_task_progress(
                        task.task_id, task.title, 100, message, event_type="auto_import_dispatch",
                    )
            finally:
                self.notifications.state.cleanup_task_progress(task.task_id)
            return

        # 1. 优先从 task_parameters 取 imageUrl（import/auto_import 任务已有）
        params = task.task_parameters or {}
        image_url: str = _select_poster(params.get("localImagePath"), params.get("imageUrl") or params.get("image_url"))

        # 2. 刷新类任务 task_parameters 通常缺标题/集数/年份/海报，从数据库补查。
        #    db_extra 收集补查到的字段，稍后仅用于填补 payload 中为空的项（不覆盖已有值）。
        db_extra: Dict[str, Any] = {}
        if task.unique_key:
            key = task.unique_key
            try:
                async with self._db.transaction():
                    if key.startswith(("refresh-episode-", "fallback-download:ep")):
                        # 补弹幕任务复用单集刷新处理器，通知同样需要补齐来源和海报。
                        try:
                            suffix = key.removeprefix("refresh-episode-").removeprefix("fallback-download:ep")
                            episode_id = int(suffix.partition("-")[0])
                        except (ValueError, IndexError):
                            episode_id = None
                        if episode_id is not None:
                            ep_info = await self._db.episode.get_episode_provider_info(episode_id)
                            if ep_info:
                                db_extra["episode"] = ep_info.get("episodeIndex")
                                # 通过 animeId 反查 Anime 标题/年份/季/海报
                                anime_row = await self._db.anime.get_by_id(ep_info.get("animeId"))
                                if anime_row:
                                    db_extra["anime_title"] = anime_row.title
                                    db_extra["season"] = anime_row.season
                                    db_extra["year"] = anime_row.year
                                    db_extra["image_url"] = _select_poster(anime_row.localImagePath, anime_row.imageUrl)
                                db_extra["source"] = ep_info.get("providerName", "")
                    elif key.startswith("refresh-latest-"):
                        # refresh-latest-{sourceId}-ep{n}：第三段是 sourceId，ep 后是集号（非 episodeId）。
                        # 按 sourceId 反查作品/源信息，集号从 -ep 后解析。
                        source_id = None
                        ep_index = None
                        try:
                            rest = key[len("refresh-latest-"):]
                            sid_part, _, ep_part = rest.partition("-ep")
                            source_id = int(sid_part)
                            if ep_part:
                                ep_index = int(ep_part)
                        except (ValueError, IndexError):
                            pass
                        if source_id is not None:
                            info = await self._db.source.get_anime_source_info(source_id)
                            if info:
                                db_extra["anime_title"] = info.get("title", "")
                                db_extra["season"] = info.get("season")
                                db_extra["year"] = info.get("year")
                                db_extra["source"] = info.get("providerName", "")
                                db_extra["image_url"] = _select_poster(info.get("localImagePath"), info.get("imageUrl"))
                                if ep_index is not None:
                                    db_extra["episode"] = ep_index
            except Exception:
                pass  # 补查失败不影响通知发出

        # 后备匹配和手动任务可能只携带 animeId，不能仅靠 unique_key 反查海报。
        if params.get("animeId") is not None and (not db_extra.get("anime_title") or not db_extra.get("image_url")):
            try:
                async with self._db.transaction():
                    anime_row = await self._db.anime.get_by_id(int(params["animeId"]))
                    if anime_row:
                        db_extra.setdefault("anime_title", anime_row.title)
                        db_extra.setdefault("season", anime_row.season)
                        db_extra.setdefault("year", anime_row.year)
                        if not db_extra.get("image_url"):
                            db_extra["image_url"] = _select_poster(anime_row.localImagePath, anime_row.imageUrl)
            except Exception:
                logger.debug("任务作品海报补查失败，继续发送文本", exc_info=True)

        # 3. 兜底：task_parameters 带 sourceId 的刷新类任务（如 TG 刷新 tg_refresh、指令刷新），
        #    其 unique_key 无 refresh 前缀，上面补不到，这里按 sourceId 反查作品/源信息。
        if not db_extra.get("anime_title") or (not image_url and not db_extra.get("image_url")):
            source_id = (task.task_parameters or {}).get("sourceId")
            # 全量刷新键包含源 ID，批量刷新键是哈希，不能当作作品 ID。
            if source_id is None and (match := re.fullmatch(r"full-refresh-([0-9]+)", task.unique_key or "")):
                source_id = int(match[1])
            if source_id is not None:
                try:
                    async with self._db.transaction():
                        info = await self._db.source.get_anime_source_info(int(source_id))
                        if info:
                            db_extra["anime_title"] = info.get("title", "")
                            db_extra["season"] = info.get("season")
                            db_extra["year"] = info.get("year")
                            db_extra["source"] = info.get("providerName", "")
                            db_extra["tmdb_id"] = info.get("tmdbId", "") or ""
                            if not db_extra.get("image_url"):
                                db_extra["image_url"] = _select_poster(info.get("localImagePath"), info.get("imageUrl"))
                except Exception:
                    pass  # 补查失败不影响通知发出

        # 4. 兜底：导入类任务（import-/ui-import-/url-import- 前缀）若 task_parameters
        #    未带 animeTitle（如 direct_import / URL导入 / 旧路径），从 unique_key 解析
        #    provider+mediaId 反查 DB 补齐作品名/季/来源。why：媒体库逐集导入等路径
        #    的微信通知只剩弹幕数，看不出是哪部作品。
        # 已有标题不代表已有海报；缺图时仍按结构化来源补查作品。
        if (not db_extra.get("anime_title") and not params.get("animeTitle")) or (not image_url and not db_extra.get("image_url")):
            key = task.unique_key or ""
            parsed = _parse_import_unique_key(key)
            if parsed is None and params.get("provider") and params.get("mediaId"):
                parsed = (params["provider"], str(params["mediaId"]), params.get("season"))
            if parsed:
                provider, media_id, season_hint = parsed
                try:
                    async with self._db.transaction():
                        anime_id = await self._db.source.get_anime_id_by_source_media_id(
                            provider, media_id, season=season_hint
                        )
                        # season 提示查不到时退化为不带 season 再查一次
                        if anime_id is None and season_hint is not None:
                            anime_id = await self._db.source.get_anime_id_by_source_media_id(
                                provider, media_id
                            )
                        if anime_id is not None:
                            anime_row = await self._db.anime.get_by_id(anime_id)
                            if anime_row:
                                db_extra["anime_title"] = anime_row.title
                                db_extra["season"] = anime_row.season
                                db_extra["year"] = anime_row.year
                                db_extra["media_type"] = anime_row.type
                                if not db_extra.get("image_url"):
                                    db_extra["image_url"] = _select_poster(anime_row.localImagePath, anime_row.imageUrl)
                            db_extra["source"] = provider
                except Exception:
                    pass  # 补查失败不影响通知发出

        # 已本地化的海报优先，避免把原始外链重新交给渠道；无本地文件时才使用任务参数。
        local_image_url = db_extra.get("image_url", "") or ""
        if local_image_url:
            image_url = local_image_url

        try:
            params = task.task_parameters or {}
            # 旧媒体手动导入快照保留处理器标记，但不能让渠道按 Webhook 覆盖手动分类。
            if event_type.startswith("import_") and params.get("webhookSource") == "media_server":
                params = {key: value for key, value in params.items() if key != "webhookSource"}
            # 提取任务参数中的上下文字段，供通知格式化使用
            extra = {
                "search_term": params.get("searchTerm", ""),
                "search_type": str(params.get("searchType", "")).replace("AutoImportSearchType.", "").lower(),
                "season": params.get("season"),
                "episode": params.get("episode") if params.get("episode") is not None else params.get("currentEpisodeIndex", params.get("episodeIndex", params.get("episode_number"))),
                "episode_range": params.get("episodeRange", params.get("episode_range")),
                "anime_title": params.get("animeTitle", "") or params.get("anime_title", ""),
                "episode_count": params.get("episodeCount"),
                "webhook_source": params.get("webhookSource", ""),
                "provider": params.get("provider", "") or params.get("providerName", ""),
                # source 字段：新消息类导入模板读取 source 展示"来源/弹幕源"，映射自 provider
                "source": params.get("provider", "") or params.get("providerName", ""),
                "media_id": params.get("mediaId", "") or params.get("media_id", ""),
                "tmdb_id": params.get("tmdbId", ""),
                "media_type": params.get("type") or params.get("mediaType") or params.get("media_type", ""),
                "year": params.get("year"),
                "finished_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            }
            # 用数据库补查结果填补 extra 中为空的字段（不覆盖任务参数已有的值）。
            # 这样刷新类任务也能在通知里显示标题/集数/年份/季/海报。
            for _k, _v in db_extra.items():
                if _v in (None, "") :
                    continue
                if extra.get(_k) in (None, "", 0):
                    extra[_k] = _v
            result = getattr(task, "completion_result", {})
            if is_success and "episode_range" in result:
                # 已有模板通常读取 episode；两个变量都使用实际完成范围，而非请求首集。
                extra["episode"] = extra["episode_range"] = result["episode_range"]
            elif not is_success and event_type == "webhook_import_failed":
                # 失败通知报告请求范围，不代表成功入库。
                selected = params.get("selectedEpisodes") or []
                requested = format_episode_ranges([i for i in selected if type(i) is int], separator=",") or extra.get("episode")
                if requested:
                    extra["episode"] = extra["episode_range"] = requested
                    message = f"请求集数：{requested}。{message}"
            await self.notifications.emit_event(event_type, {
                "task_title": task.title,
                "message": message,
                "task_id": task.task_id,
                "task_type": task.task_type,
                "unique_key": task.unique_key or "",
                "image_url": image_url,
                "task_parameters": params,
                "result": result,
                **extra,
            })
        except Exception as e:
            self.logger.error(f"发射通知事件 {event_type} 失败: {e}")
