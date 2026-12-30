"""Real journal/staging/snapshot/rename/policy, synthetic Docker command boundary.

Not a production acceptance test. Fake Docker migrates an actual SQLite fixture
at candidate startup. No daemon, network, radios or process launch is used.
"""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
from contextlib import closing
import sqlite3
from types import SimpleNamespace

import pytest

from basswiesn.update_helper import host_executor as executor, host_preflight as host
from basswiesn.update_helper import candidate_runtime as runtime, installation_cutover as cutover
from basswiesn.update_helper.journal import Journal
from basswiesn.update_helper.onboarding import _policy_value
from basswiesn.update_helper.protocol import Request
from basswiesn.update_helper.transaction import TransactionRunner
from test_update_host_preflight_300 import enrolled, observed  # noqa: F401
from test_update_installation_snapshot_300 import context  # noqa: F401
from test_update_artifact_staging_300 import OfficialFixture
from test_release_artifact_300 import VERSION, tar_bytes, content


pytestmark = pytest.mark.unit
JOB = "11223344-1234-4234-8234-123456789abc"
NEW_IMAGE = "sha256:" + "b" * 64
SCHEMA = {"schema_sha256": "a" * 64, "table_count": 12, "migrations_sha256": "e" * 64}


class DockerFixture:
    def __init__(self, policy, failure=None):
        self.policy, self.failure = policy, failure
        self.containers = {policy.container_id: deepcopy(observed(policy).container)}
        self.containers[policy.container_id]["Name"] = "/example-basswiesn-1"
        self.calls = []
        self.new_id = None
        self.old_removed = False
        self.serial = 1

    def observe(self, policy):
        value = observed(policy)
        return replace(value, container=deepcopy(self.containers[policy.container_id]))

    def stopped(self, policy):
        value = self.containers[policy.container_id]
        assert value["Image"] == policy.image_id
        return not any(c["State"]["Running"] for c in self.containers.values())

    def __call__(self, args, *, seconds):
        self.calls.append(args)
        assert 0 < seconds <= 900
        action = args[0]
        if action == "build":
            return (NEW_IMAGE+"\n").encode()
        if action == "inspect":
            if args[2] == "image":
                policy = replace(self.policy, image_id=args[3], version=VERSION if args[3] == NEW_IMAGE else self.policy.version)
                return json.dumps([observed(policy).image]).encode()
            if self.failure == "inspect-created" and self.new_id == args[3]:
                self.failure = None
                raise runtime.CandidateRejected("COMMAND_TIMEOUT")
            if self.failure == "create-unresolved" and args[3] == "basswiesn-update-live-" + JOB:
                raise runtime.CandidateRejected("COMMAND_TIMEOUT")
            item = self.containers.get(args[3]) or next((v for v in self.containers.values() if v["Name"] == "/"+args[3]),None)
            if item is None:
                raise runtime.CandidateRejected("COMMAND_FAILED")
            return json.dumps([item]).encode()
        if action == "create":
            assert args[args.index("--log-driver")+1] == "json-file"
            assert {args[i+1] for i,arg in enumerate(args) if arg == "--log-opt"} == {"max-size=10m", "max-file=3"}
            role = "restored" if args[args.index("--name")+1].startswith("basswiesn-update-restored-") else "live"
            if self.failure == "create-before" and role == "live":
                raise runtime.CandidateRejected("COMMAND_FAILED")
            identity = f"{self.serial:064x}"
            self.serial += 1
            image = args[-1]
            policy = replace(self.policy, container_id=identity, image_id=image,
                             version=VERSION if role == "live" else self.policy.version)
            value = deepcopy(observed(policy).container)
            value["Name"] = "/"+args[args.index("--name")+1]
            value["Config"]["Labels"].update({executor.LABEL:JOB,executor.ROLE:role})
            value["Config"]["Env"] = Path(args[args.index("--env-file")+1]).read_text().splitlines()
            value["State"].update(Running=False,Pid=0,Status="created")
            for index, argument in enumerate(args):
                if argument == "--mount" and ",dst=/run/basswiesn-update," in args[index+1]:
                    mount = args[index+1]
                    assert mount.endswith(",readonly")
                    source = mount.split(",src=",1)[1].split(",dst=",1)[0]
                    value["Mounts"].append({"Type":"bind","Source":source,"Destination":"/run/basswiesn-update",
                                            "RW":False,"Propagation":"rprivate"})
            self.containers[identity] = value
            if role == "live":
                self.new_id = identity
            if self.failure == "create-lost-reply" and role == "live":
                raise runtime.CandidateRejected("COMMAND_FAILED")
            if self.failure == "create-unresolved" and role == "live":
                raise runtime.CandidateRejected("COMMAND_TIMEOUT")
            return (identity+"\n").encode()
        if action == "stop":
            if self.failure == "stop-pending":
                raise runtime.CandidateRejected("COMMAND_TIMEOUT")
            self.containers[args[-1]]["State"].update(Running=False,Pid=0,Status="exited")
            if self.failure == "stop-lost-reply":
                raise runtime.CandidateRejected("COMMAND_TIMEOUT")
            return b""
        if action == "start":
            value = self.containers[args[1]]
            value["State"].update(Running=True,Pid=12345,Status="running")
            if value["Image"] == NEW_IMAGE:
                if self.failure == "restarted-before-probe":
                    value["RestartCount"] = 1
                with closing(sqlite3.connect(Path(self.policy.root) / "data/app.db")) as db, db:
                    db.execute("ALTER TABLE fixture ADD COLUMN newer TEXT")
                    db.execute("UPDATE fixture SET value='new version',newer='new schema'")
                if self.failure == "start-after":
                    raise runtime.CandidateRejected("COMMAND_FAILED")
            return b""
        if action == "exec":
            image = self.containers[args[1]]["Image"]
            version = VERSION if image == NEW_IMAGE else self.policy.version
            if args[-1] != executor.HEALTH_PROBE:
                assert args[-1] == runtime.MIGRATION_PROBE
                assert image == NEW_IMAGE
                witness = dict(SCHEMA)
                if self.failure == "schema" or (self.failure == "schema-after-retire" and self.old_removed):
                    witness["schema_sha256"] = "b" * 64
                if self.failure == "missing-migration":
                    witness["migrations_sha256"] = "c" * 64
                return json.dumps(witness).encode()
            if self.failure == "integer-ready" and image == NEW_IMAGE:
                return json.dumps({"ready": 1, "version": version}).encode()
            if self.failure == "bad-restore":
                return json.dumps({"ready": False if image == NEW_IMAGE else 1.0, "version": version}).encode()
            if image == NEW_IMAGE and (self.failure == "health" or self.failure == "after-retire" and self.old_removed):
                version = "0.0.0"
            return json.dumps({"ready":True,"version":version}).encode()
        if action == "rm":
            assert self.containers[args[1]]["State"]["Running"] is False
            del self.containers[args[1]]
            if args[1] == self.policy.container_id:
                self.old_removed = True
                if self.failure == "restart-at-retirement":
                    self.containers[self.new_id]["State"]["StartedAt"] = "2026-03-01T04:05:06Z"
                if self.failure == "remove-lost-reply":
                    raise runtime.CandidateRejected("COMMAND_FAILED")
            return b""
        if action == "ps":
            assert args[:-1] == ["ps","--all","--quiet","--no-trunc","--filter"]
            if args[-1] == "name=^/basswiesn-update-live-" + JOB + "$":
                assert self.failure == "create-before" and self.new_id is None
                return b""
            identity = args[-1].removeprefix("id=")
            assert identity in (self.policy.container_id, self.new_id)
            return (identity+"\n").encode() if identity in self.containers else b""
        pytest.fail("Unexpected Docker operation")


