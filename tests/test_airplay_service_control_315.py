"""Real local Unix socket, bounded commands; no radio or host provisioning."""
import asyncio
from dataclasses import asdict, replace
import json
import os
import signal
import sys

import pytest

from test_airplay_session_service_315 import Worker, config, service  # noqa: F401
from basswiesn.app.services.airplay_bridge.service_control import ServiceControl, decode_request, exchange
from basswiesn.app.services.airplay_bridge.session_service import SessionConflict

pytestmark = pytest.mark.integration


@pytest.mark.parametrize('raw', [b'[]', b'{}', b'{"version":true,"action":"status"}',
    b'{"version":1,"version":1,"action":"status"}',
    b'{"version":1,"action":"shell","command":"whoami"}',
    b'{"version":1,"action":"reload"}',
    b'{"version":1,"action":"status","path":"/tmp/a"}',
    b'{"version":1,"action":"start","request_id":"bad","profile":"one"}',
    b'{"version":1,"action":"start","request_id":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","profile":"../../x"}',
    b'x' * 2049])
def test_strict_command_schema(raw):
    with pytest.raises((ValueError, TypeError)):
        decode_request(raw)


def test_real_socket_start_stop_and_cleanup(tmp_path_factory, config):
    async def run():
        workers = []
        def factory(cfg):
            workers.append(Worker())
            return workers[-1]
        owner = service(tmp_path_factory.mktemp("ipc"), factory)
        control = ServiceControl(owner, {'one': config})
        await control.start()
        try:
            assert control.path.stat().st_mode & 0o777 == 0o600
            value = await exchange(owner.root, b'{"version":1,"action":"status"}')
            assert value['result']['available'] and value['result']['maturity'] == 'LAB'
            assert not workers
            body = {'version': 1, 'action': 'start', 'request_id': 'a' * 32, 'profile': 'one'}
            await exchange(owner.root, json.dumps(body).encode())
            await exchange(owner.root, json.dumps(body).encode())
            assert len(workers) == 1
            reply = await exchange(owner.root, json.dumps({**body, 'profile': 'unknown'}).encode())
            assert reply == {'ok': False, 'code': 'AIRPLAY_PROFILE_UNKNOWN'}
            await exchange(owner.root, json.dumps({'version': 1, 'action': 'stop', 'request_id': 'a' * 32}).encode())
            await owner.tasks['a' * 32]
            value = await exchange(owner.root, b'{"version":1,"action":"status"}')
            assert value['result']['sessions'][0]['state'] == 'FINISHED'
            assert value['result']['profiles'][0]['consumed']
            body['request_id'] = 'b' * 32
            assert (await exchange(owner.root, json.dumps(body).encode()))['code'] == 'AIRPLAY_FRESH_PROFILE_REQUIRED'
        finally:
            await control.close()
        assert not control.path.exists()
    asyncio.run(run())


def test_fresh_profile_requires_confirmed_end_and_a_new_explicit_start(tmp_path, config):
    async def run():
        made = []

        def factory(cfg):
            made.append(cfg)
            return Worker()

        owner = service(tmp_path, factory)
        control = ServiceControl(owner, {'one': config})
        fresh = replace(config, controller_nonce='e' * 32,
            relay_url=config.relay_url.replace('d' * 64, 'f' * 64),
            status_path=tmp_path / 'status2.json', receipt_path=tmp_path / 'receipt2.json',
            stop_path=tmp_path / 'stop2')
        try:
            owner.start('a' * 32, config)
            with pytest.raises(SessionConflict, match='BUSY_OR_UNRECONCILED'):
                control.replace_inactive_profiles({'one': fresh})
            await asyncio.sleep(0)
            owner.stop('a' * 32)
            await owner.tasks['a' * 32]
            with pytest.raises(SessionConflict, match='SCOPE_CHANGED'):
                control.replace_inactive_profiles({'one': replace(fresh, test_volume=5)})
            with pytest.raises(SessionConflict, match='FRESH_PROFILE_REQUIRED'):
                control.replace_inactive_profiles({'one': replace(fresh, relay_url=config.relay_url)})
            with pytest.raises(SessionConflict, match='FRESH_RUN_PATHS_REQUIRED'):
                control.replace_inactive_profiles({'one': replace(fresh, stop_path=config.stop_path)})
            assert control.profiles == {'one': config}
            control.replace_inactive_profiles({'one': fresh})
            assert not control.status()['profiles'][0]['consumed'] and made == [config]
            # Reload is not a request replay and doesn't acknowledge new audio.
            body = {'version': 1, 'action': 'start', 'profile': 'one', 'request_id': 'a' * 32}
            assert control.dispatch(json.dumps(body).encode())['code'] == 'AIRPLAY_REQUEST_ID_REUSED'
            assert control.dispatch(json.dumps({**body, 'request_id': 'b' * 32}).encode())['ok']
            await asyncio.sleep(0)
            assert made == [config, fresh]
        finally:
            await owner.close()

    asyncio.run(run())


