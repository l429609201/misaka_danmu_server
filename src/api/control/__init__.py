"""外部控制只挂载领域入口，动作由共享注册表分发。"""

from .http import control_router

__all__ = ['control_router']
