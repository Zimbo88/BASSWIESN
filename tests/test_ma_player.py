"""A simulated MA HTTP server and a separate simulated SoundTouch XML endpoint."""

import json
import httpx
import pytest

from basswiesn.app import db as app_db
from basswiesn.app.models import ConfigBackup, Device, DeviceActionJournal, Setting
from basswiesn.app.routers import ma_player
from basswiesn.app.services.providers.manager import ProviderManager
from basswiesn.app.services.providers.queue_player import NotReady, parse_targets
from test_admin_boundary import secured  # noqa: F401
from test_announcement_lab import Speaker, IP
from test_direct_select_transaction import BUILD, ID, info
from test_provider_framework import modern, TRACK
from test_provider_framework_api import client_and_headers

pytestmark = pytest.mark.integration
PLAYER = f"uuid:BO5EBO5E-F00D-F00D-FEED-{ID}"
PATH = "/api/lab/music-assistant/audition"
CHECK = {"device_id": ID, "item_id": TRACK["uri"], "operation": "check", "confirm": True}


class Fake(Speaker):
    def __init__(self):
        super().__init__('<ContentItem source="LOCAL_INTERNET_RADIO" location="test"/>')
        self.status = "STOP_STATE"
        self.player = {
            "player_id": PLAYER,
            "provider": "dlna",
            "type": "player",
            "device_info": {"ip_address": f"http://{IP}:8091/description.xml"},
            "available": True,
            "enabled": True,
            "synced_to": None,
            "active_group": None,
            "static_group_members": [],
            "group_members": [],
            "playback_state": "idle",
        }
        self.queue = {
            "queue_id": PLAYER,
            "available": True,
            "state": "idle",
            "items": 0,
            "flow_mode": False,
            "repeat_mode": "off",
            "shuffle_enabled": False,
            "dont_stop_the_music_enabled": False,
            "radio_source": [],
        }
        self.track = {
            **TRACK,
            "provider_mappings": [
                {
                    "provider_domain": "filesystem_local",
                    "provider_instance": "filesystem_local--music",
                    "item_id": "path-to-fixture",
                    "available": True,
                }
            ],
        }
        self.title = TRACK["name"]
        self.sources = '<sourceItem source="STORED_MUSIC_MEDIA_RENDERER" status="READY"/>'
        self.reads = []

    async def get_xml(self, path):
        self.reads.append(path)
        if path == "/sources":
            return f'<sources deviceID="{ID}">{self.sources}</sources>'
        if path == "/presets":
            return f'<presets deviceID="{ID}"/>'
        if path == "/now_playing" and self.writes:
            return (
                f'<nowPlaying deviceID="{ID}" source="STORED_MUSIC_MEDIA_RENDERER">'
                f"<playStatus>PLAY_STATE</playStatus><track>{self.title}</track></nowPlaying>"
            )
        return await super().get_xml(path)

    async def post_xml(self, path, xml):
        pytest.fail("No direct radio writes")

    def respond(self, request):
        if request.url.path == "/info":
            return httpx.Response(200, json={"server_version": "2.7.4"})
        command = json.loads(request.content)
        action, args = command["command"], command["args"]
        if action == "music/search":
            assert args == {
                "search_query": "Example",
                "media_types": ["track"],
                "library_only": True,
                "limit": 25,
            }
            return httpx.Response(
                200, json={"tracks": [self.track, {**self.track, "uri": "remote://track/12"}]}
            )
        if action == "music/item_by_uri":
            assert args == {"uri": TRACK["uri"]}
            return httpx.Response(200, json=self.track)
        if action == "players/get":
            assert args == {"player_id": PLAYER}
            return httpx.Response(200, json=self.player)
        if action == "player_queues/get":
            assert args == {"queue_id": PLAYER}
            return httpx.Response(200, json=self.queue)
        assert action == "player_queues/play_media"
        assert args == {"queue_id": PLAYER, "media": TRACK["uri"], "option": "play"}
        with app_db.SessionLocal() as db:
            assert db.query(ConfigBackup).count() == 1
        self.writes.append(args)
        if getattr(self, "flow", False):
            self.queue["flow_mode"] = True
        self.player["playback_state"] = "playing"
        self.queue.update(
            state="playing", active=True, items=1, current_item={"queue_id": PLAYER, "media_item": TRACK}
        )
        if self.lost_reply:
            raise httpx.ReadTimeout("Lost response")
        return httpx.Response(200, content=b"null", headers={"Content-Type": "application/json"})


