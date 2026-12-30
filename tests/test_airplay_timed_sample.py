"""Local excerpt probe contracts. No container, music library or hardware required."""
from __future__ import annotations

from array import array
import asyncio
import importlib
from pathlib import Path
import struct
import sys
from types import SimpleNamespace

import pytest

from basswiesn.app.services.airplay_bridge import timed_provider_contract


@pytest.fixture
def sender(monkeypatch):
    root = Path(__file__).resolve().parents[1]
    monkeypatch.syspath_prepend(str(root / 'tools'))
    monkeypatch.syspath_prepend(str(root / 'tests/fixtures/ap2-timed'))
    monkeypatch.setitem(sys.modules, 'timed_provider_contract', timed_provider_contract)
    return SimpleNamespace(
        runner=importlib.import_module('ap2_run_timed_audio'),
        analysis=importlib.import_module('ap2_timed_sender'),
        peer=importlib.import_module('peer'),
    )


def _levels(i: int) -> tuple[int, int]:
    # Independent loudness contours, changing every 70/110 ms.
    return 32 + (i // 7) * 31 % 107, 17 + (i // 11) * 13 % 83


def _sample() -> bytes:
    return b''.join(struct.pack('<ii', left << 21, right << 21) * 480
                    for left, right in map(_levels, range(600)))


def test_match_survives_fragmented_resampling_and_rejects_wrong_channel(sender):
    ref = sender.analysis.sample_reference(_sample())
    observed = sender.analysis.StereoEnvelope(44_100)
    samples = array('h', [0]) * (441 * 28 + 220) * 2
    for left, right in map(_levels, range(600)):
        samples.extend(array('h', [left * 35, right * 35]) * 441)
    samples.extend([0] * 2000)
    for start in range(0, len(samples), 768):
        observed.add(samples[start:start + 768:2], samples[start+1:start + 768:2])
    offset, score = sender.analysis.sample_match(ref, observed)
    assert offset in {28, 29} and score > .90
    observed.channels[1][:] = observed.channels[0]
    with pytest.raises(ValueError, match='MISMATCH'):
        sender.analysis.sample_match(ref, observed)
    with pytest.raises(ValueError, match='MISMATCH'):
        sender.analysis.sample_reference(b'')
    with pytest.raises(ValueError, match='DYNAMICS'):
        sender.analysis.sample_reference(bytes(sender.analysis.SAMPLE_BYTES))


@pytest.mark.parametrize("lead,lost", [(0, 16), (40, 0), (0, 0)])
def test_cold_start_differentiates_muted_head_from_sender_lead(sender, lead, lost):
    ref = sender.analysis.sample_reference(_sample())
    observed = sender.analysis.StereoEnvelope(44_100)
    for channel, levels in zip(observed.channels, ref.channels, strict=True):
        channel.extend([0] * (lead + lost))
        channel.extend(levels[lost:])
    evidence = sender.analysis.cold_start_evidence(ref, observed)
    assert evidence["alignment_ms"] == lead * 10
    assert evidence["first_signal_in_capture_ms"] == (lead + lost) * 10
    assert evidence["first_signal_source_position_ms"] == lost * 10
    assert evidence["middle_correlation"] == 1
    observed.channels[1][:] = [0] * len(observed.channels[1])
    assert "alignment_ms" not in sender.analysis.cold_start_evidence(ref, observed)


def test_cold_configuration_requires_local_media_before_docker(sender, monkeypatch):
    monkeypatch.setattr(sender.runner, 'inspect', lambda *args: pytest.fail('Docker contacted'))
    with pytest.raises(ValueError, match='COLD_SAMPLE_REQUIRED'):
        sender.runner.run('unused', Path('unused'), 'buffered', 1, cold=True)
    monkeypatch.setenv("BASSWIESN_AP2_FIXTURE_LEAD_MS", "400")
    with pytest.raises(ValueError, match="INVALID_COLD_SAMPLE_LEAD"):
        sender.runner.run('unused', Path('unused'), 'buffered', 1)


def test_post_pause_backlog_requires_capture_of_the_entire_excerpt(sender):
    ref = sender.analysis.sample_reference(_sample())
    observed = sender.analysis.StereoEnvelope(44_100)
    # A buffered sender still had 5.36 s of calibration queued after PLAY.
    # An 11 s pull of that sequence is not proof of the complete excerpt.
    for channel, levels in zip(observed.channels, ref.channels, strict=True):
        channel.extend([100] * 536)
        channel.extend(levels[:564])
    with pytest.raises(ValueError, match='SAMPLE_SIGNAL_MISMATCH'):
        sender.analysis.sample_match(ref, observed)
    for channel, levels in zip(observed.channels, ref.channels, strict=True):
        channel.extend(levels[564:])
        channel.extend([100] * 264)
    offset, score = sender.analysis.sample_match(ref, observed)
    assert offset == 536 and score > .99


def test_sample_sender_injects_one_excerpt_then_returns_to_calibration(sender, monkeypatch):
    chunks = []
    sample = sender.peer.Sample(b'abcdefgh')

    class Writer:
        def write(self, data):
            chunks.append(data)

        async def drain(self):
            if len(chunks) == 1:
                sample.ready = True
            if len(chunks) >= 6:
                raise EOFError

    async def tick(_):
        return None

    monkeypatch.setattr(sender.peer.asyncio, 'sleep', tick)
    with pytest.raises(EOFError):
        asyncio.run(sender.peer.feed_sender(Writer(), b'0011', 2, sample))
    assert chunks == [b'00', b'ab', b'cd', b'ef', b'gh', b'11']
    assert sample.start is not None


@pytest.mark.parametrize(('mode', 'count'), [('group', 2), ('buffered', 2), ('realtime', 1)])
def test_file_mode_requires_single_buffered_room_before_any_io(sender, mode, count, monkeypatch):
    monkeypatch.setattr(sender.runner, 'inspect', lambda *args: pytest.fail('Docker contacted'))
    monkeypatch.setattr(sender.runner, 'decode_excerpt', lambda *args: pytest.fail('Source opened'))
    with pytest.raises(ValueError, match='ONE_BUFFERED_SAMPLE_ROOM_REQUIRED'):
        sender.runner.run('unused', Path('unused'), mode, count, sample=Path('/unused.flac'))


def test_decode_exposes_no_path_and_cleans_up_on_error(sender, tmp_path, monkeypatch):
    source = tmp_path / 'not-a-docker,src=other.flac'
    source.write_bytes(b'fLaCfixture')
    audio = _sample()

    def ffmpeg(args, **options):
        assert args[0] == 'ffmpeg' and str(source) not in str(args)
        assert args[args.index('-protocol_whitelist') + 1] == 'pipe'
        assert args[args.index('-i') + 1] == 'pipe:0' and args[-1] == 'pipe:1'
        assert args[args.index('-t') + 1] == '6'
        assert options['stdin'].read() == source.read_bytes()
        assert options['timeout'] <= 15
        return SimpleNamespace(stdout=audio)

    monkeypatch.setattr(sender.runner.subprocess, 'run', ffmpeg)
    with pytest.raises(RuntimeError, match='interrupted'):
        with sender.runner.sample_mount(source, 'buffered', 1) as mounted:
            assert mounted.read_bytes() == audio
            assert mounted.parent.stat().st_mode & 0o077 == 0
            assert mounted.stat().st_mode & 0o222 == 0
            raise RuntimeError('interrupted')
    assert not mounted.exists() and not mounted.parent.exists()
    assert source.read_bytes() == b'fLaCfixture'


def test_decoder_refuses_external_or_indirect_inputs(sender, tmp_path, monkeypatch):
    monkeypatch.setattr(sender.runner.subprocess, 'run', lambda *a, **k: pytest.fail('decoder launched'))
    playlist = tmp_path / 'not-media.flac'
    playlist.write_bytes(b'#EXTM3U\nhttps://example.invalid/path')
    link = tmp_path / 'alias.flac'
    link.symlink_to(playlist)
    for item in (Path('https://example.invalid/a.flac'), playlist, link, Path('relative.flac')):
        with pytest.raises(ValueError):
            sender.runner.decode_excerpt(item)
