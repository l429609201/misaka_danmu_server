"""
通知渠道管理相关的 Pydantic 模型

从 src/api/ui/notification_routes.py 迁移而来
"""

from typing import Any, Dict, Optional
from pydantic import BaseModel


def canonical_channel_type(channel_type: str) -> str:
    """旧 Server酱记录沿用原 ID，以 Max 类型展示和加载。"""
    return "servermax" if channel_type == "serverchan3" else channel_type


# 仅推送渠道通过白名单隔离设备凭据、旧 Bot 参数与内部运行配置。
_PUSH_ONLY_CONFIG_FIELDS = {"servermax": ("sendkey",), "bark": ("device_key", "server_url")}


def is_push_only_channel(channel_type: str) -> bool:
    """判断渠道是否只允许出站推送。"""
    return canonical_channel_type(channel_type) in _PUSH_ONLY_CONFIG_FIELDS


def channel_config_for_type(channel_type: str, config: dict) -> dict:
    """仅保留推送渠道自己的配置，禁止继承旧凭据和回调参数。"""
    # QQ 的旧表单字段从未控制传输，不能将其提升为显式的顶层 useProxy。
    # 运行时 URL 由管理器根据全局配置注入，不接受来自客户端或历史 JSON 的值。
    if channel_type == "qq":
        return {key: value for key, value in config.items() if key not in ("use_proxy", "__proxy_url")}
    fields = _PUSH_ONLY_CONFIG_FIELDS.get(canonical_channel_type(channel_type))
    if fields is not None:
        return {key: config[key] for key in fields if key in config}
    return dict(config)


class ChannelCreate(BaseModel):
    """创建通知渠道的请求模型"""
    name: str
    channelType: str
    isEnabled: bool = True
    useProxy: bool = False
    config: Dict[str, Any] = {}
    eventsConfig: Dict[str, Any] = {}


class ChannelUpdate(BaseModel):
    """更新通知渠道的请求模型"""
    name: Optional[str] = None
    channelType: Optional[str] = None
    isEnabled: Optional[bool] = None
    useProxy: Optional[bool] = None
    config: Optional[Dict[str, Any]] = None
    eventsConfig: Optional[Dict[str, Any]] = None