def test_reloading_cannot_forget_a_session_with_unverified_restore(tmp_path, config):
    async def run():
        owner = service(tmp_path, lambda _: Worker(restored=False))
        control = ServiceControl(owner, {'one': config})
        try:
            owner.start('a' * 32, config)
            await asyncio.sleep(0)
            owner.stop('a' * 32)
            await owner.tasks['a' * 32]
            assert owner.entries['a' * 32]['state'] == 'RECOVERY_REQUIRED'
            fresh = replace(config, controller_nonce='e' * 32,
                relay_url=config.relay_url.replace('d' * 64, 'f' * 64),
                status_path=tmp_path / 'newstatus', receipt_path=tmp_path / 'newreceipt',
                stop_path=tmp_path / 'newstop')
            with pytest.raises(SessionConflict, match='BUSY_OR_UNRECONCILED'):
                control.replace_inactive_profiles({'one': fresh})
            assert control.profiles['one'] == config
        finally:
            await owner.close()

    asyncio.run(run())


def test_real_service_signal_refreshes_only_fixed_private_config(tmp_path, tmp_path_factory, config):
    async def run():
        # A long test name, TMPDIR and the worker directory can together
        # exhaust sockaddr_un.sun_path before the child opens control.sock.
        root = tmp_path_factory.mktemp("ipc")
        path = tmp_path / 'approved.json'

        def publish(value):
            replacement = path.with_suffix('.tmp')
            replacement.write_text(json.dumps({**asdict(value), 'version': 1}, default=str))
            replacement.chmod(0o600)
            replacement.replace(path)

        publish(config)
        process = await asyncio.create_subprocess_exec(sys.executable, '-m', 'tools.run_airplay_service',
            '--state-dir', str(root), '--profile', f'one={path}',
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            async with asyncio.timeout(10):
                # Poll the actual status channel before sending a signal so
                # the child has completed signal registration in serve().
                probe = b'{"version":1,"action":"status"}'
                while True:
                    assert process.returncode is None
                    try:
                        assert (await exchange(root, probe))['result']['sessions'] == []
                        break
                    except (OSError, ValueError):
                        await asyncio.sleep(.02)
                changed = replace(config, controller_nonce='e' * 32,
                    relay_url=config.relay_url.replace('d' * 64, 'f' * 64),
                    status_path=tmp_path / 'next-status', receipt_path=tmp_path / 'next-receipt',
                    stop_path=tmp_path / 'next-stop')
                publish(changed)
                process.send_signal(signal.SIGHUP)
                assert await process.stderr.readline() == b'AIRPLAY_PROFILES_RELOADED\n'
                # Broken private config must not terminate the local service
                # or invoke preflight, provisioning or a radio transaction.
                publish(replace(changed, test_volume=2))
                process.send_signal(signal.SIGHUP)
                assert await process.stderr.readline() == b'AIRPLAY_PROFILE_RELOAD_REJECTED\n'
                reply = (await exchange(root, probe))['result']
                assert reply['sessions'] == [] and reply['profiles'][0]['volume_limit'] == 1
                assert not (root / 'sessions.json').exists()
        finally:
            if process.returncode is None:
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except TimeoutError:
                process.kill()
                await process.wait()
        assert process.returncode == 0

    asyncio.run(run())


def test_profile_loader_rejects_fifo_without_waiting_for_a_writer(tmp_path):
    from basswiesn.app.services.airplay_bridge.pilot_runner import load_config

    path = tmp_path / 'not-a-profile'
    os.mkfifo(path, 0o600)
    with pytest.raises(ValueError, match='PRIVATE_CONFIG_REQUIRED'):
        load_config(path)


def test_client_rejects_untrusted_peer_before_start(tmp_path_factory, config, monkeypatch):
    from basswiesn.app.services.airplay_bridge import unix_ipc
    async def run():
        owner = service(tmp_path_factory.mktemp("ipc"), lambda cfg: pytest.fail('untrusted request must not execute'))
        control = ServiceControl(owner, {'one': config})
        await control.start()
        try:
            # Keep filesystem checks truthful, but the client demands another
            # UID. SO_PEERCRED is checked before transmitting any command.
            client = unix_ipc.UnixReceiverIPC(control.path, peer_uid=os.geteuid() + 1)
            with pytest.raises(ValueError, match='PEER_MISMATCH'):
                await client.exchange(b'{"version":1,"action":"status"}')
            assert not owner.entries
        finally:
            await control.close()
    asyncio.run(run())


def test_dispatch_redacts_preflight_exception(tmp_path, config):
    def fail(cfg):
        raise ValueError('super-secret-relay-url')
    async def run():
        owner = service(tmp_path, lambda cfg: Worker(), fail)
        control = ServiceControl(owner, {'one': config})
        result = control.dispatch(json.dumps({'version': 1, 'action': 'start',
            'profile': 'one', 'request_id': 'a' * 32}).encode())
        assert result == {'ok': False, 'code': 'AIRPLAY_PREFLIGHT_REJECTED'}
        await owner.close()
    asyncio.run(run())


def test_socket_removed_on_journal_failure_but_recovery_evidence_remains(tmp_path_factory, config, monkeypatch):
    from basswiesn.app.services.airplay_bridge import session_service
    async def run():
        worker = Worker()
        owner = service(tmp_path_factory.mktemp("ipc"), lambda cfg: worker)
        control = ServiceControl(owner, {'one': config})
        await control.start()
        owner.start('a' * 32, config)
        await asyncio.sleep(0)
        def full(*args, **kwargs):
            raise OSError('disk full')
        monkeypatch.setattr(session_service, '_state_file', full)
        with pytest.raises(RuntimeError, match='JOURNAL_FAILED'):
            await control.close()
        assert worker.stop.is_set() and not worker.cancelled
        assert not control.path.exists() and owner.journal.exists()
        assert json.loads(owner.journal.read_text())['sessions']['a' * 32]['state'] == 'STARTING'
    asyncio.run(run())
