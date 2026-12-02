import pytest

from tools.system_monitor import memory_status_from_meminfo, parse_meminfo

pytestmark = pytest.mark.unit


def test_meminfo_parser_uses_memavailable_not_free_memory():
    text = """MemTotal:        2048000 kB
MemFree:           50000 kB
MemAvailable:    1200000 kB
SwapFree:          10000 kB
"""
    parsed = parse_meminfo(text)
    status = memory_status_from_meminfo(text)

    assert parsed["MemFree"] == 48
    assert parsed["MemAvailable"] == 1171
    assert status["basis"] == "MemAvailable"
    assert status["status"] == "ok"


def test_low_memavailable_warns_even_if_parser_has_free_value():
    text = """MemTotal:        2048000 kB
MemFree:          200000 kB
MemAvailable:     200000 kB
"""
    status = memory_status_from_meminfo(text)

    assert status["available_mb"] == 195
    assert status["status"] == "warning"


@pytest.mark.parametrize("text", ["", "MemAvailable: unavailable", "MemFree: 1024 kB"])
def test_unknown_memory_does_not_raise_a_pressure_alarm(text):
    result = memory_status_from_meminfo(text)
    assert result["available_mb"] is None
    assert result["status"] == result["basis"] == "unknown"
