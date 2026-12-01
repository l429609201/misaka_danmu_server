"""
弹幕源通用配置写入。

UI 接口和外部控制 API 都会修改同一批弹幕源配置，统一在这里做归一化和持久化，
避免两边的校验范围、存储格式出现分歧。
"""

import logging
from typing import Any, List, Optional

from src.services.config_service import ConfigService
from src.services.service_container import get_database_service

logger = logging.getLogger(__name__)

# 与 scraper_manager 注入超时时的 clamp 范围保持一致
SEARCH_TIMEOUT_MIN = 5
SEARCH_TIMEOUT_MAX = 100
SEARCH_TIMEOUT_DEFAULT = 30


def _to_bool(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("true", "1", "yes", "on")
    return bool(value)


def normalize_search_timeout(value: Any) -> int:
    try:
        return max(SEARCH_TIMEOUT_MIN, min(SEARCH_TIMEOUT_MAX, int(value)))
    except (ValueError, TypeError):
        return SEARCH_TIMEOUT_DEFAULT


async def apply_scraper_common_config(
    provider: str,
    config_service: ConfigService,
    *,
    use_proxy: Optional[Any] = None,
    episode_blacklist_regex: Optional[str] = None,
    log_raw_responses: Optional[Any] = None,
    search_timeout: Optional[Any] = None,
    enrich_enabled: Optional[Any] = None,
    enrich_fields: Optional[str] = None,
) -> List[str]:
    """写入每个弹幕源都具备的通用配置项，None 表示不修改。返回已更新字段的描述列表。"""
    updated: List[str] = []

    if use_proxy is not None:
        proxy_bool = _to_bool(use_proxy)
        db = get_database_service()
        async with db.transaction():
            await db.scraper_crud.update_proxy(provider, proxy_bool)
        updated.append(f"useProxy={proxy_bool}")

    if episode_blacklist_regex is not None:
        await config_service.set(f"{provider}_episode_blacklist_regex", str(episode_blacklist_regex))
        updated.append(f"episodeBlacklistRegex='{episode_blacklist_regex}'")

    if log_raw_responses is not None:
        value = "true" if _to_bool(log_raw_responses) else "false"
        await config_service.set(f"scraper_{provider}_log_responses", value)
        updated.append(f"logRawResponses={value}")

    if search_timeout is not None:
        timeout_val = normalize_search_timeout(search_timeout)
        await config_service.set(f"scraper_{provider}_search_timeout", str(timeout_val))
        updated.append(f"searchTimeout={timeout_val}")

    if enrich_enabled is not None:
        value = "true" if _to_bool(enrich_enabled) else "false"
        await config_service.set(f"scraper_{provider}_enrich_enabled", value)
        updated.append(f"enrichEnabled={value}")

    if enrich_fields is not None:
        fields_val = str(enrich_fields or "").strip()
        await config_service.set(f"scraper_{provider}_enrich_fields", fields_val)
        updated.append(f"enrichFields='{fields_val}'")

    if updated:
        logger.info(f"[{provider}] 通用配置已更新: {', '.join(updated)}")
    return updated
