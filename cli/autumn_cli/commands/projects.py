"""Project commands for Autumn CLI."""

import click
from datetime import date, datetime, timezone
from ..utils.duration_parse import parse_duration_to_seconds
from typing import Optional
from ..api_client import APIClient, APIError
from ..utils.formatters import projects_tables, subprojects_table
from ..utils.console import console
from ..utils.projects_cache import clear_cached_projects
from ..utils.meta_cache import clear_cached_snapshot

from ..utils.cli_options import date_range_options, period_option
from ..utils.resolvers import (
    resolve_context_param,
    resolve_project_name,
    resolve_project_param,
    resolve_tag_params,
)


def _resolve_excluded_projects(client: APIClient, exclude: tuple) -> Optional[list[str]]:
    if not exclude:
        return None
    return [resolve_project_name(client, project) for project in exclude]


def _split_tags(values) -> list[str]:
    """Accept repeated and comma-separated tags: -t a -t b or -t a,b."""
    tags: list[str] = []
    for value in values or ():
        tags.extend(tag.strip() for tag in str(value).split(",") if tag.strip())
    return tags


def plan_options(func):
    options = [
        click.option("--due", help="Due date (YYYY-MM-DD)"),
        click.option("--clear-due", is_flag=True, help="Clear the due date"),
        click.option("--budget", help="Time budget (hours by default, or 40h/90m)"),
        click.option("--clear-budget", is_flag=True, help="Clear the time budget"),
        click.option("--metric", help="Metric name"),
        click.option("--unit", help="Metric unit"),
        click.option("--kind", type=click.Choice(["total", "latest"]), help="Metric aggregation"),
        click.option("--start", type=float, help="Metric starting value"),
        click.option("--target", type=float, help="Metric target value"),
        click.option("--clear-metric", is_flag=True, help="Remove the metric"),
    ]
    for option in reversed(options):
        func = option(func)
    return func


def plan_values(due, clear_due, budget, clear_budget, metric, unit, kind, start, target, clear_metric):
    if due and clear_due or budget and clear_budget or clear_metric and any(x is not None for x in (metric, unit, kind, start, target)):
        raise click.UsageError("A value and its clear option cannot be combined.")
    result = {}
    if due:
        try:
            result["due_date"] = date.fromisoformat(due).isoformat()
        except ValueError:
            raise click.BadParameter("Use YYYY-MM-DD.", param_hint="--due")
    elif clear_due:
        result["due_date"] = None
    if budget:
        try:
            seconds = parse_duration_to_seconds(budget if not budget.isdigit() else budget + "h")
            if seconds % 60:
                raise ValueError("Budget must be a whole number of minutes")
            result["estimate_minutes"] = seconds // 60
        except ValueError as exc:
            raise click.BadParameter(str(exc), param_hint="--budget")
    elif clear_budget:
        result["estimate_minutes"] = None
    if clear_metric:
        result["metric"] = None
    elif any(x is not None for x in (metric, unit, kind, start, target)):
        if not metric or unit is None or not kind:
            raise click.UsageError("A metric replacement needs --metric, --unit and --kind; include --start and --target if desired.")
        result["metric"] = {"name": metric, "unit": unit, "kind": kind, "start_value": start, "target_value": target}
    return result


def _duration(minutes):
    minutes = int(minutes)
    hours, remainder = divmod(minutes, 60)
    return (f"{hours}h" if hours else "") + (f" {remainder}m" if hours and remainder else f"{remainder}m" if not hours else "")


