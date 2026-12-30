"""Offline-only tests for the pinned Shairport 5.6.3 renderer."""

from __future__ import annotations

import builtins
from dataclasses import replace
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tarfile
from typing import Callable

import pytest

from basswiesn.app.services.airplay_bridge.multi_instance_topology import (
    ReceiverRequest,
    build_topology,
)
from basswiesn.app.services.airplay_bridge.pilot_runner import PilotConfig, PilotDevice
from basswiesn.app.services.airplay_bridge.runtime_contract import (
    AddressScope,
    SHAIRPORT_COMMIT,
    SHAIRPORT_SOURCE_SHA256,
    reviewed_runtime_artifact,
)
from basswiesn.app.services.airplay_bridge.shairport_runtime_config import (
    SHAIRPORT_BINARY,
    ShairportConfigError,
    ShairportReceiverSpec,
    build_shairport_receiver_spec,
    render_shairport_command,
    render_shairport_config,
)
from basswiesn.app.services.airplay_bridge.timed_provider_plan import (
    prepare_timed_provider_plan,
)


pytestmark = pytest.mark.unit


def _pilot(root: Path) -> PilotConfig:
    state = root / "state"
    devices = (
        PilotDevice(
            "AABBCCDDEEFF",
            "10.77.0.41",
            ("AABBCCDDEEFF", "10.77.0.41", "model-a", "27.0.6", "sm2"),
            state / "receiver-a.sock",
        ),
        PilotDevice(
            "112233445566",
            "10.77.0.42",
            ("112233445566", "10.77.0.42", "model-b", "27.0.6", "scm"),
            state / "receiver-b.sock",
        ),
    )
    return PilotConfig(
        data_dir=root,
        database_path=root / "basswiesn.db",
        devices=devices,
        master=devices[0].device_id,
        receiver_binary_sha256="1" * 64,
        controller_nonce="2" * 32,
        relay_url="http://10.77.0.10:8098/relay/example.mp3",
        base_url="http://10.77.0.10:1517",
        listen_host="10.77.0.10",
        listen_port=1517,
        lifetime_seconds=60,
        wait_seconds=10,
        test_volume=1,
        ipc_peer_uid=os.geteuid(),
        status_path=state / "status.json",
        receipt_path=state / "receipt.json",
        stop_path=state / "stop",
    )


def _plans(
    root: Path,
    *,
    first_name: str = "Sound Big",
    provider_root: Path = Path("/run/basswiesn-ap2"),
):
    config = _pilot(root)
    artifact = reviewed_runtime_artifact("linux/arm64")
    requests = [
        ReceiverRequest(
            device_id=config.devices[0].device_id,
            display_name=first_name,
            listen_address="10.77.0.10",
            listen_interface="eth0",
            identity_seed=sha256(b"test-airplay-big").digest(),
            port=7000,
        ),
        ReceiverRequest(
            device_id=config.devices[1].device_id,
            display_name="Sideboard",
            listen_address="10.77.0.10",
            listen_interface="eth0",
            identity_seed=sha256(b"test-airplay-sideboard").digest(),
            port=7001,
        ),
    ]
    topology = build_topology(
        requests,
        runtime_artifact=artifact,
        address_scope=AddressScope.RFC1918_LAN,
    )
    provider = prepare_timed_provider_plan(
        config,
        runtime_root=provider_root,
        provider_ports={
            config.devices[0].device_id: 18091,
            config.devices[1].device_id: 18092,
        },
        artifact=artifact,
        topology=topology,
    )
    return config, topology, provider


def _spec(root: Path, *, first_name: str = "Sound Big"):
    config, topology, provider = _plans(root, first_name=first_name)
    spec = build_shairport_receiver_spec(
        topology,
        provider,
        config.devices[0].device_id,
        config_path=Path("/run/basswiesn-ap2/sound-big.conf"),
    )
    return topology, provider, spec


