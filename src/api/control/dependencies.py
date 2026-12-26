"""
外部控制API的依赖注入函数
"""

import json
import logging
import re
import secrets
from typing import Any

from fastapi import HTTPException, Request
from fastapi.security import APIKeyHeader

from src.services.service_container import get_database_service
from src.services.scraper_manager import ScraperManager
from src.services.task_manager import TaskManager
from src.services.scheduler import SchedulerManager
from src.services.metadata_service import MetadataService
from src.services.config_service import ConfigService
from src.rate_limiter import RateLimiter
from src.services.ai_service import AIService
from src.utils.auth.ip import resolve_client_ip

logger = logging.getLogger(__name__)


# --- Helper Functions ---

def _normalize_for_filtering(title: str) -> str:
    """Removes brackets and standardizes a title for fuzzy matching."""
    if not title:
        return ""
    # Remove content in brackets
    title = re.sub(r'[\[【(（].*?[\]】)）]', '', title)
    # Normalize to lowercase, remove spaces, and standardize colons
    return title.lower().replace(" ", "").replace("：", ":").strip()



# --- 依赖项函数 ---

def get_scraper_manager(request: Request) -> ScraperManager:
    """依赖项：从应用状态获取 Scraper 管理器"""
    return request.app.state.scraper_manager


def get_metadata_service(request: Request) -> MetadataService:
    """从应用状态获取统一元数据服务。"""
    return request.app.state.metadata_service


def get_task_manager(request: Request) -> TaskManager:
    """依赖项：从应用状态获取任务管理器"""
    return request.app.state.task_manager


def get_scheduler_manager(request: Request) -> SchedulerManager:
    """依赖项：从应用状态获取定时任务调度器"""
    return request.app.state.scheduler_manager


def get_config_service(request: Request) -> ConfigService:
    """依赖项：获取启动流程挂载的配置服务，沿用实际的状态属性名。"""
    return request.app.state.config_service


def get_rate_limiter(request: Request) -> RateLimiter:
    """依赖项：从应用状态获取速率限制器"""
    return request.app.state.rate_limiter


def get_ai_service(request: Request) -> AIService:
    """依赖项：从应用状态获取共享 AI 服务。"""
    return request.app.state.ai_service


def get_title_recognition_manager(request: Request) -> Any:
    """依赖项：从应用状态获取标题识别管理器"""
    return request.app.state.title_recognition_manager


# API Key安全方案
api_key_scheme = APIKeyHeader(
    name="X-API-KEY",
    auto_error=False,
    description="用于所有外部控制API的访问密钥。"
)


async def verify_api_key(request: Request) -> str:
    """只接受单个有效请求头；审计留到调用结束，避免提前记录成功。"""
    keys = request.headers.getlist(api_key_scheme.model.name)
    if len(keys) == 1 and keys[0]:
        stored = await get_config_service(request).get("externalApiKey", "")
        if isinstance(stored, str) and stored and secrets.compare_digest(keys[0].encode(), stored.encode()):
            request.state.control_authenticated = True
            return keys[0]
    raise HTTPException(status_code=401, detail="外部控制认证失败")


async def audit(request: Request, action: str, code: int, elapsed_ms: float) -> None:
    """独立短事务记录最终结果；不保存请求头、参数、响应正文或原始凭证。"""
    try:
        proxies = await get_config_service(request).get("trustedProxies", "")
        client = resolve_client_ip(request.client.host if request.client else "", request.headers, proxies or "")
        task_id = getattr(request.state, "control_task_id", None)
        if not isinstance(task_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", task_id):
            task_id = None
        summary = {
            "caller": "external" if getattr(request.state, "control_authenticated", False) else "anonymous",
            "operation": action,
            "elapsedMs": round(elapsed_ms, 2),
            "code": code,
            "taskId": task_id,
        }
        db = get_database_service()
        async with db.transaction():
            await db.external_log.create(
                ip_address=client or "unknown", endpoint=request.url.path,
                status_code=code, message=json.dumps(summary, ensure_ascii=False),
            )
    except Exception:
        # 业务可能已经提交，不能因审计故障让客户端误以为需要重试写入。
        logger.warning("外部控制审计写入失败")