@click.command()
@click.option(
    "--status",
    "-S",
    type=click.Choice(["all", "active", "paused", "complete", "archived"]),
    default=None,
    help="Filter by status (default: active, or all when searching)",
)
@click.option("--context", "-c", help="Filter by context name")
@click.option("--exclude", "-x", multiple=True, help="Exclude project by name (repeatable)")
@click.option(
    "--tag", "-t", multiple=True, help="Filter by tag (can be used multiple times)"
)
@date_range_options
@click.option(
    "--pick", is_flag=True, help="Interactively pick context/tags if not provided"
)
@click.option("--desc", "-d", is_flag=True, help="Show project descriptions")
@click.option(
    "--search",
    "-q",
    help="Search project names, subprojects, descriptions and session notes",
)
@click.option(
    "--related",
    is_flag=True,
    help="With --search, also include projects that match by meaning",
)
def projects_list(
    status: Optional[str],
    context: Optional[str],
    exclude: tuple,
    tag: tuple,
    start_date: Optional[str],
    end_date: Optional[str],
    pick: bool,
    desc: bool,
    search: Optional[str],
    related: bool,
):
    """List projects grouped by status (default: active).

    \b
    Examples:
      autumn projects -S all
      autumn projects -c Work -t client
      autumn projects -q "garden" --related
    """

    status = status or ("all" if search else "active")
    try:
        client = APIClient()
        excluded_projects = _resolve_excluded_projects(client, exclude)

        # If search is provided, use the search endpoint instead
        if search:
            # When searching, status filter is optional (pass None for "all")
            search_status = None if status == "all" else status
            related_kwargs = {"related": True} if related else {}
            if excluded_projects:
                result = client.list_projects_flat(
                    status=search_status,
                    search=search,
                    exclude=excluded_projects,
                    compact=False,
                    **related_kwargs,
                )
            else:
                result = client.search_projects(
                    search, status=search_status, **related_kwargs
                )
            if isinstance(result, list):
                projects = result
            else:
                projects = result.get("projects", [])

            if related and client.related_search_status() == "unavailable":
                console.print(
                    "[autumn.muted]Related matches were unavailable (they need AI "
                    "features and an OpenAI key on your account).[/]"
                )
            if not projects:
                console.print(f"[dim]No projects found matching '{search}'.[/]")
                return

            # Display search results as a simple list
            from rich.table import Table
            table = Table(title=f"Projects matching '{search}'", show_header=True)
            table.add_column("Project", style="autumn.project")
            table.add_column("Status")
            if desc:
                table.add_column("Description")

            for proj in projects:
                name = proj.get("name") or proj.get("project")
                proj_status = proj.get("status", "")
                description = proj.get("description", "") if desc else None

                # Style status
                status_style = {
                    "active": "autumn.ok",
                    "paused": "autumn.paused",
                    "complete": "autumn.warn",
                    "archived": "dim",
                }.get(proj_status, "")

                row = [name, f"[{status_style}]{proj_status}[/]"]
                if desc:
                    row.append(description or "")
                table.add_row(*row)

            console.print(table)
            return

        meta = client.get_discovery_meta(ttl_seconds=300, refresh=False)
        contexts_payload = meta.get("contexts", [])
        tags_payload = meta.get("tags", [])

        if pick:
            from ..utils.pickers import pick_context, pick_tag

            if not context:
                chosen = pick_context(client)
                context = chosen or context

            if not tag:
                chosen = pick_tag(client)
                tag = tuple([chosen]) if chosen else tag

        ctx_res = resolve_context_param(context=context, contexts=contexts_payload)
        tag_resolved, _tag_warnings = resolve_tag_params(
            tags=list(tag) if tag else None, known_tags=tags_payload
        )

        result = client.list_projects_grouped(
            start_date=start_date,
            end_date=end_date,
            context=ctx_res.value,
            tags=tag_resolved or None,
            exclude=excluded_projects,
        )

        projects_data = result.get("projects", {})
        summary = result.get("summary", {})

        # Filter by status if requested (use "all" to show every type)
        if status and status != "all":
            filtered_projects = {status: projects_data.get(status, [])}
            result["projects"] = filtered_projects

        tables = projects_tables(result, show_descriptions=desc)

        if not tables:
            console.print("[dim]No projects found.[/]")
        else:
            for table in tables:
                console.print(table)
                console.print()
    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


@click.command()
@click.argument("project", required=False)
@click.option("--desc", "-d", is_flag=True, help="Show subproject descriptions")
@click.option("--search", "-q", help="Search subprojects by name")
def subprojects(project: Optional[str], desc: bool, search: Optional[str]):
    """List a project's subprojects (pick the project if omitted)."""

    try:
        client = APIClient()
        if not project:
            from ..utils.pickers import pick_project

            project = pick_project(client)
            if not project:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        resolved_project = resolve_project_name(client, project)

        # If search is provided, use the search endpoint
        if search:
            result = client.search_subprojects(resolved_project, search)
            if isinstance(result, list):
                subs = result
            else:
                subs = result.get("subprojects", [])

            if not subs:
                console.print(f"[dim]No subprojects found matching '{search}' in {resolved_project}.[/]")
                return

            # Display search results
            from rich.table import Table
            table = Table(title=f"Subprojects matching '{search}' in {resolved_project}", show_header=True)
            table.add_column("Subproject", style="autumn.subproject")
            if desc:
                table.add_column("Description")

            for sub in subs:
                name = sub.get("name") if isinstance(sub, dict) else sub
                description = sub.get("description", "") if isinstance(sub, dict) and desc else None

                row = [name]
                if desc:
                    row.append(description or "")
                table.add_row(*row)

            console.print(table)
            return

        # Use list_subprojects endpoint - requesting non-compact to get full metadata
        result = client.list_subprojects(resolved_project, compact=False)

        # If the API explicitly returns ok: false, show the error.
        # Otherwise, assume it's a successful response (either a list or a dict).
        if isinstance(result, dict) and result.get("ok") is False:
            raise click.ClickException(result.get("error", "Unknown error"))

        # Check if result is a list (non-compact) or dict
        if isinstance(result, list):
            subs = result
        else:
            subs = result.get("subprojects") or result.get("subs") or []

        # API now returns session_count and total_minutes directly in non-compact mode
        table = subprojects_table(resolved_project, subs, show_descriptions=desc)
        console.print(table)

    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