def test_prepare_timed_launch_round_trips_without_io(tmp_path: Path) -> None:
    from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import (
        launch_bundle_manifest,
        launch_spec_from_manifest,
    )
    from basswiesn.app.services.airplay_bridge.timed_runtime_preparation import (
        prepare_timed_launch,
    )

    root = Path("/run/basswiesn-ap2")
    shared = root / "shared"
    configs = tmp_path / "not-created"
    _, topology, provider = _plans(tmp_path, provider_root=shared)
    prepared = prepare_timed_launch(
        topology,
        provider,
        activation_nonce="1" * 32,
        runtime_root=root,
        config_root=configs,
        shared_root=shared,
        code_manifest_sha256="4" * 64,
    )
    assert not configs.exists()
    spec = prepared.spec
    assert spec.deployment_digest == provider.deployment_digest
    assert spec.namespace_address == "10.77.0.10"
    assert spec.network_lease_path == configs / "network-lease.json"
    assert len(prepared.configurations) == 2
    assert {item.role for item in spec.receivers} == {
        f"receiver-{item.backend_instance}" for item in topology.receivers
    }
    assert all(
        path == item.configuration_path and text == render_shairport_config(item.shairport)
        for (path, text), item in zip(prepared.configurations, spec.receivers, strict=True)
    )
    manifest = launch_bundle_manifest(spec)
    assert "activation_nonce" not in manifest
    assert all("initial_volume" not in item for item in manifest["receivers"])
    assert launch_spec_from_manifest(manifest, activation_nonce="1" * 32) == spec


@pytest.mark.parametrize(("level", "expected"), [(0, "-30.0"), (1, "-29.7"), (22, "-23.4"), (100, "0.0")])
def test_initial_volume_is_a_digest_bound_radio_backend_suggestion_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, level: int, expected: str,
) -> None:
    from basswiesn.app.services.airplay_bridge import shairport_runtime_config as renderer

    topology, provider, original = _spec(tmp_path)

    def build(value: int) -> ShairportReceiverSpec:
        return build_shairport_receiver_spec(
            topology, provider, original.receiver.device_id,
            config_path=original.config_path, initial_volume=value,
        )

    with pytest.raises(ShairportConfigError, match="radio-volume backend"):
        build(level)
    monkeypatch.setattr(renderer, "RADIO_VOLUME_PATCH_SHA256", provider.artifact.backend_patch_sha256)
    bound = build(level)
    assert bound.configuration_digest != original.configuration_digest
    directive = f"  default_airplay_volume = {expected};\n"
    text = render_shairport_config(bound)
    assert text.count(directive) == 1 and text.index(directive) < text.index("metadata =")
    assert text.replace(directive, "") == render_shairport_config(original)
    assert render_shairport_command(bound) == render_shairport_command(original)
    with pytest.raises(ShairportConfigError, match="specification changed"):
        render_shairport_config(replace(bound, initial_volume=(level + 1) % 101))
    for invalid in (-1, 101, True, 20.0, "20"):
        with pytest.raises(ShairportConfigError, match="initial volume"):
            build(invalid)


