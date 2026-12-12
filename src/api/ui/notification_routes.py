"""
通知渠道管理 API 路由
"""

import json
import logging
import secrets
from typing import Any, Dict

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import PlainTextResponse
from src.schemas.notification import ChannelCreate, ChannelUpdate, canonical_channel_type, channel_config_for_type, is_push_only_channel

from src.services.service_container import get_database_service
from src.api.auth import get_current_user
from src.core import settings as _settings
from src.workflows.notification_tunnel import apply_tunnel_from_notification_manager
from src.services.config_service import get_config_service
from src.utils.misc.public_url import validate_custom_domain_format
# 探针文件与 HTTP 探测由编排层协调，路由不直接写文件。
from src.workflows.image_public_url import probe_public_domain

logger = logging.getLogger(__name__)
router = APIRouter()
# webhook 端点单独注册，不带 /ui 前缀（企业微信/腾讯服务器回调不需要登录态）
webhook_router = APIRouter()


# ==================== Helper ====================

def _channel_to_response(channel: Any) -> Dict[str, Any]:
    """转换通知渠道响应，避免仅为序列化而依赖管理器服务。"""
    return {
        "id": channel.id,
        "name": channel.name,
        "channelType": canonical_channel_type(channel.channelType),
        "isEnabled": channel.isEnabled,
        "useProxy": channel.useProxy,
        "config": channel_config_for_type(channel.channelType, json.loads(channel.config or "{}")),
        "eventsConfig": json.loads(channel.eventsConfig) if channel.eventsConfig else {},
        "createdAt": channel.createdAt,
        "updatedAt": channel.updatedAt,
    }


def _get_notification_manager(request: Request):
    manager = getattr(request.app.state, "notification_manager", None)
    if not manager:
        raise HTTPException(status_code=503, detail="通知服务未初始化")
    return manager


async def _reevaluate_tunnel(request: Request):
    """渠道配置变更后重新评估 VPS 隧道是否需要启停"""
    tunnel_service = getattr(request.app.state, "tunnel_service", None)
    notification_manager = getattr(request.app.state, "notification_manager", None)
    config_service = getattr(request.app.state, "config_service", None)
    if not tunnel_service or not notification_manager or not config_service:
        return
    await apply_tunnel_from_notification_manager(
        tunnel_service=tunnel_service,
        notification_manager=notification_manager,
        config_service=config_service,
        local_port=_settings.server.port,
    )


async def _verify_webhook_api_key(api_key: str):
    """验证 Webhook API Key，与 /api/webhook/* 端点保持一致"""
    db = get_database_service()
    async with db.transaction():
        # 使用仓储真实接口，保持配置读取默认值语义。
        stored_key = await db.config.get_value("webhookApiKey", "")
    if not stored_key or not secrets.compare_digest(api_key, stored_key):
        raise HTTPException(status_code=401, detail="无效的 API Key")


def _validate_public_domain_format(raw_domain: str) -> str:
    """规范并校验外链模式域名（http/https 均接受，不含凭据），用于公网探测前的格式预检。
    格式不合规时抛 HTTPException(400)。
    """
    domain = validate_custom_domain_format(raw_domain)
    if not domain:
        raise HTTPException(status_code=400, detail="自定义域名格式不正确，需为 http(s)://hostname 格式且不含凭据")
    return domain


async def _probe_public_domain() -> Dict[str, Any]:
    """验证自定义域名能通过真实外网地址读取本服务的图片静态路由。"""
    try:
        # 仅映射协议错误；配置读取及探针落盘分别交给服务和编排层。
        raw = await get_config_service().get("custom_api_domain", "")
        domain = _validate_public_domain_format(raw)
        result = await probe_public_domain(domain)
    except OSError as e:
        logger.error(f"创建外链模式探测图片失败: {e}")
        raise HTTPException(status_code=500, detail="无法创建图片探测文件，请检查 config/image 目录权限") from e
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["detail"])
    return result


@router.get("/notification/public-domain/validate", summary="校验外链模式自定义域名")
async def validate_public_domain(
    current_user=Depends(get_current_user),
):
    """验证 Token 管理的自定义域名能否公开访问本服务的图片静态路由。"""
    return await _probe_public_domain()


# ==================== Routes ====================

