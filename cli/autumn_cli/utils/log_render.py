"""Old-CLI-inspired rendering for sessions / logs.

We deliberately avoid big ASCII tables here and instead render each session as a
compact colored block. This tends to read better in terminals and matches the
"vibes" of the older implementation.

Two main render modes:
- Logs: grouped by date (date header + sessions below)
- Active timers (status): show current duration (no End time)
"""

from __future__ import annotations

from collections import OrderedDict
from datetime import datetime
import re
from typing import Dict, Any, Iterable, List, Optional, Union

from .formatters import (
    format_duration_minutes,
    format_log_date_header,
    format_time_hms,
    format_day_total_minutes,
    session_minutes,
    session_project_name,
    session_subproject_names,
    parse_utc_to_local,
)

from rich.markup import escape as rich_escape
from rich.markdown import Markdown


_SINGLE_TILDE_STRIKE = re.compile(
    r"(^|(?<=\s))~(?!~)([^\s~](?:[^~]*?[^\s~])?)~(?!~)(?=\s|[.,!?;:]|$)",
    re.MULTILINE,
)


def _normalize_ws(text: str) -> str:
    return (text or "").strip().replace("\r", " ").replace("\n", " ")


def _session_date_key(session: Dict[str, Any]) -> str:
    """Date key for grouping in local timezone. Falls back to 'Unknown date'."""
    iso = session.get("start") or ""
    parsed = parse_utc_to_local(iso)
    if parsed:
        # Use local date for grouping
        return parsed.date().isoformat()
    # If the API sends a non-ISO string, try a cheap split.
    if iso and "T" in iso:
        return iso.split("T", 1)[0]
    return "Unknown date"


def _duration_minutes(session: Dict[str, Any]) -> float:
    try:
        return float(session_minutes(session) or 0)
    except (ValueError, TypeError):
        return 0.0


def _is_even_allocation(allocation_bp: List[int]) -> bool:
    if not allocation_bp:
        return True
    base, remainder = divmod(10000, len(allocation_bp))
    expected = [base + 1] * remainder + [base] * (len(allocation_bp) - remainder)
    return sorted(allocation_bp) == sorted(expected)


def _format_allocation_percent(allocation_bp: int) -> str:
    percent = allocation_bp / 100
    return f"{percent:g}%"


def _truncate_note(note: str, limit: Optional[int]) -> tuple[str, bool]:
    """Cut a note to about ``limit`` characters at a word break.

    Returns the (possibly shortened) note and whether it was cut.
    """
    if not limit or limit <= 0 or len(note) <= limit:
        return note, False
    cut = note[:limit]
    space = max(cut.rfind(" "), cut.rfind("\n"))
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(), True


def format_subprojects_bracketed(session: Dict[str, Any]) -> str:
    """Format a session's subprojects, showing percentages only when non-even."""
    subs = session_subproject_names(session)
    if not subs:
        return "[]"

    allocations = session.get("subproject_allocations") or []
    usable_allocations = [
        allocation
        for allocation in allocations
        if isinstance(allocation, dict)
        and allocation.get("name") is not None
        and isinstance(allocation.get("allocation_bp"), int)
    ]
    allocation_bp = [
        allocation["allocation_bp"] for allocation in usable_allocations
    ]
    if len(usable_allocations) == len(subs) and not _is_even_allocation(allocation_bp):
        inner = " · ".join(
            "[autumn.subproject]"
            f"{rich_escape(str(allocation['name']))} "
            f"{_format_allocation_percent(allocation['allocation_bp'])}"
            "[/]"
            for allocation in usable_allocations
        )
        return f"[{inner}]"

    inner = ", ".join([f"[autumn.subproject]{s}[/]" for s in subs])
    return f"[{inner}]"


def _markdown_note_renderable(note: str) -> object:
    """Render note Markdown using autumn.note as the base style.

    We intentionally return Rich's Markdown renderable directly.
    This preserves hyperlink metadata (OSC 8) so terminals that support it
    can show clickable links.
    """

    # Rich/CommonMark supports strikethrough with double tildes (~~text~~).
    # For convenience and backward compatibility with older note habits,
    # normalize single-tilde markers (~text~) into CommonMark form.
    note = _SINGLE_TILDE_STRIKE.sub(r"\1~~\2~~", note)
    return Markdown(note, style="autumn.note")


def _append_session(
    items: List[object],
    s: Dict[str, Any],
    *,
    markdown_notes: bool,
    show_ids: bool,
    max_note_length: Optional[int],
) -> None:
    """Append one session's line (and Markdown note, if any) to ``items``."""
    start = format_time_hms(s.get("start") or "")
    end = format_time_hms(s.get("end") or "")
    dur_str = format_duration_minutes(_duration_minutes(s))
    project = session_project_name(s) or ""
    note_raw = s.get("note") or ""

    subs_bracket = format_subprojects_bracketed(s)

    session_id = s.get("id")
    id_prefix = (
        f"[autumn.id]#{session_id}[/]  "
        if show_ids and session_id is not None
        else ""
    )
    base = (
        f"{id_prefix}[autumn.time]{start}[/] to [autumn.time]{end}[/]\t"
        f"{dur_str}  [autumn.project]{project}[/] "
        f"{subs_bracket}"
    )

    attachments = s.get("media") or []
    images = sum(not item.get("duration_ms") for item in attachments)
    labels = [f"{images} image{'s' if images != 1 else ''}"] if images else []
    for item in attachments:
        if item.get("duration_ms"):
            seconds = (item["duration_ms"] + 999) // 1000
            status = "transcribed" if item.get("transcribed") else "audio only"
            labels.append(f"{seconds // 60}:{seconds % 60:02} {status}")
    if labels:
        base += " [autumn.muted]" + " · ".join(labels) + "[/]"

    if not note_raw:
        items.append(base)
        return

    if not markdown_notes:
        # Notes are sanitized to single-line text; keep them on one line for stable output.
        note, cut = _truncate_note(_normalize_ws(note_raw), max_note_length)
        items.append(
            base
            + f" -> [autumn.note]{rich_escape(note)}[/]"  # extra escape to avoid breaking formatting due to urls/links
            + (" [autumn.muted]…[/]" if cut else "")
            + f"[autumn.label][/]"  # hard reset to avoid note colour bleeding
        )
        return

    # Markdown mode: keep user's original whitespace/newlines for Markdown parsing.
    note, cut = _truncate_note(note_raw.strip(), max_note_length)
    items.append(base + " ->")
    items.append(_markdown_note_renderable(note + (" …" if cut else "")))


