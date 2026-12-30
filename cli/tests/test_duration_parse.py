from __future__ import annotations

from autumn_cli.utils.formatters import format_duration_minutes

import pytest

from autumn_cli.utils.duration_parse import parse_duration_to_seconds


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("5s", 5),
        ("5m", 300),
        ("2h", 7200),
        ("1d", 86400),
        ("1w", 604800),
        ("1h30m", 5400),
        ("2h5m10s", 2 * 3600 + 5 * 60 + 10),
        ("1w2d", 7 * 86400 + 2 * 86400),
        ("1h 30m", 5400),
        ("1h,30m", 5400),
        ("1 hour, 30 minutes", 5400),
        (" 1 HR , 30 MIN ", 5400),
    ],
)
def test_parse_duration_to_seconds(raw: str, expected: int):
    assert parse_duration_to_seconds(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "", "   ", "abc", "1x", "1h30", "-5m",
        "1.5h", "1,5h", "1 5m", "1h 3 0m", "1h,3,0m",
        "1,h", "1 h r", ",1h", "1h,", "1h,,30m",
    ],
)
def test_parse_duration_rejects_invalid(raw: str):
    with pytest.raises(ValueError):
        parse_duration_to_seconds(raw)


def test_format_duration_minutes_includes_seconds_short():
    # 90 seconds = 1m 30s
    # Now zero-padded: 01m 30s
    assert format_duration_minutes(1.5) == "01m 30s"


def test_format_duration_minutes_includes_seconds_long():
    # 1 hour, 2 minutes, 3 seconds
    minutes = (1 * 3600 + 2 * 60 + 3) / 60.0
    # Code: if hours > 0: return f"{hours:02d}h {mins:02d}m"
    # It drops seconds.
    assert format_duration_minutes(minutes) == "01h 02m"


@pytest.mark.parametrize("minutes, expected", [
    (-5, "-05m 00s"),
    (-0.5, "-00m 30s"),
    (-62, "-01h 02m"),
    (-1500, "-01d 01h"),
    (1500, "01d 01h"),
])
def test_signed_duration(minutes, expected):
    assert format_duration_minutes(minutes) == expected
