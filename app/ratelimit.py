"""Per-host pacing shared by every request in a sync.

Each host gets a limiter: at most `concurrency` requests in flight, request starts spaced by
`interval` seconds (with jitter), and a shared pause for the whole host when it answers 429/503.
"""
import asyncio
import random
import time
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import urlparse

# Swapped out by tests for a fake clock.
clock: Callable[[], float] = time.monotonic
sleep = asyncio.sleep

MAX_PAUSE = 120.0
DEFAULT_PAUSE = 15.0
REWARD_AFTER = 20


@dataclass(frozen=True)
class Pace:
    concurrency: int
    interval: float


# Host suffix -> pace. Each host (each Workday tenant too) gets its own limiter.
TABLE: list[tuple[str, Pace]] = [
    ("boards-api.greenhouse.io", Pace(8, 0.10)),
    ("api.lever.co", Pace(3, 0.35)),
    ("api.ashbyhq.com", Pace(6, 0.15)),
    ("myworkdayjobs.com", Pace(2, 0.40)),
    ("api.smartrecruiters.com", Pace(4, 0.25)),
    ("www.instahyre.com", Pace(1, 1.00)),
    ("remotive.com", Pace(1, 2.00)),
    ("himalayas.app", Pace(1, 1.50)),
    ("gladiator.hirist.tech", Pace(1, 1.50)),
    ("www.hirist.tech", Pace(1, 1.50)),
    ("www.amazon.jobs", Pace(1, 1.00)),
    ("www.improving.com", Pace(1, 1.00)),
    ("www.schwabjobs.com", Pace(1, 1.00)),
    ("careers.octave.com", Pace(1, 1.00)),
    ("www.anaptyss.com", Pace(1, 1.00)),
    ("open.er-api.com", Pace(1, 1.00)),
    ("api.frankfurter.dev", Pace(1, 1.00)),
    ("www.workingnomads.com", Pace(1, 1.00)),
    ("weworkremotely.com", Pace(1, 1.00)),
    ("japan-dev.com", Pace(1, 1.00)),
    ("www.tokyodev.com", Pace(1, 1.50)),
    ("tokyodev.com", Pace(1, 1.50)),
    ("hn.algolia.com", Pace(1, 0.50)),
    ("wellfound.com", Pace(1, 3.00)),
    ("freehire.me", Pace(1, 1.50)),
    ("www.remoterocketship.com", Pace(1, 2.00)),
    ("jobicy.com", Pace(1, 1.00)),
    ("api.adzuna.com", Pace(1, 2.50)),
    ("landing.jobs", Pace(1, 1.00)),
    ("hasjob.co", Pace(1, 1.00)),
    ("nodesk.co", Pace(1, 1.00)),
    ("www.realworkfromanywhere.com", Pace(1, 1.00)),
    ("jobspresso.co", Pace(1, 1.00)),
    ("jobs.workable.com", Pace(1, 1.50)),
    ("arc.dev", Pace(1, 2.00)),
    ("www.python.org", Pace(1, 1.00)),
]
DEFAULT = Pace(2, 0.50)


def pace_for(host: str) -> Pace:
    host = host.lower()
    for suffix, pace in TABLE:
        if host == suffix or host.endswith("." + suffix):
            return pace
    return DEFAULT


async def pause(seconds: float, check: Callable[[], None] | None = None) -> None:
    """Sleep in slices of at most 0.5 s so the Stop button is honoured."""
    end = clock() + seconds
    while True:
        left = end - clock()
        if left <= 0:
            return
        await sleep(min(left, 0.5))
        if check:
            check()


class HostLimiter:
    def __init__(self, concurrency: int, interval: float, jitter: float = 0.25):
        self.concurrency = concurrency
        self.base = interval
        self.interval = interval
        self.jitter = jitter
        self.next_slot = 0.0
        self.paused_until = 0.0
        self.clean = 0
        self._sem = asyncio.Semaphore(concurrency)
        self._lock = asyncio.Lock()

    def slot(self, check: Callable[[], None] | None = None) -> "_Slot":
        return _Slot(self, check)

    async def _acquire(self, check: Callable[[], None] | None) -> None:
        await self._sem.acquire()
        try:
            async with self._lock:  # one waiter at a time keeps the spacing exact
                while True:
                    wait = max(self.paused_until, self.next_slot) - clock()
                    if wait <= 0:
                        break
                    await sleep(min(wait, 0.5))
                    if check:
                        check()
                self.next_slot = clock() + self.interval * random.uniform(1, 1 + self.jitter)
        except BaseException:
            self._sem.release()
            raise

    def _release(self) -> None:
        self._sem.release()

    def penalise(self, retry_after: float | None) -> None:
        """The host said slow down: pause every task for it and double the spacing (cap 8x)."""
        wait = min(retry_after if retry_after and retry_after > 0 else DEFAULT_PAUSE, MAX_PAUSE)
        self.paused_until = max(self.paused_until, clock() + wait)
        self.interval = min(max(self.interval * 2, self.base or 0.05), max(self.base, 0.05) * 8)
        self.clean = 0

    def reward(self) -> None:
        self.clean += 1
        if self.clean >= REWARD_AFTER and self.interval > self.base:
            self.interval = max(self.base, self.interval / 2)
            self.clean = 0


class _Slot:
    def __init__(self, limiter: HostLimiter, check: Callable[[], None] | None):
        self.limiter, self.check = limiter, check

    async def __aenter__(self) -> HostLimiter:
        await self.limiter._acquire(self.check)
        return self.limiter

    async def __aexit__(self, *exc) -> None:
        self.limiter._release()


_limiters: dict[tuple[int, str], HostLimiter] = {}


def limiter_for(url: str) -> HostLimiter:
    """The limiter for this URL's host on the running event loop, created on first use."""
    host = (urlparse(url).hostname or "").lower()
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        loop_id = 0
    key = (loop_id, host)
    if key not in _limiters:
        pace = pace_for(host)
        _limiters[key] = HostLimiter(pace.concurrency, pace.interval)
    return _limiters[key]


def reset() -> None:
    _limiters.clear()


def retry_after_seconds(value: str | None) -> float | None:
    """Retry-After as seconds: a number, or an HTTP date."""
    if not value:
        return None
    value = value.strip()
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
