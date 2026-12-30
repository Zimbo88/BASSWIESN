"""Synthetic original-restore tests: no proprietary images and no hardware IO."""
import asyncio
import errno
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock
from xml.etree.ElementTree import ParseError

import httpx
import pytest

from basswiesn.app.services.setup_rebuild import presentation_restore as r
from basswiesn.app.services.setup_rebuild import presentation_model as m
from basswiesn.app.services.setup_rebuild.backup import write_artifact
from basswiesn.app.services.setup_rebuild.presentation_transport import envelope
from test_setup_presentation import rig, snapshot, TARGET, archive  # noqa: F401
from test_setup_transaction_ownership import prepared, OwnedAdapter

BOOT = "11111111-1111-1111-1111-111111111111"


@pytest.fixture
def restore_rig(rig, monkeypatch):
    service, row, transport, client = rig
    base = m.OLD_BASES[0]
    control = f'APP={r.policy.APP_STOCK}\nRC_BEFORE=absent\n'.encode()
    files = dict(zip(m.FILES, (b"patched application", b"battery", b"logo", b"logo")))
    files.update({"mnt/nv/rc.local": b"owned hook", base.lstrip('/')+'/control.sh': control,
                  base.lstrip('/')+'/backup/splash.original': b"original splash"})
    monkeypatch.setattr(r.policy, 'SPLASH_STOCK', m.digest(b"original splash"))
    before = snapshot(boot=BOOT, base=base, control=m.digest(control), rc=m.digest(b"owned hook"), bind_ro="yes")
    for path, field in zip(m.FILES, ('app','battery','splash_a','splash_b')):
        before[field] = m.digest(files[path])
    transport.snap = before.copy()
    monkeypatch.setattr(r, 'classify', lambda *args: 'existing')
    original = transport.exchange
    async def exchange(operation, **kw):
        if operation == 'backup':
            transport.calls.append(operation)
            return archive(files)
        if operation == 'restore_original':
            transport.calls.append(operation)
            if transport.fail == operation:
                raise m.PresentationError('LOST_REPLY')
            return b'RESTORE_CONFIGURED_REBOOT_REQUIRED\n'
        if operation == 'restore_archive':
            transport.calls.append(operation)
            if transport.fail == operation:
                raise m.PresentationError('LOST_REPLY')
            transport.snap.update(base='none', control='absent', rc_installed='absent')
            return b'ARCHIVED\n'
        return await original(operation, **kw)
    transport.exchange = exchange
    return r.PresentationRestore(service), row, transport, files


def boot_original(instance, row, transport):
    plan = instance.state(row)['plan']
    transport.snap.update(boot="22222222-2222-2222-2222-222222222222", app=plan['app'],
                          rc=plan['rc'], splash_a=r.policy.SPLASH_STOCK,
                          splash_b=r.policy.SPLASH_STOCK, bind_ro='no', pending='no')


def test_restore_full_transaction_preserves_battery_and_requires_new_boot(restore_rig):
    instance, row, transport, _ = restore_rig
    async def run():
        assert (await instance.prepare(row))['restore_prepared']
        assert (await instance.activate(row))['original_verified'] is False
        with pytest.raises(m.PresentationError, match='READBACK'):
            await instance.verify(row)
        boot_original(instance, row, transport)
        assert (await instance.verify(row))['original_verified'] is True
    asyncio.run(run())
    assert instance.state(row)['phase'] == 'VERIFIED'
    assert transport.calls.count('restore_original') == 1
    assert transport.calls.count('restore_archive') == 1


@pytest.mark.parametrize('failure', [False, True])
def test_verified_restore_reports_cleanup_separately(restore_rig, monkeypatch, failure):
    from basswiesn.app.services.setup_rebuild import presentation_cleanup
    instance,row,transport,_=restore_rig
    operation=AsyncMock(side_effect=m.PresentationError('UNSAFE') if failure else None,
                        return_value={'cleanup_verified':True,'free_kib':30000})
    monkeypatch.setattr(presentation_cleanup,'cleanup',operation)
    async def run():
        await instance.prepare(row);await instance.activate(row)
        boot_original(instance,row,transport)
        return await instance.verify(row)
    result=asyncio.run(run())
    assert result['original_verified'] is True
    assert result['presentation_cleanup']['cleanup_verified'] is (not failure)
    operation.assert_awaited_once()
    assert instance.state(row)['phase']=='VERIFIED'


