"""Resume the most recently worked-on project."""

from __future__ import annotations

import click
from rich.markup import escape

from ..api_client import APIClient, APIError
from ..utils.console import console
from ..utils.formatters import session_project_name, session_subproject_names


@click.command("resume")
@click.option(
    "--stop-current/--no-stop-current",
    default=False,
    help="If a timer is currently active, stop it before resuming.",
)
@click.option(
    "--with-subprojects/--no-with-subprojects",
    "-s",
    default=False,
    help="Also resume the last session's subprojects (if any).",
)
def resume(stop_current: bool, with_subprojects: bool) -> None:
    """Start a new timer for the most recently worked-on project."""
    stopped_timer_id = None
    try:
        client = APIClient()

        timers = client.get_timer_status()

        timer_id = None
        if timers:
            if not stop_current:
                raise APIError(
                    "An active timer is running. Use --stop-current to stop it before resuming."
                )
            # Remember the same timer a bare stop would select.
            timer_id = client.newest_timer(timers).get("id")
            if timer_id is None:
                raise APIError("Could not identify the current timer.")

        # Select the completed session before the running one can enter history.
        logs = client.search_sessions(limit=1, ordering="newest")
        if not logs:
            raise APIError("No saved sessions found to resume.")

        s0 = logs[0]
        project = session_project_name(s0)
        if not project:
            raise APIError("Could not determine last project.")

        subprojects = None
        if with_subprojects:
            subprojects = session_subproject_names(s0) or None

        if timer_id is not None:
            client.stop_timer(session_id=timer_id)
            stopped_timer_id = timer_id

        session = client.start_timer(project, subprojects=subprojects)
        console.print(f"[autumn.ok]Resumed[/] [autumn.project]{escape(project)}[/] (Session ID: {session.get('id')})")

    except APIError as e:
        if stopped_timer_id is not None:
            console.print(f"Stopped timer #{stopped_timer_id} before the resume failed.")
        console.print(f"[autumn.err]Error:[/] {escape(str(e))}")
        raise click.Abort()
