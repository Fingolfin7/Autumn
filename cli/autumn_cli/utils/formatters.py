"""Text formatting utilities for CLI output."""

from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional

from rich.console import Group
from rich.markdown import Markdown
from rich.table import Table
from rich.text import Text


def parse_utc_to_local(iso_string: str) -> Optional[datetime]:
    """Parse UTC ISO string and convert to local timezone.

    The server returns dates/times in UTC (with 'Z' suffix).
    This function converts them to the user's local timezone for display.

    Args:
        iso_string: ISO 8601 datetime string, typically with 'Z' suffix

    Returns:
        datetime object in local timezone, or None if parsing fails
    """
    if not iso_string:
        return None
    try:
        # Parse the ISO string, converting 'Z' to '+00:00' for Python's parser
        dt_utc = datetime.fromisoformat(iso_string.replace("Z", "+00:00"))
        # Convert to local timezone
        return dt_utc.astimezone()
    except (ValueError, TypeError):
        return None


def format_duration_minutes(minutes: float) -> str:
    """Format duration in minutes to human-readable string.

    If duration is long enough, formats as "X day(s) Y hour(s)..."
    Otherwise uses "Hh Mm" or "Mm Ss".
    """
    if minutes is None:
        return "N/A"

    try:
        td = timedelta(minutes=float(minutes or 0))
    except (ValueError, TypeError):
        td = timedelta(minutes=0)

    sign = "-" if td <= -timedelta(seconds=1) else ""
    td = abs(td)
    days = td.days
    seconds = td.seconds
    hours, rem = divmod(seconds, 3600)
    mins, secs = divmod(rem, 60)

    if days > 0:
        # plural_form = lambda counter: "s"[: counter ^ 1]
        #
        # parts = []
        # parts.append(f"{days} day{plural_form(days)}")
        # if hours > 0:
        #     parts.append(f"{hours} hour{plural_form(hours)}")
        # if mins > 0:
        #     parts.append(f"{mins} minute{plural_form(mins)}")
        # if secs > 0:
        #     parts.append(f"{secs} second{plural_form(secs)}")

        # return " ".join(parts)
        return f"{sign}{days:02d}d {hours:02d}h"

    # Otherwise use compact format
    if hours > 0:
        return f"{sign}{hours:02d}h {mins:02d}m"
    return f"{sign}{mins:02d}m {secs:02d}s"


def format_datetime(iso_string: str) -> str:
    """Format ISO datetime string to readable format in local timezone.

    Old-CLI-inspired: shorter and easier to scan.
    Server times are in UTC, this converts to local time for display.
    """
    dt = parse_utc_to_local(iso_string)
    if dt:
        return dt.strftime("%d %b %Y %H:%M")
    return iso_string


def format_day_date(iso_string: str) -> str:
    """Format ISO date/datetime string to 'Weekday DD Month YYYY' in local timezone."""
    dt = parse_utc_to_local(iso_string)
    if dt:
        return dt.strftime("%A %d %B %Y")
    return iso_string


def format_time_hms(iso_string: str) -> str:
    """Format an ISO datetime string to time-only (HH:MM:SS) in local timezone."""
    dt = parse_utc_to_local(iso_string)
    if dt:
        return dt.strftime("%H:%M:%S")
    return iso_string


def format_log_date_header(iso_date_or_datetime: str) -> str:
    """Format a date key (YYYY-MM-DD) to 'Weekday DD Month YYYY' in local timezone.

    Note: This handles both simple date strings (YYYY-MM-DD) and full datetimes.
    For date-only strings, they're assumed to be in local timezone already.
    """
    try:
        # Accept either YYYY-MM-DD or a full ISO datetime
        part = iso_date_or_datetime.split("T", 1)[0]
        dt = datetime.fromisoformat(part)
        return dt.strftime("%A %d %B %Y")
    except (ValueError, TypeError, IndexError):
        return iso_date_or_datetime


def format_day_total_minutes(total_minutes: float) -> str:
    """Format a day total in minutes the old way (Xh Ym or Xm Ss-like).

    Mirrors old CLI behavior: if hours > 0 show 'Hh Mm', else show 'Mm Ss'.
    """
    try:
        td = timedelta(minutes=float(total_minutes or 0))
    except (ValueError, TypeError):
        td = timedelta(minutes=0)

    seconds = int(td.total_seconds())
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)

    if hours > 0:
        return f"{hours:02d}h {minutes:02d}m"
    return f"{minutes:02d}m {secs:02d}s"


def session_project_name(session: Dict) -> Optional[str]:
    return (session.get("project") or {}).get("name")


