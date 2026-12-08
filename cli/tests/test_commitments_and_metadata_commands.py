"""Coverage for commitment and metadata editing command surfaces."""

import json

from click.testing import CliRunner

from autumn_cli.commands.commitments import commitments
from autumn_cli.commands.projects import project_details
from autumn_cli.commands.meta import context, tag


class _CommitmentClient:
    created = None
    updated = None

    def __init__(self, *args, **kwargs):
        pass

    def list_commitments(self, **kwargs):
        return [{
            "id": 12,
            "aggregation_type": "project",
            "target": {"id": 7, "name": "Autumn"},
            "commitment_type": "time",
            "period": "weekly",
            "target_value": 300,
            "balance": 60,
            "active": True,
            "current_period": {"accrued": 240, "percentage": 80, "status": "on-track"},
        }]

    def get_discovery_projects(self):
        return [{"name": "Work"}]

    def resolve_commitment_target_id(self, kind, target, project=None):
        return 7

    def create_commitment(self, data):
        type(self).created = data
        return {"id": 12}

    def get_commitment(self, commitment_id):
        return {
            "id": commitment_id,
            "version": 4,
            "aggregation_type": "project",
            "commitment_type": "time",
        }

    def update_commitment(self, commitment_id, data, *, version):
        type(self).updated = (commitment_id, data, version)
        return {"id": commitment_id}


def test_commitments_list_renders_goal_and_progress(monkeypatch):
    monkeypatch.setattr("autumn_cli.commands.commitments.APIClient", _CommitmentClient)

    result = CliRunner().invoke(commitments, ["list"])

    assert result.exit_code == 0
    assert "5h/week" in result.output
    assert "80%" in result.output
    assert "on-track" in result.output


def test_commitments_list_json_keeps_public_fields(monkeypatch):
    monkeypatch.setattr("autumn_cli.commands.commitments.APIClient", _CommitmentClient)
    result = CliRunner().invoke(commitments, ["list", "--json"])

    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == {
        "ok": True,
        "count": 1,
        "commitments": [{
            "id": 12, "agg": "project", "name": "Autumn", "type": "time",
            "period": "weekly", "target": 300, "bal": 60, "active": True,
            "prog": {"actual": 240, "pct": 80, "status": "on-track"},
            "pending_revision": None,
        }],
    }


def test_commitments_new_converts_duration_to_minutes(monkeypatch):
    _CommitmentClient.created = None
    monkeypatch.setattr("autumn_cli.commands.commitments.APIClient", _CommitmentClient)

    result = CliRunner().invoke(
        commitments, ["new", "Work", "--target-value", "5h"]
    )

    assert result.exit_code == 0
    assert _CommitmentClient.created == {
        "aggregation_type": "project",
        "project_id": 7,
        "target_value": 300,
        "commitment_type": "time",
        "period": "weekly",
    }


def test_commitments_edit_converts_target_using_existing_type(monkeypatch):
    _CommitmentClient.updated = None
    monkeypatch.setattr("autumn_cli.commands.commitments.APIClient", _CommitmentClient)

    result = CliRunner().invoke(
        commitments, ["edit", "12", "--target-value", "5h"]
    )

    assert result.exit_code == 0
    assert _CommitmentClient.updated == (12, {"target_value": 300}, 4)


def test_commitments_edit_accepts_explicit_type_without_duplicate_keyword(monkeypatch):
    _CommitmentClient.updated = None
    monkeypatch.setattr("autumn_cli.commands.commitments.APIClient", _CommitmentClient)

    result = CliRunner().invoke(
        commitments,
        ["edit", "12", "--commitment-type", "time", "--target-value", "5h"],
    )

    assert result.exit_code == 0
    assert _CommitmentClient.updated == (
        12,
        {"target_value": 300, "commitment_type": "time"},
        4,
    )


def test_edit_commitment_keeps_filters_and_uses_current_version(monkeypatch):
    class FilterClient(_CommitmentClient):
        reads = 0

        def get_commitment(self, commitment_id):
            self.reads += 1
            return {
                "id": commitment_id,
                "version": self.reads,
                "aggregation_type": "context",
                "commitment_type": "time",
                "filters": {"exclude_project_ids": [self.reads + 7]},
            }

        def resolve_commitment_target_id(self, kind, target, project=None):
            assert (kind, target, self.reads) == ("project", "Extra", 2)
            return 10

    monkeypatch.setattr("autumn_cli.commands.commitments.APIClient", FilterClient)
    result = CliRunner().invoke(commitments, ["edit", "12", "--include", "Extra"])

    assert result.exit_code == 0, result.output
    assert FilterClient.updated == (
        12, {"filters": {"exclude_project_ids": [9], "include_project_ids": [10]}}, 2,
    )


