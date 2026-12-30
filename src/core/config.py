import yaml
import secrets
from pathlib import Path
from typing import Any, Dict, Tuple, Optional

from pydantic import BaseModel, field_validator
from pydantic_settings import BaseSettings, EnvSettingsSource, PydanticBaseSettingsSource

from src.core.env import is_docker_environment

# 1. 为配置的不同部分创建 Pydantic 模型，提供类型提示和默认值
class ServerConfig(BaseModel):
    host: str = "0.0.0.0"
    port: int = 7768
    ipv6: bool = True  # 是否同时启用 IPv6 监听（dual-stack）

# 新增：前端客户端配置模型
class ClientConfig(BaseModel):
    host: str = "localhost"
    port: int = 5173
    
class DatabaseConfig(BaseModel):
    type: str = "mysql"
    host: str = "127.0.0.1"
    port: int = 3306
    user: str = "root"
    password: str = "password"
    name: str = "danmaku_db"
    # 连接池配置
    pool_type: str = "QueuePool"        # QueuePool 或 NullPool
    pool_size: int = 10                 # 连接池常驻连接数
    max_overflow: int = 50              # 超出 pool_size 后允许的溢出连接数
    pool_recycle: int = 300             # 连接回收时间（秒），超过此时间的连接会被自动重建
    pool_timeout: int = 30              # 从池中获取连接的等待超时（秒）
    pool_pre_ping: bool = True          # 取连接前先 ping 检测是否存活
    echo: bool = False                  # 是否在控制台输出 SQL 语句

class JWTConfig(BaseModel):
    secret_key: str = "a_very_secret_key_that_should_be_changed"
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 4320 # 3 days

# 4. (新增) 初始管理员配置
class AdminConfig(BaseModel):
    initial_user: Optional[str] = None
    initial_password: Optional[str] = None

class LogConfig(BaseModel):
    level: str = "INFO"

# 任务管理器配置
class TaskManagerConfig(BaseModel):
    max_concurrent_tasks: int = 10  # 下载队列最大并发任务数（范围 1-10）
    max_search_workers: int = 10    # 搜索队列最大并发 worker 数（范围 1-10）

    @field_validator('max_concurrent_tasks')
    @classmethod
    def validate_concurrent_tasks(cls, v: int) -> int:
        """验证并发任务数在合理范围内"""
        if v < 1:
            return 1
        if v > 10:
            return 10
        return v

    @field_validator('max_search_workers')
    @classmethod
    def validate_search_workers(cls, v: int) -> int:
        """验证搜索 worker 数在合理范围内"""
        if v < 1:
            return 1
        if v > 10:
            return 10
        return v

# 5. (新增) Bangumi OAuth 配置
class BangumiConfig(BaseModel):
    client_id: str = "" # 将从数据库加载
    client_secret: str = "" # 将从数据库加载

def _generate_config_template(jwt_secret: str) -> str:
    """生成带注释的 config.yml 模板内容"""
    return f"""\
# ============================================================
# Misaka Danmaku API 配置文件
# 首次启动自动生成，请根据实际环境修改后重启服务
# ============================================================

# 服务器监听配置
server:
  host: "0.0.0.0"      # IPv4 监听地址，0.0.0.0 表示所有网卡
  port: 7768            # 监听端口
  ipv6: true            # 是否同时监听 IPv6（双栈）

# 数据库配置（支持 mysql / postgresql / sqlite）
database:
  type: "mysql"
  host: "127.0.0.1"
  port: 3306
  user: "root"
  password: "password"  # 请修改为实际密码
  name: "danmaku_db"
  # 连接池配置（一般无需修改）
  pool_type: "QueuePool"
  pool_size: 10
  max_overflow: 50
  pool_recycle: 300
  pool_timeout: 30
  pool_pre_ping: true
  echo: false

# JWT 鉴权配置
jwt:
  secret_key: "{jwt_secret}"   # 自动生成，请勿泄露
  algorithm: "HS256"
  access_token_expire_minutes: 4320   # 默认 3 天

# 初始管理员账号（首次启动后生效，之后修改此处无效）
admin:
  initial_user: null        # 留空则使用默认账号
  initial_password: null    # 留空则使用默认密码

# 日志级别（DEBUG / INFO / WARNING / ERROR）
log:
  level: "INFO"

# 任务管理器配置
task_manager:
  max_concurrent_tasks: 10  # 下载队列最大并发数（范围 1-10，根据 CPU 和网络调整）
  max_search_workers: 3     # 搜索队列并发 worker 数（范围 1-5，搜索不消耗下载配额）

# 缓存配置
cache:
  backend: "hybrid"          # memory / redis / database / hybrid
  redis_url: ""              # Redis 连接地址，如 redis://localhost:6379（仅 redis/hybrid 模式需要）
  redis_max_memory: "256mb"
  redis_socket_timeout: 30
  redis_socket_connect_timeout: 5
  memory_maxsize: 1024
  memory_default_ttl: 600

# 豆瓣配置（可选）
douban:
  cookie: null               # 豆瓣 Cookie，用于获取豆瓣数据

# 时区（默认 Asia/Shanghai）
tz: "Asia/Shanghai"

# 运行环境（production / development）
environment: "production"
"""


