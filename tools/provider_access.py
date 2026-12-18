"""Bounded, fair access to read-only external providers."""
import asyncio
from collections import deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from time import monotonic
from urllib.parse import urlsplit
from weakref import WeakKeyDictionary

import aiohttp

from tools.runtime_metrics import runtime_metrics


_interactive = ContextVar("interactive_provider_reads", default=False)


@contextmanager
def interactive_reads():
    token = _interactive.set(True)
    try:
        yield
    finally:
        _interactive.reset(token)


class FairWork:
    def __init__(self, capacity, priority_burst=3, name=None):
        self.capacity, self.priority_burst, self.name = capacity, priority_burst, name
        self.active = self.priority_streak = 0
        self.waiting = (deque(), deque())

    def dispatch(self):
        interactive, background = self.waiting
        while self.active < self.capacity and (interactive or background):
            use_priority = interactive and (not background or self.priority_streak < self.priority_burst)
            queue = interactive if use_priority else background
            ticket = queue.popleft()
            if ticket.cancelled():
                continue
            self.priority_streak = min(self.priority_burst, self.priority_streak + 1) if use_priority else 0
            self.active += 1
            ticket.set_result(None)
        if self.name:
            runtime_metrics.depth(self.name, len(interactive) + len(background))

    @asynccontextmanager
    async def slot(self):
        ticket = asyncio.get_running_loop().create_future()
        queue = self.waiting[0 if _interactive.get() else 1]
        started = monotonic()
        queue.append(ticket)
        self.dispatch()
        try:
            await ticket
            if self.name:
                runtime_metrics.observe(f"{self.name}.wait", monotonic() - started)
            yield
        finally:
            if ticket.done() and not ticket.cancelled():
                self.active -= 1
            else:
                ticket.cancel()
                if ticket in queue:
                    queue.remove(ticket)
            self.dispatch()


class ProviderUnavailable(aiohttp.ClientError):
    pass


class Provider:
    def __init__(self, name, clock=monotonic):
        self.name, self.clock = name, clock
        self.work = FairWork(4, name=f"provider.{name}")
        self.failures = 0
        self.resume_at = 0.0
        self.probing = False

    def reject_if_paused(self):
        if self.resume_at > self.clock() or self.probing:
            raise ProviderUnavailable(f"{self.name} is temporarily unavailable")

    def fail(self, delay=0, *, probe=False):
        self.failures += 1
        if self.failures >= 3 or probe or delay:
            self.resume_at = max(self.resume_at, self.clock() + max(delay, 30))

    @asynccontextmanager
    async def request(self, session, method, url, *, attempt=False, **kwargs):
        self.reject_if_paused()
        async with self.work.slot():
            self.reject_if_paused()
            probe = bool(self.resume_at)
            self.probing = probe
            started = self.clock()
            failed = False
            try:
                async with getattr(session, method)(url, **kwargs) as response:
                    if response.status in (408, 429) or response.status >= 500:
                        try:
                            delay = min(180, max(1, int(getattr(response, "headers", {}).get("Retry-After", 30)))) if response.status == 429 else 0
                        except (TypeError, ValueError):
                            delay = 30
                        self.fail(delay, probe=probe)
                        failed = True
                    yield response
                    if not failed and (not self.resume_at or probe):
                        # A success from a request already in flight cannot
                        # close a circuit opened by a more recent failure.
                        self.failures = 0
                        self.resume_at = 0.0
            except (aiohttp.ClientError, asyncio.TimeoutError):
                if not failed:
                    self.fail(probe=probe)
                    failed = True
                raise
            finally:
                if probe:
                    self.probing = False
                prefix = "attempt" if attempt else "provider"
                runtime_metrics.observe(f"{prefix}.{self.name}", self.clock() - started, failed)


_PROVIDERS = WeakKeyDictionary()


def provider_request(session, method, url, **kwargs):
    host = urlsplit(url).hostname or "unknown"
    providers = _PROVIDERS.setdefault(asyncio.get_running_loop(), {})
    provider = providers.get(host)
    if provider is None:
        provider = providers[host] = Provider(host)
    return provider.request(session, method, url, **kwargs)
