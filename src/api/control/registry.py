"""单一动作注册表：从处理函数签名生成扁平参数模型，不注册独立 HTTP 路由。"""

from dataclasses import dataclass
from inspect import Parameter, signature
from typing import Any, Callable, Literal

from fastapi import Request
from fastapi.params import Depends
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, create_model
from pydantic.fields import FieldInfo


class StrictArguments(BaseModel):
    """外控仅接受模型字段名，不兼容旧别名。"""

    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)


@dataclass(frozen=True)
class Operation:
    """一次注册同时约束目录、调用和输出。"""

    code: int
    access: str
    summary: str
    model: type[BaseModel]
    handler: Callable | None = None
    output: TypeAdapter | None = None
    exclude_defaults: bool = False
    body: tuple[str, type[BaseModel]] | None = None
    dependencies: tuple[tuple[str, Callable], ...] = ()
    needs_request: bool = False


OPERATIONS: dict[tuple[str, str], Operation] = {}


def register(domain: str, action: str, op: Operation) -> None:
    """禁止后导入的模块静默覆盖同名动作。"""
    if (domain, action) in OPERATIONS:
        raise ValueError(f'重复控制动作：{domain}.{action}')
    OPERATIONS[domain, action] = op


def operation(domain: str, action: str, code: int, access: str, *, summary: str,
              response_model: Any = None, response_model_exclude_defaults: bool = False) -> Callable:
    """复用原业务模型的校验器，服务依赖和请求对象不进入可提交字段。"""
    def bind(handler: Callable) -> Callable:
        fields = {}
        dependencies = []
        body = None
        needs_request = False
        for name, param in signature(handler, eval_str=True).parameters.items():
            annotation, default = param.annotation, param.default
            if isinstance(default, Depends):
                dependencies.append((name, default.dependency))
                continue
            if annotation is Request:
                needs_request = True
                continue
            if isinstance(annotation, type) and issubclass(annotation, BaseModel):
                body = (name, annotation)
                continue
            if default is Parameter.empty:
                default = ...
            if name in {'episodeId', 'animeId', 'sourceId', 'tokenId'}:
                default = Field(gt=0, le=2**63 - 1)
            elif name in {'taskId', 'groupId', 'searchId', 'provider', 'searchTerm'}:
                default = Field(min_length=1, max_length=256, pattern=r'\S')
            elif name == 'status':
                annotation = Literal['all', 'in_progress', 'completed', 'failed', 'paused', 'pending', 'running']
            elif name == 'keyword' and isinstance(default, FieldInfo) and default.is_required():
                default = Field(min_length=1, max_length=256, pattern=r'\S')
            fields[name] = (annotation, default)
        base = body[1] if body else StrictArguments
        if fields.keys() & base.model_fields.keys():
            raise ValueError('控制动作参数重名')
        model = create_model(f'{domain}_{action}', __base__=base, __config__=StrictArguments.model_config, **fields)
        register(domain, action, Operation(
            code, access, summary, model, handler,
            TypeAdapter(response_model) if response_model else None, response_model_exclude_defaults,
            body, tuple(dependencies), needs_request,
        ))
        return handler
    return bind