def session_subproject_names(session: Dict) -> List[str]:
    return [allocation["name"] for allocation in session.get("subproject_allocations") or []]


def session_minutes(session: Dict) -> Optional[float]:
    return session.get("elapsed_minutes" if session.get("active") else "duration_minutes")


def average_session_minutes(total_minutes: float, session_count: int) -> float:
    return round(total_minutes / session_count, 2) if session_count else 0


def projects_tables(
    projects: List[Dict], show_descriptions: bool = False
) -> List[Table]:
    """Create Rich tables for projects grouped by status.

    Returns a list of Table objects that can be printed directly.
    """
    tables = []
    status_order = ["active", "paused", "complete", "archived"]
    status_styles = {
        "active": "autumn.status.active",
        "paused": "autumn.status.paused",
        "complete": "autumn.status.complete",
        "archived": "autumn.status.archived",
    }

    for status_key in status_order:
        proj_list = [proj for proj in projects if proj.get("status") == status_key]
        if not proj_list:
            continue

        table = Table(
            show_header=True,
            header_style="autumn.title",
            show_lines=show_descriptions,  # Add lines between rows if descriptions are shown
            expand=False,
            title=f"[{status_styles.get(status_key, 'autumn.title')}]{status_key.upper()} ({len(proj_list)})[/]",
            title_justify="left",
            padding=(0, 1),
        )

        table.add_column("Project", no_wrap=False)  # Wrap for descriptions
        table.add_column(
            "Total", style="autumn.duration", justify="right", no_wrap=True
        )
        table.add_column("Started", style="autumn.time", no_wrap=True)
        table.add_column("Last Active", style="autumn.time", no_wrap=True)
        table.add_column(
            "Sessions", style="autumn.muted", justify="right", no_wrap=True
        )
        table.add_column(
            "Avg Duration", style="autumn.duration", justify="right", no_wrap=True
        )
        table.add_column("Context", style="autumn.subproject", no_wrap=True)
        table.add_column("Tags", style="autumn.note", overflow="fold", max_width=20)

        for proj in proj_list:
            name = proj.get("name", "")
            desc = proj.get("description", "")
            total_time = proj.get("total_minutes") or 0
            start_date = proj.get("start_date", "")
            last_updated = proj.get("last_activity")
            session_count = proj.get("session_count") or 0
            avg_session = average_session_minutes(total_time, session_count)
            context = (proj.get("context") or {}).get("name")
            tags = [tag["name"] for tag in proj.get("tags") or []]

            # Format name cell with description if requested
            if show_descriptions and desc:
                name_text = Text(name, style="autumn.project")
                desc_md = Markdown(desc, style="autumn.description")
                name_cell = Group(name_text, desc_md)
            else:
                name_cell = f"[autumn.project]{name}[/]"

            # Format the total time
            total_str = (
                format_duration_minutes(float(total_time)) if total_time else "0m"
            )

            # Format session count
            sessions_str = str(session_count) if session_count else "0"

            # Format average session duration
            avg_str = (
                format_duration_minutes(float(avg_session)) if avg_session else "-"
            )

            # Format dates
            start_str = format_day_date(start_date) if start_date else "-"
            last_str = format_day_date(last_updated) if last_updated else "-"

            # Format tags
            tags_str = ", ".join(tags) if tags else "-"

            table.add_row(
                name_cell,
                total_str,
                start_str,
                last_str,
                sessions_str,
                avg_str,
                context or "-",
                tags_str,
            )

        tables.append(table)

    return tables