@router.get("/notification/channel-types", summary="获取可用渠道类型及 Schema")
async def get_channel_types(
    request: Request,
    current_user=Depends(get_current_user),
):
    manager = _get_notification_manager(request)
    return manager.get_available_channel_types()


@router.get("/notification/schema/{channel_type}", summary="获取指定渠道类型的配置 Schema")
async def get_channel_schema(
    channel_type: str,
    request: Request,
    current_user=Depends(get_current_user),
):
    manager = _get_notification_manager(request)
    schema = manager.get_channel_schema(channel_type)
    if schema is None:
        raise HTTPException(status_code=404, detail=f"未知的渠道类型: {channel_type}")
    return schema


@router.get("/notification/channels", summary="获取所有通知渠道")
async def list_channels(
    current_user=Depends(get_current_user),
):
    db = get_database_service()
    async with db.transaction():
        channels = await db.notification.get_all()
        # 在事务内转换响应，保持前端 JSON 配置结构。
        channels = [_channel_to_response(channel) for channel in channels]
    return channels


@router.post("/notification/channels", status_code=201, summary="新增通知渠道")
async def create_channel(
    payload: ChannelCreate,
    request: Request,
    current_user=Depends(get_current_user),
):
    channel_type = canonical_channel_type(payload.channelType)
    config = channel_config_for_type(channel_type, payload.config)
    # why：外链模式依赖全局域名和真实图片静态路由，校验失败时禁止落库。
    if config.get("image_mode") == "public_url":
        await _probe_public_domain()

    db = get_database_service()
    async with db.transaction():
        channel = await db.notification.create(
            name=payload.name,
            channel_type=channel_type,
            is_enabled=payload.isEnabled,
            use_proxy=payload.useProxy,
            config=json.dumps(config, ensure_ascii=False),
            events_config=json.dumps(payload.eventsConfig, ensure_ascii=False),
        )
        channel_id = channel.id

    # 如果启用，加载到管理器
    if payload.isEnabled:
        manager = _get_notification_manager(request)
        await manager.reload_channel(channel_id)

    async with db.transaction():
        channel = await db.notification.get_by_id(channel_id)
        channel = _channel_to_response(channel) if channel else None
    return channel


@router.put("/notification/channels/{channel_id}", summary="更新通知渠道")
async def update_channel(
    channel_id: int,
    payload: ChannelUpdate,
    request: Request,
    current_user=Depends(get_current_user),
):
    db = get_database_service()
    channel_type = canonical_channel_type(payload.channelType) if payload.channelType is not None else None
    config = payload.config
    if config is not None:
        # 部分更新也应按实际渠道过滤，不能将旧回调模式或凭据写回仅推送渠道。
        if channel_type is None:
            async with db.transaction():
                current = await db.notification.get_by_id(channel_id)
                if not current:
                    raise HTTPException(status_code=404, detail="通知渠道不存在")
                effective_type = canonical_channel_type(current.channelType)
        else:
            effective_type = channel_type
        config = channel_config_for_type(effective_type, config)
        if config.get("image_mode") == "public_url":
            await _probe_public_domain()

    async with db.transaction():
        success = await db.notification.update(
            channel_id,
            name=payload.name,
            channel_type=channel_type,
            is_enabled=payload.isEnabled,
            use_proxy=payload.useProxy,
            config=json.dumps(config, ensure_ascii=False) if config is not None else None,
            events_config=json.dumps(payload.eventsConfig, ensure_ascii=False) if payload.eventsConfig is not None else None,
        )
    if not success:
        raise HTTPException(status_code=404, detail="通知渠道不存在")

    manager = _get_notification_manager(request)
    await manager.reload_channel(channel_id)

    # 渠道配置变更后重新评估 VPS 隧道
    await _reevaluate_tunnel(request)

    async with db.transaction():
        channel = await db.notification.get_by_id(channel_id)
        channel = _channel_to_response(channel) if channel else None
    return channel


@router.delete("/notification/channels/{channel_id}", status_code=204, summary="删除通知渠道")
async def delete_channel(
    channel_id: int,
    request: Request,
    current_user=Depends(get_current_user),
):
    db = get_database_service()
    async with db.transaction():
        success = await db.notification.delete(channel_id)
    if not success:
        raise HTTPException(status_code=404, detail="通知渠道不存在")

    manager = _get_notification_manager(request)
    await manager.remove_channel(channel_id)