@click.command()
@click.argument("project")
@click.option("--subproject", "-s", help="Create a subproject instead (requires existing project)")
@click.option("--description", "-d", help="Project/subproject description")
@click.option("--context", "-c", "context", help="Existing context name for a new project")
@click.option(
    "--tag", "--tags", "-t", "tags", multiple=True,
    help="Tag for a new project (repeatable or comma-separated)",
)
@click.option("--pick", is_flag=True, help="Interactively pick parent project for subproject")
@plan_options
def new_project(project: str, subproject: Optional[str], description: Optional[str], context: Optional[str], tags: tuple, pick: bool, **plan):
    """Create a new project or subproject.

    \b
    Examples:
      autumn new "My Project" -c Work -t client -t urgent
      autumn new "My Project" -s "Subproject Name"
    """
    try:
        values = plan_values(**plan)
        if (subproject or pick) and values:
            raise click.UsageError("Planning options apply to projects, not subprojects.")
        client = APIClient()

        if subproject or pick:
            # Creating a subproject - project arg is the parent
            parent_project = project

            if pick:
                from ..utils.pickers import pick_project
                picked = pick_project(client, label="parent project")
                if picked:
                    parent_project = picked
                elif not project:
                    console.print("[autumn.warn]No parent project selected.[/]")
                    raise click.Abort()

            resolved_parent = resolve_project_name(client, parent_project)

            if not subproject:
                subproject = click.prompt("Subproject name")

            result = client.create_subproject(resolved_parent, subproject, description)

            if result.get("ok") is False:
                console.print(f"[autumn.err]Error:[/] {result.get('error', 'Unknown error')}")
                raise click.Abort()

            console.print(f"[autumn.ok]Subproject created:[/] [autumn.subproject]{subproject}[/]")
            console.print(f"[autumn.label]Parent:[/] [autumn.project]{resolved_parent}[/]")
            if description:
                console.print(f"[autumn.label]Description:[/] {description}")
        else:
            # Creating a project
            tag_list = _split_tags(tags) or None
            result = client.create_project(project, description, context=context, tags=tag_list, **values)

            console.print(f"[autumn.ok]Project created:[/] [autumn.project]{project}[/]")
            if description:
                console.print(f"[autumn.label]Description:[/] {description}")
            if context:
                console.print(f"[autumn.label]Context:[/] {context}")
            if tag_list:
                console.print(f"[autumn.label]Tags:[/] {', '.join(tag_list)}")
    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


VALID_STATUSES = ["active", "paused", "complete", "archived"]


@click.command()
@click.argument("project", required=False)
@click.argument("status", required=False, type=click.Choice(VALID_STATUSES, case_sensitive=False))
@click.option("--pick", is_flag=True, help="Interactively pick project")
def mark(project: Optional[str], status: Optional[str], pick: bool):
    """Mark a project's status (active, paused, complete, archived).

    \b
    Examples:
      autumn mark "Old Project" complete
      autumn mark "Side Project" paused
      autumn mark --pick  # interactive selection
    """
    try:
        client = APIClient()

        # Interactive picker for project
        if pick or not project:
            from ..utils.pickers import pick_project
            picked = pick_project(client, label="project to mark")
            if picked:
                project = picked
            elif not project:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        resolved_project = resolve_project_name(client, project)

        # Prompt for status if not provided
        if not status:
            console.print("[autumn.label]Select status:[/]")
            for i, s in enumerate(VALID_STATUSES, 1):
                console.print(f"  {i}) {s}")
            choice = click.prompt("Enter number (1-4)", type=int)
            if 1 <= choice <= len(VALID_STATUSES):
                status = VALID_STATUSES[choice - 1]
            else:
                console.print("[autumn.err]Invalid choice.[/]")
                raise click.Abort()

        result = client.mark_project_status(resolved_project, status)

        if result.get("ok"):
            console.print(f"[autumn.ok]Project marked:[/] [autumn.project]{resolved_project}[/] → [autumn.label]{status}[/]")
        else:
            console.print(f"[autumn.err]Error:[/] {result.get('error', 'Unknown error')}")
            raise click.Abort()
    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


