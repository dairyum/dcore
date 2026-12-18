"""Bounded GET requests for NFT data and the NOVO sales monitor."""
import asyncio
from time import monotonic
from urllib.parse import urlsplit

import aiohttp

from tools.provider_access import ProviderUnavailable, provider_request
from tools.runtime_metrics import runtime_metrics


class AtomicMirrors:
    def __init__(self):
        self.retry_after = {}

    async def read(self, session, roots, path, params=None, **kwargs):
        started = monotonic()
        missing = 0
        # Prefer healthy hosts. A penalized mirror remains a last resort;
        # provider_request still enforces hard 429 cooldowns.
        for root in sorted(roots, key=lambda url: self.retry_after.get(url, 0) > started):
            try:
                async with provider_request(
                    session, "get", root.rstrip("/") + path, params=params, attempt=True,
                    timeout=aiohttp.ClientTimeout(total=3.5, connect=2), **kwargs
                ) as response:
                    if response.status == 404:
                        missing += 1
                        continue
                    if response.status == 200:
                        data = await response.json()
                        if (isinstance(data, dict) and data.get("success")
                                and isinstance(data.get("data"), (dict, list))):
                            self.retry_after.pop(root, None)
                            runtime_metrics.observe("service.atomicassets", monotonic() - started)
                            return data
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                pass
            self.retry_after[root] = monotonic() + 300

        absent = bool(roots) and missing == len(roots)
        runtime_metrics.observe("service.atomicassets", monotonic() - started, failed=not absent)
        if absent:
            return None
        raise ProviderUnavailable("AtomicAssets mirrors unavailable")


async def alcor_read(session, url, *, params=None):
    """Retry only transient failures of public sales reads, never a transfer."""
    started = monotonic()
    failed = True
    try:
        for attempt in range(2):
            try:
                async with provider_request(
                    session, "get", url, params=params, attempt=True, allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=7 if not attempt else 12, connect=4)
                ) as response:
                    if response.status == 200:
                        payload = await response.json()
                        if not isinstance(payload, (dict, list)):
                            raise ValueError("Unexpected Alcor response")
                        failed = False
                        return payload
                    if response.status != 408 and response.status < 500:
                        raise ProviderUnavailable(f"Alcor returned HTTP {response.status}")
            except ProviderUnavailable:
                raise
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                if attempt:
                    raise
            if not attempt:
                await asyncio.sleep(0.5)
        raise ProviderUnavailable(f"Alcor returned HTTP {response.status}")
    finally:
        endpoint = urlsplit(url).path.split("/")[-1]
        runtime_metrics.observe(f"service.alcor.{endpoint}", monotonic() - started, failed)
