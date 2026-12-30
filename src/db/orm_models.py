from __future__ import annotations
from datetime import datetime, timezone
from typing import Any, List, Optional

from sqlalchemy import (
    BigInteger, Boolean, Column, DateTime, Enum, ForeignKey, Index, Integer,
    String, TEXT, TypeDecorator, UniqueConstraint, DECIMAL, false, func
)
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, validates
from src.core.timezone import get_now

# anime.type 的数据库枚举取值，写死在 ORM 中，不从业务层导入（避免循环依赖）；
# 增删类型时需同步修改此处并新增迁移。
ANIME_TYPE_VALUES = ('tv_series', 'movie', 'ova', 'other', 'variety', 'short_drama')

class NaiveDateTime(TypeDecorator):
    """
    自定义数据库类型，确保无论数据库驱动返回何种datetime对象，
    在应用层面我们得到的都是不带时区信息的（naive）datetime。
    这解决了PostgreSQL驱动返回带时区时间，而MySQL驱动返回不带时区时间的不一致性问题。
    使用 DateTime 而非 TIMESTAMP，避免 MySQL 自动进行时区转换。
    """
    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: Optional[datetime], dialect: Any) -> Optional[datetime]:
        """在写入数据库时，移除时区信息。"""
        if value is not None and value.tzinfo is not None:
            return value.replace(tzinfo=None)
        return value

    def process_result_value(self, value: Optional[datetime], dialect: Any) -> Optional[datetime]:
        """从数据库读取时，移除时区信息。"""
        if value is not None and value.tzinfo is not None:
            return value.replace(tzinfo=None)
        return value

class Base(DeclarativeBase):
    pass


class AnimeGroup(Base):
    """弹幕库条目分组表"""
    __tablename__ = "anime_groups"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    sortOrder: Mapped[int] = mapped_column("sort_order", Integer, default=0, nullable=False)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False)

    animes: Mapped[List["Anime"]] = relationship(back_populates="group")


# anime.type 允许的枚举值：统一定义在 src/schemas/media_types.py（新增综艺 variety、短剧 short_drama）


class Anime(Base):
    __tablename__ = "anime"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(500), index=True)
    type: Mapped[str] = mapped_column(Enum(*ANIME_TYPE_VALUES, name="anime_type"), default='tv_series')
    imageUrl: Mapped[Optional[str]] = mapped_column("image_url", String(512))
    localImagePath: Mapped[Optional[str]] = mapped_column("local_image_path", String(512))
    season: Mapped[int] = mapped_column(Integer, default=1)
    episodeCount: Mapped[Optional[int]] = mapped_column("episode_count", Integer)
    year: Mapped[Optional[int]] = mapped_column("year", Integer)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False)
    groupId: Mapped[Optional[int]] = mapped_column("group_id", BigInteger, ForeignKey("anime_groups.id", ondelete="SET NULL"), nullable=True)

    sources: Mapped[List["AnimeSource"]] = relationship(back_populates="anime", cascade="all, delete-orphan")
    metadataRecord: Mapped["AnimeMetadata"] = relationship(back_populates="anime", cascade="all, delete-orphan", uselist=False)
    aliases: Mapped["AnimeAlias"] = relationship(back_populates="anime", cascade="all, delete-orphan", uselist=False)
    group: Mapped[Optional["AnimeGroup"]] = relationship(back_populates="animes")

    __table_args__ = (
        Index('idx_title_fulltext', 'title'),
    )

    @validates("type")
    def _normalize_type(self, _key: str, value: Optional[str]) -> str:
        """入库兜底：搜索阶段允许类型为 None（交给元数据/AI 判定），
        但 anime.type 为 NOT NULL 枚举，未判定或非法值统一落为 tv_series。"""
        if value in ANIME_TYPE_VALUES:
            return value
        return "tv_series"

class AnimeSource(Base):
    __tablename__ = "anime_sources"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    animeId: Mapped[int] = mapped_column("anime_id", ForeignKey("anime.id", ondelete="CASCADE"))
    sourceOrder: Mapped[int] = mapped_column("source_order", Integer)
    providerName: Mapped[str] = mapped_column("provider_name", String(500))
    mediaId: Mapped[str] = mapped_column("media_id", String(255))  # 255 以避免复合索引超过 3072 字节
    isFavorited: Mapped[bool] = mapped_column("is_favorited", Boolean, default=False)
    incrementalRefreshEnabled: Mapped[bool] = mapped_column("incremental_refresh_enabled", Boolean, default=False)
    isFinished: Mapped[bool] = mapped_column("is_finished", Boolean, default=False)
    incrementalRefreshFailures: Mapped[int] = mapped_column("incremental_refresh_failures", Integer, default=0)
    lastRefreshLatestEpisodeAt: Mapped[Optional[datetime]] = mapped_column("last_refresh_latest_episode_at", NaiveDateTime, nullable=True)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime)

    anime: Mapped["Anime"] = relationship(back_populates="sources")
    episodes: Mapped[List["Episode"]] = relationship(back_populates="source", cascade="all, delete-orphan")
    task_bindings: Mapped[List["ScheduledTaskSourceBinding"]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )

    __table_args__ = (
        UniqueConstraint('anime_id', 'provider_name', 'media_id', name='idx_anime_provider_media_unique'),
        UniqueConstraint('anime_id', 'source_order', name='idx_anime_source_order_unique'),
    )

class Episode(Base):
    __tablename__ = "episode"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    sourceId: Mapped[int] = mapped_column("source_id", ForeignKey("anime_sources.id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(500))
    episodeIndex: Mapped[int] = mapped_column("episode_index", Integer)
    providerEpisodeId: Mapped[Optional[str]] = mapped_column("provider_episode_id", String(500))
    sourceUrl: Mapped[Optional[str]] = mapped_column("source_url", TEXT)
    danmakuFilePath: Mapped[Optional[str]] = mapped_column("danmaku_file_path", String(1024))
    fetchedAt: Mapped[Optional[datetime]] = mapped_column("fetched_at", NaiveDateTime)
    commentCount: Mapped[int] = mapped_column("comment_count", Integer, default=0)
    # 锁属于源内分集；版本用于识别下载期间先锁定再解锁的情况。
    danmakuLocked: Mapped[bool] = mapped_column("danmaku_locked", Boolean, default=False, server_default=false())
    lockVersion: Mapped[int] = mapped_column("lock_version", Integer, default=0, server_default="0")
    mediaServerEpisodeId: Mapped[Optional[str]] = mapped_column("media_server_episode_id", String(500))

    source: Mapped["AnimeSource"] = relationship(back_populates="episodes")

    __table_args__ = (UniqueConstraint('source_id', 'episode_index', name='idx_source_episode_unique'),)

class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(500), unique=True)
    hashedPassword: Mapped[str] = mapped_column("hashed_password", String(500))
    token: Mapped[Optional[str]] = mapped_column(TEXT)
    tokenUpdate: Mapped[Optional[datetime]] = mapped_column("token_update", NaiveDateTime)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime)
    # MFA: TOTP 两步验证
    isOtp: Mapped[bool] = mapped_column("is_otp", Boolean, default=False)
    otpSecret: Mapped[Optional[str]] = mapped_column("otp_secret", String(500))

    # 关联会话
    sessions: Mapped[list["UserSession"]] = relationship(back_populates="user", cascade="all, delete-orphan")
    # 关联 PassKey
    passkeys: Mapped[list["UserPassKey"]] = relationship(back_populates="user", cascade="all, delete-orphan")


