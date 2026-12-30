"""Fixture contracts only. No Docker, subprocess, listener or radio here."""
import importlib
from dataclasses import replace
import json
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge import timed_provider_contract as contract

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def probe(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / 'tools'))
    monkeypatch.syspath_prepend(str(ROOT / 'tests/fixtures/ap2-timed'))
    monkeypatch.setitem(sys.modules, 'timed_provider_contract', contract)
    return importlib.import_module('peer')


def test_renewal_rejection_requires_clean_end_for_the_same_released_session(probe):
    receiver = importlib.import_module("receiver")
    generation = receiver.TimedOutputGeneration(1, 2)
    phase = receiver.TimedOutputPhase
    before = receiver.TimedOutputReadback(phase.RELEASED, generation, True, 900, None)
    after = replace(before, phase=phase.CLOSED, expires_monotonic_ns=None,
                    close_reason=receiver.TIMED_OUTPUT_PRODUCER_END)
    rejected = receiver.TimedLabControlError("control request rejected")
    accept = receiver.clean_end_during_renewal
    assert accept(before, after, rejected)
    assert not accept(before, after, receiver.TimedLabControlError("control peer mismatch"))
    assert not accept(replace(before, phase=phase.HELD), after, rejected)
    for changed in (
        before, replace(after, generation=receiver.TimedOutputGeneration(1, 3)),
        replace(after, provider_failure="APSERVER_BUFFER_FULL"),
        *(replace(after, close_reason=r) for r in ("PRODUCER_GENERATION_ENDED", "OWNER_LEASE_EXPIRED",
                                                  "PROVIDER_FAILED", "OWNER_CLOSED", None)),
    ):
        assert not accept(before, changed, rejected)


def test_audio_fixture_limits_are_opt_in_and_verified_before_measurement(probe, monkeypatch):
    runner = importlib.import_module('ap2_run_timed_audio')
    monkeypatch.setattr(runner.os, 'sched_getaffinity', lambda _pid: {0, 1, 2, 4}, raising=False)
    assert runner.fixture_cpus(None) == ''
    for cpus in ('0', '0-2', '4'):
        assert runner.fixture_cpus(cpus) == cpus
    for cpus in ('', '1,2', '1-3', '2-1', '1-1', '--privileged', '1-2\n', '01', '10000', '0-4'):
        with pytest.raises(ValueError, match='FIXTURE_CPU'):
            runner.fixture_cpus(cpus)
    for budget in ('', 'unbounded'):
        monkeypatch.setenv('BASSWIESN_AP2_FIXTURE_BUDGET', budget)
        monkeypatch.delenv('BASSWIESN_AP2_FIXTURE_CPUS', raising=False)
        with pytest.raises(ValueError, match='INVALID_FIXTURE_BUDGET'):
            runner.run('unused', Path('unused'), 'group', 2)

    limited = dict(CpusetCpus='0-2', NanoCpus=1_000_000_000, Memory=192 * 1024**2)
    default = dict(CpusetCpus='', NanoCpus=0, Memory=512 * 1024**2)
    runner.verify_receiver_budget(default, '', False)
    runner.verify_receiver_budget(limited, '0-2', True)
    for field in limited:
        for value in (None, default[field]):
            with pytest.raises(RuntimeError, match='RECEIVER_BUDGET_MISMATCH'):
                runner.verify_receiver_budget({**limited, field: value}, '0-2', True)


def test_timed_fixture_namespace_rejects_host_and_foreign_paths(probe, monkeypatch):
    net = importlib.import_module('ap2_fixture_network')
    interfaces = ['lo', 'eth0']
    routes = [{'dst': str(net.TIMED_NETWORK), 'dev': 'eth0'}]
    monkeypatch.delenv('BASSWIESN_TIMED_AUDIO_FIXTURE', raising=False)
    with pytest.raises(RuntimeError, match='EXPLICIT'):
        net.require_timed_bridge()
    monkeypatch.setenv('BASSWIESN_TIMED_AUDIO_FIXTURE', '1')
    for role in (net.TIMED_HOST, *net.TIMED_PEERS, net.TIMED_SENDER, net.TIMED_BROWSER):
        monkeypatch.setattr(net, '_namespace', lambda: (interfaces, [role], routes, 10001))
        assert net.require_timed_bridge() == role
        with pytest.raises(RuntimeError):
            net.validate_bridge(*net._namespace())
    for values in (
        (interfaces, [role], routes, 0), (interfaces, [role], [], 10001),
        (interfaces, ['10.77.240.1'], routes, 10001),
        (interfaces, [role, '192.0.2.1'], routes, 10001),
        (interfaces, [role], routes + [{'dev': 'eth0'}], 10001),
        (interfaces, [role], [dict(routes[0], gateway='10.77.240.1')], 10001),
        (interfaces + ['eth1'], [role], routes, 10001),
    ):
        monkeypatch.setattr(net, '_namespace', lambda: values)
        with pytest.raises(RuntimeError):
            net.require_timed_bridge()


