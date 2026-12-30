"""Opt-in boundary: no URL in argv, no real station, no real radio."""
import asyncio
from contextlib import aclosing
import io
import json
import sys

import pytest

from basswiesn import cli_live
from basswiesn.app.services import media_public
from test_media_public import Sender, URL, response
from test_media_shared import frame

pytestmark = pytest.mark.integration
ARGS = ["--allow-public-stream", "--format", "mp3", "--frames", "5"]


@pytest.mark.parametrize("args", [[], ARGS[1:], ARGS + ["--url", "PRIVATE"], ARGS + ["--readers", "9"],
                                  ARGS + ["--frames", "0"], ARGS + ["--format", "unknown"]])
def test_explicit_approval_before_reading_any_source(monkeypatch, args, capsys):
    class Refuse:
        def readline(self, *a):
            pytest.fail("read without valid input and explicit approval")
    monkeypatch.setattr(sys, "stdin", Refuse())
    with pytest.raises(SystemExit) as exc:
        cli_live.main(args)
    assert exc.value.code == 2 and "PRIVATE" not in capsys.readouterr().err


def test_rejected_link_absent_from_diagnostics(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(URL + "?key=PRIVATE\n"))
    assert cli_live.main(ARGS) == 1
    out, err = capsys.readouterr()
    assert "PRIVATE" not in out + err and URL not in out + err
    assert json.loads(out) == {"status": "FAILED", "reason": "URL_REJECTED", "radio_contacted": False}


@pytest.mark.parametrize("broken", [True, False])
def test_cli_one_upstream_read_or_explicit_interruption(monkeypatch, capsys, broken):
    source = Sender(response("audio/mpeg", frame(1) * (3 if broken else 20)))
    monkeypatch.setattr(sys, "stdin", io.StringIO(URL + "\n"))
    def station(url, *, resolver):
        assert isinstance(resolver, cli_live._StationResolver)
        return source.reader

    monkeypatch.setattr(media_public, "PublicStation", station)
    assert cli_live.main(ARGS) == int(broken)
    out, err = capsys.readouterr()
    report = json.loads(out)
    assert URL not in out + err and not report["radio_contacted"] and len(source.requests) == 1
    if broken:
        assert report["status"] == "FAILED" and report["reason"] == "STREAM_ENDED"
    else:
        assert report["status"] == "SAMPLE_VERIFIED" and report["simulated_listeners"] is True
        assert report["delivered_bytes"] == 2 * report["mp3_bytes_each"] == 4170


def test_one_lookup_worker_per_station_but_no_cached_answers(monkeypatch):
    fake = """
import socket
answers = iter(["192.0.2.1", "192.0.2.2"])
def lookup(host, port, *, type):
    assert host == "music.example.org" and port == 443 and type == socket.SOCK_STREAM
    return [(None, None, None, None, (next(answers), port))]
socket.getaddrinfo = lookup
"""
    monkeypatch.setattr(cli_live, "_LOOKUP", fake + cli_live._LOOKUP)

    async def verify():
        async with aclosing(cli_live._StationResolver()) as resolver:
            assert await resolver("music.example.org", 443) == ("192.0.2.1",)
            child = resolver._child
            for host, port in (("else.example.org", 443), ("music.example.org", 80),
                               ("music.example.org\n?", 443)):
                with pytest.raises(ValueError):
                    await resolver(host, port)
            assert await resolver("music.example.org", 443) == ("192.0.2.2",)
            assert resolver._child is child and child.returncode is None
        assert child.returncode is not None

    asyncio.run(asyncio.wait_for(verify(), timeout=4))


def test_cancel_reaps_blocked_dns_before_next_request(monkeypatch):
    # Resolve once so the worker is running, then stall the second query.
    # No resolver or network access occurs in either process.
    fake = """
import socket, time
first = True
def blocked(*args, **kwargs):
    global first
    if first:
        first = False
        return [(None, None, None, None, ("192.0.2.3", 443))]
    time.sleep(30)
socket.getaddrinfo = blocked
"""
    monkeypatch.setattr(cli_live, "_LOOKUP", fake + cli_live._LOOKUP)

    async def verify():
        async with aclosing(cli_live._StationResolver()) as resolver:
            assert await resolver("music.example.org", 443) == ("192.0.2.3",)
            child = resolver._child
            query = asyncio.create_task(resolver("music.example.org", 443))
            await asyncio.sleep(0)
            with pytest.raises(ValueError):
                await resolver("music.example.org", 443)
            query.cancel()
            with pytest.raises(asyncio.CancelledError):
                await query
            assert child.returncode is not None and resolver._child is None
            assert await resolver("music.example.org", 443) == ("192.0.2.3",)

    asyncio.run(asyncio.wait_for(verify(), timeout=4))