class UserSession(Base):
    """用户会话表，用于多端登录管理"""
    __tablename__ = "user_sessions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    userId: Mapped[int] = mapped_column("user_id", BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    jti: Mapped[str] = mapped_column(String(500), unique=True, index=True)  # JWT ID
    ipAddress: Mapped[Optional[str]] = mapped_column("ip_address", String(500))
    userAgent: Mapped[Optional[str]] = mapped_column("user_agent", String(500))
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now)
    lastUsedAt: Mapped[Optional[datetime]] = mapped_column("last_used_at", NaiveDateTime)
    expiresAt: Mapped[Optional[datetime]] = mapped_column("expires_at", NaiveDateTime)
    isRevoked: Mapped[bool] = mapped_column("is_revoked", Boolean, default=False)

    # 关联用户
    user: Mapped["User"] = relationship(back_populates="sessions")


class UserPassKey(Base):
    """用户 PassKey 凭证表，用于 WebAuthn/FIDO2 无密码认证"""
    __tablename__ = "user_passkeys"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    userId: Mapped[int] = mapped_column("user_id", BigInteger, ForeignKey("users.id", ondelete="CASCADE"))
    credentialId: Mapped[str] = mapped_column("credential_id", String(500), unique=True, index=True)  # base64url 编码的凭证ID
    publicKey: Mapped[str] = mapped_column("public_key", TEXT)  # base64url 编码的公钥
    signCount: Mapped[int] = mapped_column("sign_count", BigInteger, default=0)  # 签名计数器，防重放
    deviceName: Mapped[Optional[str]] = mapped_column("device_name", String(500))  # 设备名称（用户自定义）
    transports: Mapped[Optional[str]] = mapped_column(String(500))  # 逗号分隔的传输方式，如 "usb,ble,nfc,internal"
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now)
    lastUsedAt: Mapped[Optional[datetime]] = mapped_column("last_used_at", NaiveDateTime)

    # 关联用户
    user: Mapped["User"] = relationship(back_populates="passkeys")


class Scraper(Base):
    __tablename__ = "scrapers"
    providerName: Mapped[str] = mapped_column("provider_name", String(500), primary_key=True)
    isEnabled: Mapped[bool] = mapped_column("is_enabled", Boolean, default=True)
    displayOrder: Mapped[int] = mapped_column("display_order", Integer, default=0)
    useProxy: Mapped[bool] = mapped_column("use_proxy", Boolean, default=False)
    # 健康度统计字段
    totalSearches: Mapped[int] = mapped_column("total_searches", Integer, default=0, server_default="0")
    successCount: Mapped[int] = mapped_column("success_count", Integer, default=0, server_default="0")
    failCount: Mapped[int] = mapped_column("fail_count", Integer, default=0, server_default="0")
    timeoutCount: Mapped[int] = mapped_column("timeout_count", Integer, default=0, server_default="0")
    emptyCount: Mapped[int] = mapped_column("empty_count", Integer, default=0, server_default="0")
    totalDurationMs: Mapped[float] = mapped_column("total_duration_ms", Integer, default=0, server_default="0")
    totalResultCount: Mapped[int] = mapped_column("total_result_count", Integer, default=0, server_default="0")
    lastSearchAt: Mapped[Optional[datetime]] = mapped_column("last_search_at", NaiveDateTime, nullable=True)
    lastError: Mapped[Optional[str]] = mapped_column("last_error", String(500), nullable=True)

class MetadataSource(Base):
    __tablename__ = "metadata_sources"
    providerName: Mapped[str] = mapped_column("provider_name", String(500), primary_key=True)
    isEnabled: Mapped[bool] = mapped_column("is_enabled", Boolean, default=True)
    isAuxSearchEnabled: Mapped[bool] = mapped_column("is_aux_search_enabled", Boolean, default=True)
    displayOrder: Mapped[int] = mapped_column("display_order", Integer, default=0)
    useProxy: Mapped[bool] = mapped_column("use_proxy", Boolean, default=True)
    isFailoverEnabled: Mapped[bool] = mapped_column("is_failover_enabled", Boolean, default=False)
    logRawResponses: Mapped[bool] = mapped_column("log_raw_responses", Boolean, default=False, nullable=False)

class AnimeMetadata(Base):
    __tablename__ = "anime_metadata"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    animeId: Mapped[int] = mapped_column("anime_id", ForeignKey("anime.id", ondelete="CASCADE"), unique=True)
    tmdbId: Mapped[Optional[str]] = mapped_column("tmdb_id", String(500))
    tmdbEpisodeGroupId: Mapped[Optional[str]] = mapped_column("tmdb_episode_group_id", String(500))
    imdbId: Mapped[Optional[str]] = mapped_column("imdb_id", String(500))
    tvdbId: Mapped[Optional[str]] = mapped_column("tvdb_id", String(500))
    doubanId: Mapped[Optional[str]] = mapped_column("douban_id", String(500))
    bangumiId: Mapped[Optional[str]] = mapped_column("bangumi_id", String(500))
    mediaServerType: Mapped[Optional[str]] = mapped_column("media_server_type", String(50))
    mediaServerSeriesId: Mapped[Optional[str]] = mapped_column("media_server_series_id", String(500))
    mediaServerSeasonId: Mapped[Optional[str]] = mapped_column("media_server_season_id", String(500))
    traktId: Mapped[Optional[str]] = mapped_column("trakt_id", String(500))
    airWeekday: Mapped[Optional[int]] = mapped_column("air_weekday", Integer)  # 1=周一 ... 7=周日
    airTime: Mapped[Optional[str]] = mapped_column("air_time", String(10))  # HH:MM 格式，如 "22:00"

    anime: Mapped["Anime"] = relationship(back_populates="metadataRecord")

class Config(Base):
    __tablename__ = "config"
    configKey: Mapped[str] = mapped_column("config_key", String(500), primary_key=True)
    configValue: Mapped[str] = mapped_column("config_value", TEXT().with_variant(MEDIUMTEXT, "mysql"))
    description: Mapped[Optional[str]] = mapped_column(TEXT)

class CacheData(Base):
    __tablename__ = "cache_data"
    cacheProvider: Mapped[Optional[str]] = mapped_column("cache_provider", String(500))
    cacheKey: Mapped[str] = mapped_column("cache_key", String(500), primary_key=True)
    cacheValue: Mapped[str] = mapped_column("cache_value", TEXT().with_variant(MEDIUMTEXT, "mysql"))
    expiresAt: Mapped[datetime] = mapped_column("expires_at", NaiveDateTime, index=True)