# 2. 创建一个自定义的配置源，用于从 YAML 文件加载设置
def get_config_path() -> Path:
    """启动、预检和向导共享同一配置路径，不依赖工作目录。"""
    root = Path('/app') if is_docker_environment() else Path(__file__).resolve().parents[2]
    return root / 'config' / 'config.yml'


class YamlConfigSettingsSource(PydanticBaseSettingsSource):
    def __init__(self, settings_cls: type[BaseSettings]):
        super().__init__(settings_cls)
        self.yaml_file = get_config_path()

    def get_field_value(self, field, field_name):
        return None, None, False

    def __call__(self) -> Dict[str, Any]:
        try:
            with self.yaml_file.open(encoding='utf-8') as stream:
                data = yaml.safe_load(stream)
        except FileNotFoundError:
            return {}
        except (yaml.YAMLError, UnicodeError):
            # YAML 异常可能包含明文密码，不回显原始行。
            raise ValueError('config.yml 格式错误，请修复后重新启动') from None
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise ValueError('config.yml 顶层必须是键值映射')
        return data


# 缓存配置
class CacheConfig(BaseModel):
    backend: str = "hybrid"             # memory / redis / database / hybrid（默认混合模式：内存L1 + 数据库L2）
    redis_url: str = ""                 # Redis 连接地址，如 redis://localhost:6379
    redis_max_memory: str = "256mb"     # Redis 最大内存限制
    redis_socket_timeout: int = 30      # Redis socket 超时（秒）
    redis_socket_connect_timeout: int = 5  # Redis 连接超时（秒）
    memory_comment_budget_mb: int = 32  # 本地弹幕播放缓存估算预算，0 表示不驻留
    memory_maxsize: int = 1024          # 内存缓存最大条目数
    memory_default_ttl: int = 600       # 内存缓存默认 TTL（秒），10分钟

# (新增) 豆瓣配置
class DoubanConfig(BaseModel):
    cookie: Optional[str] = None


# 3. 定义主设置类，它将聚合所有配置
class Settings(BaseSettings):
    server: ServerConfig = ServerConfig()
    database: DatabaseConfig = DatabaseConfig()
    jwt: JWTConfig = JWTConfig()
    admin: AdminConfig = AdminConfig()
    bangumi: BangumiConfig = BangumiConfig()
    log: LogConfig = LogConfig()
    task_manager: TaskManagerConfig = TaskManagerConfig()  
    cache: CacheConfig = CacheConfig()
    douban: DoubanConfig = DoubanConfig()
    tz: str = "Asia/Shanghai"
    environment: str = "production"
    client: ClientConfig = ClientConfig()
    class Config:
        # 为环境变量设置前缀，避免与系统变量冲突
        # 例如，在容器中设置环境变量 DANMUAPI_SERVER__PORT=8080
        env_prefix = "DANMUAPI_"
        case_sensitive = False
        env_nested_delimiter = '__'

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> Tuple[PydanticBaseSettingsSource, ...]:
        # 不加载环境文件或密钥目录，未显式设置的可选项由模型补齐。
        return env_settings, YamlConfigSettingsSource(settings_cls)

    @property
    def needs_setup(self) -> bool:
        """内置的示例凭据不代表完成初始化；允许明确指定空密码。"""
        db = self.database
        return not (
            {'host', 'user', 'name', 'password'} <= db.model_fields_set
            and db.host.strip() and db.user.strip() and db.name.strip()
        )


def environment_values() -> Dict[str, Any]:
    """预检与向导沿用 Pydantic 的大小写、JSON 和嵌套字段解析规则。"""
    return EnvSettingsSource(Settings)()


settings = Settings()
