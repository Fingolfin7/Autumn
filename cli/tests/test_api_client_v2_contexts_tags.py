"""v2 context/tag management facade tests."""

from unittest.mock import MagicMock

import pytest
import requests
from click.testing import CliRunner

from autumn_cli.api_client import APIClient, APIError
from autumn_cli.commands.meta import context, tag


@pytest.fixture
def client():
    return APIClient(
        api_key="key", base_url="https://autumn.example", wake_retry=False
    )


def _error_response(status, code, message):
    response = MagicMock()
    response.status_code = status
    response.content = b'{"error": {}}'
    response.json.return_value = {
        "error": {"code": code, "message": message, "details": None}
    }
    response.raise_for_status.side_effect = requests.exceptions.HTTPError(str(status))
    return response


@pytest.mark.parametrize("method_name", ["create_context", "create_tag"])
def test_duplicate_name_conflict_uses_friendly_server_message(
    client, monkeypatch, method_name
):
    monkeypatch.setattr(
        client._session,
        "request",
        MagicMock(
            return_value=_error_response(
                409, "conflict", "A context or tag with this name already exists."
            )
        ),
    )

    with pytest.raises(
        APIError, match=r"^A context or tag with this name already exists\.$"
    ):
        getattr(client, method_name)("Focus")


@pytest.mark.parametrize("method_name", ["delete_context", "delete_tag"])
def test_commitment_target_delete_conflict_uses_friendly_server_message(
    client, monkeypatch, method_name
):
    monkeypatch.setattr(
        client._session,
        "request",
        MagicMock(
            return_value=_error_response(
                409, "conflict", "This item is targeted by a commitment."
            )
        ),
    )

    with pytest.raises(
        APIError, match=r"^This item is targeted by a commitment\.$"
    ):
        getattr(client, method_name)(3)


class _MissingMetadataClient:
    def __init__(self, *args, **kwargs):
        pass

    def list_contexts(self):
        return {"count": 1, "contexts": [{"id": 3, "name": "Work"}]}

    def list_tags(self):
        return {"count": 1, "tags": [{"id": 5, "name": "Focus"}]}


class _TagStatsClient:
    def __init__(self, *args, **kwargs):
        pass

    def list_tags(self):
        return {
            "count": 1,
            "tags": [
                {
                    "id": 5,
                    "name": "Focus",
                    "project_count": 4,
                    "session_count": 2,
                    "total_minutes": 120.0,
                    "avg_session_minutes": 60.0,
                }
            ],
        }


def test_tag_list_renders_restored_session_stats(monkeypatch):
    monkeypatch.setattr("autumn_cli.commands.meta.APIClient", _TagStatsClient)

    result = CliRunner().invoke(tag, ["list"])

    assert result.exit_code == 0
    assert "Sessions" in result.output
    assert "2h 0m" in result.output
    assert "1h 0m" in result.output


@pytest.mark.parametrize(
    ("command", "args", "message"),
    [
        (context, ["rename", "Missing", "New"], "Unknown context 'Missing'"),
        (tag, ["delete", "Missing", "--yes"], "Unknown tag 'Missing'"),
    ],
)
def test_name_based_mutations_keep_friendly_unknown_name_error(
    monkeypatch, command, args, message
):
    monkeypatch.setattr("autumn_cli.commands.meta.APIClient", _MissingMetadataClient)

    result = CliRunner().invoke(command, args)

    assert result.exit_code == 2
    assert message in result.output
