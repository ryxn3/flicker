from flicker.util import format_time


def test_format_time_minutes():
    assert format_time(0) == "0:00"
    assert format_time(5.9) == "0:05"
    assert format_time(65) == "1:05"


def test_format_time_hours():
    assert format_time(3600) == "1:00:00"
    assert format_time(3725) == "1:02:05"


def test_format_time_bad_input():
    assert format_time(None) == "0:00"
    assert format_time(-3) == "0:00"
