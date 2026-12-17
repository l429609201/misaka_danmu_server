from src.schemas.metadata import MetadataDetailsResponse
from src.schemas.search import ProviderEpisodeInfo, ProviderSearchInfo
from abc import ABC, abstractmethod
import logging
from typing import Any, Dict, List, Optional, Set

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker # type: ignore
from httpx import HTTPStatusError

from src.schemas import User
from src.services.config_service import ConfigService
from src.services.cache_service import get_cache_service

class BaseMetadataSource(ABC):
    """所有元数据源插件的抽象基类。"""

    # 每个子类必须定义自己的提供商名称
    provider_name: str
    # 用户可配置的 config key 列表，子类自行声明
    # API 层的 GET/PUT 配置接口会自动读写这些 key，无需在 API 层硬编码
    config_keys: List[str] = []
    # 布尔类型的 config key（存储为字符串 "true"/"false"，读取时自动转换）
    bool_config_keys: List[str] = []
    # 声明可配置字段；兼容旧元组格式与包含 label/type/tooltip/default 等属性的字典格式。
    configurable_fields: Dict[str, Any] = {}
    # 申请入口只用于展示，不作为可编辑配置写入数据库。
    config_links: Dict[str, str] = {}
    # 新增：是否支持获取分集URL (用于补充源功能)
    supports_episode_urls: bool = False
    # 新增：是否为搜索补充源（当弹幕源搜索无结果时，可为对应平台提供兜底数据）
    is_search_supplement_source: bool = False
    # 补充源平台映射：内部平台名 → 弹幕源 provider name
    # 子类覆盖此字典即可声明支持哪些平台的补充
    # 例如: {"qq": "tencent", "bilibili1": "bilibili", "qiyi": "iqiyi"}
    PLATFORM_TO_PROVIDER: Dict[str, str] = {}

    # 配置驱动的调度任务声明：保存源配置时由 workflow 按「开关 + cron」自动维护对应任务。
    # 每项键：jobType、name、enabledKey、cronKey、defaultCron；未声明的源不受影响。
    config_schedules: List[Dict[str, str]] = []

    # ============ 订阅助手能力（与 BaseScraper 同款契约） ============
    # 默认 supports_subscription=False，不影响现有元数据源；声明 True 的源（如 Trakt/Bangumi）
    # 在订阅页搜索栏可被搜到并创建订阅目标，由 IncrementalRefreshJob 走 auto_import 整体导入。
    supports_subscription: bool = False

    # 该源支持的订阅类型（例如 [{"type": "trakt_show", "label": "影视剧", ...}]）
    subscription_types: List[Dict[str, Any]] = []

    # URL 域名列表（前端 URL 订阅按钮按域名定位 provider）
    handled_domains: List[str] = []

    async def check_subscription_capability(self, user=None) -> Dict[str, Any]:
        """返回该源订阅能力状态。子类按需覆盖。默认不支持。

        :param user: 可选用户对象（OAuth 类源用它判断授权状态）。
        """
        return {
            "available": False,
            "authRequired": False,
            "authStatus": "none",
            "reason": "该源未实现订阅能力",
            "subscriptionTypes": [],
        }

    async def discover_subscription_targets(self, query: str, subscription_type: str = "", user=None) -> List[Dict[str, Any]]:
        """按 query 发现可订阅候选；子类在支持订阅时覆盖。

        :param user: 可选用户对象（OAuth 类源用它取 token/api-key）。
        """
        raise NotImplementedError(f"{self.provider_name} 未实现 discover_subscription_targets")

    async def validate_subscription_payload(self, subscription_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """校验并标准化订阅 payload，返回 {provider, externalId, title, animeType, subscriptionType, extraData}。"""
        raise NotImplementedError(f"{self.provider_name} 未实现 validate_subscription_payload")

    async def scan_subscription_target(self, target: Dict[str, Any]) -> List[Dict[str, Any]]:
        """扫描订阅目标。元数据源订阅(整剧导入)默认返回空列表，由 IncrementalRefreshJob 处理。"""
        return []

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], config_service: ConfigService, scraper_manager: Any):
        """
        初始化元数据源基类。

        Args:
            session_factory: 数据库会话工厂
            config_service: 配置管理器
            scraper_manager: 弹幕抓取器管理器
        """
        self._session_factory = session_factory
        self.config_service = config_service
        self.scraper_manager = scraper_manager
        # C3.2 迁移：删除 cache_manager 构造参数，改用全局单例
        self.cache_service = get_cache_service()
        self.logger = logging.getLogger(self.__class__.__name__)

    # why：C3.2 删除 cache_manager 后 tmdb/anibt 仍调用 self.cache_manager，搜索直接 500。
    # 统一走这两个容错封装：缓存不可用或读写异常时降级为不缓存，不影响主流程。
    async def _cache_get(self, region: str, key: str) -> Optional[Any]:
        """读取元数据源缓存，失败或缓存未初始化时返回 None。"""
        backend = self.cache_service or get_cache_service()
        if backend is None:
            return None
        try:
            return await backend.get(key, region=region)
        except Exception as e:
            self.logger.debug(f"缓存读取失败 region={region} key={key}: {e}")
            return None

    async def _cache_set(self, region: str, key: str, value: Any, ttl: int) -> None:
        """写入元数据源缓存，失败时仅记录调试日志。"""
        backend = self.cache_service or get_cache_service()
        if backend is None:
            return
        try:
            await backend.set(key, value, ttl=ttl, region=region)
        except Exception as e:
            self.logger.debug(f"缓存写入失败 region={region} key={key}: {e}")

    @classmethod
    def _build_provider_to_platforms(cls) -> Dict[str, List[str]]:
        """反转 PLATFORM_TO_PROVIDER 映射：弹幕源 provider → [内部平台名列表]

        例如 {"qq": "tencent", "bilibili1": "bilibili"}
        → {"tencent": ["qq"], "bilibili": ["bilibili1"]}

        子类通常不需要覆盖此方法，直接使用即可。
        """
        result: Dict[str, List[str]] = {}
        for platform_key, provider in cls.PLATFORM_TO_PROVIDER.items():
            result.setdefault(provider, []).append(platform_key)
        return result

    @abstractmethod
    async def search(self, keyword: str, user: User, mediaType: Optional[str] = None) -> List[MetadataDetailsResponse]:
        """根据关键词搜索媒体。"""
        raise NotImplementedError

    @abstractmethod
    async def get_details(self, item_id: str, user: User, mediaType: Optional[str] = None) -> Optional[MetadataDetailsResponse]:
        """获取指定ID的媒体详情。"""
        raise NotImplementedError

    @abstractmethod
    async def search_aliases(self, keyword: str, user: User) -> Set[str]:
        """根据关键词搜索别名。"""
        raise NotImplementedError

    @abstractmethod
    async def check_connectivity(self) -> Dict[str, str]:
        """检查源的配置状态，并返回状态字典。

        返回格式: {"code": "ok|unconfigured|warning|error|disabled", "message": "..."}
        """
        raise NotImplementedError
    
    async def execute_action(self, action_name: str, payload: Dict[str, Any], user: User, request: Any) -> Any:
        """
        执行一个指定的操作。
        子类可以重写此方法来处理其特定的操作。

        why：OAuth 流程已迁移到 oauth_service，bangumi/trakt 不再需要自定义操作；
        这里保留默认实现而非抽象方法，否则未覆写的源会实例化失败被跳过。
        """
        raise NotImplementedError(f"操作 '{action_name}' 在 {self.provider_name} 中未实现。")

    async def get_comments_by_failover(self, title: str, season: int, episode_index: int, user: User) -> Optional[List[dict]]:
        """
        一个故障转移方法，用于从备用源查找并返回特定分集的弹幕。
        当主搜索源找不到分集时使用此方法。
        """
        return None # 默认实现不执行任何操作

    async def get_episode_urls(self, metadata_id: str, target_provider: Optional[str] = None, *, target_platform: Optional[str] = None) -> List[tuple]:
        """
        获取分集URL列表 (补充源功能)。

        Args:
            metadata_id: 元数据源中的条目ID
            target_provider: 目标平台 (tencent/iqiyi/youku/bilibili/mgtv等), 如果为None则返回所有平台
            target_platform: 补充 ID 保存的源内平台 key，由支持该映射的子类校验并固定使用

        Returns:
            List[Tuple[int, str]]: (集数, 播放URL) 的列表
        """
        return [] # 默认实现返回空列表

    async def supplement_search(
        self,
        keyword: str,
        empty_providers: Set[str],
        user: User
    ) -> List[ProviderSearchInfo]:
        """当弹幕源搜索无结果时，为对应平台提供兜底搜索结果。（模板方法）

        基类统一处理：
        1. 过滤 empty_providers，只保留有 PLATFORM_TO_PROVIDER 映射的
        2. 调用子类 _match_supplement_items() 获取原始匹配结果
        3. 按 mediaId 去重
        4. 自动填充 supplementSource

        子类需设 is_search_supplement_source = True 并实现 _match_supplement_items()。

        Args:
            keyword: 搜索关键词
            empty_providers: 返回0结果的弹幕源名称集合（如 {"youku", "iqiyi"}）
            user: 系统用户

        Returns:
            以对应弹幕源 provider 名义生成的 ProviderSearchInfo 列表
        """
        if not self.PLATFORM_TO_PROVIDER:
            return []

        # 1. 过滤：只对有映射关系的空结果源进行补全
        provider_platforms_map = self._build_provider_to_platforms()
        providers_to_supplement = {p for p in empty_providers if p in provider_platforms_map}
        if not providers_to_supplement:
            return []

        # 2. 调用子类实现获取原始匹配结果
        raw_items = await self._match_supplement_items(keyword, providers_to_supplement, provider_platforms_map, user)
        if not raw_items:
            return []

        # 3. 去重 + 自动填充 supplementSource
        seen_media_ids: Set[str] = set()
        final_items: List[ProviderSearchInfo] = []
        for item in raw_items:
            if item.mediaId not in seen_media_ids:
                # 确保 supplementSource 统一设置
                item.supplementSource = self.provider_name
                final_items.append(item)
                seen_media_ids.add(item.mediaId)

        if final_items:
            supplemented_providers = {item.provider for item in final_items}
            self.logger.debug(f"{self.provider_name}补充搜索: 为 {supplemented_providers} 补全了 {len(final_items)} 个结果")

        return final_items

    async def _match_supplement_items(
        self,
        keyword: str,
        providers_to_supplement: Set[str],
        provider_platforms_map: Dict[str, List[str]],
        user: User
    ) -> List[ProviderSearchInfo]:
        """子类实现：根据关键词搜索并匹配可补充的条目。

        基类已完成 provider 过滤和去重，子类只需关注：
        1. 如何搜索获取候选结果
        2. 如何判断候选结果支持哪些 provider
        3. 构建 ProviderSearchInfo 返回（provider 使用弹幕源标准名称）

        Args:
            keyword: 搜索关键词
            providers_to_supplement: 需要补充的弹幕源名称集合（已过滤，只含有映射的）
            provider_platforms_map: 反转映射 {弹幕源名 → [内部平台名列表]}
            user: 系统用户

        Returns:
            匹配到的 ProviderSearchInfo 列表（无需去重，基类会处理）
        """
        return []

    async def get_calendar(self, user: User) -> List[Dict[str, Any]]:
        """获取该元数据源的日历/日程数据。

        返回条目列表，每个条目至少包含：
        - title: 标题
        - airWeekday: 播出星期 (1=周一 ... 7=周日)
        - origin: 来源标识 (= provider_name)
        - isLocal: False
        以及其他可选字段（imageUrl, rating, bangumiId, traktId 等）
        """
        return []

    async def close(self):
        """关闭所有打开的资源，例如HTTP客户端。"""
        pass