@router.get("/notification/channels/{channel_id}/actions/{action_key}", summary="查询已启用渠道的配置候选项")
async def get_channel_action_candidates(
    channel_id: int, action_key: str, request: Request, response: Response,
    current_user=Depends(get_current_user),
) -> Dict[str, Any]:
    """统一鉴权后按实例执行只读查询；选择和保存配置仍由用户完成。"""
    candidates = await _get_notification_manager(request).get_action_candidates(channel_id, action_key)
    if candidates is None:
        raise HTTPException(status_code=404, detail="渠道未启用或未声明该配置动作")
    response.headers["Cache-Control"] = "no-store"
    return {"candidates": candidates}


@router.post("/notification/channels/{channel_id}/test", summary="测试通知渠道连接")
async def test_channel(
    channel_id: int,
    request: Request,
    current_user=Depends(get_current_user),
):
    db = get_database_service()
    async with db.transaction():
        channel = await db.notification.get_by_id(channel_id)
        ch_data = _channel_to_response(channel) if channel else None
    if not ch_data:
        raise HTTPException(status_code=404, detail="通知渠道不存在")

    manager = _get_notification_manager(request)
    # 优先用已加载的实例测试
    channel_instance = manager.get_channel(channel_id)
    if channel_instance:
        result = await channel_instance.test_connection()
        return result

    # 未加载时临时创建实例测试
    result = await manager.test_unloaded_channel(ch_data)
    if result is None:
        raise HTTPException(status_code=400, detail=f"未知的渠道类型: {ch_data['channelType']}")
    return result



def _get_webhook_channel(request: Request, channel_id: int) -> Any:
    """在探测、读请求体或分发之前拒绝仅推送渠道。"""
    channel = _get_notification_manager(request).get_channel(channel_id)
    if not channel or is_push_only_channel(channel.channel_type):
        raise HTTPException(status_code=404, detail="渠道不存在、未启用或不支持 Webhook")
    return channel


@webhook_router.get("/notification/channels/{channel_id}/webhook", summary="通知渠道 Webhook URL 验证", include_in_schema=False)
async def channel_webhook_verify(
    channel_id: int,
    request: Request,
    api_key: str = Query(..., description="Webhook API Key"),
):
    """
    企业微信等渠道首次接入时的 GET 验证请求（需携带 ?api_key=）。
    - 有 echostr 参数：走企业微信签名验证，成功则返回明文 echostr
    - 无 echostr 参数：连通性探测，直接返回 200 OK（说明路由可达、api_key 有效）
    """
    await _verify_webhook_api_key(api_key)

    channel = _get_webhook_channel(request, channel_id)
    if not request.query_params.get("echostr"):
        return {"ok": True, "detail": "Webhook 路由可达，api_key 有效"}

    params = dict(request.query_params)
    result = channel.process_webhook_update({"method": "GET", "params": params})
    if result and result is not True:
        # 返回明文 echostr（企业微信要求纯文本响应）
        return PlainTextResponse(content=str(result))
    raise HTTPException(status_code=403, detail="URL 验证失败：签名校验未通过，请检查 msg_token / encoding_aes_key 配置")


@webhook_router.post("/notification/channels/{channel_id}/webhook", summary="通知渠道 Webhook 回调", include_in_schema=False)
async def channel_webhook(
    channel_id: int,
    request: Request,
    api_key: str = Query(..., description="Webhook API Key"),
):
    """通用 Webhook 回调入口，按 channel_id 路由到对应渠道实例（需携带 ?api_key=）"""
    await _verify_webhook_api_key(api_key)

    channel = _get_webhook_channel(request, channel_id)

    params = dict(request.query_params)
    try:
        body = await request.body()
        body_str = body.decode("utf-8")
    except Exception:
        body_str = ""

    # 仅在 JSON 解码失败时回退 XML，处理器异常不能触发第二次执行。
    try:
        update_json = json.loads(body_str)
    except json.JSONDecodeError:
        handled = channel.process_webhook_update({"method": "POST", "params": params, "body": body_str})
    else:
        handled = channel.process_webhook_update(update_json)

    if handled:
        return {"ok": True}
    return {"ok": False, "detail": "该渠道不支持 Webhook 回调或未启用 Webhook 模式"}