@pytest.fixture
def rig(secured, monkeypatch):
    sim = Fake()
    monkeypatch.setenv("MUSIC_ASSISTANT_DLNA_TARGETS", f"{ID}={PLAYER}")
    with app_db.SessionLocal() as db:
        db.add_all(
            [
                Setting(key="ui_mode", value="lab"),
                Device(
                    device_id=ID,
                    ip_address=IP,
                    name="Office",
                    model="SoundTouch 30",
                    firmware=BUILD,
                    info_xml=info(),
                    identity_verified=True,
                    reachable=True,
                ),
            ]
        )
        db.commit()
    monkeypatch.setattr(ma_player, "SoundTouchClient", lambda *a, **kw: sim)
    adapter, calls = modern(sim.respond)
    client, headers = client_and_headers(ProviderManager((adapter,)))
    return sim, calls, client, headers


def plan(client, headers):
    result = client.post(PATH, json=CHECK, headers=headers)
    assert result.status_code == 200, result.text
    data = result.json()
    assert data["status"] == "PREVIEW" and data["volume"] == 3
    return {**CHECK, "operation": "play", "approval": data["approval"]}


@pytest.mark.parametrize(
    "lost,title,verified",
    [(True, TRACK["name"], True), (False, TRACK["name"], True), (False, "Wrong", False)],
)
def test_ma_accepted_is_not_playback(rig, lost, title, verified):
    sim, calls, client, headers = rig
    sim.lost_reply, sim.title = lost, title
    approved = plan(client, headers)
    assert not sim.writes
    response = client.post(PATH, json=approved, headers=headers)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == ("PLAYING" if verified else "DIVERGED")
    assert data["queue_verified"] and data["radio_verified"] is verified
    assert not data["audible_verified"] and not data["automatic_retry"]
    assert PLAYER not in response.text and IP not in response.text
    with app_db.SessionLocal() as db:
        records = db.query(DeviceActionJournal).filter_by(job_id=data["job_id"]).all()
        assert [x.phase for x in records] == ["PREPARED", "DISPATCHING", data["status"]]
    sim.queue.update(state="idle", items=0, current_item=None)
    sim.player.update(playback_state="idle")
    previous = sim.writes.pop()
    assert client.post(PATH, json=approved, headers=headers).status_code == 409
    assert previous["option"] == "play" and not sim.writes


def test_flow_is_not_an_independent_queue_confirmation(rig):
    sim, _, client, headers = rig
    sim.flow = True
    sim.lost_reply = False
    observed = client.post(PATH, json=plan(client, headers), headers=headers).json()
    assert observed["radio_verified"] and not observed["queue_verified"]
    assert observed["status"] == "DIVERGED" and len(sim.writes) == 1


@pytest.mark.parametrize("change", ["volume", "within_range", "ramping", "missing_target", "source", "zone", "ceiling"])
def test_last_provider_round_trip_cannot_authorize_stale_state(rig, monkeypatch, change):
    sim, _, client, headers = rig
    approved = plan(client, headers)
    original = sim.get_xml
    from basswiesn.app.services.providers.queue_player import QueuePlayer
    play = QueuePlayer.play

    async def delayed(self, track, authorize):
        async def late_check():
            if change == "ceiling":
                with app_db.SessionLocal() as db:
                    db.add(Setting(key="safe_startup_volume", value="1"))
                    db.commit()
            elif change == "source":
                sim.sources = ""
            elif change == "ramping":
                sim.goal = 17
            elif change in {"volume", "within_range"}:
                sim.volume = sim.goal = 18 if change == "volume" else 4

            async def changed(path):
                if path == "/getZone" and change == "zone":
                    return '<zone master="OTHER"/>'
                xml = await original(path)
                if path == "/volume" and change == "missing_target":
                    return xml.replace("<targetvolume>3</targetvolume>", "")
                return xml

            monkeypatch.setattr(sim, "get_xml", changed)
            await authorize()
        await play(self, track, late_check)

    monkeypatch.setattr(QueuePlayer, "play", delayed)
    assert client.post(PATH, json=approved, headers=headers).status_code == 409
    assert not sim.writes
    with app_db.SessionLocal() as db:
        assert [row.phase for row in db.query(DeviceActionJournal).order_by(DeviceActionJournal.id)] == [
            "PREPARED", "ABORTED"
        ]