class BangumiDataIndex(Base):
    """bangumi-data 离线索引表。

    来源：https://unpkg.com/bangumi-data@0.3/dist/data.json（CC BY 4.0），定时同步。
    作为本地离线数据层，为别名补全(A2)、匹配增强(A2)、平台直链(A3)提供支撑，
    与在线 Bangumi 元数据源互补（命中本地则省一次在线请求），不耦合其主链路。
    """
    __tablename__ = "bangumi_data_index"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    bangumiId: Mapped[Optional[str]] = mapped_column("bangumi_id", String(32), index=True)
    titleMain: Mapped[str] = mapped_column("title_main", String(500), index=True)  # 日文原名（title 字段）
    titlesAll: Mapped[Optional[str]] = mapped_column("titles_all", TEXT().with_variant(MEDIUMTEXT, "mysql"))
    titleZh: Mapped[Optional[str]] = mapped_column("title_zh", String(500))   # 首选简体中文译名
    titleEn: Mapped[Optional[str]] = mapped_column("title_en", String(500))   # 首选英文名
    type: Mapped[Optional[str]] = mapped_column("type", String(32))            # tv / movie / ova / ...
    beginYear: Mapped[Optional[int]] = mapped_column("begin_year", Integer)    # 放送开始年份（保留，兼容旧逻辑）
    lang: Mapped[Optional[str]] = mapped_column("lang", String(16))            # 原始语言（如 ja）
    officialSite: Mapped[Optional[str]] = mapped_column("official_site", String(500))  # 官方网站
    beginDate: Mapped[Optional[str]] = mapped_column("begin_date", String(40))  # 完整开播时间（ISO 字符串，原样保留）
    endDate: Mapped[Optional[str]] = mapped_column("end_date", String(40))      # 完结时间（ISO 字符串，原样保留）
    broadcast: Mapped[Optional[str]] = mapped_column("broadcast", String(100))  # 放送周期规则（如 R/2022-...P7D）
    comment: Mapped[Optional[str]] = mapped_column("comment", TEXT)             # 备注
    sites: Mapped[Optional[str]] = mapped_column("sites", TEXT)                # JSON：原始 sites 数组
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime, default=get_now, nullable=False)


class ApiToken(Base):
    __tablename__ = "api_tokens"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(500))
    token: Mapped[str] = mapped_column(String(500), unique=True)
    isEnabled: Mapped[bool] = mapped_column("is_enabled", Boolean, default=True)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime)
    expiresAt: Mapped[Optional[datetime]] = mapped_column("expires_at", NaiveDateTime)
    dailyCallLimit: Mapped[int] = mapped_column("daily_call_limit", Integer, default=500, server_default="500", nullable=False)
    dailyCallCount: Mapped[int] = mapped_column("daily_call_count", Integer, default=0, server_default="0", nullable=False)
    lastCallAt: Mapped[Optional[datetime]] = mapped_column("last_call_at", NaiveDateTime)

class TokenAccessLog(Base):
    __tablename__ = "token_access_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tokenId: Mapped[int] = mapped_column("token_id", Integer)
    ipAddress: Mapped[str] = mapped_column("ip_address", String(500))
    userAgent: Mapped[Optional[str]] = mapped_column("user_agent", TEXT)
    accessTime: Mapped[datetime] = mapped_column("access_time", NaiveDateTime)
    status: Mapped[str] = mapped_column(String(500))
    path: Mapped[Optional[str]] = mapped_column(String(512))
    method: Mapped[Optional[str]] = mapped_column(String(10))
    requestHeaders: Mapped[Optional[str]] = mapped_column("request_headers", TEXT, nullable=True)
    requestBody: Mapped[Optional[str]] = mapped_column("request_body", TEXT)
    responseHeaders: Mapped[Optional[str]] = mapped_column("response_headers", TEXT, nullable=True)
    responseBody: Mapped[Optional[str]] = mapped_column("response_body", TEXT)
    statusCode: Mapped[Optional[int]] = mapped_column("status_code", Integer)

    __table_args__ = (Index('idx_token_id_time', 'token_id', 'access_time'),)

class UaRule(Base):
    __tablename__ = "ua_rules"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uaString: Mapped[str] = mapped_column("ua_string", String(500), unique=True)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime)

class BangumiAuth(Base):
    __tablename__ = "bangumi_auth"
    userId: Mapped[int] = mapped_column("user_id", BigInteger, primary_key=True)
    bangumiUserId: Mapped[Optional[int]] = mapped_column("bangumi_user_id", Integer)
    nickname: Mapped[Optional[str]] = mapped_column(String(500))
    username: Mapped[Optional[str]] = mapped_column(String(500))
    sign: Mapped[Optional[str]] = mapped_column(TEXT)
    avatarUrl: Mapped[Optional[str]] = mapped_column("avatar_url", String(512))
    accessToken: Mapped[str] = mapped_column("access_token", TEXT)
    refreshToken: Mapped[Optional[str]] = mapped_column("refresh_token", TEXT)
    expiresAt: Mapped[Optional[datetime]] = mapped_column("expires_at", NaiveDateTime)
    redirectUri: Mapped[Optional[str]] = mapped_column("redirect_uri", String(512))
    authorizedAt: Mapped[Optional[datetime]] = mapped_column("authorized_at", NaiveDateTime)

class OauthState(Base):
    __tablename__ = "oauth_states"
    stateKey: Mapped[str] = mapped_column("state_key", String(500), primary_key=True)
    userId: Mapped[int] = mapped_column("user_id", BigInteger)
    expiresAt: Mapped[datetime] = mapped_column("expires_at", NaiveDateTime, index=True)
    provider: Mapped[Optional[str]] = mapped_column(String(50), default="bangumi")  # 'bangumi' or 'trakt'

class OauthCredential(Base):
    """通用 OAuth 凭证表 — 用于存储所有第三方平台的授权信息"""
    __tablename__ = "oauth_credentials"
    userId: Mapped[int] = mapped_column("user_id", BigInteger, primary_key=True)
    provider: Mapped[str] = mapped_column(String(50), primary_key=True)  # 'trakt', 'anilist', 'mal', ...
    providerUserId: Mapped[Optional[str]] = mapped_column("provider_user_id", String(500))
    providerUsername: Mapped[Optional[str]] = mapped_column("provider_username", String(500))
    accessToken: Mapped[str] = mapped_column("access_token", TEXT)
    refreshToken: Mapped[Optional[str]] = mapped_column("refresh_token", TEXT)
    expiresAt: Mapped[Optional[datetime]] = mapped_column("expires_at", NaiveDateTime)
    authorizedAt: Mapped[Optional[datetime]] = mapped_column("authorized_at", NaiveDateTime)
    extraData: Mapped[Optional[str]] = mapped_column("extra_data", TEXT)  # JSON，各平台特有数据

class AnimeAlias(Base):
    __tablename__ = "anime_aliases"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    animeId: Mapped[int] = mapped_column("anime_id", ForeignKey("anime.id", ondelete="CASCADE"), unique=True)
    nameEn: Mapped[Optional[str]] = mapped_column("name_en", String(500))
    nameJp: Mapped[Optional[str]] = mapped_column("name_jp", String(500))
    nameRomaji: Mapped[Optional[str]] = mapped_column("name_romaji", String(500))
    aliasCn1: Mapped[Optional[str]] = mapped_column("alias_cn_1", String(500))
    aliasCn2: Mapped[Optional[str]] = mapped_column("alias_cn_2", String(500))
    aliasCn3: Mapped[Optional[str]] = mapped_column("alias_cn_3", String(500))
    aliasLocked: Mapped[bool] = mapped_column("alias_locked", Boolean, default=False, server_default="0")

    anime: Mapped["Anime"] = relationship(back_populates="aliases")

