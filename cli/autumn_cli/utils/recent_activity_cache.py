"""Cache for recent activity snippets used in the greeting.

We keep this separate from the contexts/tags cache because it is derived from logs.
"""

from __future__ import annotations

from dataclasses import dataclass
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Optional

from ..config import load_account_cache, save_account_cache, clear_account_cache


DEFAULT_TTL_SECONDS = 600  # 10 minutes


@dataclass
class ActivitySnapshot:
    info: Dict[str, Any]
    fetched_at: datetime


_mem_snapshot: Optional[ActivitySnapshot] = None


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _is_fresh(ts: Optional[datetime], ttl_seconds: int) -> bool:
    if ts is None:
        return False
    return (_now() - ts) <= timedelta(seconds=ttl_seconds)


def load_cached_activity(ttl_seconds: int = DEFAULT_TTL_SECONDS) -> Optional[ActivitySnapshot]:
    global _mem_snapshot

    if _mem_snapshot is not None and _is_fresh(_mem_snapshot.fetched_at, ttl_seconds):
        return _mem_snapshot

    block = load_account_cache("activity_cache") or {}

    try:
        fetched_at_s = block.get("fetched_at")
        if not fetched_at_s:
            return None
        fetched_at = datetime.fromisoformat(fetched_at_s)
        if fetched_at.tzinfo is None:
            fetched_at = fetched_at.replace(tzinfo=timezone.utc)

        if not _is_fresh(fetched_at, ttl_seconds):
            return None

        snap = ActivitySnapshot(info=dict(block.get("info") or {}), fetched_at=fetched_at)
        _mem_snapshot = snap
        return snap
    except (ValueError, TypeError, KeyError):
        return None


def save_cached_activity(info: Dict[str, Any]) -> None:
    global _mem_snapshot

    snap = ActivitySnapshot(info=info, fetched_at=_now())
    _mem_snapshot = snap

    save_account_cache("activity_cache", {
        "fetched_at": snap.fetched_at.isoformat(),
        "info": info,
    })


def clear_cached_activity() -> None:
    global _mem_snapshot
    _mem_snapshot = None

    clear_account_cache("activity_cache")


def get_recent_activity_snippet(client, *, ttl_seconds: int = 600) -> Dict[str, Any]:
    """Get recent saved-session activity for greetings and project selection."""
    snapshot = load_cached_activity(ttl_seconds=ttl_seconds)
    if snapshot is not None:
        return snapshot.info

    start_date = (date.today() - timedelta(days=14)).isoformat()
    sessions = client.search_sessions(start_date=start_date, active=False, limit=50, offset=0)
    today = date.today().isoformat()
    last_project = last_end = last_session_minutes = today_project = None
    project_counts = Counter()
    session_dates = set()
    for session in sessions:
        name = (session.get("project") or {}).get("name")
        if name:
            project_counts[name] += 1
        end = session.get("end")
        if not end:
            continue
        session_dates.add(end.split("T", 1)[0])
        if last_end is None:
            last_end = end
            last_project = name
            duration = session.get("duration_minutes")
            try:
                last_session_minutes = float(duration) if duration is not None else None
            except (TypeError, ValueError):
                pass
        if today_project is None and end.startswith(today):
            today_project = name

    streak_days = 0
    day = date.today()
    while day.isoformat() in session_dates:
        streak_days += 1
        day -= timedelta(days=1)

    info = {
        "last_project": last_project,
        "last_end": last_end,
        "last_session_minutes": last_session_minutes,
        "today_project": today_project,
        "most_frequent_project": project_counts.most_common(1)[0][0] if project_counts else None,
        "streak_days": streak_days,
    }
    try:
        save_cached_activity(info)
    except OSError:
        pass
    return info