@pytest.mark.parametrize("first, expected, reads", [
    ("", "PLAYING", 2),
    ("<track/>", "PLAYING", 2),
    ("<track>Wrong</track>", "DIVERGED", 1),
    ("<track>Fixture track</track><artist>Wrong</artist>", "DIVERGED", 1),
    ("<track>Fixture track</track><track/>", "DIVERGED", 1),
])
def test_metadata_may_arrive_late_but_must_not_contradict_queue(rig, monkeypatch, first, expected, reads):
    sim, _, client, headers = rig
    original = sim.get_xml
    observations = []

    async def staggered(path):
        xml = await original(path)
        if path == "/now_playing" and sim.writes:
            observations.append(xml)
            if len(observations) == 1:
                return xml.replace("<track>Fixture track</track>", first)
        return xml

    monkeypatch.setattr(sim, "get_xml", staggered)
    result = client.post(PATH, json=plan(client, headers), headers=headers).json()
    assert result["status"] == expected and len(observations) == reads
    assert len(sim.writes) == 1


def test_preconditions(rig, monkeypatch):
    sim, calls, client, headers = rig
    assert client.post(PATH, json=CHECK).status_code == 403
    for changes in ({"confirm": False}, {"item_id": "https://example.invalid/x"}, {"queue_id": PLAYER}):
        assert client.post(PATH, json={**CHECK, **changes}, headers=headers).status_code == 422
    assert not calls and not sim.reads
    approved = plan(client, headers)
    sim.volume = sim.goal = 4
    assert client.post(PATH, json=approved, headers=headers).status_code == 409
    sim.goal = sim.volume = 3
    assert client.post(PATH, json=approved, headers=headers).status_code == 409
    for obj, key, value in [
        (sim.player, "group_members", ["other"]),
        (sim.player["device_info"], "ip_address", "192.0.2.43"),
        (sim.queue, "items", 1),
        (sim.track["provider_mappings"][0], "provider_domain", "other"),
    ]:
        with monkeypatch.context() as m:
            m.setitem(obj, key, value)
            assert client.post(PATH, json=CHECK, headers=headers).status_code == 409
    assert not sim.writes


def test_ma_library_only_search_does_not_read_radio(rig):
    sim, calls, client, headers = rig
    path = "/api/lab/music-assistant/tracks"
    for data in [{"query": "Example", "uri": "other"}, {"query": "http://example.invalid/"}]:
        assert client.post(path, json=data, headers=headers).status_code in (400, 422)
    assert not calls
    assert client.post(path, json={"query": "Example"}, headers=headers).json()["items"] == [
        {"name": TRACK["name"], "artists": [a["name"] for a in TRACK["artists"]], "item_id": TRACK["uri"]}
    ]
    assert not sim.reads


def test_protected_before_any_contact(rig):
    sim, calls, client, headers = rig
    with app_db.SessionLocal() as db:
        db.add(Setting(key="protected_device_ids", value=ID))
        db.commit()
    assert client.post(PATH, json=CHECK, headers=headers).status_code == 403
    assert not calls and not sim.reads


def test_player_publishes_shapes_without_echoing_approval(rig):
    sim, calls, client, headers = rig
    schema = client.app.openapi()["paths"][PATH]["post"]
    body = schema["requestBody"]["content"]["application/json"]["schema"]
    assert set(body["required"]) == {"device_id", "item_id", "operation", "confirm"}
    assert "approval" in body["properties"]
    assert "Receipt" in schema["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    response = client.post(PATH, json={**CHECK, "approval": "never-display-this"}, headers=headers)
    assert response.status_code == 422 and "never-display-this" not in response.text
    assert not calls and not sim.reads


@pytest.mark.parametrize(
    "sources",
    [
        '<sourceItem source="STORED_MUSIC" status="READY"/>',
        '<sourceItem source="STORED_MUSIC_MEDIA_RENDERER" status="UNAVAILABLE"/>',
        '<sourceItem source="STORED_MUSIC_MEDIA_RENDERER" status="READY"/>' * 2,
    ],
)
def test_no_start_when_renderer_becomes_unavailable(rig, sources):
    sim, _, client, headers = rig
    approved = plan(client, headers)
    sim.sources = sources
    result = client.post(PATH, json=approved, headers=headers)
    assert result.json()["detail"]["code"] == "RENDERER_NOT_READY"
    assert not sim.writes


@pytest.mark.parametrize("value", ["foo", f"{ID}={PLAYER},{ID}={PLAYER}", f"001122334455={PLAYER}"])
def test_mapping_must_be_unique(value):
    with pytest.raises(NotReady):
        parse_targets(value)
