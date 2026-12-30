"""系统健康检查响应模型。"""

from pydantic import BaseModel


class SetupStatus(BaseModel):
    """初始配置状态只返回布尔值，不传递凭据或地址。"""

    token: bool
    domain: bool
    sources: bool
    fallbackMatch: bool
    fallbackSearch: bool
    fresh: bool