def test_dns_sd_browser_uses_no_known_names_and_requires_two_real_pairs(probe, monkeypatch):
    browser = importlib.import_module('browser')
    service, raop = browser.AIRPLAY_MDNS_SERVICES
    assert browser.questions([]) == [(service, 12), (raop, 12)]
    assert b'Isolated Fixture' not in browser.query(browser.questions([]))
    records = []
    for port, display in browser.EXPECTED.items():
        host = f"shairport-{browser.TIMED_HOST.replace('.', '-')}-{port}.local"
        serial = f'02000000{port}'
        txt = dict(deviceid=serial, pi='pi' + serial, psi='psi' + serial, pk='pk' + serial)
        for kind, prefix in ((service, ''), (raop, serial + '@')):
            name = prefix + display + '.' + kind
            records.extend([
                dict(name=kind, type=12, target=name), dict(name=name, type=33, target=host, port=port),
                dict(name=name, type=16, txt=txt),
            ])
        records.append(dict(name=host, type=1, address=browser.TIMED_HOST))
    data = [dict(row, ttl=120, **{'class': 1}) for row in records]
    assert browser.check(data)
    for r in data:
        assert not browser.check(data + [dict(r, ttl=0)])
    assert not browser.check([dict(r, target=data[1]['target']) if r == data[8] else r for r in data])
    assert not browser.check([dict(r, txt=data[2]['txt']) if r == data[12] else r for r in data])
    monkeypatch.setattr(browser, 'require_timed_bridge', lambda: browser.TIMED_HOST)
    with pytest.raises(RuntimeError, match='BROWSER'):
        browser.main()


def test_timed_native_inputs_are_distinct_bounded_stereo(probe):
    for buffered, expected in ((True, 7680), (False, 3528)):
        a, chunk = probe.signal(0, buffered)
        b, _ = probe.signal(1, buffered)
        assert chunk == expected and len(a) == len(b) == chunk * 50
        assert a != b
        fmt = '<ii' if buffered else '<hh'
        assert all(left == right[::-1] for left, right in zip(
            struct.iter_unpack(fmt, a), struct.iter_unpack(fmt, b), strict=True))
    with pytest.raises(ValueError):
        probe.signal(-1, True)


def test_consumer_reassembles_fragmented_headers_and_counts_pcm_only(probe):
    consumer = probe.Consumer()
    silence = contract.streaming_wav_header() + bytes(8)
    signal = struct.pack('<hhhh', 1111, -2000, -50, 77)
    wire = contract.AprtPacket(42, silence).encode() + contract.AprtPacket(43, signal).encode()
    for pos, byte in enumerate(wire):
        consumer.feed(bytes([byte]), reply_at=pos / 1000)
    assert not consumer.pending
    assert [(b.frames, b.peak) for b in consumer.blocks] == [(2, 0), (2, 2000)]
    # When a record spans pulls it cannot be decoded before its last byte.
    assert [(b.aprt_us, b.reply_at) for b in consumer.blocks] == [
        (42, (contract.APRT_HEADER_BYTES + len(silence) - 1) / 1000), (43, (len(wire) - 1) / 1000)]
    assert (consumer.blocks[1].left_peak, consumer.blocks[1].right_peak) == (1111, 2000)
    with pytest.raises(ValueError):
        probe.Consumer().feed(contract.AprtPacket(43, signal).encode())
    msg = contract.BoseEnvelope.decode(probe.request(42, 17))
    assert (msg.sequence, msg.message_type) == (42, 2)
    assert contract.AudioPullRequest.decode(msg.contents).explicit_offset() == 17


