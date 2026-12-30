"""One-shot LAB snapshot; every room is an in-memory reader without POST."""
from __future__ import annotations

import asyncio
import json

import pytest

from basswiesn.app.services.zone_observation import ZoneObservation, observe_zone

pytestmark = pytest.mark.integration
ADDRESSES = {"A": "192.0.2.41", "b": "192.0.2.42"}
PATHS = ["/info", "/getZone", "/now_playing", "/info"]
MASTER = '<zone master="A"><member ipaddress="::ffff:192.0.2.42">B</member></zone>'
MEMBER = '<zone master="a"/>'
PRIVATE = "not-for-output"


def player(identity: str, state: str = "PLAY_STATE", source: str = "AIRPLAY") -> str:
    return (f'<nowPlaying deviceID="{identity}" source="{source}"><playStatus>{state}</playStatus>'
            f'<ContentItem source="{source}" location="http://example.invalid/{PRIVATE}" '
            f'sourceAccount="{PRIVATE}"/><track>{PRIVATE}</track></nowPlaying>')


class Room:
    def __init__(self, identity: str, zone: str) -> None:
        self.calls: list[str] = []
        self.xml: dict[str, str | Exception] = {
            "/info": f'<info deviceID="{identity}"><name>{PRIVATE}</name></info>',
            "/getZone": zone, "/now_playing": player(identity),
        }
        self.final_info: str | Exception | None = None

    async def get_xml(self, path: str) -> str:
        self.calls.append(path)
        value = self.xml[path]
        if self.final_info is not None and path == "/info" and len(self.calls) > 1:
            value = self.final_info
        if isinstance(value, Exception):
            raise value
        return value


def read(master: Room, member: Room) -> ZoneObservation:
    snapshot = asyncio.run(observe_zone({"A": master, "b": member}, addresses=ADDRESSES))
    encoded = json.dumps(snapshot)
    assert PRIVATE not in encoded and "192.0.2." not in encoded and "http://" not in encoded
    assert snapshot["acoustic_sync_verified"] is False
    return snapshot


@pytest.mark.parametrize("member_view", [MEMBER, MASTER])
def test_full_master_and_sparse_or_full_member_cannot_prove_sync(member_view: str) -> None:
    master, member = Room("A", MASTER), Room("B", member_view)
    snapshot = read(master, member)
    assert master.calls == member.calls == PATHS
    assert snapshot["topology"] == "CONSISTENT"
    assert snapshot["master_device_id"] == "A" and snapshot["playback"] == "PLAYING"
    assert [(item["device_id"], item["role"], item["master_device_id"], item["issues"])
            for item in snapshot["rooms"]] == [("A", "MASTER", "A", []), ("b", "MEMBER", "A", [])]


def test_two_idle_radios_do_not_form_a_group() -> None:
    master, member = Room("A", "<zone/>"), Room("B", '<zone master="B"><member>B</member></zone>')
    for identity, room in (("A", master), ("B", member)):
        room.xml["/now_playing"] = (f'<nowPlaying deviceID="{identity}" source="STANDBY">'
                                    '<ContentItem source="STANDBY"/></nowPlaying>')
    snapshot = read(master, member)
    assert snapshot["topology"] == "STANDALONE" and snapshot["master_device_id"] is None
    assert snapshot["playback"] == "IDLE"
    assert all(item["role"] == "STANDALONE" for item in snapshot["rooms"])


@pytest.mark.parametrize(("view", "issue", "state"), [
    ('<zone master="A"><member ipaddress="192.0.2.80">B</member></zone>', "ADDRESS_MISMATCH", "DIVERGED"),
    ('<zone master="A"><member>B</member><member>not-for-output</member></zone>', "OUTSIDE_SELECTION", "INCOMPLETE"),
    ('<zone master="not-for-output"/>', "OUTSIDE_SELECTION", "INCOMPLETE"),
    ("<zone/>", "MASTER_MISMATCH", "DIVERGED"),
    ('<zone master="A"><member>b</member><member>B</member></zone>', "INVALID_ZONE", "INCOMPLETE"),
    ("<zone><unknown/></zone>", "INVALID_ZONE", "INCOMPLETE"),
    ('<!DOCTYPE zone><zone/>', "INVALID_ZONE", "INCOMPLETE"),
    ("<zone>" + " " * 65536 + "</zone>", "INVALID_ZONE", "INCOMPLETE"),
])
def test_never_follow_or_publish_xml_peers(view: str, issue: str, state: str) -> None:
    master, member = Room("A", view), Room("B", MEMBER)
    snapshot = read(master, member)
    assert snapshot["topology"] == state and snapshot["master_device_id"] is None
    assert issue in snapshot["rooms"][0]["issues"]
    assert master.calls == member.calls == PATHS