class TmdbEpisodeMapping(Base):
    __tablename__ = "tmdb_episode_mapping"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    tmdbTvId: Mapped[int] = mapped_column("tmdb_tv_id", Integer)
    tmdbEpisodeGroupId: Mapped[str] = mapped_column("tmdb_episode_group_id", String(500))
    tmdbEpisodeId: Mapped[int] = mapped_column("tmdb_episode_id", Integer)
    tmdbSeasonNumber: Mapped[int] = mapped_column("tmdb_season_number", Integer)
    tmdbEpisodeNumber: Mapped[int] = mapped_column("tmdb_episode_number", Integer)
    customSeasonNumber: Mapped[int] = mapped_column("custom_season_number", Integer)
    customEpisodeNumber: Mapped[int] = mapped_column("custom_episode_number", Integer)
    absoluteEpisodeNumber: Mapped[int] = mapped_column("absolute_episode_number", Integer)
    episodeName: Mapped[Optional[str]] = mapped_column("episode_name", String(500))

    __table_args__ = (
        UniqueConstraint('tmdb_episode_group_id', 'tmdb_episode_id', name='idx_group_episode_unique'),
        Index('idx_custom_season_episode', 'tmdb_tv_id', 'tmdb_episode_group_id', 'custom_season_number', 'custom_episode_number'),
        Index('idx_absolute_episode', 'tmdb_tv_id', 'tmdb_episode_group_id', 'absolute_episode_number'),
    )

class ScheduledTask(Base):
    __tablename__ = "scheduled_tasks"
    # 修正：将Python属性名从 'id' 改为 'taskId'，以匹配API响应模型，同时保持数据库列名为 'id'
    taskId: Mapped[str] = mapped_column("id", String(500), primary_key=True)
    name: Mapped[str] = mapped_column(String(500))
    jobType: Mapped[str] = mapped_column("job_type", String(500))
    cronExpression: Mapped[str] = mapped_column("cron_expression", String(500))
    isEnabled: Mapped[bool] = mapped_column("is_enabled", Boolean, default=True)
    taskConfig: Mapped[Optional[str]] = mapped_column("task_config", TEXT, default="{}")  # JSON 格式的任务实例级配置
    lastRunAt: Mapped[Optional[datetime]] = mapped_column("last_run_at", NaiveDateTime)
    nextRunAt: Mapped[Optional[datetime]] = mapped_column("next_run_at", NaiveDateTime)

    # 关联：任务绑定的数据源
    source_bindings: Mapped[List["ScheduledTaskSourceBinding"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )


class ScheduledTaskSourceBinding(Base):
    """定时任务与数据源的绑定关系表
    
    用于支持按源绑定自动追更/刷新任务：一个任务可以绑定多个源，一个源可以绑定多个任务。
    全局任务不绑定任何源（source_bindings 为空列表）。
    """
    __tablename__ = "scheduled_task_source_bindings"
    
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    taskId: Mapped[str] = mapped_column(
        "task_id", String(500), 
        ForeignKey("scheduled_tasks.id", ondelete="CASCADE"),
        nullable=False
    )
    sourceId: Mapped[int] = mapped_column(
        "source_id", BigInteger,
        ForeignKey("anime_sources.id", ondelete="CASCADE"),
        nullable=False
    )
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime)
    
    # 关联关系
    task: Mapped["ScheduledTask"] = relationship(back_populates="source_bindings")
    source: Mapped["AnimeSource"] = relationship(back_populates="task_bindings")
    
    __table_args__ = (
        UniqueConstraint('task_id', 'source_id', name='uk_task_source'),
        Index('idx_task_bindings', 'task_id'),
        Index('idx_source_bindings', 'source_id'),
    )

class WebhookTask(Base):
    __tablename__ = "webhook_tasks"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    receptionTime: Mapped[datetime] = mapped_column("reception_time", NaiveDateTime, index=True)
    executeTime: Mapped[datetime] = mapped_column("execute_time", NaiveDateTime, index=True)
    webhookSource: Mapped[str] = mapped_column("webhook_source", String(500))
    status: Mapped[str] = mapped_column(String(500), default="pending", index=True) # pending, processing, failed, submitted
    payload: Mapped[str] = mapped_column(TEXT().with_variant(MEDIUMTEXT, "mysql"))
    uniqueKey: Mapped[str] = mapped_column("unique_key", String(500), unique=True)
    taskTitle: Mapped[str] = mapped_column("task_title", String(500))

    __table_args__ = (Index('idx_status_execute_time', 'status', 'execute_time'),)

class TaskHistory(Base):
    __tablename__ = "task_history"
    # 修正：将Python属性名从 'id' 改为 'taskId'，以匹配Pydantic模型，同时保持数据库列名为 'id'
    taskId: Mapped[str] = mapped_column("id", String(500), primary_key=True)
    scheduledTaskId: Mapped[Optional[str]] = mapped_column("scheduled_task_id", ForeignKey("scheduled_tasks.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(500))
    progress: Mapped[int] = mapped_column(Integer, default=0)
    description: Mapped[Optional[str]] = mapped_column(TEXT().with_variant(MEDIUMTEXT, "mysql"))
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime)
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime)
    finishedAt: Mapped[Optional[datetime]] = mapped_column("finished_at", NaiveDateTime)
    uniqueKey: Mapped[Optional[str]] = mapped_column("unique_key", String(500), index=True)
    queueType: Mapped[str] = mapped_column("queue_type", String(500), default="download", server_default="download")
    # 任务恢复相关字段：在提交时保存，用于重启后恢复排队中的任务
    taskType: Mapped[Optional[str]] = mapped_column("task_type", String(500), nullable=True)
    taskParameters: Mapped[Optional[str]] = mapped_column("task_parameters", TEXT().with_variant(MEDIUMTEXT, "mysql"), nullable=True)
    # 父任务ID（用于记录任务派发关系，如搜索任务 → 下载任务）
    parentTaskId: Mapped[Optional[str]] = mapped_column(
        "parent_task_id",
        String(500),
        ForeignKey("task_history.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
        comment="父任务ID（如搜索任务ID）"
    )

    __table_args__ = (
        Index('idx_task_history_created_at', 'created_at'),
        Index('idx_parent_task', 'parent_task_id'),
    )

class TaskStateCache(Base):
    """任务状态缓存表，用于存储正在执行任务的参数，支持服务重启后的任务恢复"""
    __tablename__ = "task_state_cache"
    taskId: Mapped[str] = mapped_column("task_id", String(500), primary_key=True)
    taskType: Mapped[str] = mapped_column("task_type", String(500))  # 任务类型，如 'generic_import', 'match_fallback'
    taskParameters: Mapped[str] = mapped_column("task_parameters", TEXT().with_variant(MEDIUMTEXT, "mysql"))  # JSON格式的任务参数
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime)
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime)

    __table_args__ = (Index('idx_task_type', 'task_type'),)