@pytest.fixture
def setup(context, tmp_path, monkeypatch):
    policy = context[0]
    ignore = (cutover.BUILD_EXCLUSION+"\n").encode()
    (Path(policy.root) / ".dockerignore").write_bytes(ignore)
    policy = replace(policy,file_sha256={**policy.file_sha256,".dockerignore":hashlib.sha256(ignore).hexdigest()})
    root = tmp_path / "executor-host"
    root.mkdir(mode=0o700)
    for name in ("candidates","staging","backups","restores","journal"):
        (root / name).mkdir(mode=0o700)
    (root / "enrollment.json").write_text(json.dumps(_policy_value(policy)))
    (root / "enrollment.json").chmod(0o600)
    source = OfficialFixture(tar_bytes(content(extra={".dockerignore":ignore})))
    journal = Journal(root / "journal", owner_uid=os.getuid())
    journal.initialize()
    # Network-isolated candidate build/DB probe has its own real Docker
    # acceptance; here the focus is host orchestration around that component.
    def validated(self, policy, snapshot, version, **options):
        return {"state": "CANDIDATE_VALIDATED", "request_id": snapshot.request_id, "version": version,
                "image_id": NEW_IMAGE, "snapshot_sha256": snapshot.manifest_sha256, "production_changed": False,
                **SCHEMA}
    monkeypatch.setattr(runtime.CandidateRuntime, "validate", validated)
    yield policy,root,source,journal
    journal.close()


@pytest.mark.parametrize("failure", [None,"create-before","create-lost-reply","start-after","health","after-retire",
                                    "remove-lost-reply", "integer-ready", "schema", "schema-after-retire",
                                    "missing-migration", "restarted-before-probe", "restart-at-retirement",
                                    "inspect-created", "stop-lost-reply"])
