"""控制操作成功结果的通道投影；授权、业务状态码及诊断服务自带的信封由网关处理。"""

import json
import math
import re
from typing import Any

from src.utils.model_content_policy import is_forbidden_control_identifier


_BUDGET = 16 * 1024
_TRUNCATED = {"field": "data", "reason": "truncated", "message": "响应达到预算，请使用游标续查"}
_REDACTED = "[已脱敏]"
# 日志按固定格式提取，不尝试用黑名单猜测正文中是否包含凭据、弹幕或多行堆栈。
_LOG_TIME = re.compile(r"^\[?(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)")
_LOG_LEVEL = re.compile(r"\[(DEBUG|INFO|WARNING|ERROR|CRITICAL)\]")
_LOG_EVENTS = ("超时", "失败", "重试", "取消", "跳过", "完成", "启动", "异常", "下载", "搜索", "解析")
_SENSITIVE = re.compile(
    r"[\x00-\x1f\ud800-\udfff\\/<>]|%2f|(?:password|passwd|secret|cookie|authorization|bearer\s|"
    r"api[_-]?key|sessionid|sessdata|private[_ -]?key|密钥|密码|凭证|令牌)|"
    r"(?:token|key|sign(?:ature)?|auth|access[_-]?id)[\"'\s]*[:=]|"
    r"(?:^|\s)(?:sk-|ghp_|eyJ)[\w.-]{12,}|\b(?:\d{1,3}\.){3}\d{1,3}\b", re.I,
)

_MEDIA = "animeId title type season year episodeCount sourceCount createdAt groupId groupName"
_EXTERNAL_IDS = "tmdbId tmdbEpisodeGroupId bangumiId tvdbId doubanId imdbId"
_TASK = "taskId title status progress createdAt isSystemTask queueType taskType"
_TOKEN = "id isEnabled expiresAt createdAt"
_EPISODE = "episodeId episodeIndex title provider commentCount fetchedAt"
# 每个动作只允许明确的标量字段；即便 DTO 增加嵌套配置，也不能自动进入模型上下文。
_FIELDS = {
    ("library", "list"): _MEDIA,
    ("library", "search"): _MEDIA,
    ("library", "detail"): f"animeId title type season year episodeCount {_EXTERNAL_IDS}",
    ("library", "listSources"): "sourceId providerName isFavorited incrementalRefreshEnabled isFinished",
    ("library", "listEpisodes"): _EPISODE,
    ("library", "listGroups"): "groupId tmdbTvId episodeCount groupCount isLocal",
    ("library", "groupDetail"): "name order",
    ("search", "media"): "resultIndex provider mediaId title type season year episodeCount currentEpisodeIndex",
    ("search", "metadata"): f"id provider title type year season {_EXTERNAL_IDS}",
    ("search", "episodes"): _EPISODE,
    ("task", "list"): _TASK,
    ("task", "detail"): _TASK,
    ("task", "execution"): "schedulerTaskId executionTaskId status",
    ("scheduler", "list"): "taskId name jobType cronExpression isEnabled lastRunAt nextRunAt",
    ("scheduler", "lastResult"): _TASK,
    ("scraper", "list"): "providerName isEnabled useProxy displayOrder searchTimeout enrichEnabled",
    ("system", "listTokens"): _TOKEN,
    ("system", "tokenDetail"): _TOKEN,
    ("system", "createToken"): _TOKEN,
    ("system", "tokenLogs"): "accessTime status",
    ("system", "getDanmakuOutput"): "limitPerSource mergeOutputEnabled",
    ("system", "describeConfig"): "key type description",
    ("system", "rateLimitStatus"): "providerName directCount fallbackCount requestCount quota",
    ("diagnostic", "listLogFiles"): "name size modified",
}
# 对象内的集合和它们允许保留的同级字段；多集合按声明顺序共用一个游标。
_COLLECTIONS = {
    ("library", "groupDetail"): (("groups",), "id tmdbTvId name"),
    ("search", "media"): (("results",), "searchId"),
    ("search", "metadata"): (("results",), ""),
    ("search", "episodes"): (("episodes", "filteredEpisodes"), ""),
    ("diagnostic", "readLog"): (("lines",), "total hasMore"),
    ("system", "describeConfig"): (("configs", "availableKeys", "available_keys"), "description"),
    ("system", "rateLimitStatus"): (
        ("providers",),
        "globalEnabled globalRequestCount globalLimit globalPeriod secondsUntilReset "
        "fallbackTotalCount fallbackTotalLimit fallbackMatchCount fallbackSearchCount",
    ),
}


