"""只读检查当前进程的 Docker 运行环境，不向调用方透传运行时数据。"""

import asyncio
import os
import re
import stat
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from src.services.file_storage_service import FileStorageService
from src.utils.runtime import docker_utils

_REQUEST_TIMEOUT = 2
# 为统一诊断入口的三秒预算预留序列化时间。
_TOTAL_TIMEOUT = 2.5


def _finding(key: str, status: str, title: str, recommendation: str = "") -> dict[str, str]:
    return {"id": key, "status": status, "title": title, "recommendation": recommendation}


def _socket_check() -> dict[str, str]:
    # 默认套接字只是一条线索；代理或自定义端点不一定需要本地挂载。
    try:
        metadata = FileStorageService.resource_stat(Path(docker_utils.DOCKER_SOCKET_PATH))
        if stat.S_ISSOCK(metadata.st_mode):
            return _finding("socket", "ok", "检测到本地 Docker 套接字")
        title = "默认挂载不是套接字"
    except FileNotFoundError:
        title = "未检测到默认 Docker 套接字"
    except OSError:
        title = "无法确认默认 Docker 套接字状态"
    if os.getenv("DOCKER_HOST"):
        return _finding("socket", "info", title, "已配置连接端点，以实际连接结果为准。")
    return _finding("socket", "info", title, "如需容器监控，请核对套接字挂载和访问权限。")


def _inspect_container(client: Any, findings: list[dict[str, str]]) -> str:
    # 不按名称兜底或枚举其他容器，避免把同名容器的状态当成自身状态。
    try:
        identifier = docker_utils.get_current_container_id()
        if not identifier or not re.fullmatch(r"[0-9a-fA-F]{12}|[0-9a-fA-F]{64}", identifier):
            findings.append(_finding("identity", "warning", "未识别当前容器", "请核对容器运行环境和主机名设置。"))
            return "degraded"
        attrs = client.containers.get(identifier).attrs
        actual = attrs.get("Id", "")
        if not re.fullmatch(r"[0-9a-f]{64}", actual) or not actual.startswith(identifier.lower()):
            findings.append(_finding("identity", "warning", "无法核实当前容器身份", "请核对连接端点是否对应当前容器。"))
            return "degraded"
    except Exception:
        findings.append(_finding("identity", "warning", "无法读取当前容器信息", "请核对连接端点及容器查询权限。"))
        return "degraded"

    findings.append(_finding("identity", "ok", "已定位当前容器"))
    state = attrs.get("State") or {}
    health = (state.get("Health") or {}).get("Status")
    if state.get("Status") != "running" or state.get("Running") is False:
        findings.append(_finding("state", "warning", "未确认容器正常运行", "请检查容器运行状态和近期事件。"))
    elif health == "unhealthy":
        findings.append(_finding("state", "warning", "容器健康检查未通过", "请检查健康探针及应用日志。"))
    elif health == "starting":
        findings.append(_finding("state", "info", "容器健康检查正在启动", "请等待启动完成后复查。"))
    else:
        findings.append(_finding("state", "ok", "容器正在运行"))

    # 只有显式 host 模式才说明共享宿主统计；不能从空计数推断网络模式。
    mode = (attrs.get("HostConfig") or {}).get("NetworkMode")
    if mode == "host":
        findings.append(_finding("network", "info", "容器使用 host 网络",
                                 "容器与宿主机共享网络，回退统计包含宿主机流量，并非本服务独占。"))
    elif mode:
        findings.append(_finding("network", "info", "容器未使用 host 网络", "网络统计为空或为零不代表网络故障。"))
    else:
        findings.append(_finding("network", "info", "未获取网络模式", "无法确认网络统计范围。"))
    if health == "starting" or any(item["status"] == "warning" for item in findings):
        return "degraded"
    return "healthy"


def _inspect_sync() -> dict:
    if not docker_utils.is_running_in_docker():
        return {"status": "not_applicable", "findings": [
            _finding("runtime", "info", "未检测到 Docker 容器环境", "非 Docker 部署无需容器自检。")
        ]}

    findings = [_finding("runtime", "ok", "检测到 Docker 容器环境"), _socket_check()]
    if not docker_utils.DOCKER_AVAILABLE:
        findings.append(_finding("sdk", "error", "Docker SDK 不可用", "请核对运行环境中的 Docker 依赖。"))
        return {"status": "unavailable", "findings": findings}
    findings.append(_finding("sdk", "ok", "Docker SDK 已加载"))

    # 不借用共享客户端；按现有 SDK 的环境配置连接，独立限制超时并释放资源。
    with ExitStack() as stack:
        try:
            client = docker_utils.docker.from_env(timeout=_REQUEST_TIMEOUT)
            stack.callback(client.close)
            if not client.ping():
                raise ConnectionError
        except Exception:
            findings.append(_finding("connection", "error", "Docker 连接失败", "请核对服务、代理和连接权限。"))
            return {"status": "unavailable", "findings": findings}
        findings.append(_finding("connection", "ok", "Docker 服务连接正常"))
        status = _inspect_container(client, findings)
    return {"status": status, "findings": findings}


async def inspect_docker() -> dict:
    """限时执行 Docker 自检，仅返回固定检查项及中文建议。"""
    try:
        return await asyncio.wait_for(asyncio.to_thread(_inspect_sync), timeout=_TOTAL_TIMEOUT)
    except asyncio.TimeoutError:
        failure = _finding("timeout", "error", "Docker 自检超时", "请稍后重试并检查服务响应。")
    except Exception:
        failure = _finding("runtime", "error", "Docker 环境检查失败", "请核对运行环境及访问权限。")
    return {"status": "unavailable", "findings": [failure]}
