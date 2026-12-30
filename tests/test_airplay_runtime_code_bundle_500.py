from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from basswiesn.app.services.airplay_bridge.runtime_code_bundle import (
    DEFAULT_TIMED_RUNTIME_CODE_FILES,
    RuntimeCodeBundleError,
    build_runtime_code_manifest,
    load_and_verify_runtime_code_manifest,
    write_runtime_code_manifest,
)


def _sources(root: Path, names: tuple[str, ...] = ("sidecar/a.py", "sidecar/b.py")) -> None:
    for index, name in enumerate(names):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"VALUE = {index}\n", encoding="utf-8")
        path.chmod(0o644)


def _manifest(root: Path, allowlist: tuple[str, ...]) -> Path:
    manifest = build_runtime_code_manifest(root, allowlist=allowlist)
    path = root / "runtime-code-manifest.json"
    write_runtime_code_manifest(path, manifest)
    return path


def test_manifest_is_deterministic_and_allowlist_order_independent(tmp_path: Path) -> None:
    allowlist = ("sidecar/a.py", "sidecar/b.py")
    _sources(tmp_path, allowlist)

    first = build_runtime_code_manifest(tmp_path, allowlist=allowlist)
    second = build_runtime_code_manifest(tmp_path, allowlist=tuple(reversed(allowlist)))

    assert first == second
    assert first.canonical_bytes() == second.canonical_bytes()
    assert first.document_sha256 == second.document_sha256
    assert tuple(item.path for item in first.files) == tuple(sorted(allowlist))


def test_image_context_stages_only_allowlisted_code_and_never_overwrites(tmp_path: Path) -> None:
    from tools.stage_timed_airplay_image import stage_image_context

    source = tmp_path / "source"
    _sources(source, DEFAULT_TIMED_RUNTIME_CODE_FILES)
    dockerfile = source / "modules/airplay-bridge/Dockerfile.timed"
    dockerfile.parent.mkdir(parents=True)
    dockerfile.write_text("FROM scratch\n", encoding="utf-8")
    (source / "private-profile.json").write_text("{}", encoding="utf-8")
    destination = tmp_path / "context"

    manifest = stage_image_context(source, destination)
    assert {item.name for item in destination.iterdir()} == {
        "python", "Dockerfile", "timed-python-code-manifest.json",
    }
    assert load_and_verify_runtime_code_manifest(
        destination / "python",
        destination / "timed-python-code-manifest.json",
        expected_document_sha256=manifest.document_sha256,
    ) == manifest
    with pytest.raises(FileExistsError):
        stage_image_context(source, destination)


def test_verifier_rejects_source_drift(tmp_path: Path) -> None:
    allowlist = ("sidecar/a.py", "sidecar/b.py")
    _sources(tmp_path, allowlist)
    path = _manifest(tmp_path, allowlist)
    expected = build_runtime_code_manifest(tmp_path, allowlist=allowlist)
    (tmp_path / "sidecar/a.py").write_text("VALUE = 'changed'\n", encoding="utf-8")

    with pytest.raises(RuntimeCodeBundleError, match="source bundle changed"):
        load_and_verify_runtime_code_manifest(
            tmp_path,
            path,
            allowlist=allowlist,
            expected_document_sha256=expected.document_sha256,
        )


def test_verifier_rejects_missing_allowlisted_file(tmp_path: Path) -> None:
    allowlist = ("sidecar/a.py", "sidecar/b.py")
    _sources(tmp_path, allowlist)
    path = _manifest(tmp_path, allowlist)
    (tmp_path / "sidecar/b.py").unlink()

    with pytest.raises(RuntimeCodeBundleError, match="missing"):
        load_and_verify_runtime_code_manifest(tmp_path, path, allowlist=allowlist)


def test_verifier_rejects_extra_manifest_entry(tmp_path: Path) -> None:
    complete = ("sidecar/a.py", "sidecar/b.py", "sidecar/extra.py")
    expected = complete[:2]
    _sources(tmp_path, complete)
    path = _manifest(tmp_path, complete)

    with pytest.raises(RuntimeCodeBundleError, match="file set changed"):
        load_and_verify_runtime_code_manifest(tmp_path, path, allowlist=expected)


def test_builder_rejects_symlink_source(tmp_path: Path) -> None:
    outside = tmp_path / "outside.py"
    outside.write_text("VALUE = 1\n", encoding="utf-8")
    outside.chmod(0o644)
    source = tmp_path / "sidecar/source.py"
    source.parent.mkdir()
    source.symlink_to(outside)

    with pytest.raises(RuntimeCodeBundleError, match="permissions are unsafe"):
        build_runtime_code_manifest(tmp_path, allowlist=("sidecar/source.py",))


