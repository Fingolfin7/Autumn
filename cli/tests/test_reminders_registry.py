from __future__ import annotations

import json
from click.testing import CliRunner
from autumn_cli.commands.reminders_cmd import reminders

from autumn_cli.utils import reminders_registry as rr


def test_registry_reads_fallback_config_once(monkeypatch, tmp_path):
    calls = 0

    def fake_load_config():
        nonlocal calls
        calls += 1
        return {}

    monkeypatch.setattr(rr, "load_config", fake_load_config)
    monkeypatch.setattr(rr, "REMINDERS_FILE", tmp_path / "reminders.json")

    assert rr.load_entries(prune_dead=False) == []
    assert calls == 1


def test_registry_add_and_remove(monkeypatch, tmp_path):
    # Keep everything in-memory by stubbing config load/save.
    state = {}

    def fake_load_config():
        return dict(state)

    def fake_save_config(cfg):
        state.clear()
        state.update(cfg)

    monkeypatch.setattr(rr, "load_config", fake_load_config)
    monkeypatch.setattr(rr, "save_config", fake_save_config)
    monkeypatch.setattr(rr, "REMINDERS_FILE", tmp_path / "reminders.json")

    # Don't prune as part of add_entry/listing in this test.
    monkeypatch.setattr(rr, "_is_pid_alive", lambda pid: True)

    rr.clear_entries()
    e = rr.add_entry(
        pid=1234,
        session_id=99,
        project="Test",
        mode="remind-in",
        remind_in="5s",
        remind_poll="30s",
    )
    assert e.pid == 1234

    entries = rr.load_entries(prune_dead=False)
    assert len(entries) == 1
    assert entries[0].remind_in == "5s"
    assert entries[0].remind_poll == "30s"

    removed = rr.remove_entry_by_pid(1234)
    assert removed is True

    entries2 = rr.load_entries(prune_dead=False)
    assert entries2 == []


def test_registry_prunes_placeholder_pid_999(monkeypatch, tmp_path):
    monkeypatch.setattr(rr, "REMINDERS_FILE", tmp_path / "reminders.json")
    monkeypatch.setattr(rr, "_session_active", lambda session_id: True)
    state = {
        "reminders": [
            {"pid": 999, "session_id": 123, "project": "MyProj", "created_at": "t", "mode": "remind-in"},
            {"pid": 55555, "session_id": 1, "project": "Real", "created_at": "t", "mode": "remind-every"},
        ]
    }

    monkeypatch.setattr(rr, "load_config", lambda: dict(state))

    def fake_save_config(cfg):
        state.clear()
        state.update(cfg)

    monkeypatch.setattr(rr, "save_config", fake_save_config)
    monkeypatch.setattr(rr, "_is_pid_alive", lambda pid: True)

    entries = rr.load_entries(prune_dead=True)
    assert all(e.pid != 999 for e in entries)


def test_load_entries_prunes_inactive_session(monkeypatch, tmp_path):
    reminders_file = tmp_path / "reminders.json"
    monkeypatch.setattr(rr, "REMINDERS_FILE", reminders_file)

    # Initial state in reminders.json
    entries = [
        {
            "pid": 4242,
            "session_id": 123,
            "project": "p",
            "created_at": "2026-01-01T00:00:00Z",
            "mode": "remind-every",
            "remind_every": "30s",
            "remind_poll": "30s",
        }
    ]
    reminders_file.write_text(json.dumps(entries))

    # Mock load_config to return empty
    monkeypatch.setattr(rr, "load_config", lambda: {})

    # PID liveness returns True so we exercise the session pruning branch.
    monkeypatch.setattr(rr, "_is_pid_alive", lambda pid: True)

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        def get_timer_status(self, session_id=None, project=None):
            return []

    monkeypatch.setattr("autumn_cli.api_client.APIClient", FakeClient)

    # Act
    loaded_entries = rr.load_entries(prune_dead=True)

    # Assert
    assert loaded_entries == []
    # ensure we wrote back the pruned list
    data = json.loads(reminders_file.read_text())
    assert data == []


def test_registry_ignores_corrupt_json(monkeypatch, tmp_path):
    # Simulate a corrupted reminders.json.
    reminders_file = tmp_path / "reminders.json"
    monkeypatch.setattr(rr, "REMINDERS_FILE", reminders_file)

    # Write corrupt data
    reminders_file.write_text("not json")

    monkeypatch.setattr(rr, "load_config", lambda: {})
    entries = rr.load_entries(prune_dead=False)
    assert entries == []



def test_reminders_list_does_not_clear_when_pid_check_errors(monkeypatch, tmp_path):
    # If pid liveness check raises, we should conservatively keep entries.
    reminders_file = tmp_path / "reminders.json"
    monkeypatch.setattr(rr, "REMINDERS_FILE", reminders_file)

    # Initial state in reminders.json
    entries = [
        {"pid": 1, "session_id": 2, "project": "p", "created_at": "t", "mode": "m"}
    ]
    reminders_file.write_text(json.dumps(entries))

    # Mock load_config to return empty (no migration)
    monkeypatch.setattr(rr, "load_config", lambda: {})

    def boom(pid: int) -> bool:
        raise RuntimeError("nope")

    monkeypatch.setattr(rr, "_is_pid_alive", boom)

    runner = CliRunner()
    result = runner.invoke(reminders, ["list"])
    assert result.exit_code == 0

    # Entry should still be present (conservative behavior).
    data = json.loads(reminders_file.read_text())
    assert data
