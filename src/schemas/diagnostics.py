"""管理员只读诊断的参数白名单；不接受身份和任意资源地址。"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r'^[A-Za-z0-9_][A-Za-z0-9_.:-]*$')]
PositiveId = Annotated[int, Field(gt=0, le=2**63 - 1)]
Window = Annotated[str, Field(pattern=r'^(?:[1-9]|[1-9][0-9]|[1-9][0-9]{2}|1[0-3][0-9]{2}|14[0-3][0-9]|1440)m$|^(?:[1-9]|1[0-9]|2[0-4])h$',
                              description='最近 1–1440 分钟或 1–24 小时，例如 15m、1h')]


class DiagnosticArguments(BaseModel):
    """拒绝隐式类型转换、旧字段和未声明参数。"""

    model_config = ConfigDict(extra='forbid', strict=True)


class Resources(DiagnosticArguments):
    """查询当前实例的实时资源。"""

    instanceId: Identifier | None = None


class Page(DiagnosticArguments):
    """游标是当前查询结果中的偏移量。"""

    limit: int = Field(default=20, ge=1, le=100)
    cursor: int = Field(default=0, ge=0, le=1_000_000)


class DockerCheck(DiagnosticArguments):
    """只读检查本机 Docker 环境、连接、当前容器及网络统计可用性。"""


class DatabaseCheck(DiagnosticArguments):
    """探测数据库连接并按当前模型核对作品、来源、分集、任务表列。"""


class ErrorSummary(DiagnosticArguments):
    """汇总当前主日志末尾的错误记录，不返回日志原文。"""

    window: Window = '1h'


class DatabaseHealth(DiagnosticArguments):
    """连接池历史窗口。"""

    window: Window = '1h'


class MemoryTrend(Page):
    """按实例、时间桶查看进程内存。"""

    window: Window = '1h'
    interval: Literal['1m', '5m', '10m', '15m', '30m', '1h'] = '5m'


class ProviderWindow(Page):
    """按来源聚合近期观测。"""

    provider: Identifier | None = None
    window: Window = '1h'


class TaskPage(Page):
    """单个任务的历史明细。"""

    taskId: Identifier
    window: Window = '1h'


class Segments(TaskPage):
    """按库内分集编号筛选任务分段。"""

    episodeId: PositiveId | Identifier | None = None


class SearchPerformance(Page):
    """按请求链路查看搜索。"""

    traceId: Identifier
    window: Window = '1h'


class FallbackTrace(Page):
    """请求链路和任务编号二选一。"""

    model_config = ConfigDict(json_schema_extra={'oneOf': [{'required': ['traceId']}, {'required': ['taskId']}]})
    traceId: Identifier | None = None
    taskId: Identifier | None = None
    window: Window = '1h'

    @model_validator(mode='after')
    def exclusive_selector(self) -> 'FallbackTrace':
        """仅允许一种范围，防止缺省为整实例明细。"""
        if (self.traceId is None) == (self.taskId is None):
            raise ValueError('必须且只能指定 traceId 或 taskId')
        return self


class PredownloadStatus(Page):
    """按作品与集号筛选预下载。"""

    animeId: PositiveId
    episode: PositiveId | None = None
    window: Window = '1h'


class CacheStatistics(Page):
    """缓存查询只接受已埋点的区域，不接受具体缓存键。"""

    region: Literal['default', 'search']
    window: Window = '1h'


class RustStatistics(Page):
    """默认查看实例累计；指定任务时只查看该任务证据。"""

    operation: Identifier | None = None
    taskId: Identifier | None = None


DIAGNOSTIC_MODELS: dict[str, type[BaseModel]] = {
    'dockerCheck': DockerCheck,
    'databaseCheck': DatabaseCheck,
    'errorSummary': ErrorSummary,
    'resources': Resources,
    'memoryTrend': MemoryTrend,
    'databaseHealth': DatabaseHealth,
    'taskPerformance': TaskPage,
    'downloadPerformance': ProviderWindow,
    'downloadSegments': Segments,
    'searchPerformance': SearchPerformance,
    'fallbackTrace': FallbackTrace,
    'predownloadStatus': PredownloadStatus,
    'cacheStatistics': CacheStatistics,
    'rustStatus': DiagnosticArguments,
    'rustStatistics': RustStatistics,
    'notificationHistory': TaskPage,
    'sourceHealth': ProviderWindow,
}
