from datetime import UTC, datetime, timedelta
import json

import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import DeviceInteraction, DiagnosticEvent, RuntimeState
from basswiesn.app.services.radio_incidents import recent_events
from basswiesn.app.services.radio_reboots import JOB_PREFIX


@pytest.mark.integration
def test_summarize_only_attributable_recent_events():
    now = datetime.now(UTC)
    yesterday = now - timedelta(days=1)
    with app_db.SessionLocal() as db:
        for index, (device, stamp, error) in enumerate((
            ("A", yesterday, "ConnectTimeout"), ("A", now, "HTTPStatusError"),
            ("B", now - timedelta(days=8), "ReadTimeout"), ("C", now + timedelta(hours=2), "ReadTimeout"),
        )):
            db.add(DeviceInteraction(event_id=str(index), device_id=device, started_at=stamp, result="error",
                                     error_class=error))
        db.add(DiagnosticEvent(device_id="B", event_id="e", domain="PLAYBACK", severity="ERROR",
                               code="INVALID_SOURCE_OBSERVED", occurred_at=now, message="private"))
        confirmed = dict(status="VERIFIED", verified=True, endpoint_restart_observed=True)
        db.add(RuntimeState(key=JOB_PREFIX + "job", updated_at=now, value=json.dumps({
            "id": "job", "device_ids": ["A", "B"], "status": "PARTIAL_OR_UNCONFIRMED",
            "results": [dict(confirmed, device_id="A"), dict(confirmed, device_id="C"),
                        dict(confirmed, device_id="B", endpoint_restart_observed=False)],
        })))
        db.add(RuntimeState(key=JOB_PREFIX + "corrupt", updated_at=now, value="{"))
        db.commit()
        assert recent_events(db, now) == {
            "A": {"connection": yesterday.isoformat(), "restart": now.isoformat()},
            "B": {"playback": now.isoformat()},
        }