class ExternalApiLog(Base):
    __tablename__ = "external_api_logs"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    accessTime: Mapped[datetime] = mapped_column("access_time", NaiveDateTime)
    ipAddress: Mapped[str] = mapped_column("ip_address", String(500))
    endpoint: Mapped[str] = mapped_column(String(500))
    statusCode: Mapped[int] = mapped_column("status_code", Integer)
    message: Mapped[Optional[str]] = mapped_column(TEXT().with_variant(MEDIUMTEXT, "mysql"))
    requestHeaders: Mapped[Optional[str]] = mapped_column("request_headers", TEXT().with_variant(MEDIUMTEXT, "mysql"), nullable=True)
    requestBody: Mapped[Optional[str]] = mapped_column("request_body", TEXT().with_variant(MEDIUMTEXT, "mysql"), nullable=True)
    responseHeaders: Mapped[Optional[str]] = mapped_column("response_headers", TEXT().with_variant(MEDIUMTEXT, "mysql"), nullable=True)
    responseBody: Mapped[Optional[str]] = mapped_column("response_body", TEXT().with_variant(MEDIUMTEXT, "mysql"), nullable=True)

class RateLimitState(Base):
    __tablename__ = "rate_limit_state"
    providerName: Mapped[str] = mapped_column("provider_name", String(500), primary_key=True)
    requestCount: Mapped[int] = mapped_column("request_count", Integer, default=0)
    lastResetTime: Mapped[datetime] = mapped_column("last_reset_time", NaiveDateTime)
    checksum: Mapped[Optional[str]] = mapped_column(String(500), nullable=True, default=None)

class TitleRecognition(Base):
    """识别词配置表 - 单记录全量存储"""
    __tablename__ = "title_recognition"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    content: Mapped[str] = mapped_column(TEXT().with_variant(MEDIUMTEXT, "mysql"))
    created_at: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now)
    updated_at: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime, default=get_now, onupdate=get_now)


class MediaServer(Base):
    """媒体服务器配置表"""
    __tablename__ = "media_servers"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)  # BigInteger 以匹配数据库和外键
    name: Mapped[str] = mapped_column(String(500))
    providerName: Mapped[str] = mapped_column("provider_name", String(500))  # emby, jellyfin, plex
    url: Mapped[str] = mapped_column(String(512))
    apiToken: Mapped[str] = mapped_column("api_token", String(512))
    isEnabled: Mapped[bool] = mapped_column("is_enabled", Boolean, default=True)
    selectedLibraries: Mapped[Optional[str]] = mapped_column("selected_libraries", TEXT)  # JSON array
    filterRules: Mapped[Optional[str]] = mapped_column("filter_rules", TEXT)  # JSON object
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now)
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime, default=get_now, onupdate=get_now)

    mediaItems: Mapped[List["MediaItem"]] = relationship(back_populates="server", cascade="all, delete-orphan")


class MediaItem(Base):
    """扫描到的媒体项"""
    __tablename__ = "media_items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    serverId: Mapped[int] = mapped_column("server_id", BigInteger, ForeignKey("media_servers.id", ondelete="CASCADE"))
    mediaId: Mapped[str] = mapped_column("media_id", String(500))  # 媒体服务器中的ID
    libraryId: Mapped[Optional[str]] = mapped_column("library_id", String(500))  # 所属媒体库ID
    seriesId: Mapped[Optional[str]] = mapped_column("series_id", String(500))  # 剧集级ID
    seasonId: Mapped[Optional[str]] = mapped_column("season_id", String(500))  # 季级ID
    episodeId: Mapped[Optional[str]] = mapped_column("episode_id", String(500))  # 集级ID/电影自身ID
    title: Mapped[str] = mapped_column(String(500))
    mediaType: Mapped[str] = mapped_column("media_type", Enum('movie', 'tv_series', name="media_item_type"))
    season: Mapped[Optional[int]] = mapped_column(Integer)
    episode: Mapped[Optional[int]] = mapped_column(Integer)
    year: Mapped[Optional[int]] = mapped_column(Integer)
    tmdbId: Mapped[Optional[str]] = mapped_column("tmdb_id", String(500))
    tvdbId: Mapped[Optional[str]] = mapped_column("tvdb_id", String(500))
    imdbId: Mapped[Optional[str]] = mapped_column("imdb_id", String(500))
    posterUrl: Mapped[Optional[str]] = mapped_column("poster_url", String(1024))
    isImported: Mapped[bool] = mapped_column("is_imported", Boolean, default=False)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now)
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime, default=get_now, onupdate=get_now)

    server: Mapped["MediaServer"] = relationship(back_populates="mediaItems")

    __table_args__ = (
        UniqueConstraint('server_id', 'media_id', name='idx_server_media_unique'),
        Index('idx_media_type', 'media_type'),
        Index('idx_is_imported', 'is_imported'),
        # 性能优化索引
        Index('idx_server_id', 'server_id'),  # 按服务器过滤
        Index('idx_media_items_created_at', 'created_at'),  # 按创建时间排序
        Index('idx_server_type', 'server_id', 'media_type'),  # 复合索引：服务器+类型
        Index('idx_server_type_title', 'server_id', 'media_type', 'title'),  # 复合索引：电视剧分组
    )


class LocalDanmakuItem(Base):
    """本地扫描的弹幕文件"""
    __tablename__ = "local_danmaku_items"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    filePath: Mapped[str] = mapped_column("file_path", String(1024))  # .xml文件路径
    title: Mapped[str] = mapped_column(String(512))  # 标题
    mediaType: Mapped[str] = mapped_column("media_type", Enum('movie', 'tv_series', name="local_media_type"))
    season: Mapped[Optional[int]] = mapped_column(Integer)  # 季度
    episode: Mapped[Optional[int]] = mapped_column(Integer)  # 集数
    year: Mapped[Optional[int]] = mapped_column(Integer)  # 年份
    tmdbId: Mapped[Optional[str]] = mapped_column("tmdb_id", String(500))
    tvdbId: Mapped[Optional[str]] = mapped_column("tvdb_id", String(500))
    imdbId: Mapped[Optional[str]] = mapped_column("imdb_id", String(500))
    posterUrl: Mapped[Optional[str]] = mapped_column("poster_url", String(1024))
    nfoPath: Mapped[Optional[str]] = mapped_column("nfo_path", String(1024))  # nfo文件路径
    isImported: Mapped[bool] = mapped_column("is_imported", Boolean, default=False)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now)
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime, default=get_now, onupdate=get_now)

    __table_args__ = (
        Index('idx_local_file_path', 'file_path', mysql_length=255),
        Index('idx_local_media_type', 'media_type'),
        Index('idx_local_is_imported', 'is_imported'),
    )


