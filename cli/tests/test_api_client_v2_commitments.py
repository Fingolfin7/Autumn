"""v2 commitment API façade tests."""

import re
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests

from autumn_cli.api_client import APIClient, APIError


@pytest.fixture
def client():
    return APIClient(
        api_key="key", base_url="https://autumn.example", wake_retry=False
    )


def _resource(
    *,
    commitment_id=7,
    version=4,
    name="Deep Work",
    aggregation_type="project",
    active=True,
    pending_revision=None,
):
    return {
        "id": commitment_id,
        "version": version,
        "active": active,
        "aggregation_type": aggregation_type,
        "target": {"kind": aggregation_type, "id": 8, "name": name},
        "commitment_type": "time",
        "period": "weekly",
        "start_date": "2026-07-01",
        "timezone": "Europe/Prague",
        "generation": 2,
        "target_value": 300,
        "banking_enabled": True,
        "max_balance": 600,
        "min_balance": -120,
        "balance": 60,
        "filters": {
            "include_project_ids": [9],
            "exclude_project_ids": [],
            "include_subproject_ids": [],
            "exclude_subproject_ids": [],
            "include_context_ids": [],
            "exclude_context_ids": [],
            "include_tag_ids": [],
            "exclude_tag_ids": [],
        },
        "current_period": {
            "start": "2026-07-13T00:00:00+02:00",
            "end": "2026-07-20T00:00:00+02:00",
            "accrued": 240,
            "target": 300,
            "met": False,
        },
        "pending_revision": pending_revision,
        "ledger_start_at": "2026-07-13T08:00:00+02:00",
    }


def test_list_commitments_filters_by_active_and_aggregation(client, monkeypatch):
    active = _resource()
    inactive = _resource(commitment_id=8, active=False)
    context = _resource(commitment_id=9, aggregation_type="context")
    monkeypatch.setattr(
        client, "_request",
        MagicMock(return_value={"commitments": [active, inactive, context]}),
    )

    assert client.list_commitments(active=True, aggregation_type="project") == [active]


@pytest.mark.parametrize(
    ("kind", "target", "project", "expected"),
    [
        ("project", "Deep Work", None, 8),
        ("subproject", "Build", "Deep Work", 11),
        ("subproject", "11", None, 11),
        ("context", "Office", None, 4),
        ("tag", "Focus", None, 6),
    ],
)
def test_resolve_commitment_target_ids(client, monkeypatch, kind, target, project, expected):
    monkeypatch.setattr(client, "_resolve_project_id", {"Deep Work": 8}.__getitem__)
    monkeypatch.setattr(client, "_resolve_subproject_ids", lambda name, pid, subs: [11])
    monkeypatch.setattr(client, "get_discovery_meta", lambda **kw: {
        "contexts": [{"id": 4, "name": "Office"}],
        "tags": [{"id": 6, "name": "Focus"}],
    })

    assert client.resolve_commitment_target_id(kind, target, project) == expected


def test_restart_required_envelope_names_the_cli_restart_command(client, monkeypatch):
    response = MagicMock()
    response.status_code = 400
    response.content = b'{"error": {}}'
    response.json.return_value = {
        "error": {
            "code": "restart_required",
            "message": "period requires restart",
            "details": None,
        }
    }
    response.raise_for_status.side_effect = requests.exceptions.HTTPError("400")
    monkeypatch.setattr(client._session, "request", MagicMock(return_value=response))

    with pytest.raises(
        APIError,
        match=r"requires restarting the commitment.*autumn commitments restart",
    ):
        client._request(
            "PATCH", "/api/v2/commitments/7", json={"period": "monthly"}
        )


def test_commitment_version_conflict_uses_established_friendly_error(
    client, monkeypatch
):
    response = MagicMock()
    response.status_code = 409
    response.content = b'{"error": {}}'
    response.json.return_value = {
        "error": {
            "code": "version_conflict",
            "message": "Version mismatch",
            "details": {"current": _resource(version=5)},
        }
    }
    response.raise_for_status.side_effect = requests.exceptions.HTTPError("409")
    monkeypatch.setattr(client._session, "request", MagicMock(return_value=response))

    with pytest.raises(
        APIError,
        match=r"The commitment changed on the server.*Re-run the command",
    ):
        client._request(
            "PATCH", "/api/v2/commitments/7", json={"target_value": 360}
        )


def test_only_allowed_non_v2_api_urls_remain():
    package = Path(__file__).parents[1] / "autumn_cli"
    source = "\n".join(
        path.read_text(encoding="utf-8") for path in package.rglob("*.py")
    )
    routes = set(re.findall(r'["\'](/api/[^"\']+)', source))
    non_v2 = {route for route in routes if not route.startswith("/api/v2/")}

    # S12 complete: the CLI's entire runtime surface is API v2.
    assert non_v2 == set()