def test_initial_volumes_bind_all_rooms_and_round_trip_without_nulls(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from basswiesn.app.services.airplay_bridge import shairport_runtime_config, timed_runtime_supervisor
    from basswiesn.app.services.airplay_bridge.timed_runtime_bundle import (
        launch_bundle_manifest, launch_spec_from_manifest,
    )
    from basswiesn.app.services.airplay_bridge.timed_runtime_preparation import prepare_timed_launch
    from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import TimedRuntimeError

    root = Path("/run/basswiesn-ap2")
    _, topology, provider = _plans(tmp_path, provider_root=root / "shared")
    first, second = (item.device_id for item in topology.receivers)
    levels = {second: 42, first: 13}
    kwargs = dict(
        activation_nonce="1" * 32, runtime_root=root, config_root=tmp_path / "configs",
        shared_root=root / "shared", code_manifest_sha256="4" * 64,
    )
    plain = prepare_timed_launch(topology, provider, **kwargs)
    for bad in ({}, {first: 13}, {**levels, "other": 1}, {first: 13, second: None}, {**levels, first: False}):
        with pytest.raises(TimedRuntimeError, match="initial volumes"):
            prepare_timed_launch(topology, provider, initial_volumes=bad, **kwargs)
    patch = provider.artifact.backend_patch_sha256
    monkeypatch.setattr(shairport_runtime_config, "RADIO_VOLUME_PATCH_SHA256", patch)
    # The launch guard is independent of the builder: an otherwise internally
    # consistent receiver document cannot enable this on a PCM-only runtime.
    with pytest.raises(TimedRuntimeError, match="radio-volume backend"):
        prepare_timed_launch(topology, provider, initial_volumes=levels, **kwargs)
    monkeypatch.setattr(timed_runtime_supervisor, "RADIO_VOLUME_PATCH_SHA256", patch)
    spec = prepare_timed_launch(topology, provider, initial_volumes=levels, **kwargs).spec
    with pytest.raises(TimedRuntimeError, match="incomplete initial volume"):
        replace(spec, receivers=(spec.receivers[0], plain.spec.receivers[1])).validate()
    manifest = launch_bundle_manifest(spec)
    assert {row["receiver"]["device_id"]: row["initial_volume"] for row in manifest["receivers"]} == levels
    assert launch_spec_from_manifest(manifest, activation_nonce=spec.activation_nonce) == spec

    # An explicitly null suggestion is not equivalent to an absent one, even
    # in an otherwise valid bundle with a recomputed outer digest.
    malformed = launch_bundle_manifest(plain.spec)
    malformed["receivers"][0]["initial_volume"] = None
    del malformed["bundle_digest"]
    encoded = json.dumps(malformed, separators=(",", ":"), sort_keys=True).encode()
    malformed["bundle_digest"] = sha256(encoded).hexdigest()
    with pytest.raises(TimedRuntimeError, match="initial volume must be an integer"):
        launch_spec_from_manifest(malformed, activation_nonce=spec.activation_nonce)


def test_prepare_timed_launch_rejects_mismatched_paths_and_plans(tmp_path: Path) -> None:
    from basswiesn.app.services.airplay_bridge.timed_runtime_preparation import (
        prepare_timed_launch,
    )
    from basswiesn.app.services.airplay_bridge.timed_runtime_supervisor import TimedRuntimeError

    root = Path("/run/basswiesn-ap2")
    shared = root / "shared"
    _, topology, provider = _plans(tmp_path, provider_root=shared)
    _, renamed, _ = _plans(tmp_path, first_name="Different Name", provider_root=shared)
    arguments = dict(
        activation_nonce="1" * 32,
        runtime_root=root,
        config_root=tmp_path / "config",
        shared_root=shared,
        code_manifest_sha256="4" * 64,
    )
    with pytest.raises(TimedRuntimeError, match="plans? do not match"):
        prepare_timed_launch(renamed, provider, **arguments)
    with pytest.raises(TimedRuntimeError, match="outside its owner root"):
        prepare_timed_launch(topology, provider, **{**arguments, "shared_root": root / "other"})


def test_golden_config_contains_every_reviewed_runtime_binding(tmp_path: Path) -> None:
    _topology, _provider, spec = _spec(tmp_path)
    receiver = spec.receiver
    target = spec.target
    airplay_integer = "0x" + receiver.airplay_device_id.replace(":", "") + "L"
    expected = (
        "general =\n"
        "{\n"
        f'  name = "{receiver.name}";\n'
        '  service_type = "airplay2";\n'
        '  output_backend = "basswiesn";\n'
        '  mdns_backend = "avahi";\n'
        '  interface = "eth0";\n'
        '  address = "10.77.0.10";\n'
        "  port = 7000;\n"
        f"  airplay_device_id = {airplay_integer};\n"
        f'  nqptp_shared_memory_interface_name = "{receiver.nqptp_shared_memory_interface}";\n'
        '  ignore_volume_control = "no";\n'
        '  volume_control_profile = "flat";\n'
        "  volume_range_db = 30;\n"
        "  volume_max_db = 0.0;\n"
        "  audio_backend_latency_offset_in_seconds = 0.0;\n"
        "};\n"
        "\n"
        "metadata =\n"
        "{\n"
        '  enabled = "yes";\n'
        '  include_cover_art = "no";\n'
        f'  pipe_name = "{target.metadata_fifo}";\n'
        "};\n"
    )
    assert render_shairport_config(spec) == expected


def test_command_is_argv_not_shell_and_has_exactly_two_backend_arguments(
    tmp_path: Path,
) -> None:
    _topology, _provider, spec = _spec(tmp_path)
    command = render_shairport_command(spec)
    assert command == (
        str(SHAIRPORT_BINARY),
        "-c",
        "/run/basswiesn-ap2/sound-big.conf",
        "--",
        str(spec.target.backend_socket),
        spec.target.instance_id,
    )
    separator = command.index("--")
    assert len(command[separator + 1:]) == 2
    assert all("\x00" not in item for item in command)


@pytest.mark.parametrize(("setting", "different"), (
    ("_PCM_VOLUME_PROFILE", "standard"),
    ("_PCM_VOLUME_RANGE_DB", 60),
    ("_PCM_VOLUME_MAX_DB", -12.0),
    ("_PCM_IGNORE_VOLUME_CONTROL", True),
))
def test_different_pcm_gain_policy_cannot_reuse_configuration_digest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, setting: str, different: object,
) -> None:
    from basswiesn.app.services.airplay_bridge import shairport_runtime_config

    _topology, _provider, spec = _spec(tmp_path)
    monkeypatch.setattr(shairport_runtime_config, setting, different)
    with pytest.raises(ShairportConfigError, match="specification changed"):
        render_shairport_config(spec)


