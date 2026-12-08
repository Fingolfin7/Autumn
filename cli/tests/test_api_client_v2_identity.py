"""v2 identity facade tests."""

from unittest.mock import MagicMock

import pytest

from autumn_cli.api_client import APIClient


@pytest.fixture
def client():
    return APIClient(
        api_key="key", base_url="https://autumn.example", wake_retry=False
    )


def test_refresh_bypasses_cached_user(client, monkeypatch):
    user = {"id": 9, "username": "alice", "timezone": "Europe/Prague"}
    monkeypatch.setattr(client, "get_me", lambda: {"user": user})
    cached_user = MagicMock()
    monkeypatch.setattr("autumn_cli.utils.user_cache.load_cached_user", cached_user)
    save = MagicMock()
    monkeypatch.setattr("autumn_cli.utils.user_cache.save_cached_user", save)

    assert client.get_cached_me(refresh=True) == user
    cached_user.assert_not_called()
    save.assert_called_once_with(user)