@pytest.mark.parametrize("failure", [
    RuntimeError("radio identity changed during setup"),
    httpx.ReadTimeout("identity unavailable"),
    ParseError("incomplete identity"),
])
def test_identity_failure_before_cleanup_preserves_verified_restore(restore_rig, failure):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    asyncio.run(instance.activate(row))
    boot_original(instance, row, transport)
    # The independent cleanup transaction identifies the radio afresh.
    instance.service.transport.side_effect = [transport, failure]
    result = asyncio.run(instance.verify(row))
    assert result["original_verified"] is True
    assert result["presentation_cleanup"] == {"cleanup_verified": False, "status": "MANUAL_REVIEW_REQUIRED"}
    assert instance.state(row)["cleanup"] == result["presentation_cleanup"]
    assert "cleanup_backup" not in transport.calls
    assert "cleanup_remove" not in transport.calls


def test_restore_registry_failure_keeps_archive_intent_and_never_replays(restore_rig, monkeypatch):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    asyncio.run(instance.activate(row))
    boot_original(instance, row, transport)
    write = r.write_json_artifact

    def fail_receipt(root, name, value):
        if name == "receipt.json":
            raise OSError("registry unavailable")
        return write(root, name, value)

    monkeypatch.setattr(r, "write_json_artifact", fail_receipt)
    with pytest.raises(OSError, match="registry unavailable"):
        asyncio.run(instance.verify(row))
    assert instance.state(row)["phase"] == "ARCHIVE_INTENT"
    with pytest.raises(m.PresentationError, match="PHASE_REVIEW_REQUIRED"):
        asyncio.run(instance.verify(row))
    assert transport.calls.count("restore_archive") == 1
    assert "cleanup_backup" not in transport.calls


@pytest.mark.parametrize("failure", ["cancelled", "disk_full"])
def test_cleanup_interruption_leaves_verified_original_and_unconfirmed_cleanup(restore_rig, monkeypatch, failure):
    from basswiesn.app.services.setup_rebuild import presentation_cleanup

    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    asyncio.run(instance.activate(row))
    boot_original(instance, row, transport)
    cleanup = AsyncMock(side_effect=asyncio.CancelledError if failure == "cancelled" else None,
                        return_value={"cleanup_verified": True})
    monkeypatch.setattr(presentation_cleanup, "cleanup", cleanup)
    write = r.write_json_artifact

    def store(root, name, value):
        if value.get("cleanup", {}).get("cleanup_verified"):
            raise OSError(errno.ENOSPC, "disk full")
        return write(root, name, value)

    monkeypatch.setattr(r, "write_json_artifact", store)
    pending = {"cleanup_verified": False, "status": "MANUAL_REVIEW_REQUIRED"}
    if failure == "cancelled":
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(instance.verify(row))
    else:
        result = asyncio.run(instance.verify(row))
        assert result["original_verified"] is True and result["presentation_cleanup"] == pending
    assert instance.state(row)["phase"] == "VERIFIED"
    assert instance.state(row)["cleanup"] == pending
    with pytest.raises(m.PresentationError, match="PHASE_REVIEW_REQUIRED"):
        asyncio.run(instance.verify(row))
    cleanup.assert_awaited_once()
    assert transport.calls.count("restore_archive") == 1


@pytest.mark.parametrize('field,value', [('app','f'*64),('battery','f'*64),('rc','f'*64),
                                      ('splash_a','f'*64),('splash_b','f'*64),('bind_ro','yes'),('pending','yes'),
                                      ('healthy', BOOT)])
def test_restore_divergence_never_archives_or_claims_success(restore_rig, field, value):
    instance, row, transport, _ = restore_rig
    async def run():
        await instance.prepare(row); await instance.activate(row)
        boot_original(instance, row, transport)
        transport.snap[field] = value
        with pytest.raises(m.PresentationError, match='READBACK'):
            await instance.verify(row)
    asyncio.run(run())
    assert 'restore_archive' not in transport.calls