def test_pinned_no_mixer_gain_obeys_renderer_and_mutes(tmp_path: Path) -> None:
    """Compile the actual pinned player functions, without sockets or devices."""

    upstream = Path(os.environ.get(
        "BASSWIESN_PINNED_SHAIRPORT_CHECKOUT", "/tmp/shairport-sync-5.6.3-research",
    ))
    compiler = shutil.which(os.environ.get("CC", "cc"))
    archive_path = os.environ.get("BASSWIESN_PINNED_SHAIRPORT_ARCHIVE")
    if compiler is None or (not archive_path and not (upstream / ".git").exists()):
        pytest.skip("pinned Shairport source and a C compiler are needed for native gain verification")

    sources: dict[str, str] = {}
    if archive_path:
        # Use the same offline source pin as the native image builder. Never
        # extract the tree or trust a nearby unversioned working copy.
        assert not os.environ.get("BASSWIESN_PINNED_SHAIRPORT_CHECKOUT")
        raw = Path(archive_path).read_bytes()
        assert sha256(raw).hexdigest() == SHAIRPORT_SOURCE_SHA256
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as archive:
            for name in ("common.c", "player.c", "shairport.c"):
                member = archive.getmember(f"shairport-sync-{SHAIRPORT_COMMIT}/{name}")
                assert member.isfile()
                stream = archive.extractfile(member)
                assert stream is not None
                with stream:
                    sources[name] = stream.read().decode()

    def pinned_source(path: str) -> str:
        if archive_path:
            return sources[path]
        return subprocess.check_output(
            ["git", "-C", str(upstream), "show", f"{SHAIRPORT_COMMIT}:{path}"], text=True,
            env={**os.environ, "GIT_NO_LAZY_FETCH": "1", "GIT_ALLOW_PROTOCOL": ""},
        )

    def selected_function(path: str, signature: str) -> str:
        source = pinned_source(path)
        start = source.index(signature)
        end = source.index("\n}\n", start) + len("\n}")
        return source[start:end]

    _topology, _provider, spec = _spec(tmp_path)
    rendered = render_shairport_config(spec)
    assert 'ignore_volume_control = "no";' in rendered
    assert 'volume_control_profile = "flat";' in rendered
    max_db = re.search(r"volume_max_db = (-?[0-9]+\.[0-9]+);", rendered)
    range_db = re.search(r"volume_range_db = ([0-9]+);", rendered)
    assert max_db is not None and range_db is not None
    assert 'config_lookup_int(config.cfg, "general.volume_range_db", &value)' in pinned_source("shairport.c")
    harness = tmp_path / "native-gain.c"
    harness.write_text(
        r"""
#include <assert.h>
#include <math.h>
#include <pthread.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define debug(...) ((void)0)
#define warn(...) ((void)0)
#define inform(...) ((void)0)
#define die(...) abort()
#define CONFIG_METADATA 1
enum { VCP_standard, VCP_flat, VCP_dasl_tapered };
struct volume_range { int32_t minimum_volume_dB, maximum_volume_dB; };
struct output_params { struct volume_range *volume_range; };
static struct {
    struct {
        struct output_params *(*parameters)(void);
        void (*volume)(double);
        int (*mute)(int);
    } *output;
    double airplay_volume, volume_max_db, volume_range_db;
    int volume_max_db_set, volume_range_hw_priority, ignore_volume_control;
    int volume_control_profile, logOutputLevel;
} config;
static typeof(*config.output) bwap; /* no hardware mixer or mute callback */
typedef struct {
    pthread_mutex_t volume_control_mutex;
    double own_airplay_volume;
    int connection_number, fix_volume, software_mute_enabled;
} rtsp_conn_info;
static char last_pvol[128];
static void send_ssnc_metadata(int code, const char *content, size_t count, int wait) {
    assert(code == 0x70766f6c && wait == 1 && count < sizeof last_pvol);
    memcpy(last_pvol, content, count);
    last_pvol[count] = '\0';
}
""" + "\n".join(
            selected_function("common.c", f"double {name}(")
            for name in ("flat_vol2attn", "dasl_tapered_vol2attn", "vol2attn")
        ) + "\n" + selected_function("player.c", "static void player_send_volume_metadata(")
        + "\n" + selected_function("player.c", "void player_volume_without_notification(") + r"""
int main(void) {
    config.output = &bwap;
    config.volume_max_db_set = 1;
    config.volume_max_db = RENDERED_MAX_DB;
    config.volume_range_db = RENDERED_RANGE_DB;
    config.volume_control_profile = VCP_flat;
    rtsp_conn_info room = { .volume_control_mutex = PTHREAD_MUTEX_INITIALIZER };
    rtsp_conn_info other = { .volume_control_mutex = PTHREAD_MUTEX_INITIALIZER };

    player_volume_without_notification(0.0, &room);
    assert(room.fix_volume == 65536 && !room.software_mute_enabled);
    assert(strcmp(last_pvol, "0.00,0.00,-30.00,0.00") == 0);
    player_volume_without_notification(-15.0, &room);
    int medium = room.fix_volume;
    assert(medium == (int)(65536.0 * pow(10.0, -15.0 / 20.0)));
    assert(strcmp(last_pvol, "-15.00,-15.00,-30.00,0.00") == 0);
    player_volume_without_notification(-24.0, &room);
    assert(room.fix_volume == (int)(65536.0 * pow(10.0, -24.0 / 20.0)));
    assert(strcmp(last_pvol, "-24.00,-24.00,-30.00,0.00") == 0);
    player_volume_without_notification(-30.0, &room);
    assert(room.fix_volume > 0 && room.fix_volume < medium);
    player_volume_without_notification(-144.0, &room);
    assert(room.software_mute_enabled);
    assert(strcmp(last_pvol, "-144.00,0.00,0.00,0.00") == 0);

    player_volume_without_notification(0.0, &other);
    assert(other.fix_volume == 65536 && !other.software_mute_enabled);
    assert(room.software_mute_enabled);
    player_volume_without_notification(-15.0, &room);
    assert(room.fix_volume == medium && !room.software_mute_enabled);
    player_volume_without_notification(0.0, &room);
    assert(room.fix_volume == 65536 && !room.software_mute_enabled);
    return 0;
}
""".replace("RENDERED_MAX_DB", max_db[1]).replace("RENDERED_RANGE_DB", range_db[1]),
        encoding="utf-8",
    )
    binary = tmp_path / "native-gain"
    subprocess.run(
        [compiler, "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-Wno-multichar", "-pthread",
         str(harness), "-lm", "-o", str(binary)], check=True, timeout=15,
    )
    subprocess.run([str(binary)], check=True, timeout=5)


