"""安装探测与启动共用的数据库错误分类，不向未登录页面传递异常原文。"""
import errno
import socket
import ssl


_REASONS = {
    'auth': (1045, 1698, '28P01'),
    'access': (1130, '28000'),
    'permission': (1044, 1142, 1143, 1227, 1370, '42501'),
    'missing': (1049, '3D000'),
    'limit': (1040, 1203, '53300'),
    'dns': (2005,),
    'network': (2002, 2003, 2006, 2013, '08001', '08006', '57P03'),
    'tls': (2026,),
    'readonly': (1792, '25006'),
}
_CODES = {code: reason for reason, codes in _REASONS.items() for code in codes}


def database_failure(error: BaseException, stage: str) -> dict[str, str]:
    """解开 SQLAlchemy 和驱动包装；仅返回白名单错误码和固定分类。"""
    result = {'stage': stage, 'reason': 'unknown'}
    seen = set()
    while error is not None and id(error) not in seen:
        seen.add(id(error))
        code = (getattr(error, 'sqlstate', None) or getattr(error, 'pgcode', None)
                or getattr(error, 'errno', None) or (error.args[0] if error.args else None))
        if isinstance(code, (int, str)) and code in _CODES:
            result.update(reason=_CODES[code], code=str(code))
            # 驱动会把 DNS、超时和拒绝连接统一包装成 2003。
            if result['reason'] != 'network':
                break
        if isinstance(error, socket.gaierror):
            result['reason'] = 'dns'
        elif isinstance(error, TimeoutError):
            result['reason'] = 'timeout'
        elif isinstance(error, ssl.SSLError):
            result['reason'] = 'tls'
        elif isinstance(error, ConnectionRefusedError):
            result['reason'] = 'refused'
        elif isinstance(error, OSError) and error.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH):
            result['reason'] = 'network'
        error = getattr(error, 'orig', None) or error.__cause__ or error.__context__
    return result