@pytest.mark.parametrize("change", ["base", "control", "rc_installed", "backup"])
def test_restore_requires_same_package_and_backup_before_archiving(restore_rig, change):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    asyncio.run(instance.activate(row))
    boot_original(instance, row, transport)
    if change == "backup":
        write_artifact(instance.service.root(row), "restore.private.tar", b"changed")
    else:
        transport.snap[change] = "none" if change == "base" else "0" * 64
    with pytest.raises(m.PresentationError):
        asyncio.run(instance.verify(row))
    assert "restore_archive" not in transport.calls
    assert instance.state(row)["phase"] == "REBOOT_REQUIRED"


@pytest.mark.parametrize("change", [
    {"boot": "33333333-3333-3333-3333-333333333333"},
    {"control": "a" * 64}, {"rc_installed": "b" * 64}, {"healthy": BOOT},
])
def test_inconsistent_readback_after_archive_is_not_success(restore_rig, change):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    asyncio.run(instance.activate(row))
    boot_original(instance, row, transport)
    original = transport.exchange

    async def changed_after_archive(operation, **kwargs):
        result = await original(operation, **kwargs)
        if operation == "restore_archive":
            transport.snap.update(change)
        return result

    transport.exchange = changed_after_archive
    with pytest.raises(m.PresentationError, match="FINAL_READBACK"):
        asyncio.run(instance.verify(row))
    assert instance.state(row)["phase"] == "ARCHIVE_INTENT"
    assert "cleanup_backup" not in transport.calls


@pytest.mark.parametrize('operation', ['restore_original','restore_archive'])
def test_lost_reply_is_durable_and_never_replayed(restore_rig, operation):
    instance, row, transport, _ = restore_rig
    async def run():
        await instance.prepare(row)
        transport.fail = operation
        if operation == 'restore_archive':
            await instance.activate(row); boot_original(instance,row,transport)
        action = instance.activate if operation == 'restore_original' else instance.verify
        with pytest.raises(m.PresentationError, match='LOST_REPLY'): await action(row)
        with pytest.raises(m.PresentationError): await action(row)
    asyncio.run(run())
    assert transport.calls.count(operation) == 1
    assert instance.state(row)['phase'] in ('WRITE_INTENT','ARCHIVE_INTENT')


def test_corrupt_backup_stops_before_restore_write(restore_rig):
    instance,row,transport,_ = restore_rig
    asyncio.run(instance.prepare(row))
    write_artifact(instance.service.root(row),'restore.private.tar',b'corrupt')
    transport.calls.clear()
    with pytest.raises(m.PresentationError,match='BACKUP_CORRUPT'):
        asyncio.run(instance.activate(row))
    assert not transport.calls


@pytest.mark.parametrize("during_inspect", [False, True])
def test_interrupted_restore_capture_preserves_partial_backup(restore_rig, during_inspect):
    instance, row, transport, _ = restore_rig
    root = instance.service.root(row)
    exchange = transport.exchange

    async def concurrent_capture(command, **kwargs):
        response = await exchange(command, **kwargs)
        if command == "backup":
            write_artifact(root, "restore.private.tar", b"first")
        return response

    if during_inspect:
        transport.exchange = concurrent_capture
    else:
        write_artifact(root, "restore.private.tar", b"first")
    with pytest.raises(m.PresentationError, match="EXISTING_INTENT"):
        asyncio.run(instance.prepare(row))
    assert r.read_private(root / "restore.private.tar") == b"first"
    assert not (root / "restore.json").exists()


def test_changed_current_state_stops_before_write(restore_rig):
    instance,row,transport,_ = restore_rig
    asyncio.run(instance.prepare(row))
    transport.snap['battery'] = 'f'*64
    with pytest.raises(m.PresentationError,match='PRECONDITION'):
        asyncio.run(instance.activate(row))
    assert 'restore_original' not in transport.calls


