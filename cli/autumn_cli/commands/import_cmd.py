"""Import command for Autumn CLI."""

import json
import zlib
from pathlib import Path
from typing import Any, Dict, Optional

import click

from ..api_client import APIClient, APIError
from ..utils.console import console
from ..utils.zipjson import json_unzip


def _read_import_file(path: Path) -> Dict[str, Any]:
    """Read an export file, compressed or not."""
    try:
        data = json_unzip(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, TypeError, ValueError, zlib.error) as error:
        raise click.ClickException(f"Could not read import file: {error}")
    if not isinstance(data, dict):
        raise click.ClickException("Could not read import file: it isn't an Autumn export.")
    return data


@click.command(name="import")
@click.argument("file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--force", is_flag=True, help="Delete existing same-named projects first")
@click.option("--merge", is_flag=True, help="Merge into existing projects")
@click.option("--tolerance", type=int, default=2, show_default=True, help="Duplicate-session tolerance in minutes")
@click.option("--autumn-format", "autumn_format", is_flag=True, help="file uses the legacy Autumn CLI export format")
@click.option("--context", type=str, help="Import into this context, created if missing")
@click.option("--yes", "yes", "-y", is_flag=True, help="Skip confirmation prompt")
def import_cmd(
    file: Path,
    force: bool,
    merge: bool,
    tolerance: int,
    autumn_format: bool,
    context: Optional[str],
    yes: bool,
):
    """Import projects and sessions from an export FILE."""
    if force and merge:
        raise click.UsageError("--force and --merge cannot be used together.")

    data = _read_import_file(file)
    projects = data.get("projects", []) if data.get("format") == 2 else data
    console.print(f"Importing {len(projects)} projects from {file}...")

    if not yes and not click.confirm("Continue with import?", default=False):
        console.print("[dim]Cancelled.[/]")
        return

    try:
        client = APIClient()
        result = client.import_data(
            data=data,
            force=force,
            merge=merge,
            tolerance=tolerance,
            autumn_import=autumn_format,
            context=context,
        )
    except APIError as error:
        console.print(f"[autumn.err]Error:[/] {error}")
        raise click.Abort()

    console.print("[autumn.ok]Import complete.[/]")
    console.print(f"[autumn.label]Projects created:[/] {result['projects_created']}")
    console.print(f"[autumn.label]Projects updated:[/] {result['projects_updated']}")
    console.print(f"[autumn.label]Sessions imported:[/] {result['sessions_imported']}")
    # Format 2 skips sessions Autumn already has; format 1 skips whole projects.
    if result["sessions_skipped"]:
        console.print(f"[autumn.label]Sessions already there:[/] {result['sessions_skipped']}")

    skipped = result.get("skipped", [])
    if skipped:
        console.print("[autumn.warn]Skipped projects:[/]")
        for project in skipped:
            console.print(f"[autumn.warn]- {project}[/]")
        console.print("[autumn.warn]Hint: use --merge or --force to include skipped projects.[/]")
