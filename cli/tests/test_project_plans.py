from unittest.mock import MagicMock

from click.testing import CliRunner

from autumn_cli.api_client import APIClient
from autumn_cli.commands import projects


def test_plan_payloads_and_resource_translation(monkeypatch):
    client = APIClient(api_key="key", base_url="https://autumn.example", wake_retry=False)
    monkeypatch.setattr(client, "_metadata_ids", lambda **kwargs: (None, None))
    monkeypatch.setattr(client, "_resolve_project_id", lambda name: 7)
    request = MagicMock(return_value={"name": "Gym", "due_date": "2026-12-31", "estimate_minutes": 2400, "metric": {"name": "Weight"}, "metric_summary": {"current": 63.4}})
    monkeypatch.setattr(client, "_request", request)
    metric = {"name": "Weight", "unit": "kg", "kind": "latest", "start_value": 59, "target_value": 67}
    created = client.create_project("Gym", due_date="2026-12-31", estimate_minutes=2400, metric=metric)
    request.assert_called_with("POST", "/api/v2/projects/", json={"name": "Gym", "due_date": "2026-12-31", "estimate_minutes": 2400, "metric": metric})
    assert created["metric_summary"]["current"] == 63.4
    client.update_project_metadata("Gym", due_date=None, estimate_minutes=None, metric=None)
    request.assert_called_with("PATCH", "/api/v2/projects/7", json={"due_date": None, "estimate_minutes": None, "metric": None})


def test_reading_and_subproject_commands(monkeypatch):
    client = MagicMock()
    monkeypatch.setattr(projects, "APIClient", lambda: client)
    monkeypatch.setattr(projects, "resolve_project_name", lambda client, name: name)
    runner = CliRunner()
    result = runner.invoke(projects.project_details, ["readings", "add", "Gym", "63.4", "-n", "Morning"])
    assert result.exit_code == 0, result.output
    client.create_reading.assert_called_once_with("Gym", 63.4, "Morning")
    result = runner.invoke(projects.project_details, ["sub-done", "Gym", "Warmup"])
    assert result.exit_code == 0, result.output
    assert client.set_subproject_completed.call_args.args[:2] == ("Gym", "Warmup")
    assert client.set_subproject_completed.call_args.args[2].endswith("+00:00")
    result = runner.invoke(projects.project_details, ["sub-done", "Gym", "Warmup", "--reopen"])
    assert result.exit_code == 0, result.output
    client.set_subproject_completed.assert_called_with("Gym", "Warmup", None)


def test_plan_option_parsing():
    values = projects.plan_values("2026-12-31", False, "90m", False, "Weight", "kg", "latest", 59, 67, False)
    assert values["estimate_minutes"] == 90
    assert values["metric"]["target_value"] == 67


def test_stop_logs_a_reading(monkeypatch):
    from autumn_cli.commands import timer

    client = MagicMock()
    client.get_timer_status.return_value = [{"id": 3, "project": {"name": "Gym"}}]
    client.stop_timer.return_value = {"id": 3, "project": {"name": "Gym"}, "reading": {"name": "Weight", "unit": "kg", "value": 64.5}}
    monkeypatch.setattr(timer, "APIClient", lambda: client)
    monkeypatch.setattr(timer, "_running_project", lambda client, project: project)
    result = CliRunner().invoke(timer.stop, ["Gym", "-r", "64.5"])
    assert result.exit_code == 0, result.output
    assert client.stop_timer.call_args.kwargs["reading"] == 64.5
    assert "Weight: 64.5 kg" in result.output