def render_sessions_list(
    sessions: Iterable[Dict[str, Any]],
    *,
    markdown_notes: bool = False,
    show_ids: bool = False,
    max_note_length: Optional[int] = None,
) -> Union[str, List[object]]:
    """Render logs grouped by date header in the old CLI style.

    Args:
        sessions: Session dicts from the API.
        markdown_notes: If True, notes are rendered as Rich Markdown blocks.
        max_note_length: If set, notes longer than this many characters are
            cut at a word break and marked with an ellipsis.

    Returns:
        Either a single markup string (default) or a list of Rich renderables
        (strings + Markdown objects) when markdown_notes is enabled.
    """

    sessions_list = list(sessions)
    if not sessions_list:
        empty = "[autumn.muted]No sessions found.[/]"
        return [empty] if markdown_notes else empty

    grouped: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()
    day_totals: Dict[str, float] = {}

    for s in sessions_list:
        key = _session_date_key(s)
        grouped.setdefault(key, []).append(s)
        day_totals[key] = day_totals.get(key, 0.0) + _duration_minutes(s)

    items: List[object] = []

    first_header = True
    for date_key in reversed(list(grouped.keys())):
        day_sessions = grouped[date_key]
        header = format_log_date_header(date_key)
        total_str = format_day_total_minutes(day_totals.get(date_key, 0.0))

        # Blank line above each new date header (except the first)
        if not first_header:
            items.append("")
        first_header = False

        # Date header should be plain (uncolored) text, but underlined. Day total stays blue.
        items.append(f"[underline]{header}[/] [autumn.duration]({total_str})[/]")

        def _sort_key(sess: Dict[str, Any]):

            end_iso = sess.get("end") or ""
            start_iso = sess.get("start") or ""
            return end_iso or start_iso

        for s in sorted(day_sessions, key=_sort_key):
            _append_session(
                items,
                s,
                markdown_notes=markdown_notes,
                show_ids=show_ids,
                max_note_length=max_note_length,
            )

    return items if markdown_notes else "\n".join([x for x in items if isinstance(x, str)])


def render_ranked_sessions_list(
    sessions: Iterable[Dict[str, Any]],
    *,
    markdown_notes: bool = False,
    show_ids: bool = False,
    max_note_length: Optional[int] = None,
) -> Union[str, List[object]]:
    """Render sessions in the order given, each under its own date line.

    For ranked results (search relevance, best first): grouping by day and
    reordering by date would turn the ranking upside down.
    """
    sessions_list = list(sessions)
    if not sessions_list:
        empty = "[autumn.muted]No sessions found.[/]"
        return [empty] if markdown_notes else empty

    items: List[object] = []
    for index, s in enumerate(sessions_list):
        if index:
            items.append("")
        items.append(f"[underline]{format_log_date_header(_session_date_key(s))}[/]")
        _append_session(
            items,
            s,
            markdown_notes=markdown_notes,
            show_ids=show_ids,
            max_note_length=max_note_length,
        )
    return items if markdown_notes else "\n".join([x for x in items if isinstance(x, str)])


def render_active_timers_list(sessions: Iterable[Dict[str, Any]]) -> str:
    """Render active timer status in the old CLI style."""
    sessions_list = list(sessions)
    if not sessions_list:
        return "[autumn.muted]No active timers.[/]"

    lines: List[str] = []
    for s in sessions_list:
        sid = s.get("id")
        sid_suffix = f"\nSession ID: #[autumn.id]{sid}[/]" if sid is not None else ""

        project = session_project_name(s) or ""
        dur_str = format_duration_minutes(_duration_minutes(s))

        subs_bracket = format_subprojects_bracketed(s)

        stop_at_raw = s.get("auto_stop_at")
        auto_stop_info = ""
        stop_at = parse_utc_to_local(stop_at_raw) if stop_at_raw else None
        if stop_at is not None:
            remaining_seconds = (stop_at - datetime.now(stop_at.tzinfo)).total_seconds()
            if remaining_seconds <= 0:
                auto_stop_info = " [autumn.muted]\u00b7 stopping...[/]"
            else:
                remaining_minutes = max(1, int((remaining_seconds + 59) // 60))
                auto_stop_info = (
                    " [autumn.muted]\u00b7 auto-stops in [/]"
                    f"[autumn.duration]{remaining_minutes}m[/]"
                )

        lines.append(
            f"Started [autumn.project]{project}[/] {subs_bracket}, "
            f"[autumn.duration]{dur_str}[/] ago{auto_stop_info}{sid_suffix}"
        )

    return "\n".join(lines)