@click.command()
@click.argument("old_name", required=False)
@click.argument("new_name", required=False)
@click.option("--project", "-p", help="Parent project (for renaming subprojects)")
@click.option("--pick", is_flag=True, help="Interactively pick project/subproject")
def rename(old_name: Optional[str], new_name: Optional[str], project: Optional[str], pick: bool):
    """Rename a project or subproject.

    \b
    Examples:
      autumn rename "Old Name" "New Name"
      autumn rename "OldSub" "NewSub" -p "Parent Project"
    """
    try:
        client = APIClient()

        if project or pick:
            # Renaming a subproject
            if pick:
                from ..utils.pickers import pick_project, pick_subproject
                if not project:
                    project = pick_project(client, label="parent project")
                    if not project:
                        console.print("[autumn.warn]No project selected.[/]")
                        raise click.Abort()

            resolved_project = resolve_project_name(client, project)

            if pick and not old_name:
                from ..utils.pickers import pick_subproject
                old_name = pick_subproject(client, resolved_project, label="subproject to rename")
                if not old_name:
                    console.print("[autumn.warn]No subproject selected.[/]")
                    raise click.Abort()

            if not old_name:
                old_name = click.prompt("Current subproject name")
            if not new_name:
                new_name = click.prompt("New subproject name")

            result = client.rename_subproject(resolved_project, old_name, new_name)

            if result.get("ok"):
                console.print(f"[autumn.ok]Subproject renamed:[/] [autumn.subproject]{old_name}[/] → [autumn.subproject]{new_name}[/]")
                console.print(f"[autumn.label]Project:[/] [autumn.project]{resolved_project}[/]")
            else:
                console.print(f"[autumn.err]Error:[/] {result.get('error', 'Unknown error')}")
                raise click.Abort()
        else:
            # Renaming a project
            if pick and not old_name:
                from ..utils.pickers import pick_project
                old_name = pick_project(client, label="project to rename")
                if not old_name:
                    console.print("[autumn.warn]No project selected.[/]")
                    raise click.Abort()

            if not old_name:
                old_name = click.prompt("Current project name")
            if not new_name:
                new_name = click.prompt("New project name")

            resolved_old = resolve_project_name(client, old_name, partial=False)

            result = client.rename_project(resolved_old, new_name)

            if result.get("ok"):
                console.print(f"[autumn.ok]Project renamed:[/] [autumn.project]{resolved_old}[/] → [autumn.project]{new_name}[/]")
            else:
                console.print(f"[autumn.err]Error:[/] {result.get('error', 'Unknown error')}")
                raise click.Abort()
    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


@click.command("delete-project")
@click.argument("project", required=False)
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt")
@click.option("--pick", is_flag=True, help="Interactively pick project")
def delete_project(project: Optional[str], yes: bool, pick: bool):
    """Delete a project and all its sessions.

    WARNING: This is destructive and cannot be undone!
    """
    try:
        client = APIClient()

        if pick or not project:
            from ..utils.pickers import pick_project
            picked = pick_project(client, label="project to delete")
            if picked:
                project = picked
            elif not project:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        resolved_project = resolve_project_name(client, project)

        if not yes:
            console.print(f"[autumn.warn]WARNING:[/] This will permanently delete project [autumn.project]{resolved_project}[/] and all its sessions!")
            confirm = click.confirm("Are you sure?", default=False)
            if not confirm:
                console.print("[dim]Cancelled.[/]")
                return

        result = client.delete_project(resolved_project)

        if result.get("ok"):
            console.print(f"[autumn.ok]Deleted project:[/] [autumn.project]{resolved_project}[/]")
        else:
            console.print(f"[autumn.err]Error:[/] {result.get('error', 'Unknown error')}")
            raise click.Abort()
    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


@click.command("delete-sub")
@click.argument("project", required=False)
@click.argument("subproject", required=False)
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt")
@click.option("--pick", is_flag=True, help="Interactively pick project/subproject")
def delete_sub(project: Optional[str], subproject: Optional[str], yes: bool, pick: bool):
    """Delete a subproject from a project.

    WARNING: This is destructive and cannot be undone!
    """
    try:
        client = APIClient()

        if pick or not project:
            from ..utils.pickers import pick_project
            picked = pick_project(client, label="parent project")
            if picked:
                project = picked
            elif not project:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        resolved_project = resolve_project_name(client, project)

        if pick or not subproject:
            from ..utils.pickers import pick_subproject
            picked = pick_subproject(client, resolved_project, label="subproject to delete")
            if picked:
                subproject = picked
            elif not subproject:
                console.print("[autumn.warn]No subproject selected.[/]")
                raise click.Abort()

        if not yes:
            console.print(f"[autumn.warn]WARNING:[/] This will permanently delete subproject [autumn.subproject]{subproject}[/] from [autumn.project]{resolved_project}[/]!")
            confirm = click.confirm("Are you sure?", default=False)
            if not confirm:
                console.print("[dim]Cancelled.[/]")
                return

        result = client.delete_subproject(resolved_project, subproject)

        if result.get("ok"):
            console.print(f"[autumn.ok]Deleted subproject:[/] [autumn.subproject]{subproject}[/] from [autumn.project]{resolved_project}[/]")
        else:
            console.print(f"[autumn.err]Error:[/] {result.get('error', 'Unknown error')}")
            raise click.Abort()
    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