def test_native_fixture_preserves_peer_error_before_stderr_traceback(probe, monkeypatch):
    runner = importlib.import_module('ap2_run_timed_audio')
    marker = json.dumps({'peer_error': 'ValueError', 'reason': 'NOTCH_SEQUENCE_CHANGED'})
    events = [('stdout', 'old')] * 12 + [('stdout', marker)] + [('stderr', 'private')] * 25

    def logs(command, option, count, cid):
        assert (command, option, cid) == ('logs', '--tail', 'room')
        return '\n'.join(line for stream, line in events[-int(count):] if stream == 'stdout')

    monkeypatch.setattr(runner, 'docker', logs)
    assert runner.fixture_summary('room').splitlines() == ['old'] * 9 + [marker]


def test_group_pause_needs_real_silence_and_a_live_clock(probe):
    runner = importlib.import_module('ap2_run_timed_audio')
    quiet = lambda at: probe.Block(at, 22050, 0, 0)
    tone = lambda at: probe.Block(at, 44100, 3276, 440, 660, 3276)
    blocks = [quiet(0), tone(1), tone(2), *[quiet(t / 2) for t in range(6, 28)],
              tone(14), tone(15), tone(16), quiet(17), tone(18), tone(19), quiet(20), tone(21)]
    first = probe.measure_group(0, blocks, paused=True)
    shared = dict(start_monotonic_ns=0, result='PASS', shared_clock=True,
                  rooms=[dict(room=i, pause_ms=2990, play_ms=13000) for i in (0, 1)])
    rooms = [first, dict(first, room=1)]
    assert runner.pause_measurements(rooms, shared) == {'pause_ms': [10, 10], 'play_ms': [1000, 1000]}
    with pytest.raises(ValueError, match='SHARED_CLOCK'):
        runner.pause_measurements(rooms, dict(shared, shared_clock=False))
    with pytest.raises(ValueError, match='CONTROL_DELAY'):
        runner.pause_measurements(rooms, dict(shared, start_monotonic_ns=20_000_000))
    blocks.insert(9, probe.Block(5.8, 320, 420, 0))
    with pytest.raises(ValueError, match='PAUSE_LEAK'):
        probe.measure_group(0, blocks, paused=True)


def test_group_detects_both_simultaneous_stalls_and_skew(probe):
    runner = importlib.import_module('ap2_run_timed_audio')
    expected = [n + edge for n in (3, 6, *range(63, 604, 60)) for edge in (0, .5)]
    assert len(expected) == 24
    clean = [dict(room=i, markers=[m + .002 * i for m in expected],
                  edge_frames=[round(m * 44100) for m in expected], last_tone=613, end=609)
             for i in range(2)]
    assert runner.group_measurements(clean, soak=True)['max_cadence_error_ms'] == [0, 0]
    clean[0]['edge_frames'][10] += 4410
    with pytest.raises(RuntimeError, match='GROUP_EDGE_PCM_DRIFT'):
        runner.group_measurements(clean, soak=True)
    clean[0]['edge_frames'][10] -= 4410
    for i, shifts in enumerate(((1.486, 1.448), (1.728, 1.869))):
        for j, drift in enumerate(shifts):
            clean[i]['markers'][12+j] += drift
    with pytest.raises(RuntimeError, match='GROUP_EDGE_SKEW'):
        runner.group_measurements(clean, soak=True)
    clean[1]['markers'] = clean[0]['markers'].copy()
    with pytest.raises(RuntimeError, match='GROUP_EDGE_CADENCE'):
        runner.group_measurements(clean, soak=True)


