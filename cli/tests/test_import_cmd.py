"""Tests for the import command."""

import base64
import json
import zlib

import pytest
from click.testing import CliRunner

from autumn_cli.commands.import_cmd import import_cmd


class _ImportClient:
    calls = []
    # What POST /api/v2/import/ answers; format 1 adds "skipped" when it skipped projects.
    summary = {
        "projects_created": 1, "projects_updated": 0, "sessions_imported": 2,
        "sessions_skipped": 0, "conflicts": [],
    }

    def __init__(self, *args, **kwargs):
        pass

    def import_data(self, **kwargs):
        type(self).calls.append(kwargs)
        return type(self).summary


def test_import_plain_json_posts_data_and_options(monkeypatch, tmp_path):
    _ImportClient.calls = []
    monkeypatch.setattr("autumn_cli.commands.import_cmd.APIClient", _ImportClient)
    runner = CliRunner()

    monkeypatch.chdir(tmp_path)
    with open("export.json", "w", encoding="utf-8") as export_file:
        json.dump({"Project A": {"Session History": []}}, export_file)
    result = runner.invoke(
        import_cmd,
        ["export.json", "--force", "--tolerance", "5", "--autumn-format", "--context", "Work", "--yes"],
    )

    assert result.exit_code == 0
    assert "Importing 1 projects from" in result.output
    assert _ImportClient.calls == [{
        "data": {"Project A": {"Session History": []}},
        "force": True,
        "merge": False,
        "tolerance": 5,
        "autumn_import": True,
        "context": "Work",
    }]


def test_import_unpacks_a_compressed_export(monkeypatch, tmp_path):
    _ImportClient.calls = []
    monkeypatch.setattr("autumn_cli.commands.import_cmd.APIClient", _ImportClient)
    document = {"format": 2, "projects": [{"name": "A", "sessions": []}, {"name": "B", "sessions": []}]}
    packed = base64.b64encode(zlib.compress(json.dumps(document).encode("utf-8"))).decode("ascii")
    path = tmp_path / "export.json"

    path.write_text(json.dumps({"base64(zip(o))": packed}, indent=2), encoding="utf-8")
    result = CliRunner().invoke(import_cmd, [str(path), "--yes"])
    assert result.exit_code == 0
    assert "Importing 2 projects" in result.output
    assert _ImportClient.calls[0]["data"] == document

    for broken in ('{"base64(zip(o))": "bm90IHppcHBlZA=="}', "not json", "[]"):
        path.write_text(broken, encoding="utf-8")
        result = CliRunner().invoke(import_cmd, [str(path), "--yes"])
        assert result.exit_code == 1
        assert "Could not read import file" in result.output
    assert len(_ImportClient.calls) == 1


def test_import_rejects_force_and_merge_before_api_call(monkeypatch, tmp_path):
    _ImportClient.calls = []
    monkeypatch.setattr("autumn_cli.commands.import_cmd.APIClient", _ImportClient)
    runner = CliRunner()

    monkeypatch.chdir(tmp_path)
    with open("export.json", "w", encoding="utf-8") as export_file:
        export_file.write("{}")
    result = runner.invoke(import_cmd, ["export.json", "--force", "--merge"])

    assert result.exit_code != 0
    assert "cannot be used together" in result.output
    assert _ImportClient.calls == []


@pytest.mark.parametrize("document, extra, expected, unexpected", [
    ({"Kept": {}, "New": {}}, {"skipped": ["Kept"]}, "- Kept", "already there"),
    ({"format": 2, "projects": [{}, {}]}, {"sessions_skipped": 3}, "Sessions already there: 3", "Skipped projects"),
])
def test_import_reports_what_the_server_did(monkeypatch, tmp_path, document, extra, expected, unexpected):
    monkeypatch.setattr(_ImportClient, "summary", {**_ImportClient.summary, "projects_updated": 5, **extra})
    monkeypatch.setattr("autumn_cli.commands.import_cmd.APIClient", _ImportClient)
    path = tmp_path / "export.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    output = CliRunner().invoke(import_cmd, [str(path), "--yes"], catch_exceptions=False).output

    assert "Importing 2 projects" in output
    assert "Projects created: 1" in output
    assert "Projects updated: 5" in output
    assert "Sessions imported: 2" in output
    assert expected in output
    assert unexpected not in output


def test_import_confirmation_can_abort_or_be_skipped(monkeypatch, tmp_path):
    _ImportClient.calls = []
    monkeypatch.setattr("autumn_cli.commands.import_cmd.APIClient", _ImportClient)
    runner = CliRunner()

    monkeypatch.chdir(tmp_path)
    with open("export.json", "w", encoding="utf-8") as export_file:
        export_file.write("{}")
    aborted = runner.invoke(import_cmd, ["export.json"], input="n\n")
    confirmed = runner.invoke(import_cmd, ["export.json", "--yes"])

    assert aborted.exit_code == 0
    assert "Cancelled." in aborted.output
    assert confirmed.exit_code == 0
    assert _ImportClient.calls == [{
        "data": {},
        "force": False,
        "merge": False,
        "tolerance": 2,
        "autumn_import": False,
        "context": None,
    }]
