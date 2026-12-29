from unittest.mock import patch
from click.testing import CliRunner

from autumn_cli.commands.sessions import media
from autumn_cli.utils.log_render import render_sessions_list


def test_compact_media():
    row = {"id": 8, "start": "2026-01-01T10:00:00Z", "end": "2026-01-01T10:05:00Z",
           "note": "Searchable transcript", "media": [{"duration_ms": 0}, {"duration_ms": 120000, "transcribed": True}]}
    rendered = render_sessions_list([row])
    assert "1 image" in rendered and "2:00 transcribed" in rendered
    assert "Searchable transcript" in rendered
    assert "1 image" in render_sessions_list([{**row, "note": ""}])


@patch("webbrowser.open")
@patch("autumn_cli.commands.sessions.APIClient")
def test_explicit_play(client, browser):
    client.return_value.base_url = "https://example.test"
    client.return_value.get_session.return_value = {"media": [{"id": 17, "duration_ms": 1200}]}
    result = CliRunner().invoke(media, ["8", "--play"])
    assert result.exit_code == 0, result.output
    browser.assert_called_once_with("https://example.test/api/v2/session-media/17/file/")
    assert CliRunner().invoke(media, ["8", "--play", "--index", "2"]).exit_code != 0
    assert browser.call_count == 1