def test_group_probe_rejects_false_synchrony_and_missing_survivor(probe):
    runner = importlib.import_module('ap2_run_timed_audio')
    # One preroll, three tone intervals and two intentional notches.
    def room(index, shift):
        return [probe.Block(i + shift, 44100 if tone else 22050, 3276 if tone else 0,
                            (440, 660)[index] if tone else 0, (660, 440)[index] if tone else 0,
                            3276 if tone else 0) for i, tone in
                enumerate([False, True, False, True, False, True])]
    first = probe.measure_group(0, room(0, 0))
    second = probe.measure_group(1, room(1, .003))
    first.update(last_tone=20.)
    second.update(end=16.)
    result = runner.group_measurements([first, second])
    assert result['abs_arrival_delta_ms'] == [3.] * 4
    assert result['acoustic_sync'] == 'NOT_MEASURED'
    with pytest.raises(RuntimeError, match='SURVIVING'):
        runner.group_measurements([first, dict(second, end=19.)])
    with pytest.raises(ValueError, match='MISMATCH'):
        probe.measure_group(1, room(0, 0))
    with pytest.raises(ValueError, match='NOTCH'):
        probe.measure_group(0, room(0, 0)[:-2])
    for changed in ({"right_peak": 0}, {"left_peak": 100}, {"right_crossings": 440}):
        altered = room(0, 0)
        altered[3] = replace(altered[3], **changed)
        with pytest.raises(ValueError, match='SUSTAINED_WEAK_PCM|GROUP_TONE_MISMATCH'):
            probe.measure_group(0, altered)


