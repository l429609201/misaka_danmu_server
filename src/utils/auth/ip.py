"""客户端地址及网段匹配的纯函数，不读取配置或访问数据库。"""

import ipaddress
from typing import Mapping

from src.utils.runtime.ip_address import normalize_ip


def resolve_client_ip(peer_ip: str, headers: Mapping[str, str], trusted_proxies: str) -> str:
    """仅当直连地址属于可信代理时读取转发头。"""
    client_ip = normalize_ip(peer_ip)
    try:
        peer = ipaddress.ip_address(client_ip)
    except ValueError:
        return ""
    networks = []
    for entry in trusted_proxies.split(","):
        try:
            networks.append(ipaddress.ip_network(entry.strip(), strict=True))
        except ValueError:
            continue
    if not any(peer in network for network in networks):
        return client_ip

    # 从直连代理向外回溯，在第一个非可信节点停止；更远的地址不是它能证明的。
    # items() 保留 ASGI 同名头；来源不唯一时不给免登录资格。
    entries = [(name.lower(), value) for name, value in headers.items()]
    values = [value for name, value in entries if name == 'x-forwarded-for']
    if not values:
        values = [value for name, value in entries if name == 'x-real-ip']
        if any(',' in value for value in values):
            return ""
    if len(values) != 1:
        return ""
    forwarded = values[0]
    for hop in reversed(forwarded.split(",")):
        try:
            address = ipaddress.ip_address(normalize_ip(hop.strip()))
        except ValueError:
            break
        if not any(address in network for network in networks):
            return str(address)
    # 缺少可确认的客户端时，不把代理自身当作白名单用户。
    return ""


def is_ip_whitelisted(client_ip: str, whitelist: str) -> bool:
    """匹配白名单，统一拒绝覆盖范围过大的危险网段。"""
    try:
        address = ipaddress.ip_address(normalize_ip(client_ip))
    except ValueError:
        return False
    for entry in whitelist.split(","):
        if not entry.strip():
            continue
        try:
            network = ipaddress.ip_network(entry.strip(), strict=False)
        except ValueError:
            continue
        if network.prefixlen < (8 if network.version == 4 else 32):
            continue
        if address in network:
            return True
    return False