def test_real_host_transaction_and_matching_schema_rollback(setup, failure):
    policy,root,fetch,journal = setup
    docker = DockerFixture(policy,failure)
    adapter = executor.ProductionExecutor(root=str(root),owner_uid=os.getuid(),run=docker,
        observe=docker.observe,stopped=docker.stopped,fetch=fetch,health_seconds=1)
    request = Request("install",JOB,VERSION,policy.version)
    outcome = TransactionRunner(journal,adapter).execute(request)
    expected = "COMPLETE" if failure in (None,"create-lost-reply") else "RESTORED"
    assert outcome["state"] == expected
    current = host.load_enrollment(str(root / "enrollment.json"),policy_owner_uid=os.getuid())
    host.inspect_files(current)
    host.inspect_runtime(current,docker.observe(current))
    assert len(docker.containers) == 1
    assert next(iter(docker.containers.values()))["State"]["Running"]
    with closing(sqlite3.connect(Path(policy.root) / "data/app.db")) as db, db:
        assert db.execute("PRAGMA quick_check").fetchall() == [("ok",)]
        if expected == "COMPLETE":
            assert current.version == VERSION and current.image_id == NEW_IMAGE
            assert db.execute("SELECT * FROM fixture").fetchall() == [(1,"new version","new schema")]
        else:
            assert current.version == policy.version and current.image_id == policy.image_id
            assert db.execute("SELECT * FROM fixture").fetchall() == [(1,"old schema")]
    assert "DO_NOT_REPORT_THIS_VALUE" not in json.dumps(outcome)+json.dumps(journal.read())
    calls = list(docker.calls)
    assert TransactionRunner(journal,adapter).execute(request) == outcome
    assert docker.calls == calls  # reconnecting Web client cannot replay work
    if failure == "stop-lost-reply":
        assert sum(args[0] == "stop" for args in calls) == 1


@pytest.mark.parametrize("failure", ["stop-pending", "candidate-cleanup", "create-unresolved"])
def test_unresolved_mutation_is_not_a_verified_rollback(setup, monkeypatch, failure):
    policy, root, fetch, journal = setup
    docker = DockerFixture(policy, failure)
    adapter = executor.ProductionExecutor(root=str(root), owner_uid=os.getuid(), run=docker,
        observe=docker.observe, stopped=docker.stopped, fetch=fetch, health_seconds=1)
    if failure == "candidate-cleanup":
        def cleanup_failed(*args, **kwargs):
            raise runtime.CandidateRejected("CLEANUP_FAILED")
        monkeypatch.setattr(adapter.runtime, "validate", cleanup_failed)
    request = Request("install", JOB, VERSION, policy.version)
    outcome = TransactionRunner(journal, adapter).execute(request)
    assert outcome["state"] == "MANUAL_ACTION_REQUIRED"
    assert docker.containers[policy.container_id]["State"]["Running"] is True
    assert sum(args[0] == "stop" for args in docker.calls) == 1
    assert sum(args[0] == "create" for args in docker.calls) == int(failure == "create-unresolved")
    assert not any(args[0] == "rm" for args in docker.calls)
    if failure == "create-unresolved":
        assert not docker.containers[docker.new_id]["State"]["Running"]
        assert ["start", docker.new_id] not in docker.calls


@pytest.mark.parametrize("stage", ["probe", "migration", "observe", "files", "rollback", "retry"])
def test_health_budget_includes_readbacks_and_retries(setup, monkeypatch, stage):
    policy, root, fetch, journal = setup
    docker = DockerFixture(policy, "health" if stage == "rollback" else None)
    now = 0.0
    attempts = []
    checked = None

    def advance(delay):
        nonlocal now
        now += delay

    monkeypatch.setattr(executor, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance))

    def run(args, *, seconds):
        nonlocal checked
        reply = docker(args, seconds=seconds)
        if args[0] == "exec":
            checked = args[1]
            if checked == docker.new_id:
                if args[-1] == executor.HEALTH_PROBE:
                    attempts.append(seconds)
                    if stage == "retry" and len(attempts) == 1:
                        advance(0.25)
                        raise runtime.CandidateRejected("COMMAND_TIMEOUT")
                    if stage == "probe":
                        advance(1)
                elif stage == "migration":
                    advance(1)
        return reply

    def observe(current):
        if stage == "observe" and checked is not None and current.container_id == docker.new_id:
            advance(1)
        return docker.observe(current)

    inspect_files = host.inspect_files

    def files(current):
        inspect_files(current)
        if checked == current.container_id and stage == ("files" if checked == docker.new_id else "rollback"):
            advance(1)

    monkeypatch.setattr(host, "inspect_files", files)
    adapter = executor.ProductionExecutor(root=str(root), owner_uid=os.getuid(), run=run,
        observe=observe, stopped=docker.stopped, fetch=fetch, health_seconds=1)
    outcome = TransactionRunner(journal, adapter).execute(Request("install", JOB, VERSION, policy.version))
    if stage == "retry":
        assert outcome["state"] == "COMPLETE"
        assert attempts == [1, 0.25, 1]
    else:
        assert outcome["state"] == ("MANUAL_ACTION_REQUIRED" if stage == "rollback" else "RESTORED")
        assert attempts == [1]
        assert not docker.old_removed