def test_group_rejects_sustained_weak_pcm_even_with_perfect_marker_timing(probe):
    def trace(weak_frames):
        return [
            probe.Block(-.5, 22050, 0, 0),
            probe.Block(0, 44100, 3276, 440, 660, 3276),
            *[probe.Block(1 + i * .02, 882, 100, 8, 13, 100) for i in range(weak_frames // 882)],
            probe.Block(1 + weak_frames / 44100, 88200 - weak_frames, 3276,
                        round(440 * (2 - weak_frames / 44100)), round(660 * (2 - weak_frames / 44100)), 3276),
            probe.Block(3, 22050, 0, 0), probe.Block(3.5, 110250, 3276, 1100, 1650, 3276),
            probe.Block(6, 22050, 0, 0), probe.Block(6.5, 44100, 3276, 440, 660, 3276),
        ]

    assert probe.measure_group(0, trace(882))['markers'] == [3, 3.5, 6, 6.5]
    with pytest.raises(ValueError, match='SUSTAINED_WEAK_PCM'):
        probe.measure_group(0, trace(44100))


@pytest.fixture
def advancing_clocks(probe, monkeypatch):
    clock = importlib.import_module('clock_probe')
    paths = [SimpleNamespace(inode=i) for i in (1, 2)]
    raw = SimpleNamespace(now=1_000_000_000, ticks=[1, 1])
    monkeypatch.setattr(clock, 'time', SimpleNamespace(CLOCK_MONOTONIC_RAW=1, clock_gettime_ns=lambda _: raw.now))

    def sample(path):
        tick = raw.ticks[path.inode - 1]
        return (7, tick, 0) if tick else None

    monkeypatch.setattr(clock, 'sample', sample)
    clocks = clock.GroupClock()
    for tick in range(1, 5):
        raw.now += 100_000_000
        raw.ticks = [tick, tick]
        clocks.observe(paths)
    assert clocks.report()['same_advancing_source']
    return clocks, paths, raw


@pytest.mark.parametrize("stale", [None, 4])
def test_clock_stall_after_initial_progress_cannot_pass_soak(advancing_clocks, stale):
    clocks, paths, raw = advancing_clocks
    raw.ticks = [5, stale]
    raw.now += 300_000_000
    clocks.observe(paths)
    assert clocks.report()['same_advancing_source']  # short teardown or publication gap
    raw.now += 3_000_000_000
    raw.ticks[0] += 1
    with pytest.raises(RuntimeError, match='CLOCK_STALLED'):
        clocks.observe(paths)
    assert not clocks.report()['same_advancing_source']


def test_scheduled_pause_requires_fresh_clock_progress_after_resume(advancing_clocks):
    clocks, paths, raw = advancing_clocks
    raw.ticks = [None, None]
    clocks.observe(paths, paused=True)
    raw.now += 10_000_000_000
    clocks.observe(paths, paused=True)
    clocks.observe(paths)
    assert not clocks.report()['same_advancing_source']
    raw.ticks = [5, 5]
    clocks.observe(paths)
    assert clocks.report()['same_advancing_source']


def test_clock_pause_grace_is_bounded(advancing_clocks):
    clocks, paths, raw = advancing_clocks
    raw.ticks = [None, None]
    clocks.observe(paths, paused=True)
    raw.now += 13_000_000_000
    with pytest.raises(RuntimeError, match='CLOCK_STALLED'):
        clocks.observe(paths, paused=True)
    assert not clocks.report()['same_advancing_source']


def test_smi_clock_requires_owned_stable_advancing_copies(probe, tmp_path, monkeypatch):
    clock = importlib.import_module('clock_probe')
    monkeypatch.setattr(clock, 'time', SimpleNamespace(CLOCK_MONOTONIC_RAW=1, clock_gettime_ns=lambda _: 4_000_000_000))

    def publish(name, tick, *, source=7, offset=10, version=11, torn=False):
        primary = (source, tick, offset, 0, 1)
        mirror = (source, tick - int(torn), offset, 0, 1)
        path = tmp_path / name
        path.write_bytes(struct.pack('<H6x10Q', version, *primary, *mirror))
        st = path.stat()
        return SimpleNamespace(path=path, device=st.st_dev, inode=st.st_ino)

    clocks = clock.GroupClock()
    tick = 3_900_000_000
    pair = [publish('a', tick), publish('b', tick)]
    for _ in range(5):
        clocks.observe(pair)
    assert not clocks.report()['same_advancing_source']
    assert clock.sample(publish('x', tick, torn=True)) is None
    assert clock.sample(publish('x', 2_000_000_000)) is None
    assert clock.sample(publish('x', 5_000_000_000)) is None
    assert clock.sample(publish('x', tick, source=0)) is None
    with pytest.raises(RuntimeError, match='VERSION_CHANGED'):
        clock.sample(publish('x', tick, version=10))
    with pytest.raises(RuntimeError, match='OWNERSHIP_CHANGED'):
        clock.sample(SimpleNamespace(path=pair[0].path, device=pair[0].device, inode=0))
    with pytest.raises(RuntimeError, match='TWO_INDEPENDENT'):
        clocks.observe([pair[0], pair[0]])
    for step in (1, 2, 3):
        clocks.observe([publish('a', tick+step, offset=(1 << 64)-10), publish('b', tick+step)])
    assert clocks.report() == {'same_advancing_source': True, 'advances': 3,
                               'max_offset_delta_ns': 20, 'unavailable': 0}
    with pytest.raises(RuntimeError, match='SOURCE_CHANGED'):
        clocks.observe([publish('a', tick+4, source=8), publish('b', tick+4)])
    with pytest.raises(RuntimeError, match='BACKWARDS'):
        clocks.observe([publish('a', tick+4), publish('b', tick)])


@pytest.mark.parametrize("implicit", [False, True])
def test_virtual_provider_validates_entire_minute_across_wrap_pause_seek(probe, implicit):
    exercise = importlib.import_module("ap2_timed_virtual").exercise
    result = exercise(61, implicit=implicit, interrupted=True)
    assert result["rtp_wraps"] == 1 and result["stale_rejected"] == 2
    assert result["pulls"] == 3050 and result["bytes"] == 3050 * 3558 + 44
    assert result["hardware"] == "NOT_RUN"
    with pytest.raises(ValueError):
        exercise(True, implicit=implicit, interrupted=True)


def test_fixture_cleanup_never_removes_foreign_ids_and_attempts_other_rooms(probe, monkeypatch):
    runner = importlib.import_module('ap2_run_timed_audio')
    removed = []

    def inspect(kind, uid):
        if uid == "gone":
            raise OSError()
        labels = {runner.LABEL: "other" if uid == "foreign" else "test"}
        return {'Id': uid, 'Labels': labels, 'Config': {'Labels': labels}}

    monkeypatch.setattr(runner, 'inspect', inspect)
    monkeypatch.setattr(runner, 'docker', lambda *args: removed.append(args))
    with pytest.raises(RuntimeError, match='CLEANUP_UNCONFIRMED'):
        runner.cleanup("test", "net", ["owner", "foreign", "gone", "peer"])
    assert removed == [("rm", "-f", "peer"), ("rm", "-f", "owner"), ("network", "rm", "net")]


def test_group_join_checks_both_release_times_against_delayed_room(probe):
    runner = importlib.import_module('ap2_run_timed_audio')
    group = importlib.import_module('group_sender')
    rooms = [{"room": 0, "first_tone": 5.005}, {"room": 1, "first_tone": 14.005}]
    first = json.dumps({"room": 0, "released_at": 5.0})
    last = {"room": 1, "released_at": 14.0, "hold_to_release_ms": 4923, "hold_to_silent_pull_ms": 720}
    logs = first + "\n" + json.dumps(last)
    assert runner.joined_measurements(rooms, logs)["release_to_tone_ms"] == [5, 5]
    with pytest.raises(ValueError, match='MISSING_RELEASE_PROOF'):
        runner.joined_measurements(rooms, first)
    with pytest.raises(ValueError, match='UNVERIFIED_LATE_JOIN'):
        runner.joined_measurements(rooms, first + "\n" + json.dumps(dict(last, released_at=14.1)))
    with pytest.raises(ValueError, match='MISSING_DELAYED_VERIFICATION'):
        runner.joined_measurements(rooms, first + "\n" + json.dumps(dict(last, hold_to_release_ms=721)))
    # The lead-in at negative offsets must contain tone, not a wrapped notch.
    frames = [group.block(b'x' * 50, 1, i - 450) for i in range(900)]
    assert [i for i, frame in enumerate(frames) if frame == bytes(1)] == [
        *range(600, 625), *range(750, 775)]


def test_sender_rejects_unknown_executable_even_if_name_is_correct(probe, tmp_path):
    path = tmp_path / "cliairplay"
    path.write_bytes(b"not the reviewed executable")
    with pytest.raises(ValueError, match="SENDER_BINARY_MISMATCH"):
        probe.sender_version(path, "x86_64")


@pytest.mark.parametrize("index", [0, 1])
def test_mixed_rooms_reject_shared_mute_and_channel_substitution(probe, index, capsys):
    def tone(t):
        if t < 0 or 12 <= t < 12.5 or 15 <= t < 15.5 or (index and 3 <= t < 5):
            return probe.Block(t, 4410, 0, 0)
        amplitude = 1642 if not index and 7 <= t < 9 else 3276
        return probe.Block(t, 4410, amplitude, (44, 66)[index], (66, 44)[index], amplitude)

    blocks = [tone(t / 10) for t in range(-5, 180)]
    result = probe.measure_mix(index, blocks)
    assert result["markers"] == [12, 12.5, 15, 15.5]
    assert result["mix_peaks"][1] == (0 if index else 3276)
    assert result["initial_peak_s16"] == 3276
    for interrupted in (True, False):
        incomplete = [b for b in blocks if b.at < 5.5 or (not interrupted and b.at > 6.5)]
        with pytest.raises(ValueError, match="MIX_WINDOW_INCOMPLETE"):
            probe.measure_mix(index, incomplete)
        observation = json.loads(capsys.readouterr().out)
        assert observation["mix_room"] == index
        assert observation["mix_window_ms"] == [5500, 6500]
        assert observation["received_frames"] == 0
        assert observation["longest_gap_ms"] == 1000
        assert (observation["last_block_ms"] < 5500) == interrupted
        assert (observation["pcm_target_reached_ms"] is None) == interrupted
        assert observation["mix_delivery"] is None  # no APRT or reply timestamps in this trace
    for level in (300, 2400, 6200):
        wrong = [replace(b, left_peak=level) if 0 <= b.at < .4 else b for b in blocks]
        with pytest.raises(ValueError, match="INITIAL_GAIN"):
            probe.measure_mix(index, wrong)
    wrong = [replace(b, left_peak=3276 if index else 0) if 3 <= b.at < 5 else b for b in blocks]
    with pytest.raises(ValueError, match="MIX_LEVEL_CHANGED"):
        probe.measure_mix(index, wrong)
    with pytest.raises(ValueError, match="MIX_CHANNEL_MISMATCH"):
        probe.measure_mix(index, [replace(b, right_crossings=b.crossings) for b in blocks])
    with pytest.raises(ValueError, match="MIX_LEVEL_CHANGED"):
        probe.measure_mix(index, [replace(b, right_peak=100) if 6 <= b.at < 6.5 else b for b in blocks])


@pytest.mark.parametrize("stage", ["aprt", "reply", "analysis"])
def test_mix_window_separates_late_packet_assembly_reply_and_analysis(probe, capsys, stage):
    # All traces present the same short first window and the same eventual
    # sample count. Only the point at which the delay begins differs.
    blocks = [probe.Block(99.9, 4410, 0, 0)]
    for i in range(32):
        base = 100 + i / 10
        late = 10 <= i <= 29
        aprt = 102.901 if late and stage == "aprt" else base + .001
        # If processing stalls after reading one reply, subsequent pulls
        # must also wait for the peer to resume.
        reply = 102.903 if late and not (stage == "analysis" and i == 10) else base + .002
        at = 102.903 if late else base + .003
        blocks.append(probe.Block(at, 4410, 3276, 66, 44, 3276, round(aprt * 1e6), reply))
    with pytest.raises(ValueError, match="MIX_WINDOW_INCOMPLETE"):
        probe.measure_mix(1, blocks)
    evidence = json.loads(capsys.readouterr().out)
    assert evidence["mix_window_ms"] == [500, 2400]
    assert evidence["expected_frames"] == 83790
    assert evidence["received_frames"] == 5 * 4410
    assert evidence["pcm_target_reached_ms"] == 2900
    timing = evidence["mix_delivery"]
    assert timing["aprt_window_frames"] == (4 if stage == "aprt" else 19) * 4410
    assert timing["reply_window_frames"] == (5 if stage == "analysis" else 4) * 4410
    assert timing["late_reply_frames"] == {"aprt": 0, "reply": 15, "analysis": 14}[stage] * 4410
    assert timing["late_analysis_frames"] == (4410 if stage == "analysis" else 0)


@pytest.mark.parametrize("index", [0, 1])
def test_independent_probe_requires_two_full_tones_but_allows_a_short_tail(probe, index):
    data, _ = probe.signal(index, False)
    consumer = probe.Consumer()
    consumer.feed(contract.AprtPacket(42, contract.streaming_wav_header() + data[:17640]).encode())
    tone = consumer.blocks[0]
    assert tone.in_band(2700, 4200)
    assert probe.stereo_tone(index, [tone], tone.frames, 2700)
    for changed in ({"left_peak": 0}, {"right_peak": 200}, {"right_peak": 4201}):
        assert not replace(tone, **changed).in_band(2700, 4200)
    swapped = replace(tone, right_crossings=tone.crossings)
    assert not probe.stereo_tone(index, [swapped], tone.frames, 2700)
    tail = replace(tone, frames=12, right_peak=200)
    assert tail.in_band(2700, 4200)
    assert not probe.stereo_tone(index, [tail], tail.frames, 2700)
    assert not replace(tail, left_peak=0).in_band(0, 1)


def test_mix_window_shortfall_can_accumulate_across_many_short_gaps(probe, capsys):
    # Synthetic counterexample matching the 55,625-frame/59-ms-gap observation.
    # The original trace did not record APRT timings, so its cause is unknown.
    blocks = [probe.Block(99.9, 4410, 0, 0)]

    def tone(ms, frames):
        at = 100 + ms / 1000
        blocks.append(probe.Block(at, frames, 3276, round(frames * 660 / 44100),
                                  round(frames * 440 / 44100), 3276, round(at * 1e6) - 500, at - .0001))

    for i in range(5):
        tone(i * 100, 4410)
    for i in range(172):
        # 10.75 ms between successive blocks except for one gap of 59 ms.
        tone(501 + i * 10.75 + (48.25 if i >= 86 else 0), 323 + int(i < 69))
    for i in range(160):
        tone(2401 + i * 100, 4410)
    with pytest.raises(ValueError, match="MIX_WINDOW_INCOMPLETE"):
        probe.measure_mix(1, blocks)
    result = json.loads(capsys.readouterr().out)
    assert result["received_frames"] == result["mix_delivery"]["aprt_window_frames"] == 55_625
    assert result["longest_gap_ms"] == 59
    assert result["pcm_target_reached_ms"] > 2400
    assert result["mix_delivery"]["late_reply_frames"] == 0


@pytest.mark.parametrize("corrupt", [
    {"aprt_us": None}, {"aprt_us": 0}, {"aprt_us": 1}, {"aprt_us": 3_000_000},
    {"reply_at": None}, {"aprt_us": 1_999_100, "reply_at": 1.9995}, {"reply_at": 2.05},
])
def test_mix_delivery_untrusted_clock_is_not_a_zero_delay_measurement(probe, corrupt):
    first = probe.Block(2., 324, 3276, 3, 5, 3276, 1_999_000, 2.)
    last = replace(first, at=2.01, aprt_us=2_001_000, reply_at=2.005)
    assert probe.mix_delivery([first, replace(last, **corrupt)], 0., 1.) is None
