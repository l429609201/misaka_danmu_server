"""离线入口：不初始化 Web、数据库、缓存或任务队列，只检查当前容器。"""

import asyncio
import json

from src.services.docker_diagnostics import inspect_docker


def main() -> int:
    """输出脱敏 JSON；检查异常返回非零，非容器部署跳过。"""
    report = asyncio.run(inspect_docker())
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return int(report['status'] in {'degraded', 'unavailable'})


if __name__ == '__main__':
    raise SystemExit(main())