def _log_summary(line: Any) -> str:
    if not isinstance(line, str):
        return _REDACTED
    text = line[:512]
    timestamp = _LOG_TIME.match(text)
    level = _LOG_LEVEL.search(text)
    event = next((word for word in _LOG_EVENTS if word in text), _REDACTED)
    return " ".join(part for part in (timestamp and timestamp[1], level and level[0], event) if part)


def _scalar(value: Any) -> Any:
    if isinstance(value, str):
        if len(value) > 256 or _SENSITIVE.search(value) or is_forbidden_control_identifier(value):
            return _REDACTED
        return value
    if (isinstance(value, int) and value.bit_length() <= 64) or (isinstance(value, float) and math.isfinite(value)):
        return value
    return None


def _pick(item: dict, fields: str) -> dict:
    return {key: _scalar(item[key]) for key in fields.split() if key in item}


def _summary(operation: tuple[str, str], item: Any) -> Any:
    if operation in {("diagnostic", "recentLogs"), ("diagnostic", "readLog")}:
        return _log_summary(item)
    if not isinstance(item, dict):
        return _scalar(item) if operation == ("system", "describeConfig") else None
    # 写操作不回显带用户输入的 message，只保留后续查询需要的标识。
    row = _pick(item, _FIELDS.get(operation, "taskId animeId sourceId groupId episodeCount"))
    if operation == ("library", "groupDetail") and isinstance(item.get("episodes"), list):
        row["episodeCount"] = len(item["episodes"])
    return row


def _size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def project(domain: str, action: str, data: Any, *, channel: str, cursor: int = 0, limit: int = 20) -> dict:
    """对已编码的业务结果做只读投影；工具游标是本次业务结果内的零基偏移量。"""
    operation = (domain, action)
    result = {"code": 200, "missing": [], "data": None}
    http = channel == "http"
    if http and operation not in {
        ("diagnostic", "readLog"), ("diagnostic", "recentLogs"), ("diagnostic", "listLogFiles"),
        ("system", "tokenLogs"),
    }:
        return {**result, "data": data}
    if operation == ("system", "rateLimitStatus") and channel != "mcp":
        return {**result, "code": 403, "missing": [{"field": None, "reason": "forbidden", "message": "无权读取"}]}
    if isinstance(data, list):
        result["data"] = []
        collections = [(data, result["data"])]
    elif isinstance(data, dict) and operation in _COLLECTIONS:
        keys, fields = _COLLECTIONS[operation]
        payload = _pick(data, fields)
        result["data"] = payload
        collections = []
        for key in keys:
            if isinstance(data.get(key), list):
                output_key = "availableKeys" if key == "available_keys" else key
                payload[output_key] = []
                collections.append((data[key], payload[output_key]))
    elif operation == ("danmaku", "get") and isinstance(data, dict):
        count = data.get("count")
        result["data"] = {"count": count if type(count) is int and 0 <= count < 2**64 else None}
        return result
    else:
        result["data"] = _summary(operation, data)
        return result

    if http:
        for source, output in collections:
            output.extend(_summary(operation, item) for item in source)
        return result

    # 先预留截断说明和游标空间，再按整条记录计费，避免反复序列化整页或跳过被截断项。
    total = sum(len(source) for source, _ in collections)
    start = max(0, cursor)
    stop = min(total, start + max(1, min(100, limit)))
    remaining = _BUDGET - _size({**result, "missing": [_TRUNCATED], "nextCursor": total})
    offset = 0
    for source, output in collections:
        for index in range(max(start - offset, 0), min(stop - offset, len(source))):
            row = _summary(operation, source[index])
            remaining -= _size(row) + 2
            if remaining < 0:
                return {**result, "missing": [_TRUNCATED.copy()], "nextCursor": offset + index}
            output.append(row)
        offset += len(source)
    result["nextCursor"] = stop if stop < total else None
    return result