def test_non_boolean_ready_cannot_certify_restored_runtime(setup):
    policy, root, fetch, journal = setup
    docker = DockerFixture(policy, "bad-restore")
    adapter = executor.ProductionExecutor(root=str(root), owner_uid=os.getuid(), run=docker,
        observe=docker.observe, stopped=docker.stopped, fetch=fetch, health_seconds=1)
    outcome = TransactionRunner(journal, adapter).execute(Request("install", JOB, VERSION, policy.version))
    assert outcome["state"] == "MANUAL_ACTION_REQUIRED"


@pytest.mark.parametrize("field,value", [
    ("request_id", "not-this-job"), ("version", "0.0.0"), ("image_id", "sha256:" + "d" * 64),
    ("snapshot_sha256", "d" * 64), ("state", "PENDING"), ("production_changed", 0),
    ("schema_sha256", None), ("table_count", True), ("migrations_sha256", ""),
])
def test_validation_receipt_must_match_before_any_file_cutover(setup, monkeypatch, field, value):
    policy, root, fetch, journal = setup
    docker = DockerFixture(policy)
    adapter = executor.ProductionExecutor(root=str(root), owner_uid=os.getuid(), run=docker,
        observe=docker.observe, stopped=docker.stopped, fetch=fetch, health_seconds=1)
    validate = adapter.runtime.validate
    monkeypatch.setattr(adapter.runtime, "validate", lambda *a, **k: {**validate(*a, **k), field: value})
    outcome = TransactionRunner(journal, adapter).execute(Request("install", JOB, VERSION, policy.version))
    assert outcome["state"] == "RESTORED"
    assert adapter.cutover is None and docker.new_id is None
    assert not any(args[0] == "create" for args in docker.calls)


def test_live_environment_preserves_https_but_cannot_enable_validation_mode():
    body = runtime.environment_bytes(["BASSWIESN_ENABLE_HTTPS=1", "BASSWIESN_UPDATE_VALIDATION_MODE=1",
        "BASSWIESN_LAN_HOST=192.0.2.42","PYTHONPATH=/untrusted","LD_PRELOAD=/untrusted"],validation=False)
    assert b"BASSWIESN_ENABLE_HTTPS=1\n" in body
    assert b"BASSWIESN_UPDATE_VALIDATION_MODE=0\n" in body
    assert b"PYTHONPATH" not in body and b"LD_PRELOAD" not in body


@pytest.mark.parametrize("failure", [None, "after-retire"])
def test_update_and_late_rollback_preserve_narrow_control_directory(setup, failure):
    policy,root,fetch,journal = setup
    docker = DockerFixture(policy,failure)
    expected={"Type":"bind","Source":"/run/basswiesn-update","Destination":"/run/basswiesn-update",
              "RW":False,"Propagation":"rprivate"}
    docker.containers[policy.container_id]["Mounts"].append(expected)
    adapter = executor.ProductionExecutor(root=str(root),owner_uid=os.getuid(),run=docker,
        observe=docker.observe,stopped=docker.stopped,fetch=fetch,health_seconds=1)
    outcome=TransactionRunner(journal,adapter).execute(Request("install",JOB,VERSION,policy.version))
    assert outcome["state"] == ("COMPLETE" if failure is None else "RESTORED")
    container=next(iter(docker.containers.values()))
    assert len(container["Mounts"])==3 and expected in container["Mounts"]


@pytest.mark.parametrize("bind", ["127.0.0.1", "::1", "0.0.0.0", "::", ""])
def test_loopback_bindings_never_widen_during_replacement(setup, bind):
    policy,root,fetch,journal = setup
    docker = DockerFixture(policy)
    for bindings in docker.containers[policy.container_id]["HostConfig"]["PortBindings"].values():
        bindings[0]["HostIp"] = bind
    adapter = executor.ProductionExecutor(root=str(root),owner_uid=os.getuid(),run=docker,
        observe=docker.observe,stopped=docker.stopped,fetch=fetch,health_seconds=1)
    result = TransactionRunner(journal,adapter).execute(Request("install",JOB,VERSION,policy.version))
    assert result["state"] == "COMPLETE"
    call = next(c for c in docker.calls if c[0] == "create")
    flags = [call[i+1] for i,x in enumerate(call) if x == "--publish"]
    prefix = "["+bind+"]:" if ":" in bind else bind+":" if bind else ""
    assert flags == [prefix+p.split("/")[0]+":"+p for p in sorted(host.PORTS)]