class _PendingCommitmentClient(_CommitmentClient):
    def list_commitments(self, **kwargs):
        result = super().list_commitments(**kwargs)
        result[0]["pending_revision"] = {
            "effective_from": "2026-07-20T00:00:00+02:00",
            "changes": {"target_value": 360, "filters": {"include_project_ids": [2]}},
        }
        return result

    def get_commitment(self, commitment_id):
        item = self.list_commitments()[0]
        item.update(
            id=commitment_id,
            banking_enabled=True,
            filters={"include_project_ids": [2]},
            current_period={
                "accrued": 240,
                "target": 300,
                "met": False,
                "start": "2026-07-13T00:00:00+02:00",
                "end": "2026-07-20T00:00:00+02:00",
            },
            ledger_start_at="2026-07-13T08:00:00+02:00",
            pending_revision={
                "effective_from": "2026-07-20T00:00:00+02:00",
                "changes": {"target_value": 360},
            },
        )
        return item


def test_commitments_list_and_show_render_pending_revision(monkeypatch):
    monkeypatch.setattr(
        "autumn_cli.commands.commitments.APIClient", _PendingCommitmentClient
    )
    runner = CliRunner()

    listed = runner.invoke(commitments, ["list"])
    shown = runner.invoke(commitments, ["show", "12"])

    assert listed.exit_code == 0
    assert "pending: target-value=360, filters from 2026-07-20" in listed.output
    assert shown.exit_code == 0
    assert "pending: target-value=360 from 2026-07-20" in shown.output
    assert "2026-07-13T08:00:00+02:00 to 2026-07-20T00:00:00+02:00" in shown.output
    assert "include projects: 2" in shown.output


class _CommitmentActionClient:
    restarted = None
    adjusted = None

    def __init__(self, *args, **kwargs):
        pass

    def list_commitments(self, **kwargs):
        return [{"id": 12, "target": {"name": "Deep Work"}}]

    def get_commitment(self, commitment_id):
        return {"id": commitment_id, "commitment_type": "sessions"}

    def restart_commitment(self, commitment_id, *, keep_balance, changes=None):
        type(self).restarted = (commitment_id, keep_balance, changes)
        return {"id": commitment_id}

    def adjust_commitment(self, commitment_id, *, amount, reason=None):
        type(self).adjusted = (commitment_id, amount, reason)
        return {"balance": 30}


def test_commitments_restart_requires_exactly_one_balance_flag():
    runner = CliRunner()

    missing = runner.invoke(commitments, ["restart", "12"])
    conflicting = runner.invoke(
        commitments, ["restart", "12", "--keep-balance", "--reset-balance"]
    )

    assert missing.exit_code == 2
    assert "Specify exactly one" in missing.output
    assert conflicting.exit_code == 2
    assert "Specify exactly one" in conflicting.output


def test_commitments_restart_resolves_name_and_sends_restart_fields(monkeypatch):
    _CommitmentActionClient.restarted = None
    monkeypatch.setattr(
        "autumn_cli.commands.commitments.APIClient", _CommitmentActionClient
    )

    result = CliRunner().invoke(
        commitments,
        [
            "restart",
            "deep work",
            "--reset-balance",
            "--period",
            "monthly",
            "--commitment-type",
            "sessions",
            "--start-date",
            "2026-08-01",
            "--timezone",
            "UTC",
        ],
    )

    assert result.exit_code == 0
    assert _CommitmentActionClient.restarted == (
        12,
        False,
        {
            "period": "monthly",
            "commitment_type": "sessions",
            "start_date": "2026-08-01",
            "timezone": "UTC",
        },
    )


def test_commitments_restart_changes_type_and_target_together(monkeypatch):
    _CommitmentActionClient.restarted = None
    monkeypatch.setattr(
        "autumn_cli.commands.commitments.APIClient", _CommitmentActionClient
    )

    result = CliRunner().invoke(
        commitments,
        [
            "restart",
            "Deep Work",
            "--reset-balance",
            "--commitment-type",
            "time",
            "--target-value",
            "5h",
        ],
    )

    assert result.exit_code == 0
    assert _CommitmentActionClient.restarted == (
        12,
        False,
        {"commitment_type": "time", "target_value": 300},
    )