@pytest.mark.parametrize(("field", "remaining"), [
    ("root_space", "1023"), ("root_space", ""), ("space", "0"), ("space", "unknown"),
])
def test_restore_rechecks_free_space_before_recording_a_write(restore_rig, field, remaining):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    transport.snap[field] = remaining
    with pytest.raises(m.PresentationError, match="PRESENTATION_(INSUFFICIENT_SPACE|SPACE_UNVERIFIED)"):
        asyncio.run(instance.activate(row))
    assert instance.state(row)["phase"] == "PREPARED"
    assert "restore_original" not in transport.calls


def test_restore_budget_includes_staging_the_original_startup_file(restore_rig):
    instance, row, transport, files = restore_rig
    prefix = transport.snap["base"].lstrip("/") + "/"
    original = b"# fixture\n" * 30000
    control = f"APP={r.policy.APP_STOCK}\nRC_BEFORE={m.digest(original)}\n".encode()
    files[prefix + "control.sh"] = control
    files[prefix + "backup/rc.original"] = original
    transport.snap["control"] = m.digest(control)
    asyncio.run(instance.prepare(row))
    transport.snap["space"] = "256"
    with pytest.raises(m.PresentationError, match="INSUFFICIENT_SPACE"):
        asyncio.run(instance.activate(row))
    assert "restore_original" not in transport.calls


def test_the_recorded_restore_plan_must_still_match_its_private_backup(restore_rig):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    state = instance.state(row)
    state["plan"]["app"] = r.policy.APP_LEGACY
    instance.save(row, state, "PREPARED")
    with pytest.raises(m.PresentationError, match="RESTORE_PLAN"):
        asyncio.run(instance.activate(row))
    assert "restore_original" not in transport.calls


@pytest.mark.parametrize(("operation", "phase"), [
    ("restore_original", "WRITE_INTENT"), ("restore_archive", "ARCHIVE_INTENT"),
])
@pytest.mark.parametrize("failure", ["disk_full", "lost_intent", "cancelled", "lost_completion"])
def test_restore_requires_durable_intent_and_never_replays_after_dispatch(
    restore_rig, monkeypatch, operation, phase, failure,
):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    if operation == "restore_archive":
        asyncio.run(instance.activate(row))
        boot_original(instance, row, transport)
    action = instance.activate if operation == "restore_original" else instance.verify
    previous_phase = instance.state(row)["phase"]
    write = r.write_json_artifact
    exchange = transport.exchange

    def store(root, name, value):
        if name == "restore.json" and value["phase"] == phase:
            if failure == "disk_full":
                raise OSError(errno.ENOSPC, "disk full")
            if failure == "lost_intent":
                return None
        if failure == "lost_completion" and operation in transport.calls:
            raise OSError(errno.ENOSPC, "disk full")
        return write(root, name, value)

    async def dispatch(command, **kwargs):
        result = await exchange(command, **kwargs)
        if command == operation and failure == "cancelled":
            raise asyncio.CancelledError
        return result

    monkeypatch.setattr(r, "write_json_artifact", store)
    transport.exchange = dispatch
    expected = {"lost_intent": m.PresentationError, "cancelled": asyncio.CancelledError}.get(failure, OSError)
    with pytest.raises(expected):
        asyncio.run(action(row))
    if failure in ("disk_full", "lost_intent"):
        assert operation not in transport.calls and instance.state(row)["phase"] == previous_phase
    else:
        assert instance.state(row)["phase"] == phase
        # A fresh service after process loss must not try the same write again.
        restarted = r.PresentationRestore(instance.service)
        retry = restarted.activate if operation == "restore_original" else restarted.verify
        with pytest.raises(m.PresentationError):
            asyncio.run(retry(row))
        assert transport.calls.count(operation) == 1
    assert "cleanup_backup" not in transport.calls


def test_unconfirmed_registry_change_does_not_authorize_cleanup(restore_rig, monkeypatch):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    asyncio.run(instance.activate(row))
    boot_original(instance, row, transport)
    write = r.write_json_artifact

    def lost_registry(root, name, value):
        if name == "receipt.json":
            return write(root, name, {**value, "verified": True})
        return write(root, name, value)

    monkeypatch.setattr(r, "write_json_artifact", lost_registry)
    with pytest.raises(m.PresentationError, match="RECEIPT"):
        asyncio.run(instance.verify(row))
    assert instance.state(row)["phase"] == "ARCHIVE_INTENT"
    assert transport.calls.count("restore_archive") == 1
    assert "cleanup_backup" not in transport.calls


