"""Helpers for confirming server-managed timer auto-stops."""

from __future__ import annotations

from typing import Any, Callable, Optional


def session_is_active(timers: list[dict], session_id: int) -> bool:
    """Check whether the requested session is among the running timers."""
    return any(timer.get("id") == session_id and timer.get("active") for timer in timers)


def session_still_active_after_auto_stop(
    client: Any,
    session_id: Optional[int],
    *,
    attempts: int = 4,
    poll_seconds: int = 10,
    sleep: Callable[[int], None],
) -> bool:
    """Poll server status after an auto-stop deadline.

    Timer status checks trigger lazy expiry on the server. Return ``True`` only
    if the session remains positively active after the polling window, so the
    caller can use its single belt-and-braces ``stop_timer`` fallback.
    """
    if session_id is None:
        return False

    last_known_active = False
    for attempt in range(attempts):
        try:
            active = session_is_active(
                client.get_timer_status(session_id=session_id), session_id
            )
        except Exception:
            active = None

        if active is False:
            return False
        if active is True:
            last_known_active = True

        if attempt < attempts - 1:
            sleep(poll_seconds)

    return last_known_active
