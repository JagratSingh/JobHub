"""Data version and response memo: "cache everything until the next sync".

Every write that can change an API response calls bump(). Responses are memoised under the
current version, and the version doubles as the HTTP ETag, so an unchanged refresh costs nothing.
"""
import threading
import time
from collections import OrderedDict
from typing import Callable, Hashable, TypeVar

T = TypeVar("T")
CAP = 256

_version = 0
_boot = f"{int(time.time()):x}"  # a restart always invalidates browser copies
_memo: "OrderedDict[Hashable, object]" = OrderedDict()
_lock = threading.Lock()


def version() -> str:
    return f"{_boot}-{_version}"


def bump() -> str:
    global _version
    with _lock:
        _version += 1
        _memo.clear()
    return version()


def memo(key: tuple, build: Callable[[], T]) -> T:
    """Value for key under the current data version; built once, LRU-capped."""
    stamp = version()
    full = (stamp, key)
    with _lock:
        if full in _memo:
            _memo.move_to_end(full)
            return _memo[full]  # type: ignore[return-value]
    value = build()
    with _lock:
        if version() == stamp:  # a write landed while building: do not store a stale value
            _memo[full] = value
            while len(_memo) > CAP:
                _memo.popitem(last=False)
    return value


def clear() -> None:
    with _lock:
        _memo.clear()


# Functions that rebuild the most-used responses (registered by main.py) so the first visitor
# after a sync never waits on a cold disk.
warmers: list[Callable[[], object]] = []


def warm(background: bool = True) -> None:
    def run() -> None:
        for fn in list(warmers):
            try:
                fn()
            except Exception:
                pass
    if background:
        threading.Thread(target=run, name="cache-warm", daemon=True).start()
    else:
        run()