@pytest.mark.parametrize(("operation", "intent"), [
    ("restore_original", "WRITE_INTENT"), ("restore_archive", "ARCHIVE_INTENT"),
])
def test_stale_inspection_cannot_overwrite_an_interrupted_owners_intent(restore_rig, operation, intent):
    instance, row, transport, _ = restore_rig
    asyncio.run(instance.prepare(row))
    if operation == "restore_archive":
        asyncio.run(instance.activate(row))
        boot_original(instance, row, transport)
    exchange = transport.exchange

    async def interrupted(command, **kwargs):
        response = await exchange(command, **kwargs)
        if command == "inspect":
            instance.save(row, instance.state(row), intent)
        return response

    transport.exchange = interrupted
    action = instance.activate if operation == "restore_original" else instance.verify
    with pytest.raises(m.PresentationError, match="REVIEW_REQUIRED"):
        asyncio.run(action(row))
    assert operation not in transport.calls and instance.state(row)["phase"] == intent


@pytest.mark.parametrize('change', ['controller','splash','startup','app'])
def test_original_backup_validation(restore_rig, change):
    instance,row,transport,files = restore_rig
    prefix = transport.snap['base'].lstrip('/')+'/'
    if change=='controller': files[prefix+'control.sh'] += b'#changed'
    if change=='splash': files[prefix+'backup/splash.original']=b'bad'
    if change=='startup': files[prefix+'backup/rc.original']=b'unexpected'
    if change=='app':
        files[prefix+'control.sh']=b'APP=unknown\n'
        transport.snap['control']=m.digest(files[prefix+'control.sh'])
    with pytest.raises(m.PresentationError):
        r.restoration_plan(transport.snap,files)


def test_legacy_non_display_app_changes_are_preserved(restore_rig):
    _,_,transport,files=restore_rig
    p=transport.snap['base'].lstrip('/')+'/control.sh'
    files[p]=f'APP={r.policy.APP_LEGACY}\nRC_BEFORE=absent\n'.encode()
    transport.snap['control']=m.digest(files[p])
    assert r.restoration_plan(transport.snap,files)['app']==r.policy.APP_LEGACY


def test_shell_has_no_warm_app_replacement_or_battery_write(restore_rig):
    _,_,transport,files=restore_rig
    plan=r.restoration_plan(transport.snap,files)
    for op in ('restore_original','restore_archive'):
        command=envelope(TARGET)+r.restore_command(op,transport.snap,plan)
        checked=subprocess.run(['/bin/sh','-n'],input=command,text=True,capture_output=True)
        assert checked.returncode==0,checked.stderr
        assert 'umount' not in command and 'kill' not in command
        assert 'cp /opt/Bose/BoseApp' not in command
        assert 'mv /opt/Bose/BoseApp' not in command
        assert '> /opt/Bose/BatteryMonitor' not in command
        assert 'rm -rf' not in command
    with pytest.raises(m.PresentationError):
        r.restore_command('restore_original',transport.snap,plan|{'base':'/etc'})
    with pytest.raises(m.PresentationError):
        r.restore_command('restore_original',transport.snap,plan|{'boot':'x;reboot'})


@pytest.mark.parametrize("has_original_hook", [False, True])
def test_restore_stages_both_writers_before_disabling_the_startup_hook(restore_rig, has_original_hook):
    _, _, transport, files = restore_rig
    plan = r.restoration_plan(transport.snap, files)
    if has_original_hook:
        plan["rc"] = m.digest(b"previous hook")
    command = r.restore_command("restore_original", transport.snap, plan)
    # Inspect only the generated control flow; never run a radio command.
    checked = subprocess.run(["/bin/sh", "-n"], input=envelope(TARGET) + command, text=True, capture_output=True)
    assert checked.returncode == 0, checked.stderr
    intent = command.index("RESTORE_ORIGINAL_INTENT")
    assert command.index("df -Pk /mnt/nv") < intent
    staged = command.index('cp "$base/backup/splash.original" "$p.basswiesn-restore"')
    staged_pair = command.index("\ndone", staged)
    disable = command.index('mv "$base/enabled" "$base/restore-disabled"')
    assert intent < staged < staged_pair < disable < command.index('mv "$p.basswiesn-restore" "$p"')
    assert "sync" in command[staged_pair:disable]
    if has_original_hook:
        assert command.index('cmp /mnt/nv/rc.local.basswiesn-restore') < disable


