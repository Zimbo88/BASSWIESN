"""Use only local database rows and injected receivers, never a tuner."""
import json
import socket

import pytest
from fastapi.testclient import TestClient

from basswiesn.app import db as app_db
from basswiesn.app.main import create_web_app
from basswiesn.app.models import RuntimeState, Setting, Station
from basswiesn.app.services import lab_reception as reception
from basswiesn.app.services.lab_sdr_signal import parse_signal, tuning


URL = "/api/lab/reception"
FM = {"mode": "fm", "hz": 97_100_000}


@pytest.mark.integration
def test_invalid_saved_plans_are_not_overwritten_or_exposed():
    tuner = {"name":"USB", "slot":1, "decoder":"rtl_fm"}
    entry = {"id":2, "name":"Programme", "tuner":1, "signal":FM}
    base = {"revision":3, "tuners":[tuner], "programmes":[entry]}
    invalid = [
        "bad private-data", "{}", json.dumps({**base, "programmes":[entry, dict(entry, id=3, name="FM")]}),
        json.dumps({**base, "tuners":[tuner, dict(tuner, name="Other")]}),
        json.dumps({**base, "tuners":[dict(tuner, decoder="welle_cli")]}),
        json.dumps({**base, "programmes":[dict(entry, tuner=2)]}),
        json.dumps({**base, "programmes":[dict(entry, id=4)]}),
        json.dumps({**base, "programmes":[dict(entry, station_id=2)]}),
        json.dumps({**base, "programmes":[dict(entry, fingerprint="a"*64)]}),
        json.dumps({**base, "revision": 2**53}),
    ]
    with TestClient(create_web_app(background_tasks=False)) as client, app_db.SessionLocal() as db:
        db.add(Setting(key="ui_mode", value="lab"))
        row = RuntimeState(key=reception.KEY)
        db.add(row)
        for raw in invalid:
            row.value = raw
            db.commit()
            for response in [client.get(URL), client.post(URL+"/remove",
                    json={"kind": "programme", "id": 2, "revision": 3})]:
                assert response.status_code == 409 and response.json()["detail"]["code"] == "PLAN_UNREADABLE"
                assert "private-data" not in response.text
            db.refresh(row)
            assert row.value == raw


def test_replaced_station_is_not_resurrected_from_the_session_identity_map():
    with app_db.SessionLocal() as db:
        reception.change(db, 0, reception.Tuner(name="FM", slot=1, decoder="rtl_fm"))
        row = Station(name="Original", stream_url="http://10.22.33.44/live.mp3", stream_codec="mp3", is_direct_audio=1)
        db.add(row)
        db.commit()
        db.refresh(row)
        station, = reception.describe(db)["stations"]
        entry = reception.Programme(name="Local FM", tuner=1, signal=FM, station_id=row.id,
                                    fingerprint=station["fingerprint"])
        with app_db.SessionLocal() as other:
            other.get(Station, row.id).stream_url = "http://10.22.33.55/new.mp3"
            other.commit()
        with pytest.raises(reception.Rejected, match="STATION_CHANGED"):
            reception.change(db, 1, entry)
        assert reception.describe(db)["revision"] == 1


def test_station_changed_during_assignment_does_not_consume_a_revision(monkeypatch):
    with app_db.SessionLocal() as db:
        reception.change(db, 0, reception.Tuner(name="FM", slot=1, decoder="rtl_fm"))
        db.add(Station(name="FM", stream_url="http://10.22.33.44/live.mp3", stream_codec="mp3", is_direct_audio=1))
        db.commit()
        station, = reception.describe(db)["stations"]
        entry = reception.Programme(name="Local FM", tuner=1, signal=FM, station_id=station["id"],
                                    fingerprint=station["fingerprint"])
        prepare = reception._assign

        def concurrent(*args):
            prepare(*args)
            with app_db.SessionLocal() as other:
                other.get(Station, station["id"]).internal = True
                other.commit()

        monkeypatch.setattr(reception, "_assign", concurrent)
        with pytest.raises(reception.Rejected, match="STATION_CHANGED"):
            reception.change(db, 1, entry)
        assert reception.describe(db)["revision"] == 1
        assert not reception.describe(db)["programmes"]


