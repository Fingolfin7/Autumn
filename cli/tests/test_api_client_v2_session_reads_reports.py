"""v2 completed-session read and report façade tests."""

from unittest.mock import MagicMock, call

import pytest
from click.testing import CliRunner

from autumn_cli.api_client import APIClient
from autumn_cli.commands.sessions import log
from autumn_cli.utils.formatters import subproject_tally_rows


def _resource(*, session_id=21, project_id=8, project="Deep Work", note="Focus"):
    return {
        "id": session_id,
        "uuid": f"00000000-0000-0000-0000-{session_id:012d}",
        "version": 4,
        "project": {"id": project_id, "name": project},
        "subproject_allocations": [
            {"subproject_id": 31, "name": "Build", "allocation_bp": 6000},
            {"subproject_id": 32, "name": "Review", "allocation_bp": 4000},
        ],
        "start": "2026-07-16T08:00:00+00:00",
        "end": "2026-07-16T08:45:00+00:00",
        "active": False,
        "duration_minutes": 45.0,
        "elapsed_minutes": None,
        "note": note,
    }


@pytest.fixture
def client():
    return APIClient(
        api_key="key", base_url="https://autumn.example", wake_retry=False
    )


def test_log_activity_resolves_name_filters_and_paginates(
    client, monkeypatch
):
    project_ids = {"Deep Work": 8, "Admin": 9}
    monkeypatch.setattr(client, "_resolve_project_id", project_ids.__getitem__)
    monkeypatch.setattr(
        client,
        "get_discovery_meta",
        lambda **kwargs: {
            "contexts": [{"id": 4, "name": "Office"}],
            "tags": [{"id": 6, "name": "Python"}],
        },
    )
    second = _resource(session_id=20, project_id=7, project="Planning", note=None)
    request = MagicMock(
        side_effect=[
            {"count": 1, "total": 2, "sessions": [_resource()]},
            {"count": 1, "total": 2, "sessions": [second]},
        ]
    )
    monkeypatch.setattr(client, "_request", request)

    result = client.log_activity(
        project="Deep Work",
        start_date="2026-07-01",
        end_date="2026-07-16",
        context="office",
        tags=["python"],
        exclude=["Admin"],
    )

    common = {
        "project_ids": "8",
        "start_date": "2026-07-01",
        "end_date": "2026-07-16",
        "context_ids": "4",
        "tag_ids": "6",
        "exclude_project_ids": "9",
        "include": "note",
        "limit": 100,
    }
    assert request.call_args_list == [
        call("GET", "/api/v2/sessions/", params={**common, "offset": 0}),
        call("GET", "/api/v2/sessions/", params={**common, "offset": 1}),
    ]
    assert result == [_resource(), second]


def test_search_sessions_maps_note_limit_and_offset(
    client, monkeypatch
):
    monkeypatch.setattr(client, "_resolve_project_id", lambda name: 8)
    request = MagicMock(
        return_value={"count": 1, "total": 8, "sessions": [_resource()]}
    )
    monkeypatch.setattr(client, "_request", request)

    result = client.search_sessions(
        project="Deep Work", note_snippet="Focus", limit=1, offset=5, active=False
    )

    request.assert_called_once_with(
        "GET",
        "/api/v2/sessions/",
        params={
            "project_ids": "8",
            "note_snippet": "Focus",
            "include": "note",
            "limit": 1,
            "offset": 5,
        },
    )
    assert result == [_resource()]


def test_project_tally_resolves_all_filter_names(
    client, monkeypatch
):
    monkeypatch.setattr(client, "_resolve_project_id", lambda name: 8)
    monkeypatch.setattr(
        client,
        "get_discovery_meta",
        lambda **kwargs: {
            "contexts": [{"id": 4, "name": "Office"}],
            "tags": [{"id": 6, "name": "Python"}],
        },
    )
    request = MagicMock(
        return_value={
            "by": "project",
            "entries": [
                {"id": 8, "name": "Deep Work", "total_minutes": 90.5, "session_count": 2}
            ],
        }
    )
    monkeypatch.setattr(client, "_request", request)

    result = client.list_tallies(
        "project", project="Deep Work", context="office", tags=["python"]
    )

    request.assert_called_once_with(
        "GET",
        "/api/v2/reports/tallies/",
        params={"by": "project", "project_ids": "8", "context_ids": "4", "tag_ids": "6"},
    )
    assert [(row["name"], row["total_minutes"]) for row in result] == [("Deep Work", 90.5)]


def test_subproject_tally_display_collapses_residuals_in_a_final_row():
    build = {"kind": "subproject", "id": 31, "name": "Build", "total_minutes": 50}
    rows = subproject_tally_rows([
        {"kind": "residual", "project_id": 8, "name": None, "total_minutes": 10},
        build,
        {"kind": "residual", "project_id": 9, "name": None, "total_minutes": 15.5},
    ])

    assert rows == [build, {"name": "no subproject", "total_minutes": 25.5}]


def test_log_command_keeps_period_to_explicit_iso_date_conversion(monkeypatch):
    captured = {}

    class FakeClient:
        def get_discovery_meta(self, **kwargs):
            return {"contexts": [], "tags": []}

        def log_activity(self, **kwargs):
            captured.update(kwargs)
            return []

    monkeypatch.setattr("autumn_cli.commands.sessions.APIClient", FakeClient)
    monkeypatch.setattr(
        "autumn_cli.utils.periods.period_to_dates",
        lambda period: ("2026-07-09", "2026-07-16"),
    )

    result = CliRunner().invoke(log, ["--period", "week"])

    assert result.exit_code == 0
    assert captured["period"] is None
    assert captured["start_date"] == "2026-07-09"
    assert captured["end_date"] == "2026-07-16"


def test_get_project_totals_includes_subproject_breakdown(client, monkeypatch):
    calls = []

    def fake_request(method, endpoint, params=None, json=None, **kwargs):
        calls.append((endpoint, dict(params or {})))
        if endpoint == "/api/v2/reports/totals/":
            return {"total_minutes": 120.0, "session_count": 3}
        assert endpoint == "/api/v2/reports/tallies/"
        assert params["by"] == "subproject"
        return {
            "by": "subproject",
            "entries": [
                {"kind": "subproject", "id": 1, "name": "alpha", "total_minutes": 70.0},
                {"kind": "residual", "id": None, "name": None, "total_minutes": 30.0,
                 "project_id": 9},
                {"kind": "residual", "id": None, "name": None, "total_minutes": 20.0,
                 "project_id": 10},
            ],
        }

    monkeypatch.setattr(client, "_request", fake_request)
    monkeypatch.setattr(client, "_resolve_project_id", lambda name: 9)

    totals, entries = client.get_project_totals("Alpha Project")

    assert totals["total_minutes"] == 120.0
    assert [entry["total_minutes"] for entry in entries] == [70.0, 30.0, 20.0]
    assert calls == [
        ("/api/v2/reports/totals/", {"project_ids": "9"}),
        ("/api/v2/reports/tallies/", {"project_ids": "9", "by": "subproject"}),
    ]