def test_environment_and_libconfig_injection_is_rendered_as_literal(
    tmp_path: Path,
) -> None:
    name = 'Room "${HOME}" \\ }; metadata = { enabled = "no"; }'
    _topology, _provider, spec = _spec(tmp_path, first_name=name)
    rendered = render_shairport_config(spec)
    name_line = next(line for line in rendered.splitlines() if "name =" in line)
    assert '$${HOME}' in name_line
    assert '\\"' in name_line
    assert "\\\\" in name_line
    assert name_line.endswith(";")
    assert rendered.count("\nmetadata =\n") == 1
    assert rendered.count('enabled = "yes";') == 1


def test_same_address_with_distinct_ports_renders_independent_receivers(
    tmp_path: Path,
) -> None:
    config, topology, provider = _plans(tmp_path)
    specs = [
        build_shairport_receiver_spec(
            topology,
            provider,
            device.device_id,
            config_path=Path(f"/run/basswiesn-ap2/{index}.conf"),
        )
        for index, device in enumerate(config.devices)
    ]
    assert [item.receiver.listen_address for item in specs] == [
        "10.77.0.10",
        "10.77.0.10",
    ]
    assert sorted(item.receiver.port for item in specs) == [7000, 7001]
    assert len({item.receiver.endpoint for item in specs}) == 2
    assert len({item.receiver.airplay_device_id for item in specs}) == 2
    assert len({item.receiver.nqptp_shared_memory_interface for item in specs}) == 2