def test_two_catalogue_aliases_cannot_claim_one_direct_stream():
    with app_db.SessionLocal() as db:
        reception.change(db, 0, reception.Tuner(name="FM", slot=1, decoder="rtl_fm"))
        for alias, port in enumerate(["", ":80"]):
            db.add(Station(name=f"Alias {alias}", stream_url=f"http://10.22.33.44{port}/live.mp3",
                           stream_codec="mp3", is_direct_audio=1))
        db.commit()
        first, second = reception.describe(db)["stations"]
        reception.change(db, 1, reception.Programme(name="News", tuner=1, signal=FM,
                         station_id=first["id"], fingerprint=first["fingerprint"]))
        with pytest.raises(reception.Rejected, match="STATION_ASSIGNED"):
            reception.change(db, 2, reception.Programme(name="Rock", tuner=1, signal={**FM,"hz":97_200_000},
                             station_id=second["id"], fingerprint=second["fingerprint"]))


def test_concurrent_tuner_change_preserves_the_newer_plan(monkeypatch):
    with app_db.SessionLocal() as db:
        reception.change(db, 0, reception.Tuner(name="FM", slot=1, decoder="rtl_fm"))
        prepare = reception._assign

        def concurrent(*args):
            prepare(*args)
            with app_db.SessionLocal() as other:
                reception.change(other, 1, reception.Remove(kind="tuner", id=1))

        monkeypatch.setattr(reception, "_assign", concurrent)
        with pytest.raises(reception.Rejected, match="PLAN_CHANGED"):
            reception.change(db, 1, reception.Programme(name="News", tuner=1, signal=FM))
        plan = reception.describe(db)
        assert plan["revision"] == 2 and not plan["tuners"] and not plan["programmes"]


def test_carrier_conflict_and_capacity_do_not_change_saved_programmes():
    with app_db.SessionLocal() as db:
        tuner = reception.Tuner(name="One", slot=1, decoder="external")
        reception.change(db, 0, tuner)
        reception.change(db, 1, reception.Programme(name="FM", tuner=1, signal=FM))
        same = {"mode":"custom", "modulation":"wbfm", "hz":FM["hz"]}
        with pytest.raises(reception.Rejected, match="PROGRAMME_EXISTS"):
            reception.change(db, 2, reception.Programme(name="Again", tuner=1, signal=same))
        with pytest.raises(reception.Rejected, match="TUNER_EXISTS"):
            reception.change(db, 2, reception.Tuner(name="ONE", slot=2, decoder="external"))
        with pytest.raises(reception.Rejected, match="NO_TUNER"):
            reception.change(db, 2, reception.Programme(name="Unassigned", tuner=2, signal=same))
        for i in range(1, 24):
            block = {"mode":"dab", "block":"5C", "service_id":i}
            reception.change(db, i+1, reception.Programme(name=f"DAB {i}", tuner=1, signal=block))
        with pytest.raises(reception.Rejected, match="PROGRAMME_LIMIT"):
            reception.change(db, 25, reception.Programme(name="Full", tuner=1, signal={**FM, "hz":98_500_000}))
        saved = reception.describe(db)
        assert saved["revision"] == 25 and len(saved["programmes"]) == 24