@pytest.mark.parametrize(
    "allowlist",
    [
        ("../outside.py",),
        ("/absolute.py",),
        ("sidecar/./a.py",),
        ("sidecar\\a.py",),
        ("sidecar/a.py", "sidecar/a.py"),
    ],
)
def test_builder_rejects_traversal_noncanonical_and_duplicates(
    tmp_path: Path,
    allowlist: tuple[str, ...],
) -> None:
    _sources(tmp_path, ("sidecar/a.py",))

    with pytest.raises(RuntimeCodeBundleError, match="allowlist path"):
        build_runtime_code_manifest(tmp_path, allowlist=allowlist)


def test_builder_rejects_world_writable_source(tmp_path: Path) -> None:
    allowlist = ("sidecar/a.py",)
    _sources(tmp_path, allowlist)
    (tmp_path / "sidecar/a.py").chmod(0o666)

    with pytest.raises(RuntimeCodeBundleError, match="permissions are unsafe"):
        build_runtime_code_manifest(tmp_path, allowlist=allowlist)


def test_runtime_owner_mode_rejects_group_writable_source(tmp_path: Path) -> None:
    allowlist = ("sidecar/a.py",)
    _sources(tmp_path, allowlist)
    (tmp_path / "sidecar/a.py").chmod(0o664)

    with pytest.raises(RuntimeCodeBundleError, match="permissions are unsafe"):
        build_runtime_code_manifest(
            tmp_path,
            allowlist=allowlist,
            required_owner_uid=os.geteuid(),
        )


def test_verifier_rejects_noncanonical_or_wrong_document_hash(tmp_path: Path) -> None:
    allowlist = ("sidecar/a.py", "sidecar/b.py")
    _sources(tmp_path, allowlist)
    path = _manifest(tmp_path, allowlist)
    value = json.loads(path.read_text(encoding="utf-8"))
    path.unlink()
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")
    path.chmod(0o644)

    with pytest.raises(RuntimeCodeBundleError, match="hash mismatch"):
        load_and_verify_runtime_code_manifest(
            tmp_path,
            path,
            allowlist=allowlist,
            expected_document_sha256="0" * 64,
        )
    with pytest.raises(RuntimeCodeBundleError, match="not canonical"):
        load_and_verify_runtime_code_manifest(tmp_path, path, allowlist=allowlist)


def test_default_closure_imports_under_python_s_and_cli_verifies(
    tmp_path: Path,
) -> None:
    project = Path(__file__).resolve().parents[1]
    context = tmp_path / "context"
    stage = context / "python"

    def run(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-E", "-B", "-S", *args],
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=15,
        )

    staged = run(project, "-m", "tools.stage_timed_airplay_image", "--output", str(context))
    assert staged.returncode == 0, staged.stdout + staged.stderr
    manifest_path = tmp_path / "independent-manifest.json"
    manifest_tool = "tools.build_timed_airplay_code_manifest"
    build = run(
        project, "-m", manifest_tool, "build", "--root", str(stage), "--output", str(manifest_path)
    )
    assert build.returncode == 0, build.stdout + build.stderr
    document_digest = json.loads(build.stdout)["document_sha256"]
    assert document_digest == json.loads(staged.stdout)["code_manifest_sha256"]
    assert manifest_path.read_bytes() == (context / "timed-python-code-manifest.json").read_bytes()
    verify = run(
        project, "-m", manifest_tool, "verify", "--root", str(stage),
        "--manifest", str(manifest_path), "--expected-sha256", document_digest,
    )
    assert verify.returncode == 0, verify.stdout + verify.stderr

    assert json.loads(verify.stdout)["status"] == "VERIFIED"

    # The runner redacts import errors as well as invalid bundles. Check its
    # dependencies independently using only the actual staged sidecar tree.
    imported = run(
        stage, "-c",
        "from basswiesn.app.services.airplay_bridge import "
        "timed_lab_control, timed_provider, timed_provider_runtime, "
        "timed_runtime_bundle, timed_runtime_supervisor",
    )
    assert imported.returncode == 0, imported.stdout + imported.stderr
    rejected = run(
        stage, "-m", "tools.run_timed_airplay_runtime", "verify",
        "--bundle", str(tmp_path / "absent.json"),
    )
    assert rejected.returncode == 1, rejected.stdout + rejected.stderr
    assert json.loads(rejected.stdout) == {
        "status": "FAILED",
        "error": "TIMED_RUNTIME_REJECTED",
        "hardware_validation": "NOT_RUN",
        "radio_writes": 0,
    }


def test_module_import_does_not_perform_runtime_io(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("runtime I/O attempted during manifest import")

    monkeypatch.setattr("socket.socket", forbidden)
    monkeypatch.setattr("subprocess.Popen", forbidden)
    module = importlib.import_module(
        "basswiesn.app.services.airplay_bridge.runtime_code_bundle"
    )
    importlib.reload(module)