def test_commitments_restart_rejects_type_change_without_target(monkeypatch):
    _CommitmentActionClient.restarted = None
    monkeypatch.setattr(
        "autumn_cli.commands.commitments.APIClient", _CommitmentActionClient
    )

    result = CliRunner().invoke(
        commitments,
        [
            "restart",
            "Deep Work",
            "--reset-balance",
            "--commitment-type",
            "time",
        ],
    )

    assert result.exit_code == 2
    assert "--target-value is required" in result.output
    assert "cannot be safely reinterpreted" in result.output
    assert _CommitmentActionClient.restarted is None


def test_commitments_adjust_accepts_negative_minutes_and_displays_balance(monkeypatch):
    _CommitmentActionClient.adjusted = None
    monkeypatch.setattr(
        "autumn_cli.commands.commitments.APIClient", _CommitmentActionClient
    )

    result = CliRunner().invoke(
        commitments,
        ["adjust", "Deep Work", "--amount", "-30", "--reason", "Correction"],
    )

    assert result.exit_code == 0
    assert _CommitmentActionClient.adjusted == (12, -30, "Correction")
    assert "Balance: 30m" in result.output


class _ProjectEditClient:
    calls = []

    def __init__(self, *args, **kwargs):
        pass

    def list_projects(self):
        return [{
            "name": "Autumn",
            "status": "active",
            "context": {"name": "Work"},
            "tags": [{"name": "python"}, {"name": "cli"}],
        }]

    def update_project_metadata(self, project, **data):
        type(self).calls.append((project, data))
        resource = {"name": project, **data}
        if "tags" in data:
            resource["tags"] = [{"name": tag} for tag in data["tags"]]
        return resource


def test_project_edit_add_tag_merges_current_tags(monkeypatch):
    _ProjectEditClient.calls = []
    monkeypatch.setattr("autumn_cli.commands.projects.APIClient", _ProjectEditClient)
    monkeypatch.setattr("autumn_cli.commands.projects.clear_cached_projects", lambda: None)
    monkeypatch.setattr("autumn_cli.commands.projects.clear_cached_snapshot", lambda: None)

    result = CliRunner().invoke(project_details, ["edit", "autumn", "--add-tag", "server"])

    assert result.exit_code == 0
    assert _ProjectEditClient.calls == [("Autumn", {"tags": ["python", "cli", "server"]})]


def test_project_edit_clear_context_sends_null(monkeypatch):
    _ProjectEditClient.calls = []
    monkeypatch.setattr("autumn_cli.commands.projects.APIClient", _ProjectEditClient)
    monkeypatch.setattr("autumn_cli.commands.projects.clear_cached_projects", lambda: None)
    monkeypatch.setattr("autumn_cli.commands.projects.clear_cached_snapshot", lambda: None)

    result = CliRunner().invoke(project_details, ["edit", "Autumn", "--clear-context"])

    assert result.exit_code == 0
    assert _ProjectEditClient.calls == [("Autumn", {"context": None})]


def test_project_edit_rejects_replace_and_add_together():
    result = CliRunner().invoke(
        project_details, ["edit", "Autumn", "--tags", "one", "--add-tag", "two"]
    )

    assert result.exit_code != 0
    assert "cannot be combined" in result.output


class _MetadataClient:
    deleted_context = None
    renamed_tag = None

    def __init__(self, *args, **kwargs):
        pass

    def create_context(self, name, description=None):
        return {"id": 1, "name": name, "description": description}

    def list_contexts(self):
        return {"contexts": [{"id": 1, "name": "Work"}]}

    def delete_context(self, context_id):
        type(self).deleted_context = context_id

    def list_tags(self):
        return {"tags": [{"id": 2, "name": "urgent"}]}

    def update_tag(self, tag_id, **data):
        type(self).renamed_tag = (tag_id, data)
        return {"id": tag_id, **data}


def test_context_new_and_delete_and_tag_rename(monkeypatch):
    _MetadataClient.deleted_context = None
    _MetadataClient.renamed_tag = None
    monkeypatch.setattr("autumn_cli.commands.meta.APIClient", _MetadataClient)
    monkeypatch.setattr("autumn_cli.commands.meta._clear_metadata_caches", lambda: None)
    runner = CliRunner()

    assert runner.invoke(context, ["new", "Work", "--description", "Office"]).exit_code == 0
    assert runner.invoke(context, ["delete", "work", "--yes"]).exit_code == 0
    assert _MetadataClient.deleted_context == 1
    assert runner.invoke(tag, ["rename", "URGENT", "Now"]).exit_code == 0
    assert _MetadataClient.renamed_tag == (2, {"name": "Now"})
