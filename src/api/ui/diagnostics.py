"""
诊断中心 API
- 日志智能诊断助手 (16)
- 运行环境诊断 (39)
合并为一个诊断页面
"""
import asyncio
import logging
import os
import platform
import re
import sys
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from importlib.util import find_spec
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict
from starlette.exceptions import HTTPException

from src._version import APP_VERSION
from src.core import get_now, settings
from src.api.auth import get_current_user
from src.schemas import User
from src.services.cache_service import get_cache_service
from src.services.diagnostic_service import DiagnosticService
from src.core.env import is_docker_environment
from src.services import log_manager

logger = logging.getLogger(__name__)
# 诊断数据只供已登录用户查看，所有处理函数共享同一个受保护的路由器。
router = APIRouter(dependencies=[Depends(get_current_user)])


class DiagnosticRequest(BaseModel):
    """不接受身份参数；内部参数由各动作模型校验。"""

    model_config = ConfigDict(extra='forbid', strict=True)
    action: str
    arguments: dict[str, Any]


class DiagnosticRoute(APIRoute):
    """仅转换新诊断端点的认证和校验错误，不影响旧页面协议。"""

    def get_route_handler(self) -> Callable[[Request], Awaitable[Response]]:
        """阻断 FastAPI 默认的错误输入回显。"""
        handler = super().get_route_handler()

        async def dispatch(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                code, reason, headers = 422, 'invalid_argument', None
            except HTTPException as exc:
                code, headers = exc.status_code, exc.headers
                reason = {401: 'unauthorized', 403: 'forbidden', 429: 'rate_limited',
                          503: 'unavailable'}.get(code, 'invalid_request')
            return JSONResponse({'code': code, 'data': None, 'missing': [
                {'field': None, 'reason': reason, 'message': '无法受理该诊断请求'}]}, status_code=code, headers=headers)

        return dispatch


async def query_diagnostic(payload: DiagnosticRequest, user: User = Depends(get_current_user)) -> JSONResponse:
    """Web 会话独立鉴权，只有初始化管理员能读诊断摘要。"""
    if user.username != (settings.admin.initial_user or 'admin'):
        raise HTTPException(status_code=403)
    result = await DiagnosticService().query(payload.action, payload.arguments)
    headers = {'Retry-After': str(result['retryAfter'])} if result.get('retryAfter') else None
    return JSONResponse(result, status_code=result['code'], headers=headers)


router.add_api_route('/diagnostic', query_diagnostic, methods=['POST'], route_class_override=DiagnosticRoute)


# ==================== Models ====================

class EnvironmentInfo(BaseModel):
    appVersion: str = ""
    pythonVersion: str = ""
    platform: str = ""
    architecture: str = ""
    osName: str = ""
    dbType: str = ""
    cacheBackend: str = ""
    configDir: str = ""
    logsDir: str = ""
    configDirWritable: bool = False
    logsDirWritable: bool = False
    timezone: str = ""
    isDocker: bool = False
    uvloopEnabled: bool = False


class LogDiagnosticItem(BaseModel):
    errorType: str = ""
    count: int = 0
    latestMessage: str = ""
    latestTime: str = ""
    suggestion: str = ""


class DiagnosticSummary(BaseModel):
    environment: EnvironmentInfo
    logDiagnostics: List[LogDiagnosticItem] = []
    checks: List[Dict[str, Any]] = []


# ==================== 环境诊断 ====================

ERROR_PATTERNS = [
    ("proxy_error", re.compile(r"proxy|代理.*失败|ProxyError|CONNECT.*failed", re.I),
     "检查代理配置是否正确，代理服务器是否正常运行"),
    ("timeout", re.compile(r"timeout|超时|timed?\s*out|ReadTimeout|ConnectTimeout", re.I),
     "网络超时，检查网络连接或增加超时时间"),
    ("source_error", re.compile(r"搜索.*失败|search.*fail|scraper.*error|源.*异常", re.I),
     "弹幕源请求失败，检查源是否可用或网络是否正常"),
    ("db_error", re.compile(r"database|数据库.*错误|SQLAlchemy|OperationalError|IntegrityError", re.I),
     "数据库异常，检查数据库连接和磁盘空间"),
    ("ai_error", re.compile(r"AI.*fail|openai.*error|api.*key.*invalid|模型.*失败|quota|余额", re.I),
     "AI接口异常，检查API Key是否有效、额度是否充足"),
    ("auth_error", re.compile(r"401|403|unauthorized|forbidden|认证.*失败|token.*expired", re.I),
     "认证/授权异常，检查Token或密钥是否过期"),
    ("disk_error", re.compile(r"disk.*full|磁盘.*满|No space|ENOSPC|IOError.*write", re.I),
     "磁盘空间不足，清理日志或备份文件"),
    ("memory_error", re.compile(r"MemoryError|内存.*不足|OOM|killed", re.I),
     "内存不足，考虑增加内存或减少并发"),
]


@router.get("/diagnostics/environment", response_model=EnvironmentInfo, summary="运行环境诊断")
async def get_environment_info(request: Request) -> EnvironmentInfo:
    """读取实际运行环境，不注入未使用的配置服务。"""
    config_dir = os.path.join(os.getcwd(), "config")
    logs_dir = os.path.join(config_dir, "logs")
    is_docker = is_docker_environment()
    uvloop_enabled = find_spec('uvloop') is not None

    # 仅展示配置类型，不在 UI 层访问数据库引擎。
    db_type = settings.database.type.lower()

    # 从服务公开属性读取实际后端，兼容服务协调的混合缓存模式。
    try:
        cache_service = get_cache_service()
        cache_backend = cache_service.backend_type if cache_service is not None else "unknown"
    except Exception:
        cache_backend = "unknown"
    tz_name = time.tzname[0] if time.tzname else "Unknown"
    # 计算当前 UTC 偏移，格式如 UTC+8 或 UTC-5
    utc_offset_seconds = -time.timezone if not time.daylight else -time.altzone
    utc_offset_hours = utc_offset_seconds / 3600
    if utc_offset_hours == int(utc_offset_hours):
        utc_offset_str = f"UTC{int(utc_offset_hours):+d}"
    else:
        h = int(utc_offset_hours)
        m = int(abs(utc_offset_hours - h) * 60)
        utc_offset_str = f"UTC{h:+d}:{m:02d}"
    tz_display = f"{tz_name} ({utc_offset_str})"

    return EnvironmentInfo(
        appVersion=APP_VERSION,
        pythonVersion=sys.version.split()[0],
        platform=platform.system(),
        architecture=platform.machine(),
        osName=f"{platform.system()} {platform.release()}",
        dbType=str(db_type),
        cacheBackend=str(cache_backend),
        configDir=config_dir,
        logsDir=logs_dir,
        configDirWritable=os.access(config_dir, os.W_OK) if os.path.exists(config_dir) else False,
        logsDirWritable=os.access(logs_dir, os.W_OK) if os.path.exists(logs_dir) else False,
        timezone=tz_display,
        isDocker=is_docker,
        uvloopEnabled=uvloop_enabled,
    )


# ==================== 日志智能诊断 ====================

@router.get("/diagnostics/log-analysis", summary="日志智能诊断分析")
async def analyze_logs(
    hours: int = 24,
    max_lines: int = 5000,
) -> List[Dict[str, Any]]:
    """分析最近的日志文件，自动识别常见错误并给出建议"""
    results: Dict[str, Dict] = {}
    now = get_now()
    for metadata in await asyncio.to_thread(log_manager.list_log_files):
        fname = metadata['name']
        if not fname.endswith(".log"):
            continue
        try:
            mtime = datetime.fromtimestamp(metadata['modified'])
            if (now - mtime).total_seconds() > hours * 3600 * 2:
                continue
            lines = (await asyncio.to_thread(log_manager.read_log_file, fname, min(5000, max(1, max_lines))))['lines']
            for line in lines:
                for err_type, pattern, suggestion in ERROR_PATTERNS:
                    if pattern.search(line):
                        if err_type not in results:
                            results[err_type] = {
                                "errorType": err_type,
                                "count": 0,
                                "latestMessage": "",
                                "latestTime": "",
                                "suggestion": suggestion,
                            }
                        results[err_type]["count"] += 1
                        # 只输出固定类别，禁止把可能含令牌、路径的原始日志返回页面。
                        results[err_type]["latestMessage"] = err_type
                        ts_match = re.match(r"\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}", line)
                        if ts_match:
                            results[err_type]["latestTime"] = ts_match.group()
                        break
        except Exception:
            continue

    items = sorted(results.values(), key=lambda x: x["count"], reverse=True)
    return items


# ==================== 综合诊断 ====================

@router.get("/diagnostics/full", response_model=DiagnosticSummary, summary="完整诊断报告")
async def get_full_diagnostics(request: Request) -> DiagnosticSummary:
    """汇总环境和日志诊断，直接复用环境查询而不传递配置依赖。"""
    env = await get_environment_info(request)
    log_items = await analyze_logs(hours=24)

    checks = []
    # 目录检查
    checks.append({
        "name": "config_dir", "label": "配置目录",
        "status": "ok" if env.configDirWritable else "warning",
        "detail": env.configDir,
    })
    checks.append({
        "name": "logs_dir", "label": "日志目录",
        "status": "ok" if env.logsDirWritable else "warning",
        "detail": env.logsDir,
    })
    # Python版本
    py_ok = sys.version_info >= (3, 10)
    checks.append({
        "name": "python_version", "label": "Python版本",
        "status": "ok" if py_ok else "warning",
        "detail": env.pythonVersion,
    })

    return DiagnosticSummary(environment=env, logDiagnostics=log_items, checks=checks)
