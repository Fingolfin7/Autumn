"""Compatibility tests for the two export and import formats."""

import pytest
from unittest.mock import patch


@pytest.fixture
def mock_client():
    """Create an APIClient with mocked requests."""
    with patch("autumn_cli.api_client.get_api_key", return_value="test-key"):
        with patch("autumn_cli.api_client.get_base_url", return_value="http://test"):
            from autumn_cli.api_client import APIClient
            client = APIClient(wake_retry=False)
            return client


class TestExportData:
    def test_export_data_preserves_format_one_options(self, mock_client):
        with (
            patch.object(mock_client, "_resolve_project_id", return_value=9),
            patch.object(mock_client, "_request") as mock_req,
        ):
            mock_req.return_value = {"sessions": [], "projects": []}

            mock_client.export_data(
                project="MyProject",
                start_date="2026-01-01",
                end_date="2026-01-31",
                compress=True,
                legacy=True,
            )

            mock_req.assert_called_once_with(
                "GET",
                "/api/v2/export/",
                params={
                    "export_format": "1",
                    "autumn_compatible": "true",
                    "project_ids": "9",
                    "start_date": "2026-01-01",
                    "end_date": "2026-01-31",
                    "compress": "true",
                },
            )


class TestImportData:
    def test_import_data_sends_correct_payload(self, mock_client):
        with patch.object(mock_client, "_request") as mock_req:
            mock_req.return_value = {"projects_created": 1, "sessions_imported": 0}

            mock_client.import_data(
                data={"Project A": {}},
                force=True,
                tolerance=5,
                autumn_import=True,
                context="Work",
            )

            mock_req.assert_called_once_with(
                "POST",
                "/api/v2/import/",
                json={
                    "data": {"Project A": {}},
                    "force": True,
                    "merge": False,
                    "tolerance": 5,
                    "autumn_import": True,
                    "context": "Work",
                },
            )

    def test_import_format_two_omits_format_one_options(self, mock_client):
        with patch.object(mock_client, "_request") as mock_req:
            mock_req.return_value = {"sessions_imported": 1}

            document = {"format": 2, "projects": []}
            mock_client.import_data(data=document, force=True)

            mock_req.assert_called_once_with(
                "POST",
                "/api/v2/import/",
                json={"data": document, "force": True},
            )
