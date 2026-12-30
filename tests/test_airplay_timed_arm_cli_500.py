"""Verify the explicit timed LAB CLI passes the selected level policy, without I/O."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from basswiesn.app.services.airplay_bridge import timed_lab_app
from tools import run_timed_airplay_app as cli


ARM = [
    "arm",
    "--scope", "fixture.json",
    "--lease-address", "192.0.2.42",
    "--control", "fixture.sock",
    "--owner-digest", "a" * 64,
    "--confirm", "EXPLICIT_TIMED_RADIO_TRIAL",
]


@pytest.mark.parametrize(
    ("flags", "live", "pinned"),
    [
        ([], True, {}),
        (["--trial-nonrealtime"], True, {}),
        (["--trial-pair-buffer"], True, {}),
        (["--preserve-existing-levels"], True, {}),
        (["--quiet-test"], False, {}),
        (["--preserve-volume", "4"], False, {"fixture-master": 4}),
    ],
)
def test_arm_uses_live_readback_by_default_without_early_probe(monkeypatch, flags, live, pinned):
    args = cli.parser().parse_args([*ARM, *flags])
    pilot = SimpleNamespace(master="fixture-master")
    plan = SimpleNamespace(targets=())
    engine, session_factory = Mock(), object()
    owner = Mock()
    owner.run = AsyncMock(return_value={"status": "FINISHED"})
    make_owner = Mock(return_value=owner)
    open_database = Mock(return_value=engine)
    monkeypatch.setattr(cli, "load_private_lab_config", Mock(return_value={}))
    monkeypatch.setattr(cli, "parse_owned_lab", Mock(return_value=(pilot, None, plan)))
    monkeypatch.setattr(cli.os, "geteuid", lambda: 10001)
    monkeypatch.setattr(cli, "database", open_database)
    monkeypatch.setattr(cli, "sessionmaker", Mock(return_value=session_factory))
    monkeypatch.setattr(timed_lab_app, "TimedLabApp", make_owner)

    assert asyncio.run(cli.run(args)) == 0
    open_database.assert_called_once_with(pilot, readonly=False)
    assert make_owner.call_args.args == (pilot, session_factory)
    assert make_owner.call_args.kwargs["preserve_current_levels"] is live
    assert make_owner.call_args.kwargs["preserve_volumes"] == pinned
    assert make_owner.call_args.kwargs["trial_nonrealtime"] is ("--trial-nonrealtime" in flags)
    assert make_owner.call_args.kwargs["trial_pair_buffer"] is ("--trial-pair-buffer" in flags)
    engine.dispose.assert_called_once()


@pytest.mark.parametrize(
    "flags",
    [
        ["--preserve-existing-levels", "--quiet-test"],
        ["--preserve-existing-levels", "--preserve-volume", "3"],
        ["--quiet-test", "--preserve-volume", "3"],
        ["--trial-nonrealtime", "--trial-pair-buffer"],
    ],
)
def test_arm_does_not_allow_conflicting_volume_policies(flags):
    with pytest.raises(SystemExit) as exc:
        cli.parser().parse_args([*ARM, *flags])
    assert exc.value.code == 2
