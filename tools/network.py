# tools/network.py — Shared Network Utilities
import aiohttp
import socket

class IPv4Connector(aiohttp.TCPConnector):
    """
    TCP Connector that forces IPv4 to avoid IPv6 connection issues.
    
    Some hosting providers have broken IPv6 connectivity, causing
    connection errors like: OSError: [Errno 101] Connect call failed
    
    Usage:
        connector = IPv4Connector()
        async with aiohttp.ClientSession(connector=connector) as session:
            async with session.get(url) as resp:
                data = await resp.json()
    """
    def __init__(self, *args, **kwargs):
        kwargs['family'] = socket.AF_INET
        super().__init__(*args, **kwargs)


def get_ipv4_connector(limit: int = 100, limit_per_host: int = 10) -> IPv4Connector:
    """
    Create an IPv4-only connector with sensible defaults.
    
    Args:
        limit: Total connection limit
        limit_per_host: Per-host connection limit
    
    Returns:
        IPv4Connector instance
    """
    return IPv4Connector(limit=limit, limit_per_host=limit_per_host)
