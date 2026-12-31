# 注意：本模块位于最底层数据库层，禁止反向依赖 services 层。
# get_session_factory 由本文件自身定义（见下方），不得从 service_container 导入。
# 注意：不得在模块顶层导入 src.db.crud —— crud 已废弃，且其包内部会 import 本模块，
#      顶层导入会形成循环导入。数据访问统一走 repositories。
import logging
import platform
from fastapi import FastAPI, Request
from sqlalchemy.engine.url import URL
from sqlalchemy import NullPool
from sqlalchemy.pool import AsyncAdaptedQueuePool
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy import text
from sqlalchemy.exc import OperationalError, DBAPIError # Import specific SQLAlchemy exceptions
from src.core.config import DatabaseConfig, settings
from src.utils.diagnostics.database_failure import database_failure
from .orm_models import Base # type: ignore
from src.core.timezone import get_app_timezone, get_timezone_offset_str, get_now
from .migrations import run_migrations, mark_all_migrations_done
from .db_maintainer import sync_database_schema
# 使用模块级日志记录器
logger = logging.getLogger(__name__)


class DatabaseStartupError(Exception):
    """数据库启动失败异常，用于在 lifespan 中捕获并干净退出"""
    def __init__(self, message: str, *, diagnostic: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.diagnostic = diagnostic or {'reason': 'unknown', 'stage': 'connect'}

# 全局 session_factory，在应用启动时设置
_global_session_factory = None

def get_db_type() -> str:
    """获取数据库类型"""
    return settings.database.type.lower()


def get_session_factory():
    """获取全局 session_factory"""
    if _global_session_factory is None:
        raise RuntimeError("Session factory 尚未初始化，请确保应用已启动")
    return _global_session_factory


async def sync_postgres_sequence(session: AsyncSession, table_name: str = "anime", sequence_name: str = "anime_id_seq"):
    """
    同步PostgreSQL序列到表的最大ID值,避免主键冲突

    Args:
        session: 数据库会话
        table_name: 表名,默认为"anime"
        sequence_name: 序列名,默认为"anime_id_seq"
    """
    if get_db_type() == "postgresql":
        await session.execute(text(
            f"SELECT setval('{sequence_name}', (SELECT MAX(id) FROM {table_name}))"
        ))
        logger.info(f"已同步PostgreSQL序列 {sequence_name} 到表 {table_name} 的最大ID")


def _get_db_url(include_db_name: bool = True, for_server: bool = False) -> URL:
    """
    根据配置生成数据库连接URL。
    :param include_db_name: URL中是否包含数据库名称。
    :param for_server: 是否为连接到服务器（而不是特定数据库）生成URL，主要用于PostgreSQL。
    """
    return database_url(settings.database, include_db_name, for_server)


def database_url(config: DatabaseConfig, include_db_name: bool = True, for_server: bool = False) -> URL:
    """安装探测和正式启动使用相同的驱动与连接参数。"""
    db_type = config.type.lower()
    
    if db_type == "mysql":
        # Windows 上 asyncmy 的 Cython 编译版本存在 C unsigned long 32位溢出 bug
        # (read_uint64 在 Windows C ABI 中 unsigned long 只有 4 字节)
        # 使用纯 Python 的 aiomysql 作为后备驱动，避免此问题
        if platform.system() == "Windows":
            drivername = "mysql+aiomysql"
        else:
            drivername = "mysql+asyncmy"
        query = {"charset": "utf8mb4"}
        database = config.name if include_db_name else None
    elif db_type == "postgresql":
        drivername = "postgresql+asyncpg"
        # 修正：移除在连接URL中设置时区的逻辑。
        # 这确保了应用与数据库的交互在时间处理上是“时区无关”的，
        # 避免了因驱动程序自动转换时区而导致的数据不一致问题。
        query = None # 确保不通过查询参数传递时区
        if for_server:
            database = "postgres"
        else:
            database = config.name if include_db_name else None
    else:
        raise ValueError(f"不支持的数据库类型: '{db_type}'。请使用 'mysql' 或 'postgresql'。")

    return URL.create(
        drivername=drivername, username=config.user, password=config.password,
        host=config.host, port=config.port, database=database, query=query,
    )

async def probe_installation(config: DatabaseConfig) -> bool:
    """只读检查目标库；只有明确不存在的库才视为新库。"""
    engine = create_async_engine(database_url(config), poolclass=NullPool)
    try:
        async with engine.connect() as conn:
            return bool(await conn.scalar(text('SELECT 1 FROM users LIMIT 1')))
    except Exception as exc:
        error = getattr(exc, 'orig', exc)
        state = getattr(error, 'sqlstate', None)
        number = error.args[0] if error.args else None
        if state == '42P01' or number == 1146:
            return False
        if state != '3D000' and number != 1049:
            raise
    finally:
        await engine.dispose()

    # 目标库尚未创建时仅检查服务器登录，建库仍由正式启动负责。
    server = create_async_engine(database_url(config, False, True), poolclass=NullPool)
    try:
        async with server.connect() as conn:
            await conn.execute(text('SELECT 1'))
        return False
    finally:
        await server.dispose()


def _get_connect_args() -> dict:
    """
    根据数据库类型生成驱动层的网络超时参数（connect_args）。

    why: pool_pre_ping 只在"借出连接的瞬间"检测存活，无法防止连接被借出后、
    在请求/事务执行途中被服务端(wait_timeout)或网络抖动掐断。给驱动加上
    连接/命令超时，可以让卡死的网络操作快速失败并释放，避免长时间挂起，
    是缓解 MySQL(asyncmy/aiomysql) 与 PG(asyncpg) 连接失效错误的关键一环。
    """
    db_type = get_db_type()

    if db_type == "mysql":
        # asyncmy 与 aiomysql 均支持 connect_timeout（建立连接的超时，单位秒）
        return {"connect_timeout": 10}
    elif db_type == "postgresql":
        # asyncpg dialect：timeout=建立连接超时；command_timeout=单条语句超时（秒）
        # command_timeout 设为 None 表示不限制单条语句，避免误杀正常的慢查询/长事务
        return {"timeout": 10, "command_timeout": None}
    return {}


def _log_db_connection_error(context_message: str, e: Exception):
    """
    按照三个方面记录数据库连接错误：连接、用户名密码、权限
    """
    logger.error("="*60)
    logger.error(f"数据库连接失败，应用无法启动")
    logger.error("="*60)

    # 根据错误类型进行分类诊断
    if isinstance(e, OperationalError):
        if hasattr(e.orig, 'errno'):
            # MySQL错误码
            if e.orig.errno == 2003:
                logger.error("1. 连接数据库方面：无法连接到数据库服务器")
                logger.error(f"   - 数据库服务器地址：{settings.database.host}:{settings.database.port}")
                logger.error("   - 请检查数据库服务是否启动")
                logger.error("   - 请检查网络连接和防火墙设置")
            elif e.orig.errno == 1045:
                logger.error("2. 用户名、密码方面：身份验证失败")
                logger.error(f"   - 数据库用户：{settings.database.user}")
                logger.error("   - 请检查用户名和密码是否正确")
            elif e.orig.errno == 1044:
                logger.error("3. 权限方面：数据库访问权限不足")
                logger.error(f"   - 数据库用户：{settings.database.user}")
                logger.error(f"   - 目标数据库：{settings.database.name}")
                logger.error("   - 请检查用户是否有访问该数据库的权限")
            else:
                logger.error(f"数据库错误：{e}")
        elif isinstance(e.orig, Exception):
            # PostgreSQL错误
            err_str = str(e.orig).lower()
            if "connection refused" in err_str or "could not connect" in err_str:
                logger.error("1. 连接数据库方面：无法连接到数据库服务器")
                logger.error(f"   - 数据库服务器地址：{settings.database.host}:{settings.database.port}")
                logger.error("   - 请检查数据库服务是否启动")
                logger.error("   - 请检查网络连接和防火墙设置")
            elif "password authentication failed" in err_str:
                logger.error("2. 用户名、密码方面：身份验证失败")
                logger.error(f"   - 数据库用户：{settings.database.user}")
                logger.error("   - 请检查用户名和密码是否正确")
            elif "permission denied" in err_str or "privilege" in err_str:
                logger.error("3. 权限方面：数据库访问权限不足")
                logger.error(f"   - 数据库用户：{settings.database.user}")
                logger.error(f"   - 目标数据库：{settings.database.name}")
                logger.error("   - 请检查用户是否有访问该数据库的权限")
            else:
                logger.error(f"数据库错误：{e}")
    else:
        logger.error(f"数据库错误：{e}")

    logger.error("="*60)

async def create_db_engine_and_session(app: FastAPI):
    """创建数据库引擎和会话工厂，并存储在 app.state 中"""
    global _global_session_factory

    try:
        db_url = _get_db_url()
        db_cfg = settings.database
        pool_class = NullPool if db_cfg.pool_type == "NullPool" else AsyncAdaptedQueuePool

        engine_args = {
            "echo": db_cfg.echo,
            "pool_pre_ping": db_cfg.pool_pre_ping,
            "pool_recycle": db_cfg.pool_recycle,
            "poolclass": pool_class,
            # 驱动层网络超时，避免死连接长时间挂起（详见 _get_connect_args 说明）
            "connect_args": _get_connect_args(),
        }

        # QueuePool 特有参数，NullPool 不需要这些
        if pool_class is AsyncAdaptedQueuePool:
            engine_args.update({
                "pool_size": db_cfg.pool_size,
                "max_overflow": db_cfg.max_overflow,
                "pool_timeout": db_cfg.pool_timeout,
            })

        engine = create_async_engine(db_url, **engine_args)
        session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

        app.state.db_engine = engine
        app.state.db_session_factory = session_factory
        _global_session_factory = session_factory  # 设置全局变量

        logger.info("数据库引擎和会话工厂创建成功。")
    except Exception as e:
        _log_db_connection_error(f"连接目标数据库 '{settings.database.name}'", e)
        raise DatabaseStartupError("数据库连接失败", diagnostic=database_failure(e, 'connect')) from None

async def _create_db_if_not_exists():
    """如果数据库不存在，则使用 SQLAlchemy 引擎创建它。"""
    db_type = settings.database.type.lower()
    db_name = settings.database.name

    if db_type == "mysql":
        server_url = _get_db_url(include_db_name=False)
        check_sql = text("SELECT 1 FROM information_schema.schemata WHERE schema_name = :name")
    elif db_type == "postgresql":
        # 对于PostgreSQL，连接到默认的 'postgres' 数据库来执行创建操作
        server_url = _get_db_url(for_server=True)
        check_sql = text("SELECT 1 FROM pg_database WHERE datname = :name")
    else:
        logger.warning(f"不支持为数据库类型 '{db_type}' 自动创建数据库。请确保数据库已手动创建。")
        return

    # 设置隔离级别以允许 DDL 语句
    engine_args = {
        "echo": False,
        "isolation_level": "AUTOCOMMIT"
    }

    stage = 'server'
    engine = create_async_engine(server_url, connect_args=_get_connect_args(), **engine_args)
    try:
        async with engine.connect() as conn:
            # 检查数据库是否存在
            result = await conn.execute(check_sql, {"name": db_name})
            if result.scalar_one_or_none() is None:
                logger.info(f"数据库 '{db_name}' 不存在，正在创建...")
                # 标识符不能绑定参数，交由当前方言转义。
                quoted = engine.dialect.identifier_preparer.quote_identifier(db_name)
                suffix = ' CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci' if db_type == 'mysql' else ''
                stage = 'create'
                await conn.exec_driver_sql(f'CREATE DATABASE {quoted}{suffix}')
                logger.info(f"数据库 '{db_name}' 创建成功。")
            else:
                logger.info(f"数据库 '{db_name}' 已存在，跳过创建。")
    except Exception as e:
        _log_db_connection_error("检查或创建数据库时连接服务器", e)
        raise DatabaseStartupError("数据库连接失败", diagnostic=database_failure(e, stage)) from None
    finally:
        await engine.dispose()

async def get_db_session(request: Request) -> AsyncSession:
    """依赖项：从应用状态获取数据库会话"""
    session_factory = get_session_factory()
    session = session_factory()
    try:
        yield session
    finally:
        # why: 连接可能在请求执行途中被服务端(wait_timeout)或网络抖动断开，
        # 此时 async with 自动触发的 rollback()/close() 会对死连接操作而抛出
        # asyncmy.InternalError / asyncpg 相关异常，刷一屏 traceback。
        # 这里显式 close，并吞掉"断连型"异常降级为一条 warning：连接既然已断，
        # 回滚本就无意义，SQLAlchemy 会把这条坏连接从池中作废(invalidate)，
        # 不影响后续请求；其它未知异常仍向上抛出，避免掩盖真实问题。
        try:
            await session.close()
        except (DBAPIError, OperationalError) as e:
            logger.warning(f"关闭数据库会话时连接已失效（已自动作废该连接，不影响后续请求）: {e}")
            # why: close() 内 rollback 因断连失败时，Session._close_impl 中途退出，
            # sync_session._transaction 未被清为 None。GC 回收 session 对象时，
            # SQLAlchemy __del__ 见 _transaction is not None，会再次调度
            # asyncio.ensure_future(session.close())，该 Task 同样失败 →
            # "Task exception was never retrieved" 刷屏。
            # 手动置 None 与 _close_impl 正常结束时行为等价，阻止重复调度。
            try:
                session.sync_session._transaction = None
            except Exception:
                pass

async def close_db_engine(app: FastAPI):
    """关闭数据库引擎"""
    if hasattr(app.state, "db_engine"):
        await app.state.db_engine.dispose()
        logger.info("数据库引擎已关闭。")

async def _is_fresh_database(engine) -> bool:
    """
    检测是否为全新的空数据库（没有任何应用表）。
    通过检查核心表 'config' 是否存在来判断。
    """
    db_type = get_db_type()
    async with engine.connect() as conn:
        if db_type == "mysql":
            sql = text("SELECT 1 FROM information_schema.tables WHERE table_schema = DATABASE() AND table_name = 'config'")
        else:  # postgresql
            sql = text("SELECT 1 FROM information_schema.tables WHERE table_name = 'config'")
        result = await conn.execute(sql)
        return result.scalar_one_or_none() is None


async def init_db_tables(app: FastAPI):
    """初始化数据库和表"""

    # 1. 确保数据库存在
    await _create_db_if_not_exists()

    # 2. 创建数据库引擎和会话工厂
    await create_db_engine_and_session(app)

    engine = app.state.db_engine

    # 3. 检测是否为全新数据库（在 create_all 之前检查）
    try:
        is_fresh = await _is_fresh_database(engine)
    except Exception as exc:
        diagnostic = database_failure(exc, 'connect')
        if diagnostic['reason'] == 'unknown' and not isinstance(exc, (DBAPIError, OSError)):
            raise
        _log_db_connection_error("连接目标数据库", exc)
        raise DatabaseStartupError("数据库连接失败", diagnostic=diagnostic) from None

    # 登录成功不代表有建表、改表权限。只重试可识别的故障，迁移代码错误仍向上抛出。
    try:
        await _prepare_schema(engine, is_fresh)
    except Exception as exc:
        diagnostic = database_failure(exc, 'schema')
        if diagnostic['reason'] == 'unknown':
            raise
        logger.error('数据库结构初始化失败：%s', diagnostic)
        raise DatabaseStartupError('数据库结构初始化失败', diagnostic=diagnostic) from None


async def _prepare_schema(engine: AsyncEngine, is_fresh: bool) -> None:

    # 4. 创建所有表（基于 ORM 模型）
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    if is_fresh:
        # 全新数据库：create_all 已按 ORM 模型正确创建所有表，
        # 无需同步字段或执行迁移，只需标记所有迁移为已完成
        logger.info("检测到全新数据库，跳过结构同步和历史迁移。")
        async with engine.begin() as conn:
            await mark_all_migrations_done(conn)
    else:
        # 已有数据库：执行正常的同步和迁移流程
        # 5. 同步数据库结构（自动检测并补充缺失的字段）
        async with engine.begin() as conn:
            await sync_database_schema(conn, settings.database.type.lower())

        # 6. 执行数据库迁移任务
        async with engine.begin() as conn:
            await run_migrations(conn, settings.database.type.lower(), settings.database.name)