class AIMetricsLog(Base):
    """AI 调用统计日志表"""
    __tablename__ = "ai_metrics_log"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column("timestamp", NaiveDateTime, default=get_now, index=True)
    method: Mapped[str] = mapped_column(String(100))  # select_best_match, recognize_title 等
    success: Mapped[bool] = mapped_column(Boolean, default=True)
    durationMs: Mapped[int] = mapped_column("duration_ms", Integer, default=0)
    tokensUsed: Mapped[int] = mapped_column("tokens_used", Integer, default=0)
    model: Mapped[str] = mapped_column(String(100))
    error: Mapped[Optional[str]] = mapped_column(TEXT)
    cacheHit: Mapped[bool] = mapped_column("cache_hit", Boolean, default=False)

    __table_args__ = (
        Index('idx_ai_metrics_timestamp', 'timestamp'),
        Index('idx_ai_metrics_method', 'method'),
        Index('idx_ai_metrics_success', 'success'),
    )


class NotificationChannel(Base):
    """通知渠道实例"""
    __tablename__ = "notification_channels"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(500))                                      # 显示名称
    channelType: Mapped[str] = mapped_column("channel_type", String(100))               # 渠道类型: telegram / bark / ...
    isEnabled: Mapped[bool] = mapped_column("is_enabled", Boolean, default=True)
    useProxy: Mapped[bool] = mapped_column("use_proxy", Boolean, default=False)        # 是否使用代理
    config: Mapped[Optional[str]] = mapped_column(TEXT, default="{}")                   # JSON - 渠道专属配置
    eventsConfig: Mapped[Optional[str]] = mapped_column("events_config", TEXT, default="{}")  # JSON - 事件订阅
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now)
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime, default=get_now, onupdate=get_now)


class ExternalCalendarItem(Base):
    """通用外部日历条目表 - 持久化所有外部元数据源（Bangumi/Trakt/...）拉取的日历数据。

    设计原则：
    1. 与本地番表（anime/anime_sources/episode）完全独立 —— 物理上不污染本地追更数据
    2. 通过 (provider, externalId) 联合唯一约束去重
    3. 跨源 ID 字段（bangumiId/traktId/tmdbId/imdbId）都加索引，支持快速反查
    4. 平台特有字段塞入 extraData (JSON)，保证表结构通用
    5. fetchedAt 标记数据新鲜度，配合上层缓存与定时清理形成三层数据架构

    用途：
    - 日历视图 weekly 接口的外部番数据来源
    - 订阅推荐、智能匹配、AI 检索等模块的复用数据底座
    - 长期累积可做趋势分析（季节流行度、订阅热度等）
    """
    __tablename__ = "external_calendar_item"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    # === 数据源标识 ===
    provider: Mapped[str] = mapped_column(String(50), nullable=False)                   # 'bangumi' | 'trakt' | ...
    externalId: Mapped[str] = mapped_column("external_id", String(100), nullable=False)  # 该 provider 下的唯一 ID

    # === 核心展示字段 ===
    animeTitle: Mapped[str] = mapped_column("anime_title", String(500), nullable=False)
    titleZh: Mapped[Optional[str]] = mapped_column("title_zh", String(500))             # 中文标题（懒加载填充，TMDB 中文）
    animeType: Mapped[str] = mapped_column("anime_type", String(20), default="tv_series")
    season: Mapped[Optional[int]] = mapped_column(Integer)
    year: Mapped[Optional[int]] = mapped_column(Integer)

    # === 播出信息 ===
    airWeekday: Mapped[Optional[int]] = mapped_column("air_weekday", Integer)           # 1=周一 ... 7=周日
    airTime: Mapped[Optional[str]] = mapped_column("air_time", String(10))              # "HH:MM"
    airDate: Mapped[Optional[str]] = mapped_column("air_date", String(10))              # "YYYY-MM-DD"

    # === 集数信息 ===
    episodeCount: Mapped[Optional[int]] = mapped_column("episode_count", Integer)        # 总集数
    latestEpisodeIndex: Mapped[Optional[int]] = mapped_column("latest_episode_index", Integer)  # 最新一集序号

    # === 媒体资源 ===
    imageUrl: Mapped[Optional[str]] = mapped_column("image_url", String(512))
    rating: Mapped[Optional[float]] = mapped_column(DECIMAL(3, 1))                       # 评分 0.0~10.0

    # === 跨源 ID 映射（都加索引，支持反查） ===
    bangumiId: Mapped[Optional[str]] = mapped_column("bangumi_id", String(100), index=True)
    traktId: Mapped[Optional[str]] = mapped_column("trakt_id", String(100), index=True)
    tmdbId: Mapped[Optional[str]] = mapped_column("tmdb_id", String(100), index=True)
    imdbId: Mapped[Optional[str]] = mapped_column("imdb_id", String(100))

    # === 与本地库的强关联（订阅导入成功后回写） ===
    localAnimeId: Mapped[Optional[int]] = mapped_column("local_anime_id", BigInteger, index=True, nullable=True)
    localSourceId: Mapped[Optional[int]] = mapped_column("local_source_id", BigInteger, index=True, nullable=True)

    # === 平台用户私人状态（OAuth 绑定的 BGM/Trakt 账号下的「我在看」记录） ===
    # 与本地 anime_sources.incrementalRefreshEnabled 完全独立 —— 这里仅反映平台账号的标记
    platformWatchStatus: Mapped[Optional[str]] = mapped_column(
        "platform_watch_status", String(20), index=True
    )  # 'watching' | 'wish' | 'done' | 'on_hold' | 'dropped' | None
    platformWatchedEpisodes: Mapped[Optional[int]] = mapped_column(
        "platform_watched_episodes", Integer
    )  # 平台上记录看到第几集
    platformRating: Mapped[Optional[float]] = mapped_column(
        "platform_rating", DECIMAL(3, 1)
    )  # 用户在平台上给的评分

    # === 平台特有数据（JSON 序列化字符串） ===
    extraData: Mapped[Optional[str]] = mapped_column("extra_data", TEXT)

    # === 缓存元信息 ===
    fetchedAt: Mapped[datetime] = mapped_column("fetched_at", NaiveDateTime, default=get_now, nullable=False)
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime, default=get_now, onupdate=get_now, nullable=False)

    # === 订阅意向字段 ===
    isSubscribed: Mapped[bool] = mapped_column("is_subscribed", Boolean, default=False, nullable=False)
    subscriptionStatus: Mapped[Optional[str]] = mapped_column("subscription_status", String(20), nullable=True)  # 'pending' | 'importing' | 'imported' | 'failed'
    subscriptionFailureCount: Mapped[int] = mapped_column("subscription_failure_count", Integer, default=0, nullable=False)
    subscriptionLastAttemptAt: Mapped[Optional[datetime]] = mapped_column("subscription_last_attempt_at", NaiveDateTime, nullable=True)

    __table_args__ = (
        UniqueConstraint('provider', 'external_id', name='idx_external_provider_external_unique'),
        Index('idx_external_provider_weekday', 'provider', 'air_weekday'),  # 按 provider+周几快速查
        Index('idx_external_fetched_at', 'fetched_at'),                      # 过期清理用
        Index('idx_external_subscription_status', 'is_subscribed', 'subscription_status'),  # 订阅扫描用
    )