def test_plan_consistency_and_multiple_services_on_one_dab_carrier():
    with app_db.SessionLocal() as db:
        def add(revision, action):
            reception.change(db, revision, action)

        tuner = reception.Tuner(slot=1, name="DAB decoder", decoder="welle_cli")
        add(0, tuner)
        with pytest.raises(reception.Rejected, match="PLAN_CHANGED"):
            add(0, tuner)
        with pytest.raises(reception.Rejected, match="DECODER_MISMATCH"):
            add(1, reception.Programme(name="Wrong", tuner=1, signal=FM))
        for i in (1, 2):
            signal = {"mode": "dab", "block": "5C", "service_id": i}
            add(i, reception.Programme(name="News " + str(i), tuner=1, signal=signal))
        plan = reception.describe(db)
        assert len(plan["programmes"]) == 2
        assert all(item["hz"] == 178352000 for item in plan["programmes"])
        with pytest.raises(reception.Rejected, match="PROGRAMME_EXISTS"):
            add(3, reception.Programme(name="Again", tuner=1, signal=signal))
        with pytest.raises(reception.Rejected, match="TUNER_ASSIGNED"):
            add(3, reception.Remove(kind="tuner", id=1))
        add(3, reception.Remove(kind="programme", id=2))
        assert [p["id"] for p in reception.describe(db)["programmes"]] == [3]
        assert not db.query(Station).count()


def test_local_station_binding_rejects_replaced_sources_and_excludes_private_data(monkeypatch):
    def no_dns(*args, **kwargs):
        pytest.fail("No network resolution expected")

    monkeypatch.setattr(socket, "getaddrinfo", no_dns)
    with app_db.SessionLocal() as db:
        for n, url in enumerate(("http://10.22.33.44/live.mp3", "http://192.168.50.25/blocked.mp3",
                                 "http://example.invalid/path.mp3", "https://10.22.33.44/live?token=hidden",
                                 "http://127.0.0.1/loopback.mp3")):
            db.add(Station(name="Station " + str(n), stream_url=url, stream_codec="mp3", is_direct_audio=1))
        db.commit()
        reception.change(db, 0, reception.Tuner(name="FM", slot=1, decoder="rtl_fm"))
        plan = reception.describe(db)
        assert [s["name"] for s in plan["stations"]] == ["Station 0"]
        station = plan["stations"][0]
        assert "http" not in repr(plan)
        programme = reception.Programme(name="Local FM", tuner=1, signal=FM,
                                       station_id=station["id"], fingerprint=station["fingerprint"])
        reception.change(db, 1, programme)
        assert reception.describe(db)["programmes"][0]["mapping"] == "LINKED"
        assert "http" not in db.query(RuntimeState).filter_by(key=reception.KEY).one().value
        db.get(Station, station["id"]).name = "Replacement"
        db.commit()
        assert reception.describe(db)["programmes"][0]["mapping"] == "CHANGED"
        reception.change(db, 2, reception.Remove(kind="programme", id=2))
        assert db.query(Station).count() == 5
        with pytest.raises(reception.Rejected, match="STATION_CHANGED"):
            reception.change(db, 3, programme)


@pytest.mark.integration
def test_api_is_lab_only_does_not_accept_urls_and_persists_config():
    with TestClient(create_web_app(background_tasks=False)) as client:
        assert client.get(URL).status_code == 409
        with app_db.SessionLocal() as db:
            db.add(Setting(key="ui_mode", value="lab"))
            db.commit()
        payload = {"name":"USB", "slot":1, "decoder":"external", "revision":0}
        assert client.post(URL+"/tuner", content="{}").status_code == 415
        assert client.post(URL+"/tuner", json={**payload, "revision":False}).status_code == 422
        assert client.post(URL+"/tuner", json={**payload, "name":"https://example.invalid"}).status_code == 422
        assert client.post(URL+"/tuner", json=payload).status_code == 200
        custom = {"mode":"custom", "hz":123456789, "modulation":"nfm"}
        entry = {"tuner":1, "name":"Test", "signal":custom, "revision":1}
        assert client.post(URL+"/programme", json={**entry, "url":"http://example.invalid"}).status_code == 422
        assert client.post(URL+"/programme", json=entry).status_code == 200
        data = client.get(URL).json()
        assert not data["hardware_access"] and not data["radio_contacted"] and not data["receiver_active"]
        assert tuning(parse_signal(data["programmes"][0]["signal"])) == ("nfm",123456789)
        assert client.post(URL+"/play", json={}).status_code == 422