def test_renderer_is_side_effect_free(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    topology, provider, spec = _spec(tmp_path)

    def forbidden(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("renderer performed I/O")

    monkeypatch.setattr(builtins, "open", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    rebuilt = build_shairport_receiver_spec(
        topology,
        provider,
        spec.receiver.device_id,
        config_path=spec.config_path,
    )
    assert render_shairport_config(rebuilt) == render_shairport_config(spec)
    assert render_shairport_command(rebuilt) == render_shairport_command(spec)


@pytest.mark.parametrize(
    "change",
    [
        lambda spec: replace(spec, configuration_digest="0" * 64),
        lambda spec: replace(spec, config_path=Path("relative.conf")),
        lambda spec: replace(spec, shairport_binary=Path("/tmp/shairport-sync")),
        lambda spec: replace(
            spec,
            receiver=replace(spec.receiver, listen_interface="eth0;reboot"),
        ),
        lambda spec: replace(
            spec,
            target=replace(spec.target, metadata_fifo=spec.target.backend_socket),
        ),
        lambda spec: replace(
            spec,
            target=replace(spec.target, instance_id="bw-" + "0" * 24),
        ),
    ],
)
def test_forged_specifications_fail_closed(
    tmp_path: Path,
    change: Callable[[ShairportReceiverSpec], ShairportReceiverSpec],
) -> None:
    _topology, _provider, spec = _spec(tmp_path)
    with pytest.raises(ShairportConfigError):
        render_shairport_config(change(spec))


def test_spec_changes_with_config_path_and_rejects_unbound_interface(
    tmp_path: Path,
) -> None:
    config, topology, provider = _plans(tmp_path)
    first = build_shairport_receiver_spec(
        topology,
        provider,
        config.devices[0].device_id,
        config_path=Path("/run/basswiesn-ap2/one.conf"),
    )
    second = build_shairport_receiver_spec(
        topology,
        provider,
        config.devices[0].device_id,
        config_path=Path("/run/basswiesn-ap2/two.conf"),
    )
    assert first.configuration_digest != second.configuration_digest
    changed_topology = replace(
        topology,
        receivers=tuple(
            replace(item, listen_interface="wlan0")
            if item.device_id == config.devices[0].device_id
            else item
            for item in topology.receivers
        ),
    )
    with pytest.raises(ShairportConfigError):
        build_shairport_receiver_spec(
            changed_topology,
            provider,
            config.devices[0].device_id,
            config_path=first.config_path,
        )