class TaskPerfEvent(Base):
    """任务性能事件表 — 记录每次任务流程的步骤级计时数据。

    why: 现有 task_history 只有总耗时，无法定位慢在哪个阶段。
    本表每行代表一个任务中的一个步骤，前端可按 flow_type 聚合展示各阶段平均/最大耗时。
    数据只保留 90 天，由 DatabaseMaintenanceJob 定期清理。
    """
    __tablename__ = "task_perf_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 流程类型，如「弹幕通用导入」「全量刷新」，用于前端分组聚合
    flowType: Mapped[str] = mapped_column("flow_type", String(100), nullable=False, index=True)
    # 关联 ID：任务型填 task_id，请求型填 UUID
    correlationId: Mapped[str] = mapped_column("correlation_id", String(200), nullable=False, index=True)
    # 步骤名称
    stepName: Mapped[str] = mapped_column("step_name", String(200), nullable=False)
    # 该步骤耗时（毫秒）
    durationMs: Mapped[float] = mapped_column("duration_ms", DECIMAL(12, 2), nullable=False)
    # 该步骤是否成功（失败不中断记录，success=False + details 记录错误）
    success: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # 失败时的错误信息（截断至 500 字符）
    details: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    # 整条流程从开始到该步骤结束时的累计总耗时
    totalDurationMs: Mapped[Optional[float]] = mapped_column("total_duration_ms", DECIMAL(12, 2), nullable=True)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False, index=True)

    __table_args__ = (
        Index('idx_perf_flow_created', 'flow_type', 'created_at'),
    )


class SubscriptionCandidateItem(Base):
    """订阅候选项表（纯候选池）- 存储合集/UP主/番剧扫描出的分集列表。

    设计原则（方案 C）：
    1. 仅记录「有哪些集」，不记录导入状态（导入与否由 episode 表决定）
    2. 与 ExternalCalendarItem 是父子关系：parent_id 外键关联
    3. 前端查询时 JOIN episode 表获取 is_imported 字段

    用途：
    - 订阅合集/UP主时，扫描出的单集存入此表
    - 前端「其他作品」列表数据源
    - 允许用户手动选择导入部分集，未导入的集仍保留在候选池
    """
    __tablename__ = "subscription_candidate_item"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    parentId: Mapped[int] = mapped_column(
        "parent_id", BigInteger, ForeignKey("external_calendar_item.id", ondelete="CASCADE"), nullable=False
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    externalId: Mapped[str] = mapped_column("external_id", String(255), nullable=False)
    title: Mapped[Optional[str]] = mapped_column(String(500))
    # 建库所需的扩展字段（aid/cid/episodeIndex/parentTitle/mediaType/season 等），JSON 序列化字符串
    # 定时扫描导入时需要这些字段拉弹幕+建库，故候选池需保留（不再是纯候选池）
    extraData: Mapped[Optional[str]] = mapped_column("extra_data", TEXT)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False)

    # 关联：父订阅目标
    parent: Mapped["ExternalCalendarItem"] = relationship(
        "ExternalCalendarItem", foreign_keys=[parentId], backref="candidate_items"
    )

    __table_args__ = (
        UniqueConstraint('parent_id', 'external_id', name='uk_candidate_parent_external'),
        Index('idx_candidate_parent', 'parent_id'),
    )


class AssistantSession(Base):
    """御坂助手会话表（P4：多会话历史）"""
    __tablename__ = "assistant_sessions"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    # 客户端生成的会话唯一标识（web-xxx）
    sessionId: Mapped[str] = mapped_column("session_id", String(128), unique=True, index=True, nullable=False)
    # 旧全局会话保持 NULL，不推断归属；所有授权查询均要求匹配用户 id。
    ownerId: Mapped[Optional[int]] = mapped_column(
        "owner_id", BigInteger, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True
    )
    title: Mapped[str] = mapped_column(String(200), default="", nullable=False)
    persona: Mapped[str] = mapped_column(String(64), default="misaka_20001", nullable=False)
    # 是否正在处理中（断流恢复用：SSE 期间为 True，完成置 False）
    isProcessing: Mapped[bool] = mapped_column("is_processing", Boolean, default=False, nullable=False)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False)
    updatedAt: Mapped[datetime] = mapped_column("updated_at", NaiveDateTime, default=get_now, onupdate=get_now, nullable=False)

    messages: Mapped[List["AssistantMessage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class AssistantMessage(Base):
    """御坂助手消息表（P4：会话内消息）"""
    __tablename__ = "assistant_messages"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    sessionDbId: Mapped[int] = mapped_column(
        "session_db_id", BigInteger,
        ForeignKey("assistant_sessions.id", ondelete="CASCADE"), index=True, nullable=False
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # user / bot
    content: Mapped[str] = mapped_column(TEXT().with_variant(MEDIUMTEXT, "mysql"), default="", nullable=False)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False)

    session: Mapped["AssistantSession"] = relationship(back_populates="messages")

    __table_args__ = (
        Index('idx_assistant_msg_session', 'session_db_id'),
    )


class AssistantPendingAction(Base):
    """助手写工具的一次性确认记录，仅存确认令牌哈希。"""
    __tablename__ = "assistant_pending_actions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    ownerId: Mapped[int] = mapped_column(
        "owner_id", BigInteger, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    sessionId: Mapped[str] = mapped_column("session_id", String(128), nullable=False)
    toolName: Mapped[str] = mapped_column("tool_name", String(128), nullable=False)
    argumentsJson: Mapped[str] = mapped_column("arguments_json", TEXT, nullable=False)
    tokenHash: Mapped[str] = mapped_column("token_hash", String(64), unique=True, nullable=False)
    expiresAt: Mapped[datetime] = mapped_column("expires_at", NaiveDateTime, nullable=False)
    consumedAt: Mapped[Optional[datetime]] = mapped_column("consumed_at", NaiveDateTime)
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False)


class PerformanceMetric(Base):
    """性能监测指标表"""
    __tablename__ = 'performance_metrics'

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    # 指标分类
    category: Mapped[str] = mapped_column(String(50), nullable=False, index=True, comment='指标分类: db_pool/task_queue/slow_query/cache/api_response')
    metricName: Mapped[str] = mapped_column("metric_name", String(100), nullable=False, index=True, comment='指标名称')

    # 指标值（至少一个字段有值）
    metricValue: Mapped[Optional[float]] = mapped_column("metric_value", DECIMAL(20, 4), nullable=True, comment='数值型指标值')
    metricText: Mapped[Optional[str]] = mapped_column("metric_text", TEXT, nullable=True, comment='文本型指标值')
    metricJson: Mapped[Optional[str]] = mapped_column("metric_json", TEXT, nullable=True, comment='JSON型指标值（复杂数据）')

    # 状态标记
    status: Mapped[str] = mapped_column(String(20), nullable=False, default='normal', comment='状态: normal/warning/critical')
    thresholdWarning: Mapped[Optional[float]] = mapped_column("threshold_warning", DECIMAL(20, 4), nullable=True, comment='警告阈值')
    thresholdCritical: Mapped[Optional[float]] = mapped_column("threshold_critical", DECIMAL(20, 4), nullable=True, comment='严重阈值')

    # 元数据
    serverInstance: Mapped[Optional[str]] = mapped_column("server_instance", String(100), nullable=True, comment='服务器实例标识')
    tags: Mapped[Optional[str]] = mapped_column(TEXT, nullable=True, comment='标签JSON（用于分组和过滤）')
    description: Mapped[Optional[str]] = mapped_column(TEXT, nullable=True, comment='详细说明')

    # 时间戳
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False, comment='记录时间')

    # 索引优化
    __table_args__ = (
        Index('idx_perf_category_created', 'category', 'created_at'),
        Index('idx_perf_metric_name_created', 'metric_name', 'created_at'),
        Index('idx_perf_status_created', 'status', 'created_at'),
        {'comment': '性能监测指标表'}
    )


