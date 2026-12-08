"""Cache for v2 identity user metadata.

Used for greetings and account display.
Stored in the same YAML config file as api_key/base_url.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from ..config import load_account_cache, save_account_cache, clear_account_cache


DEFAULT_TTL_SECONDS = 3600  # 1 hour
CACHE_SCHEMA_VERSION = 2


@dataclass
class UserSnapshot:
    user: Dict[str, Any]
    fetched_at: datetime


_mem_snapshot: Optional[UserSnapshot] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_fresh(ts: Optional[datetime], ttl_seconds: int) -> bool:
    if ts is None:
        return False
    return (_now() - ts) <= timedelta(seconds=ttl_seconds)


def load_cached_user(ttl_seconds: int = DEFAULT_TTL_SECONDS) -> Optional[UserSnapshot]:
    global _mem_snapshot

    if _mem_snapshot is not None and _is_fresh(_mem_snapshot.fetched_at, ttl_seconds):
        return _mem_snapshot

    block = load_account_cache("user_cache") or {}

    try:
        if block.get("schema_version") != CACHE_SCHEMA_VERSION:
            return None
        fetched_at_s = block.get("fetched_at")
        if not fetched_at_s:
            return None
        fetched_at = datetime.fromisoformat(fetched_at_s)
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)

        if not _is_fresh(fetched_at, ttl_seconds):
            return None

        snap = UserSnapshot(user=dict(block.get("user") or {}), fetched_at=fetched_at)
        _mem_snapshot = snap
        return snap
    except (ValueError, TypeError, KeyError):
        return None


def save_cached_user(user: Dict[str, Any]) -> None:
    global _mem_snapshot

    snap = UserSnapshot(user=user, fetched_at=_now())
    _mem_snapshot = snap

    save_account_cache("user_cache", {
        "schema_version": CACHE_SCHEMA_VERSION,
        "fetched_at": snap.fetched_at.isoformat(),
        "user": user,
    })


def clear_cached_user() -> None:
    global _mem_snapshot
    _mem_snapshot = None

    clear_account_cache("user_cache")
