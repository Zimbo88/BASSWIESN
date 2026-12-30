"""Isolated release/snapshot fixtures and fake Docker; never contact hardware."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from basswiesn.update_helper import candidate_runtime as candidate
from basswiesn.update_helper import artifact_staging, installation_snapshot
from test_update_artifact_staging_300 import OfficialFixture, VERSION
from test_update_host_preflight_300 import enrolled, substitute_child
from test_update_installation_snapshot_300 import context, capture


pytestmark = pytest.mark.unit
JOB = "11223344-1234-4234-8234-123456789abc"
IMAGE = "sha256:" + "b" * 64
CONTAINER = "d" * 64


class DockerFixture:
    def __init__(self):
        self.calls = []
        self.failure = None
        self.removed = False
        self.image = {"Id": IMAGE, "Os": "linux", "Architecture": "arm64",
            "Config": {"User": "basswiesn", "WorkingDir": "/app", "Entrypoint": None,
                "Cmd": ["python", "tools/run_dev.py"], "Labels": {
                    "org.opencontainers.image.version": VERSION,
                    "org.opencontainers.image.source": artifact_staging.REPOSITORY}}}
        self.container = {"Id": CONTAINER, "Image": IMAGE, "RestartCount": 0,
            "Name": "/basswiesn-update-check-" + JOB,
            "Config": {"User": "10001:10001", "Labels": {candidate.LABEL: JOB, candidate.ROLE: "validation"}},
            "State": {"Running": False, "Pid": 0, "OOMKilled": False, "Restarting": False, "StartedAt": "not-started"},
            "HostConfig": {"NetworkMode": "none", "ReadonlyRootfs": True, "Privileged": False, "PortBindings": {}}}
        self.probe = {"ready": True, "version": VERSION, "validation_mode": True,
                      "sqlite_integrity": True, "schema_sha256": "a" * 64, "table_count": 12}
        self.migration = {"schema_sha256": "a" * 64, "table_count": 12, "migrations_sha256": "e" * 64}

    def __call__(self, args, *, seconds):
        self.calls.append(list(args))
        assert 0 < seconds <= 900
        command = args[0]
        if command == self.failure:
            raise candidate.CandidateRejected("COMMAND_FAILED")
        if command == "build":
            return IMAGE.encode()
        if command == "inspect":
            assert args[1:3] in [["--type", "image"], ["--type", "container"]]
            value = self.image if args[2] == "image" else self.container
            assert args[3] in (value["Id"], value.get("Name", "").lstrip("/"))
            return json.dumps([value]).encode()
        if command == "create":
            assert args[args.index("--log-driver")+1] == "json-file"
            assert {args[i+1] for i,arg in enumerate(args) if arg == "--log-opt"} == {"max-size=10m", "max-file=3"}
            assert args[-1] == IMAGE
            assert "--network" in args and args[args.index("--network")+1] == "none"
            assert not any(a in args for a in ("--privileged", "--publish", "-p", "--net=host"))
            assert args[args.index("--user")+1] == "10001:10001"
            env = Path(args[args.index("--env-file")+1]).read_text()
            assert "BASSWIESN_UPDATE_VALIDATION_MODE=1\n" in env
            assert "BASSWIESN_ENABLE_HTTPS=0\n" in env
            assert "fixture-admin-secret" not in str(args)
            return CONTAINER.encode()
        if command == "start":
            self.container["State"].update(Running=True, Pid=123, StartedAt="one-start")
            return CONTAINER.encode()
        if command == "stop":
            self.container["State"].update(Running=False, Pid=0)
            return CONTAINER.encode()
        if command == "exec":
            if args == ["exec", CONTAINER, "python", "-I", "-B", "-c", candidate.MIGRATION_PROBE]:
                return json.dumps(self.migration).encode()
            assert args == ["exec", CONTAINER, "python", "-I", "-B", "-c", candidate.PROBE]
            return json.dumps(self.probe).encode()
        if command == "rm":
            assert args == ["rm", CONTAINER] and not self.container["State"]["Running"]
            self.removed = self.failure != "rm-retained"
            if self.failure == "rm-lost":
                raise candidate.CandidateRejected("COMMAND_TIMEOUT")
            return CONTAINER.encode()
        if command == "ps":
            assert args == ["ps", "--all", "--quiet", "--no-trunc", "--filter", "id=" + CONTAINER]
            return b"" if self.removed else CONTAINER.encode()
        pytest.fail("unexpected Docker action")


@pytest.fixture
def prepared(context, tmp_path):
    policy, backups, restores = context
    staging, candidates = tmp_path / "source-staging", tmp_path / "candidates"
    staging.mkdir(mode=0o700)
    candidates.mkdir(mode=0o700)
    artifact_staging.stage_release(JOB, VERSION, staging_root=str(staging), owner_uid=os.getuid(), fetch=OfficialFixture())
    docker = DockerFixture()
    runtime = candidate.CandidateRuntime(root=str(candidates), staging_root=str(staging),
        restore_root=str(restores), owner_uid=os.getuid(), run=docker)
    return runtime, docker, context


def validate(prepared, **kwargs):
    runtime, docker, context = prepared
    runtime.build(JOB, VERSION)
    receipt = capture(context)
    return runtime.validate(context[0], receipt, VERSION, assert_stopped=lambda _: True,
        backup_root=str(context[1]), environment=["BASSWIESN_TEST_CREDENTIAL=fixture-admin-secret"], **kwargs)


def assert_removed(docker):
    assert docker.calls[-2:] == [
        ["rm", CONTAINER], ["ps", "--all", "--quiet", "--no-trunc", "--filter", "id=" + CONTAINER]
    ]
    assert docker.removed


def test_verified_source_build_isolated_copy_start_health_schema_and_cleanup(prepared):
    runtime, docker, context = prepared
    before = (Path(context[0].root) / "data/app.db").read_bytes()
    result = validate(prepared)
    assert result["state"] == "CANDIDATE_VALIDATED" and not result["production_changed"]
    assert result["version"] == VERSION and result["schema_sha256"] == "a" * 64
    assert result["migrations_sha256"] == "e" * 64
    assert (Path(context[0].root) / "data/app.db").read_bytes() == before
    assert not docker.container["State"]["Running"]
    assert_removed(docker)
    assert "fixture-admin-secret" not in json.dumps(result)
    assert (Path(runtime.root) / JOB / "validated.json").exists()
    assert (Path(runtime.root) / JOB / "candidate.env").stat().st_mode & 0o777 == 0o600
    for args in docker.calls:
        assert context[0].container_id not in args
        if args[0] == "create":
            assert not any(context[0].root in a for a in args)


def test_build_reservation_refuses_second_attempt(prepared):
    runtime, docker, _ = prepared
    runtime.build(JOB, VERSION)
    previous = len(docker.calls)
    with pytest.raises(candidate.CandidateRejected, match="^CANDIDATE_EXISTS$"):
        runtime.build(JOB, VERSION)
    assert len(docker.calls) == previous


def test_modified_source_rejected_before_any_build(prepared):
    runtime, docker, _ = prepared
    (Path(runtime.staging_root) / JOB / "source/Dockerfile").write_text("modified source")
    with pytest.raises(artifact_staging.StagingRejected):
        runtime.build(JOB, VERSION)
    assert docker.calls == []


@pytest.mark.parametrize("key,value", [("User", "root"), ("Entrypoint", ["sh"]),
    ("Cmd", ["sh", "-c", "bad"]), ("WorkingDir", "/")])
def test_candidate_image_runtime_contract_is_checked(prepared, key, value):
    runtime, docker, _ = prepared
    docker.image["Config"][key] = value
    with pytest.raises(candidate.CandidateRejected, match="^IMAGE_INVALID$"):
        runtime.build(JOB, VERSION)
    assert not any(a[0] == "create" for a in docker.calls)


@pytest.mark.parametrize("key,value", [("ready", False), ("version", "2.0.0"), ("validation_mode", False),
    ("sqlite_integrity", False), ("table_count", 0), ("table_count", True), ("schema_sha256", "bad")])
def test_false_health_schema_or_version_never_passes_and_stops_candidate(prepared, key, value):
    runtime, docker, _ = prepared
    docker.probe[key] = value
    with pytest.raises(ValueError):
        validate(prepared)
    assert_removed(docker)
    assert not (Path(runtime.root) / JOB / "validated.json").exists()


@pytest.mark.parametrize("key,value", [
    ("schema_sha256", "b" * 64), ("table_count", 11), ("table_count", True),
    ("migrations_sha256", None), ("unexpected_field", "never-export"),
])
def test_isolated_migration_evidence_must_match_readiness(prepared, key, value):
    runtime, docker, _ = prepared
    docker.migration[key] = value
    with pytest.raises(ValueError):
        validate(prepared)
    assert_removed(docker)
    assert not (Path(runtime.root) / JOB / "validated.json").exists()


@pytest.mark.parametrize("optimization", [0, 2])
def test_migration_probe_reads_real_columns_and_completion_markers_without_modifying_them(
    optimization, capsys, monkeypatch,
):
    from sqlalchemy import text
    from basswiesn.app import db

    monkeypatch.setattr(sys, "path", list(sys.path))
    code = compile(candidate.MIGRATION_PROBE, "<migration-probe>", "exec", optimize=optimization)

    def evidence():
        exec(code, {})
        return candidate.migration_evidence(json.loads(capsys.readouterr().out))

    before = evidence()
    with db.engine.begin() as conn:
        conn.execute(text("UPDATE schema_migrations SET description='PRIVATE FIXTURE'"))
    assert evidence() == before
    with db.engine.begin() as conn:
        conn.execute(text("DELETE FROM schema_migrations WHERE version='2.0.0-write-ledger'"))
    after = evidence()
    assert after["migrations_sha256"] != before["migrations_sha256"]
    assert after["schema_sha256"] == before["schema_sha256"]
    with db.engine.begin() as conn:
        conn.execute(text("ALTER TABLE schema_migrations RENAME COLUMN description TO missing"))
    with pytest.raises(SystemExit) as rejected:
        evidence()
    assert rejected.value.code == 2 and not capsys.readouterr().out


def test_candidate_crash_cannot_look_ready(prepared):
    runtime, docker, _ = prepared
    real = docker.__call__
    def run(args, **kwargs):
        result = real(args, **kwargs)
        if args[0] == "exec":
            docker.container["State"].update(Running=False, Pid=0)
        return result
    runtime.run = run
    with pytest.raises(candidate.CandidateRejected, match="^CANDIDATE_UNHEALTHY$"):
        validate(prepared)
    assert_removed(docker)


@pytest.mark.parametrize("late_at", [None, "initial", "current", "readiness", "migration", "final"])
def test_candidate_probe_has_one_deadline_but_cleanup_keeps_its_budget(prepared, monkeypatch, late_at):
    runtime, docker, _ = prepared
    now = 0.0
    calls = []
    started = False
    steps = ["initial", "current", "readiness", "migration", "final"]
    monkeypatch.setattr(candidate, "time", SimpleNamespace(monotonic=lambda: now))

    def run(args, *, seconds):
        nonlocal now, started
        reply = docker(args, seconds=seconds)
        if started:
            calls.append((args[0], seconds))
            if len(calls) <= len(steps) and steps[len(calls) - 1] == late_at:
                # The command returned a valid reply, but its caller resumed
                # only at the deadline. It must not issue another probe.
                now = 1.0
            else:
                now += 0.125
        elif args[0] == "start":
            started = True
        return reply

    runtime.run = run
    if late_at is None:
        assert validate(prepared, seconds=1)["state"] == "CANDIDATE_VALIDATED"
    else:
        with pytest.raises(candidate.CandidateRejected, match="^CANDIDATE_UNHEALTHY$"):
            validate(prepared, seconds=1)
        assert not (Path(runtime.root) / JOB / "validated.json").exists()
    count = len(steps) if late_at is None else steps.index(late_at) + 1
    assert calls[:-5] == [
        ("inspect", 1), ("inspect", 0.875), ("exec", 0.75), ("exec", 0.625), ("inspect", 0.5)
    ][:count]
    assert calls[-5:] == [("inspect", 10), ("stop", 15), ("inspect", 10), ("rm", 10), ("ps", 10)]
    assert not docker.container["State"]["Running"]


@pytest.mark.parametrize("delay", [0.25, 0.75])
def test_readiness_retry_uses_only_remaining_candidate_budget(prepared, monkeypatch, delay):
    runtime, docker, _ = prepared
    now = 0.0
    attempts = []

    def advance(seconds):
        nonlocal now
        now += seconds

    def run(args, *, seconds):
        reply = docker(args, seconds=seconds)
        if args[-1] == candidate.PROBE:
            attempts.append(seconds)
            if len(attempts) == 1:
                advance(delay)
                raise candidate.CandidateRejected("COMMAND_TIMEOUT")
        return reply

    monkeypatch.setattr(candidate, "time", SimpleNamespace(monotonic=lambda: now, sleep=advance))
    runtime.run = run
    if delay == 0.25:
        assert validate(prepared, seconds=1)["state"] == "CANDIDATE_VALIDATED"
        assert attempts == [1, 0.25]  # 250 ms lost reply + 500 ms retry delay
    else:
        with pytest.raises(candidate.CandidateRejected, match="^CANDIDATE_UNHEALTHY$"):
            validate(prepared, seconds=1)
        assert attempts == [1] and now == 1
        assert not (Path(runtime.root) / JOB / "validated.json").exists()
    assert docker.calls.count(["start", CONTAINER]) == 1
    assert_removed(docker)


@pytest.mark.parametrize("changed", ["restart-before-first-inspect", "missing-pid", "pid-after-first-inspect"])
def test_fresh_candidate_must_have_one_known_process_for_entire_probe(prepared, changed):
    runtime, docker, _ = prepared
    started = False

    def run(args, **kwargs):
        nonlocal started
        result = docker(args, **kwargs)
        if args[0] == "start":
            started = True
            if changed == "restart-before-first-inspect":
                docker.container["RestartCount"] = 1
            if changed == "missing-pid":
                docker.container["State"].pop("Pid")
        elif started and args[0] == "inspect" and changed == "pid-after-first-inspect":
            docker.container["State"]["Pid"] = 456
            started = False
        return result

    runtime.run = run
    with pytest.raises(candidate.CandidateRejected, match="^CANDIDATE_UNHEALTHY$"):
        validate(prepared)
    assert_removed(docker)
    assert not (Path(runtime.root) / JOB / "validated.json").exists()


@pytest.mark.parametrize("failure", ["rm-lost", "rm-retained", "rm", "ps"])
def test_validation_cleanup_needs_verified_absence_without_replaying_rm(prepared, failure):
    runtime, docker, _ = prepared
    docker.failure = failure
    if failure == "rm-lost":
        assert validate(prepared)["state"] == "CANDIDATE_VALIDATED"
        assert_removed(docker)
    else:
        with pytest.raises(candidate.CandidateRejected) as exc:
            validate(prepared)
        assert exc.value.cleanup_unverified
        assert not (Path(runtime.root) / JOB / "validated.json").exists()
    assert docker.calls.count(["rm", CONTAINER]) == 1


def test_cleanup_failure_does_not_write_success(prepared):
    runtime, docker, _ = prepared
    docker.failure = "stop"
    with pytest.raises(candidate.CandidateRejected):
        validate(prepared)
    assert not (Path(runtime.root) / JOB / "validated.json").exists()
    assert not any(a[0] == "rm" for a in docker.calls)


def test_wrong_container_label_never_authorizes_stop_or_remove(prepared):
    _, docker, _ = prepared
    docker.container["Config"]["Labels"][candidate.LABEL] = "different-owner"
    with pytest.raises(candidate.CandidateRejected, match="^CONTAINER_INVALID$"):
        validate(prepared)
    assert not any(a[0] in {"start", "stop", "rm"} for a in docker.calls)


@pytest.mark.parametrize("reply", ["timeout", "not-a-container-id", "non-ascii"])
def test_uncertain_create_recovers_only_exact_owned_container(prepared, reply):
    runtime, docker, _ = prepared
    real = docker.__call__
    def run(args, **kwargs):
        result = real(args, **kwargs)
        if args[0] == "create":
            if reply == "timeout":
                raise candidate.CandidateRejected("COMMAND_TIMEOUT")
            return b"\xff" if reply == "non-ascii" else reply.encode()
        return result
    runtime.run = run
    with pytest.raises(candidate.CandidateRejected):
        validate(prepared)
    assert_removed(docker)
    assert not any(a[0] == "start" for a in docker.calls)
    assert not (Path(runtime.root) / JOB / "validated.json").exists()


@pytest.mark.parametrize("different", ["label", "image", "name", "unavailable"])
def test_uncertain_create_never_removes_unproven_target(prepared, different):
    runtime, docker, _ = prepared
    real = docker.__call__
    def run(args, **kwargs):
        if args[0] == "inspect" and args[-1] == "basswiesn-update-check-" + JOB:
            if different == "unavailable":
                raise candidate.CandidateRejected("COMMAND_FAILED")
            value = deepcopy(docker.container)
            if different == "label":
                value["Config"]["Labels"][candidate.LABEL] = "other"
                docker.container = value
            elif different == "image":
                value["Image"] = "sha256:" + "f" * 64
                docker.container = value
            else:
                value["Name"] = "/unrelated-container"
            return json.dumps([value]).encode()
        result = real(args, **kwargs)
        if args[0] == "create":
            raise candidate.CandidateRejected("COMMAND_TIMEOUT")
        return result
    runtime.run = run
    with pytest.raises(candidate.CandidateRejected, match="^CLEANUP_FAILED$"):
        validate(prepared)
    assert not any(a[0] in {"start", "stop", "rm"} for a in docker.calls)
    assert not (Path(runtime.root) / JOB / "validated.json").exists()


@pytest.mark.parametrize("value", [None, ["BROKEN"], ["X=1", "X=2"], ["BASSWIESN_X=line\nsecond"],
    ["BASSWIESN_X=a\x00b"], ["=value"], [True], ["x=" + "s" * 16384]])
def test_environment_refuses_ambiguous_secret_boundaries(value):
    with pytest.raises(candidate.CandidateRejected, match="^ENVIRONMENT_INVALID$"):
        candidate.environment_bytes(value)


def test_env_does_not_inherit_code_injection_and_does_not_evaluate_shell():
    result = candidate.environment_bytes(["PYTHONPATH=/unsafe", "LD_PRELOAD=/unsafe", "PATH=/unsafe",
        "BASSWIESN_X=$(not-executed)", "BASSWIESN_UPDATE_VALIDATION_MODE=0", "PROTECTED_DEVICE_IDS=EXAMPLE"])
    assert b"unsafe" not in result
    assert b"BASSWIESN_X=$(not-executed)\n" in result
    assert b"BASSWIESN_UPDATE_VALIDATION_MODE=1\n" in result
    assert b"PROTECTED_DEVICE_IDS=EXAMPLE\n" in result


@pytest.mark.parametrize("mode", ["ok", "error", "timeout", "late-exit", "overflow"])
def test_bounded_real_command_child_no_host_context_or_output_leak(monkeypatch, tmp_path, mode):
    monkeypatch.setattr(candidate.local_docker, "_trusted_tools", lambda: None)
    monkeypatch.setattr(candidate.local_docker, "CLIENT_CONFIG", str(tmp_path))
    seen = []
    code = {"ok": "print('approved-result')", "error": "raise RuntimeError('secret-fixture')",
        "late-exit": "import os,time;os.close(1);time.sleep(5)",
        "timeout": "import time;time.sleep(5)", "overflow": "print('x' * (2*1024*1024+1))"}[mode]
    substitute_child(monkeypatch, code, seen)
    if mode == "ok":
        assert candidate._command(["start", CONTAINER], seconds=1) == b"approved-result\n"
    else:
        with pytest.raises(candidate.CandidateRejected) as error:
            candidate._command(["start", CONTAINER], seconds=0.2)
        assert "secret-fixture" not in str(error.value)
        if mode in {"late-exit", "timeout"}:
            assert error.value.code == "COMMAND_TIMEOUT"
    args, options = seen[0]
    assert args[:4] == ["/usr/bin/docker", "--host", "unix:///run/docker.sock", "--config"]
    assert str(Path(args[4]).parent) == str(tmp_path)
    assert not Path(args[4]).exists()
    assert not list(tmp_path.glob("command-*"))
    assert options["env"] == {"PATH": "/usr/bin:/bin", "LC_ALL": "C"}
    assert options["stderr"] is subprocess.DEVNULL and not options.get("shell")


@pytest.mark.parametrize("title", ["basswiesn WebGUI", "basswiesn Cloud Emulator", "basswiesn Diagnostics"])
def test_validation_boot_never_starts_background_or_event_tasks(monkeypatch, tmp_path, title):
    from basswiesn.app import main
    from basswiesn.app.routers import system_api
    from basswiesn.app.config import get_settings
    from basswiesn.app.services.research_runtime import ResearchRuntime
    from basswiesn.app.services import runtime_health
    settings = get_settings().model_copy(update={"update_validation_mode": True, "data_dir": tmp_path})
    monkeypatch.setattr(main, "get_settings", lambda: settings)
    monkeypatch.setattr(system_api, "get_settings", lambda: settings)
    monkeypatch.setattr(runtime_health, "get_settings", lambda: settings)
    def unexpected(*args, **kwargs):
        pytest.fail("validation startup must not start hardware/background work")
    monkeypatch.setattr(main, "start_owned_task", unexpected)
    monkeypatch.setattr(ResearchRuntime, "start", unexpected)
    monkeypatch.setattr(ResearchRuntime, "enable_event_tasks", unexpected)
    app = FastAPI(title=title, lifespan=main.lifespan)
    app.state.database_schema_prepared = True
    app.add_api_route("/api/readiness", system_api.readiness)
    with TestClient(app) as client:
        response = client.get("/api/readiness")
        assert response.status_code == 200
        assert response.json()["update_validation_mode"] is True