@click.command()
@click.argument("project", required=False)
@period_option(help_suffix=" (default: all time)")
@date_range_options
@click.option("--context", "-c", help="Only sessions in this context")
@click.option("--tag", "-t", multiple=True, help="Only projects with this tag (repeatable)")
@click.option("--pick", is_flag=True, help="Interactively pick project")
def totals(
    project: Optional[str],
    period: Optional[str],
    start_date: Optional[str],
    end_date: Optional[str],
    context: Optional[str],
    tag: tuple,
    pick: bool,
):
    """Show time totals for a project and its subprojects.

    \b
    Examples:
      autumn totals "My Project"
      autumn totals "My Project" -P month
      autumn totals "My Project" --since 2026-01-01
      autumn totals --pick
    """
    if period and not start_date and not end_date:
        from ..utils.periods import period_to_dates

        start_date, end_date = period_to_dates(period)
    try:
        client = APIClient()

        if pick or not project:
            from ..utils.pickers import pick_project
            picked = pick_project(client, label="project")
            if picked:
                project = picked
            elif not project:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        resolved_project = resolve_project_name(client, project)

        filter_kwargs = {}
        if context:
            filter_kwargs["context"] = context
        if tag:
            filter_kwargs["tags"] = list(tag)
        result = client.get_project_totals(
            resolved_project, start_date=start_date, end_date=end_date, **filter_kwargs
        )

        project_name = result.get("project", resolved_project)
        total_minutes = result.get("total", 0)
        subs = result.get("subs", [])

        # Format total time
        hours = int(total_minutes // 60)
        mins = int(total_minutes % 60)
        if hours > 0:
            total_str = f"{hours}h {mins}m"
        else:
            total_str = f"{mins}m"

        console.print(f"[autumn.label]Project:[/] [autumn.project]{project_name}[/]")
        console.print(f"[autumn.label]Total:[/] [autumn.duration]{total_str}[/] ({total_minutes:.1f} minutes)")

        if subs:
            console.print()
            console.print("[autumn.label]Subprojects:[/]")
            for sub_name, sub_minutes in subs:
                sub_hours = int(sub_minutes // 60)
                sub_mins = int(sub_minutes % 60)
                if sub_hours > 0:
                    sub_str = f"{sub_hours}h {sub_mins}m"
                else:
                    sub_str = f"{sub_mins}m"
                pct = (sub_minutes / total_minutes * 100) if total_minutes > 0 else 0
                console.print(f"  [autumn.subproject]{sub_name}[/]: [autumn.duration]{sub_str}[/] ({pct:.1f}%)")
    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


class _ProjectGroup(click.Group):
    """Route legacy `project <name>` calls to the hidden show command."""

    def parse_args(self, ctx: click.Context, args: list) -> list:
        if "--help" not in args and "-h" not in args:
            commands = set(self.list_commands(ctx))
            first_positional = next((arg for arg in args if not arg.startswith("-")), None)
            if first_positional is None or first_positional not in commands:
                args.insert(0, "show")
        return super().parse_args(ctx, args)


@click.group("project", cls=_ProjectGroup)
def project_details() -> None:
    """Show one project's details, or edit its metadata.

    \b
    Examples:
      autumn project Autumn          # same as: autumn project show Autumn
      autumn project edit Autumn -c Work -t client
    """


def _show_project_details(name: Optional[str], pick: bool) -> None:
    """Show detailed information about a single project.

    Examples:
        autumn project "My Project"
        autumn project --pick
    """
    try:
        client = APIClient()

        if pick or not name:
            from ..utils.pickers import pick_project
            picked = pick_project(client, label="project")
            if picked:
                name = picked
            elif not name:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        resolved_name = resolve_project_name(client, name)

        result = client.get_project(resolved_name)

        # Extract project details
        project_name = result.get("name") or result.get("project") or resolved_name
        status = result.get("status", "unknown")
        description = result.get("description", "")
        total_minutes = result.get("total_time") or result.get("total") or 0
        session_count = result.get("session_count", 0)
        avg_session = result.get("avg_session_duration") or result.get("avg_session", 0)
        context_name = result.get("context") or result.get("context_name")
        tags = result.get("tags", [])
        created = result.get("created") or result.get("created_at")
        subprojects_list = result.get("subprojects", [])

        # Format total time
        hours = int(total_minutes // 60)
        mins = int(total_minutes % 60)
        if hours > 0:
            total_str = f"{hours}h {mins}m"
        else:
            total_str = f"{mins}m"

        # Format avg session
        avg_mins = int(avg_session)
        avg_str = f"{avg_mins}m" if avg_mins > 0 else "-"

        # Status styling
        status_style = {
            "active": "autumn.ok",
            "paused": "autumn.paused",
            "complete": "autumn.warn",
            "archived": "dim",
        }.get(status, "")

        console.print(f"[autumn.label]Project:[/] [autumn.project]{project_name}[/]")
        console.print(f"[autumn.label]Status:[/] [{status_style}]{status}[/]")

        if description:
            console.print(f"[autumn.label]Description:[/] {description}")

        console.print(f"[autumn.label]Total time:[/] [autumn.duration]{total_str}[/] ({total_minutes:.1f} minutes)")
        if result.get("due_date"):
            due = date.fromisoformat(result["due_date"])
            days = (due - date.today()).days
            relative = f"in {days} days" if days > 0 else f"{-days} days late" if days < 0 else "today"
            console.print(f"[autumn.label]Due:[/] {due} ({relative})")
        if result.get("estimate_minutes") is not None:
            console.print(f"[autumn.label]Budget:[/] {_duration(total_minutes)} of {_duration(result['estimate_minutes'])}")
        metric = result.get("metric")
        if metric:
            current = (result.get("metric_summary") or {}).get("current")
            unit = metric.get("unit") or ""
            value = f"{current:g} {unit}" if current is not None else "no readings"
            target = metric.get("target_value")
            if target is not None:
                value += f" → target {target:g} {unit}"
            console.print(f"[autumn.label]{metric['name']}:[/] {value}")
        console.print(f"[autumn.label]Sessions:[/] {session_count}")
        console.print(f"[autumn.label]Avg session:[/] {avg_str}")

        if context_name:
            console.print(f"[autumn.label]Context:[/] {context_name}")

        if tags:
            tag_names = [t.get("name") if isinstance(t, dict) else t for t in tags]
            console.print(f"[autumn.label]Tags:[/] {', '.join(tag_names)}")

        if created:
            console.print(f"[autumn.label]Created:[/] [autumn.time]{created}[/]")

        if subprojects_list:
            sub_names = [(s.get("name", "") + (" (done)" if s.get("completed_at") else "")) if isinstance(s, dict) else s for s in subprojects_list]
            console.print(f"[autumn.label]Subprojects:[/] {len(sub_names)}")
            for sub in sub_names[:10]:  # Show first 10
                console.print(f"  [autumn.subproject]{sub}[/]")
            if len(sub_names) > 10:
                console.print(f"  [dim]... and {len(sub_names) - 10} more[/]")

    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


@project_details.command("show")
@click.argument("name", required=False)
@click.option("--pick", is_flag=True, help="Interactively pick project")
def project_show(name: Optional[str], pick: bool) -> None:
    """Show detailed information about a single project."""
    _show_project_details(name, pick)


def _grouped_project_items(result: dict) -> list[dict]:
    """Flatten the grouped project response for metadata edits."""
    projects = result.get("projects", {})
    if isinstance(projects, list):
        return [item for item in projects if isinstance(item, dict)]
    items: list[dict] = []
    if isinstance(projects, dict):
        for group in projects.values():
            if isinstance(group, list):
                items.extend(item for item in group if isinstance(item, dict))
    return items


@project_details.command("edit")
@click.argument("name")
@click.option("--description", "-d", "description", help="New description (pass an empty string to clear)")
@click.option("--context", "-c", "context", help="Set context by name")
@click.option("--clear-context", is_flag=True, help="Remove the current context")
@click.option("--tags", "tags", help="Comma-separated complete replacement tag list")
@click.option("--add-tag", "-t", "add_tags", multiple=True, help="Add a tag (repeatable)")
@click.option("--remove-tag", "-T", "remove_tags", multiple=True, help="Remove a tag (repeatable)")
@plan_options
def project_edit(
    name: str,
    description: Optional[str],
    context: Optional[str],
    clear_context: bool,
    tags: Optional[str],
    add_tags: tuple,
    remove_tags: tuple,
    **plan,
) -> None:
    """Edit a project's description, context, or tags."""
    if tags is not None and (add_tags or remove_tags):
        raise click.UsageError("--tags cannot be combined with --add-tag or --remove-tag.")
    if context is not None and clear_context:
        raise click.UsageError("--context cannot be combined with --clear-context.")
    values = plan_values(**plan)
    if (
        not values
        and description is None
        and context is None
        and not clear_context
        and tags is None
        and not add_tags
        and not remove_tags
    ):
        raise click.UsageError("Specify metadata to update.")

    try:
        client = APIClient()
        grouped = client.list_projects_grouped()
        known_projects = _grouped_project_items(grouped)
        resolved = resolve_project_param(project=name, projects=known_projects, partial=True)
        if resolved.warning:
            console.print(f"[autumn.warn]Warning:[/] {resolved.warning}")
        if resolved.note:
            console.print(f"[autumn.muted]{resolved.note}[/]")
        project_name = resolved.value or name
        current = next(
            (item for item in known_projects if item.get("name") == project_name), {}
        )

        update: dict = dict(values)
        if description is not None:
            update["description"] = description
        if context is not None:
            update["context"] = context
        elif clear_context:
            update["context"] = None

        if tags is not None:
            update["tags"] = [tag.strip() for tag in tags.split(",") if tag.strip()]
        elif add_tags or remove_tags:
            current_tags = current.get("tags", []) or []
            current_names = [tag.get("name") if isinstance(tag, dict) else tag for tag in current_tags]
            remove_keys = {tag.strip().casefold() for tag in remove_tags if tag.strip()}
            final_tags = [tag for tag in current_names if tag and tag.casefold() not in remove_keys]
            final_keys = {tag.casefold() for tag in final_tags}
            for tag in add_tags:
                clean = tag.strip()
                if clean and clean.casefold() not in final_keys:
                    final_tags.append(clean)
                    final_keys.add(clean.casefold())
            update["tags"] = final_tags

        result = client.update_project_metadata(project_name, **update)
        clear_cached_projects()
        clear_cached_snapshot()
        updated = result.get("project", {})
        shown_name = updated.get("name") or updated.get("p") or project_name
        console.print(f"[autumn.ok]Project metadata updated:[/] [autumn.project]{shown_name}[/]")
        if "description" in update:
            console.print(f"[autumn.label]Description:[/] {updated.get('description', updated.get('desc', update['description'])) or '-'}")
        if "context" in update:
            console.print(f"[autumn.label]Context:[/] {updated.get('context', updated.get('ctx', update['context'])) or '-'}")
        if "tags" in update:
            returned_tags = updated.get("tags", update["tags"]) or []
            returned_names = [tag.get("name") if isinstance(tag, dict) else tag for tag in returned_tags]
            console.print(f"[autumn.label]Tags:[/] {', '.join(returned_names) or '-'}")
    except APIError as exc:
        console.print(f"[autumn.err]Error:[/] {exc}")
        raise click.Abort()


@project_details.group("readings")
def project_readings():
    """Record and manage project metric readings."""


@project_readings.command("add")
@click.argument("project")
@click.argument("value", type=float)
@click.option("--note", "-n")
def reading_add(project, value, note):
    """Record a metric value."""
    try:
        client = APIClient()
        project = resolve_project_name(client, project)
        client.create_reading(project, value, note)
        console.print(f"[autumn.ok]Reading recorded:[/] {value:g}")
    except APIError as exc:
        raise click.ClickException(str(exc))


@project_readings.command("list")
@click.argument("project")
def reading_list(project):
    """List recent metric readings."""
    try:
        client = APIClient()
        project = resolve_project_name(client, project)
        readings = client.list_readings(project).get("readings", [])
        if not readings:
            console.print("[dim]No readings.[/]")
        for reading in readings:
            console.print(f"#{reading['id']}  {reading['recorded_at']}  {reading['value']}  {reading.get('note') or ''}")
    except APIError as exc:
        raise click.ClickException(str(exc))


@project_readings.command("delete")
@click.argument("project")
@click.argument("reading_id", type=int)
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation")
def reading_delete(project, reading_id, yes):
    """Delete a reading by ID."""
    if not yes and not click.confirm(f"Delete reading #{reading_id}?", default=False):
        return
    try:
        client = APIClient()
        project = resolve_project_name(client, project)
        client.delete_reading(project, reading_id)
        console.print(f"[autumn.ok]Deleted reading:[/] #{reading_id}")
    except APIError as exc:
        raise click.ClickException(str(exc))


@project_details.command("sub-done")
@click.argument("project")
@click.argument("subproject")
@click.option("--reopen", is_flag=True, help="Reopen the subproject")
def sub_done(project, subproject, reopen):
    """Mark a subproject done, or reopen it."""
    try:
        client = APIClient()
        project = resolve_project_name(client, project)
        completed_at = None if reopen else datetime.now(timezone.utc).isoformat()
        client.set_subproject_completed(project, subproject, completed_at)
        console.print(f"[autumn.ok]Subproject {'reopened' if reopen else 'completed'}:[/] [autumn.subproject]{subproject}[/]")
    except APIError as exc:
        raise click.ClickException(str(exc))


@click.command()
@click.argument("project1", required=False)
@click.argument("project2", required=False)
@click.option("--into", required=False, help="Name for the merged project")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt")
@click.option("--pick", is_flag=True, help="Interactively pick projects")
def merge(project1: Optional[str], project2: Optional[str], into: Optional[str], yes: bool, pick: bool):
    """Merge two projects into a new one.

    All sessions and subprojects from both projects will be moved to the new project.
    The original projects will be deleted.

    \b
    Examples:
      autumn merge "Project A" "Project B" --into "Combined Project"
      autumn merge --pick --into "Merged"
    """
    try:
        client = APIClient()

        if pick or not project1:
            from ..utils.pickers import pick_project
            picked = pick_project(client, label="first project to merge")
            if picked:
                project1 = picked
            elif not project1:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        if pick or not project2:
            from ..utils.pickers import pick_project
            picked = pick_project(client, label="second project to merge")
            if picked:
                project2 = picked
            elif not project2:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        resolved_p1 = resolve_project_name(client, project1)
        resolved_p2 = resolve_project_name(client, project2)

        if not into:
            into = click.prompt("Name for the merged project")

        if not yes:
            console.print(f"[autumn.warn]WARNING:[/] This will merge [autumn.project]{resolved_p1}[/] and [autumn.project]{resolved_p2}[/] into [autumn.project]{into}[/].")
            console.print("[autumn.warn]The original projects will be deleted![/]")
            confirm = click.confirm("Are you sure?", default=False)
            if not confirm:
                console.print("[dim]Cancelled.[/]")
                return

        result = client.merge_projects(resolved_p1, resolved_p2, into)

        message = result.get("message", "Projects merged successfully")
        console.print(f"[autumn.ok]{message}[/]")

        new_proj = result.get("project", {})
        if new_proj:
            console.print(f"[autumn.label]New project:[/] [autumn.project]{new_proj.get('name', into)}[/]")

    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()


@click.command("merge-subs")
@click.argument("project", required=False)
@click.argument("subproject1", required=False)
@click.argument("subproject2", required=False)
@click.option("--into", required=False, help="Name for the merged subproject")
@click.option("--yes", "-y", is_flag=True, help="Skip confirmation prompt")
@click.option("--pick", is_flag=True, help="Interactively pick project/subprojects")
def merge_subs(project: Optional[str], subproject1: Optional[str], subproject2: Optional[str], into: Optional[str], yes: bool, pick: bool):
    """Merge two subprojects into a new one within a project.

    All sessions from both subprojects will be moved to the new subproject.
    The original subprojects will be deleted.

    \b
    Examples:
      autumn merge-subs "My Project" "Frontend" "UI" --into "Frontend UI"
      autumn merge-subs --pick --into "Merged"
    """
    try:
        client = APIClient()

        if pick or not project:
            from ..utils.pickers import pick_project
            picked = pick_project(client, label="parent project")
            if picked:
                project = picked
            elif not project:
                console.print("[autumn.warn]No project selected.[/]")
                raise click.Abort()

        resolved_project = resolve_project_name(client, project)

        # Get project ID - we need to fetch the project details
        proj_details = client.get_project(resolved_project)
        project_id = proj_details.get("id")
        if not project_id:
            console.print(f"[autumn.err]Error:[/] Could not find project ID for '{resolved_project}'")
            raise click.Abort()

        if pick or not subproject1:
            from ..utils.pickers import pick_subproject
            picked = pick_subproject(client, resolved_project, label="first subproject to merge")
            if picked:
                subproject1 = picked
            elif not subproject1:
                console.print("[autumn.warn]No subproject selected.[/]")
                raise click.Abort()

        if pick or not subproject2:
            from ..utils.pickers import pick_subproject
            picked = pick_subproject(client, resolved_project, label="second subproject to merge")
            if picked:
                subproject2 = picked
            elif not subproject2:
                console.print("[autumn.warn]No subproject selected.[/]")
                raise click.Abort()

        if not into:
            into = click.prompt("Name for the merged subproject")

        if not yes:
            console.print(f"[autumn.warn]WARNING:[/] This will merge [autumn.subproject]{subproject1}[/] and [autumn.subproject]{subproject2}[/] into [autumn.subproject]{into}[/]")
            console.print(f"[autumn.warn]within project [autumn.project]{resolved_project}[/]. The original subprojects will be deleted![/]")
            confirm = click.confirm("Are you sure?", default=False)
            if not confirm:
                console.print("[dim]Cancelled.[/]")
                return

        result = client.merge_subprojects(project_id, subproject1, subproject2, into)

        message = result.get("message", "Subprojects merged successfully")
        console.print(f"[autumn.ok]{message}[/]")

    except APIError as e:
        console.print(f"[autumn.err]Error:[/] {e}")
        raise click.Abort()
