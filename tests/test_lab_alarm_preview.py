"""An alarm preview must use the same local-minute semantics as execution."""
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from basswiesn.app.services.lab_routines import Plan, Rule
from basswiesn.app.services.lab_routine_runner import due, next_alarm_at

pytestmark = pytest.mark.unit
BERLIN = ZoneInfo("Europe/Berlin")


def _alarm():
    return Rule(device_id="desk", binding="local", approved_timezone=str(BERLIN),
                plan=Plan(kind="alarm", station=1, start=3, target=3, days=[6], at="02:30"))


@pytest.mark.parametrize("local,expected",[
    (datetime(2030, 3, 31, 1, 50), datetime(2030, 4, 7, 2, 30)),
    (datetime(2030, 10, 27, 1, 50), datetime(2030, 10, 27, 2, 30)),
    (datetime(2030, 10, 27, 2, 48), datetime(2030, 10, 27, 2, 30, fold=1)),
    (datetime(2030, 10, 27, 2, 30, 45), datetime(2030, 10, 27, 2, 30)),
])
def test_local_minute_including_spring_gap_and_fall_repeat(local, expected):
    rule = _alarm()
    planned = next_alarm_at(rule, local.replace(tzinfo=BERLIN))
    assert planned == expected.replace(tzinfo=BERLIN).timestamp()
    assert due(rule, datetime.fromtimestamp(planned, BERLIN))


def test_handled_minute_disabled_rule_or_wrong_zone():
    rule = _alarm()
    local = datetime(2030, 10, 27, 2, 5, fold=1, tzinfo=BERLIN)
    rule.minute = "2030-10-27T02:30"
    assert next_alarm_at(rule, local) == datetime(2030, 11, 3, 2, 30, tzinfo=BERLIN).timestamp()
    assert next_alarm_at(rule, local.astimezone(ZoneInfo("UTC"))) is None
    rule.enabled = False
    assert next_alarm_at(rule, local) is None
    rule.enabled = True
    rule.phase = "CLAIMED"
    assert next_alarm_at(rule, local) is None