def _format_duration_short(minutes: float) -> str:
    """Format minutes as hours and minutes string."""
    if minutes is None or minutes == 0:
        return "-"
    hours = int(minutes // 60)
    mins = int(minutes % 60)
    if hours > 0:
        return f"{hours}h {mins}m"
    return f"{mins}m"


def contexts_table(
    contexts: List[Dict[str, Any]], show_description: bool = False, *, compact: bool = False
) -> Table:
    """Render a table of contexts with optional stats."""
    table = Table(show_header=True, header_style="autumn.title", padding=(0, 1))
    table.add_column("ID", style="autumn.id", no_wrap=True, justify="right")
    table.add_column("Name", style="autumn.project", no_wrap=True)

    has_stats = not compact and contexts and contexts[0].get("project_count", 0) is not None

    if has_stats:
        table.add_column("Projects", justify="right")
        table.add_column("Sessions", justify="right")
        table.add_column("Total Time", style="autumn.duration", justify="right")
        table.add_column("Avg Session", justify="right")

    if show_description:
        table.add_column("Description", style="autumn.description", overflow="fold")

    for c in contexts:
        cid = c.get("id")
        name = c.get("name", "")

        row = [str(cid) if cid is not None else "-", name]

        if has_stats:
            row.extend([
                str(c.get("project_count", 0)),
                str(c.get("session_count", 0)),
                _format_duration_short(c.get("total_minutes", 0)),
                _format_duration_short(c.get("avg_session_minutes", 0)),
            ])

        if show_description:
            row.append("" if compact else c.get("description") or "")

        table.add_row(*row)

    return table


def tags_table(tags: List[Dict[str, Any]], show_color: bool = False, *, compact: bool = False) -> Table:
    """Render a table of tags with optional stats."""
    table = Table(show_header=True, header_style="autumn.title", padding=(0, 1))
    table.add_column("ID", style="autumn.id", no_wrap=True, justify="right")
    table.add_column("Name", style="autumn.note", no_wrap=True)

    has_stats = not compact and tags and tags[0].get("project_count", 0) is not None

    if has_stats:
        table.add_column("Projects", justify="right")
        table.add_column("Sessions", justify="right")
        table.add_column("Total Time", style="autumn.duration", justify="right")
        table.add_column("Avg Session", justify="right")

    if show_color:
        table.add_column("Color", style="autumn.muted", no_wrap=True)

    for t in tags:
        tid = t.get("id")
        name = t.get("name", "")

        row = [str(tid) if tid is not None else "-", name]

        if has_stats:
            row.extend([
                str(t.get("project_count", 0)),
                str(t.get("session_count", 0)),
                _format_duration_short(t.get("total_minutes", 0)),
                _format_duration_short(t.get("avg_session_minutes", 0)),
            ])

        if show_color:
            row.append("" if compact else t.get("color") or "")

        table.add_row(*row)

    return table


def subprojects_table(
    project_name: str, subprojects: List[Dict], show_descriptions: bool = False
) -> Table:
    """Create a Rich table for subprojects of a specific project."""
    table = Table(
        show_header=True,
        header_style="autumn.title",
        show_lines=show_descriptions,  # Add lines between rows if descriptions are shown
        expand=False,
        title=f"[autumn.label]Project:[/] [autumn.project]{project_name}[/]",
        title_justify="left",
        padding=(0, 1),
    )

    table.add_column(
        "Subproject", no_wrap=False
    )  # Wrap for descriptions, style moved to cells
    table.add_column(
        "Total Time", style="autumn.duration", justify="right", no_wrap=True
    )
    table.add_column("Last Active", style="autumn.time", no_wrap=True)
    table.add_column("Sessions", style="autumn.muted", justify="right", no_wrap=True)

    if not subprojects:
        table.add_row("No subprojects found.", "-", "-", "-")
        return table

    for sub in subprojects:
        name = sub.get("name") or ""
        if sub.get("completed_at"):
            name += " (done)"
        desc = sub.get("description") or ""
        total_time = sub.get("total_minutes") or 0
        last_active = sub.get("last_activity")
        session_count = sub.get("session_count") or 0

        # Format name cell with description if requested
        if show_descriptions and desc:
            name_text = Text(name, style="autumn.subproject")
            desc_md = Markdown(desc, style="autumn.description")
            name_cell = Group(name_text, desc_md)
        else:
            name_cell = f"[autumn.subproject]{name}[/]"

        total_str = (
            format_duration_minutes(float(total_time)) if total_time else "0m"
        )
        last_str = format_day_date(last_active) if last_active else "-"
        sessions_str = str(session_count) if session_count is not None else "-"

        table.add_row(name_cell, total_str, last_str, sessions_str)

    return table


def subproject_tally_rows(entries: List[Dict]) -> List[Dict]:
    """Fold residual time into one 'no subproject' row at the end."""
    rows = []
    residual = 0
    for entry in entries:
        if entry.get("kind") == "residual" or entry.get("name") is None:
            residual += entry.get("total_minutes") or 0
        else:
            rows.append(entry)
    if residual:
        rows.append({"name": "no subproject", "total_minutes": residual})
    return rows


def format_session_reading(reading: dict) -> str:
    """'Weight: 64.5 kg' for the reading logged with a session."""
    unit = reading.get("unit") or ""
    value = f"{reading.get('value'):g}"
    spaced = f"{value}{unit}" if unit[:1] in ("%", "°") else f"{value} {unit}".strip()
    return f"[autumn.label]{reading.get('name') or 'Reading'}:[/] {spaced}"