def test_master_omits_selected_member_that_still_reports_it() -> None:
    snapshot = asyncio.run(observe_zone({"A": Room("A", MASTER), "B": Room("B", MEMBER), "C": Room("C", MEMBER)}))
    assert snapshot["topology"] == "DIVERGED" and snapshot["master_device_id"] is None
    assert "MEMBERSHIP_MISMATCH" in snapshot["rooms"][0]["issues"]


@pytest.mark.parametrize(("path", "reply", "count", "issue"), [
    ("/info", '<info deviceID="A"/>', 1, "IDENTITY_MISMATCH"),
    ("/getZone", '<zone deviceID="A"/>', 2, "IDENTITY_MISMATCH"),
    ("/now_playing", player("A"), 3, "IDENTITY_MISMATCH"),
    ("/now_playing", player("B").replace("<ContentItem ", '<ContentItem deviceID="A" '), 3, "IDENTITY_MISMATCH"),
    ("final", '<info deviceID="A"/>', 4, "IDENTITY_MISMATCH"),
    ("final", TimeoutError(PRIVATE), 4, "READ_FAILED"),
])
def test_failed_identity_fence_discards_entire_room(
    path: str, reply: str | Exception, count: int, issue: str,
) -> None:
    member = Room("B", MEMBER)
    if path == "final":
        member.final_info = reply
    else:
        member.xml[path] = reply
    snapshot = read(Room("A", MASTER), member)
    assert member.calls == PATHS[:count]
    assert snapshot["topology"] == "INCOMPLETE" and snapshot["playback"] == "UNKNOWN"
    assert snapshot["rooms"][1] == {
        "device_id": "b", "role": "UNKNOWN", "master_device_id": None, "source": None,
        "play_status": None, "issues": [issue],
    }


@pytest.mark.parametrize(("reply", "state", "issues"), [
    (player("B", "BUFFERING_STATE"), "BUFFERING", []),
    (player("B", "PAUSE_STATE"), "MIXED", []),
    (player("B", source="AUX"), "MIXED", []),
    (player("B", source=PRIVATE), "UNKNOWN", ["INVALID_PLAYBACK"]),
    (player("B", state=PRIVATE), "UNKNOWN", ["INVALID_PLAYBACK"]),
    (player("B").replace("</nowPlaying>", "<playStatus>PLAY_STATE</playStatus></nowPlaying>"),
     "UNKNOWN", ["INVALID_PLAYBACK"]),
    (TimeoutError(PRIVATE), "UNKNOWN", ["READ_FAILED"]),
])
def test_playback_is_separate_from_topology(reply: str | Exception, state: str, issues: list[str]) -> None:
    member = Room("B", MEMBER)
    member.xml["/now_playing"] = reply
    snapshot = read(Room("A", MASTER), member)
    assert snapshot["topology"] == "CONSISTENT" and snapshot["playback"] == state
    assert snapshot["rooms"][1]["issues"] == issues
    assert member.calls == PATHS


def test_ambiguous_or_protected_selection_never_contacts_even_the_first_room() -> None:
    master, member = Room("A", MASTER), Room("B", MEMBER)
    for identities in (["A"], ["A", "a"], ["A", "CCDDEEFF0011"], list("ABCDEFGHI")):
        with pytest.raises(ValueError):
            asyncio.run(observe_zone({name: master if name == "A" else member for name in identities}))
    for address in ("::ffff:192.0.2.41", "192.168.50.25", "example.invalid"):
        with pytest.raises(ValueError):
            asyncio.run(observe_zone({"A": master, "b": member}, addresses={**ADDRESSES, "b": address}))
    assert not master.calls and not member.calls


def test_parallel_rooms_are_drained_before_cancellation_returns() -> None:
    async def scenario() -> None:
        started = asyncio.Event()
        entering: set[str] = set()
        leaving: set[str] = set()

        class Waiting:
            def __init__(self, identity: str) -> None:
                self.identity = identity

            async def get_xml(self, path: str) -> str:
                entering.add(self.identity)
                if len(entering) == 2:
                    started.set()
                try:
                    await asyncio.Event().wait()
                    raise AssertionError("unreachable")
                finally:
                    await asyncio.sleep(0)
                    leaving.add(self.identity)

        task = asyncio.create_task(observe_zone({name: Waiting(name) for name in ADDRESSES}))
        await asyncio.wait_for(started.wait(), 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert entering == leaving == set(ADDRESSES)

    asyncio.run(scenario())