class RestoreAdapter(OwnedAdapter):
    async def presentation_preflight(self,row): return await self._result('presentation_preflight',{})
    async def restore_prepare(self,row): return await self._result('restore_prepare',{'restore_prepared':True})
    async def restore_activate(self,row): return await self._result('restore_activate',{'restore_configured':True})
    async def restore_verify(self,row): return await self._result('restore_verify',{'original_verified':True})


def test_coordinator_restore_never_routes_plays_or_changes_preferences(setup_sessions):
    adapter=RestoreAdapter();coordinator,job=prepared(adapter, setup_sessions,presentation_mode='original')
    result=asyncio.run(coordinator.execute(job))
    assert result['status']=='completed',result
    assert adapter.calls==['identify','presentation_preflight','backup','restore_prepare','restore_activate','reboot','reconnect','restore_verify']
    assert result['devices'][0]['evidence']['original_verified'] is True
    assert result['devices'][0]['evidence']['presentation_required'] == []
    with pytest.raises(ValueError,match='Original-Rückbau'):
        asyncio.run(coordinator.rollback(job))


@pytest.mark.parametrize("observation", [
    {"reachable": True},
    {"reachable": True, "listener_identity_verified": False, "control_plane_ready": True},
    {"reachable": True, "listener_identity_verified": True, "control_plane_ready": 1},
    {"reachable": True, "listener_identity_verified": True, "control_plane_ready": True,
     "device_id": "OTHER"},
])
def test_restore_needs_the_same_verified_reconnect_as_setup(setup_sessions, observation):
    adapter = RestoreAdapter()
    adapter.reconnect = AsyncMock(return_value=observation)
    coordinator, job = prepared(adapter, setup_sessions, presentation_mode="original")
    result = asyncio.run(coordinator.execute(job))
    assert result["status"] == "failed"
    assert result["summary"]["verified"] == 0
    assert result["devices"][0]["last_error"] == "RESTORE_RECONNECT_UNCONFIRMED"
    assert "restore_verify" not in adapter.calls
    adapter.reconnect.assert_awaited_once()


@pytest.mark.parametrize('step', ['restore_prepare','restore_activate','restore_verify'])
def test_coordinator_false_result_cannot_be_success(step, setup_sessions):
    adapter=RestoreAdapter()
    setattr(adapter,step,AsyncMock(return_value={}))
    coordinator,job=prepared(adapter, setup_sessions,presentation_mode='original')
    assert asyncio.run(coordinator.execute(job))['status']=='failed'
    assert 'route' not in adapter.calls and 'playback_test' not in adapter.calls


@pytest.mark.parametrize('ack', [None,False,'yes',1])
def test_api_requires_separate_restore_ack(monkeypatch,ack):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from basswiesn.app.routers import setup_rebuild as router
    from basswiesn.app.services.setup_rebuild.server_target import ServerTarget
    candidate=SimpleNamespace(simulated=False,audio_safety_locked=False,public_dict=lambda:{'presentation_supported':True})
    monkeypatch.setattr(router,'selected_setup_devices',lambda *a,**k:[(SimpleNamespace(device_id='AA11BB22CC33'),candidate)])
    monkeypatch.setattr(router,'resolve_server_target',lambda p:ServerTarget('192.0.2.10',1328,1516,1860))
    monkeypatch.setattr(router,'_ensure_test_mode_simulation_device',lambda db:None)
    def forbidden(): raise AssertionError('No job without original-restore acknowledgement')
    monkeypatch.setattr(router,'get_coordinator',forbidden)
    app=FastAPI();app.include_router(router.router)
    with TestClient(app) as client:
        response=client.post('/api/setup/rebuild/start',json={'device_ids':['AA11BB22CC33'],'presentation_mode':'original','restore_acknowledged':ack})
    assert response.status_code==400
    assert 'Originaldarstellung' in response.json()['detail']