class PerformanceAlert(Base):
    """性能告警记录表"""
    __tablename__ = 'performance_alerts'

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    # 关联指标
    metricCategory: Mapped[str] = mapped_column("metric_category", String(50), nullable=False, index=True, comment='指标分类')
    metricName: Mapped[str] = mapped_column("metric_name", String(100), nullable=False, index=True, comment='指标名称')

    # 告警信息
    alertLevel: Mapped[str] = mapped_column("alert_level", String(20), nullable=False, comment='告警级别: warning/critical')
    alertMessage: Mapped[str] = mapped_column("alert_message", TEXT, nullable=False, comment='告警消息')
    currentValue: Mapped[Optional[float]] = mapped_column("current_value", DECIMAL(20, 4), nullable=True, comment='当前值')
    thresholdValue: Mapped[Optional[float]] = mapped_column("threshold_value", DECIMAL(20, 4), nullable=True, comment='阈值')

    # 状态
    isResolved: Mapped[int] = mapped_column("is_resolved", Integer, nullable=False, default=0, comment='是否已解决: 0=未解决, 1=已解决')
    resolvedAt: Mapped[Optional[datetime]] = mapped_column("resolved_at", NaiveDateTime, nullable=True, comment='解决时间')
    resolutionNote: Mapped[Optional[str]] = mapped_column("resolution_note", TEXT, nullable=True, comment='解决说明')

    # 时间戳
    createdAt: Mapped[datetime] = mapped_column("created_at", NaiveDateTime, default=get_now, nullable=False, comment='告警时间')

    # 索引
    __table_args__ = (
        Index('idx_alert_status', 'is_resolved', 'created_at'),
        Index('idx_alert_level', 'alert_level', 'created_at'),
        {'comment': '性能告警记录表'}
    )


class SystemMetric(Base):
    """
    系统指标通用表

    采用宽表设计，支持记录各类系统性能和运行指标：
    - 数据库连接池状态
    - 任务队列状态
    - 慢查询记录
    - 缓存命中率
    - API响应时间
    - CPU/内存使用率
    - 自定义业务指标

    设计理念：
    - 通用性：支持任意类型的指标记录
    - 灵活性：多种数值类型 + JSON扩展字段
    - 可查询：按分类、时间范围高效检索
    - 可告警：内置阈值和状态判断
    """
    __tablename__ = 'system_metrics'

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)

    # ===== 指标标识 =====
    category: Mapped[str] = mapped_column(
        String(50), nullable=False,
        comment='指标大类: database/task/cache/api/system/custom'
    )
    subcategory: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True,
        comment='指标子类: pool/queue/slow_query/hit_rate/response_time/cpu/memory等'
    )
    metricName: Mapped[str] = mapped_column(
        "metric_name", String(100), nullable=False,
        comment='指标名称（唯一标识符）'
    )
    displayName: Mapped[Optional[str]] = mapped_column(
        "display_name", String(200), nullable=True,
        comment='显示名称（用于前端展示）'
    )

    # ===== 指标值（多类型支持）=====
    # 数值型指标（支持整数、浮点数、百分比）
    valueInt: Mapped[Optional[int]] = mapped_column(
        "value_int", BigInteger, nullable=True,
        comment='整数值（如：连接数、任务数、请求数）'
    )
    valueFloat: Mapped[Optional[float]] = mapped_column(
        "value_float", DECIMAL(20, 4), nullable=True,
        comment='浮点值（如：CPU使用率、响应时间、命中率）'
    )
    # 文本型指标
    valueText: Mapped[Optional[str]] = mapped_column(
        "value_text", TEXT, nullable=True,
        comment='文本值（如：SQL语句、错误信息、状态描述）'
    )
    # JSON扩展字段（复杂数据结构）
    valueJson: Mapped[Optional[str]] = mapped_column(
        "value_json", TEXT, nullable=True,
        comment='JSON值（如：完整的慢查询详情、连接池状态快照）'
    )

    # ===== 单位和格式化 =====
    unit: Mapped[Optional[str]] = mapped_column(
        String(20), nullable=True,
        comment='单位: ms/s/count/percent/MB/GB等'
    )

    # ===== 阈值和状态 =====
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default='normal',
        comment='状态: normal/warning/critical/unknown'
    )
    thresholdWarning: Mapped[Optional[float]] = mapped_column(
        "threshold_warning", DECIMAL(20, 4), nullable=True,
        comment='警告阈值（超过此值 status=warning）'
    )
    thresholdCritical: Mapped[Optional[float]] = mapped_column(
        "threshold_critical", DECIMAL(20, 4), nullable=True,
        comment='严重阈值（超过此值 status=critical）'
    )

    # ===== 元数据和标签 =====
    serverInstance: Mapped[Optional[str]] = mapped_column(
        "server_instance", String(100), nullable=True,
        comment='服务器实例标识（多实例部署时区分）'
    )
    tags: Mapped[Optional[str]] = mapped_column(
        TEXT, nullable=True,
        comment='标签JSON（用于分组、过滤、聚合）格式: {"env":"prod","region":"us-east"}'
    )
    source: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True,
        comment='数据来源: auto_collect/manual/external_monitor'
    )

    # ===== 详细说明 =====
    description: Mapped[Optional[str]] = mapped_column(
        TEXT, nullable=True,
        comment='详细说明（用于前端提示或告警消息）'
    )
    context: Mapped[Optional[str]] = mapped_column(
        TEXT, nullable=True,
        comment='上下文信息（如：慢查询的完整SQL、堆栈跟踪）'
    )

    # ===== 时间戳 =====
    collectedAt: Mapped[datetime] = mapped_column(
        "collected_at", NaiveDateTime, default=get_now, nullable=False, index=True,
        comment='指标采集时间'
    )
    createdAt: Mapped[datetime] = mapped_column(
        "created_at", NaiveDateTime, default=get_now, nullable=False,
        comment='记录创建时间'
    )

    # ===== 复合索引 =====
    # why：原有 17 个索引（大量重复前缀）使每行写入/删除需维护十余个索引条目，
    # 清理历史数据时打满数据库 IO。保留 collected_at 单列索引（清理/时间范围）
    # 与 (category, metric_name, collected_at)（趋势/最新值查询，前缀覆盖按分类查询）。
    __table_args__ = (
        Index('idx_metric_cat_name_time', 'category', 'metric_name', 'collected_at'),
        {'comment': '系统性能指标通用表'}
    )
