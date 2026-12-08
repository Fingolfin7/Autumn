from autumn_cli.utils.banner import cell_len_markup, pad_right_markup

from autumn_cli.utils.log_render import render_sessions_list, render_active_timers_list
from datetime import datetime, timedelta, timezone
from rich.console import Console

# Use a non-color console for stable capture assertions.
_plain_console = Console(color_system=None, width=200)


def test_logs_match_old_style_and_include_notes():
    sessions = [
        {
            'id': 1,
            'project': {'name': 'Project A'},
            'subproject_allocations': [{'name': 'Sub1'}],
            'start': '2026-01-01T10:00:00',
            'end': '2026-01-01T11:00:00',
            'duration_minutes': 60,
            'note': 'Did some work\nwith a newline',
        },
        {
            'id': 2,
            'project': {'name': 'Project A'},
            'subproject_allocations': [],
            'start': '2026-01-01T12:00:00',
            'end': '2026-01-01T12:30:00',
            'duration_minutes': 30,
            'note': '',
        },
    ]

    with _plain_console.capture() as capture:
        _plain_console.print(render_sessions_list(sessions))
    rendered = capture.get()

    # Date header is plain and underlined; ensure it appears.
    assert "Thursday 01 January 2026" in rendered

    # Line format: HH:MM:SS to HH:MM:SS \t <dur>  <project> <subs> -> <note>
    assert "10:00:00" in rendered and "11:00:00" in rendered
    assert "Project A" in rendered
    assert "Sub1" in rendered

    # Notes included + sanitized + uses arrow
    assert "->" in rendered
    assert "Did some work with a newline" in rendered
    assert "Did some work\nwith a newline" not in rendered

    # Subprojects are bracketed
    assert "[Sub1]" in rendered


def test_logs_can_include_session_ids_when_requested():
    sessions = [
        {
            'id': 42,
            'project': {'name': 'Project A'},
            'subproject_allocations': [],
            'start': '2026-01-01T10:00:00',
            'end': '2026-01-01T11:00:00',
            'duration_minutes': 60,
            'note': '',
        }
    ]

    with _plain_console.capture() as capture:
        _plain_console.print(render_sessions_list(sessions, show_ids=True))
    rendered = capture.get()

    assert "#42" in rendered


def test_status_matches_old_style_without_end_and_with_duration():
    active_sessions = [
        {
            'id': 10,
            'project': {'name': 'Project Active'},
            'subproject_allocations': [{'name': 'SubX'}],
            'start': '2026-01-03T10:00:00',
            'elapsed_minutes': 125,
            'active': True,
            'note': 'Still going',
        }
    ]

    with _plain_console.capture() as capture:
        _plain_console.print(render_active_timers_list(active_sessions))
    rendered = capture.get()

    assert "Started" in rendered
    assert "Project Active" in rendered
    assert "[SubX]" in rendered
    assert " ago" in rendered
    assert "2h" in rendered and "5m" in rendered
    assert "End" not in rendered


def test_status_shows_remaining_server_auto_stop_time():
    active_sessions = [
        {
            'id': 10,
            'project': {'name': 'Project Active'},
            'elapsed_minutes': 1,
            'active': True,
            'auto_stop_at': (datetime.now(timezone.utc) + timedelta(minutes=12)).isoformat(),
        }
    ]

    with _plain_console.capture() as capture:
        _plain_console.print(render_active_timers_list(active_sessions))
    rendered = capture.get()

    assert "auto-stops in 12m" in rendered


def test_markdown_notes_support_single_tilde_strikethrough():
    sessions = [
        {
            'id': 5,
            'project': {'name': 'Project A'},
            'subproject_allocations': [],
            'start': '2026-01-01T10:00:00',
            'end': '2026-01-01T11:00:00',
            'duration_minutes': 60,
            'note': 'before ~removed~ after',
        }
    ]

    with _plain_console.capture() as capture:
        for item in render_sessions_list(sessions, markdown_notes=True):
            _plain_console.print(item)
    rendered = capture.get()

    # Terminal text still includes the content; we mainly verify this doesn't
    # render literal single-tilde markers in markdown mode.
    assert "before removed after" in rendered
    assert "~removed~" not in rendered


def test_markdown_notes_only_convert_bounded_single_tilde_strikethrough():
    sessions = [
        {
            'id': 5,
            'project': {'name': 'Project A'},
            'subproject_allocations': [],
            'start': '2026-01-01T10:00:00',
            'end': '2026-01-01T11:00:00',
            'duration_minutes': 60,
            'note': 'keep a~b~c and ~ spaced ~ but convert ~removed~.',
        }
    ]

    with _plain_console.capture() as capture:
        for item in render_sessions_list(sessions, markdown_notes=True):
            _plain_console.print(item)
    rendered = capture.get()

    assert "a~b~c" in rendered
    assert "~ spaced ~" in rendered
    assert "convert removed." in rendered
    assert "~removed~" not in rendered


def test_pad_right_markup_produces_exact_cell_width_for_emoji_and_markup() -> None:
    console = Console(width=120, force_terminal=True, color_system=None)

    title_line = "  🍁 [bold]autumn[/]"
    greeting_line = "  Good afternoon [bold]Henry[/]! Back to Daily Summaries."

    width = max(
        cell_len_markup(title_line, console=console),
        cell_len_markup(greeting_line, console=console),
    )

    padded_title = pad_right_markup(title_line, width, console=console)
    padded_greeting = pad_right_markup(greeting_line, width, console=console)

    assert cell_len_markup(padded_title, console=console) == width
    assert cell_len_markup(padded_greeting, console=console) == width
