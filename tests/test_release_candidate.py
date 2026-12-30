import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from basswiesn import __release_stage__, __version__
from basswiesn.app.main import create_web_app


pytestmark = [pytest.mark.unit, pytest.mark.release]


def test_release_candidate_version_is_consistent_across_read_only_status_api():
    with TestClient(create_web_app()) as client:
        health = client.get("/api/health").json()
        version = client.get("/api/version").json()
        readiness = client.get("/api/readiness").json()

    assert __version__ == "6.0.0"
    assert __release_stage__ == "stable"
    assert health["version"] == __version__
    assert version["version"] == __version__
    assert version["build_type"] == "Stable Release"
    assert not version.get("published_at")
    assert readiness["version"] == __version__


def test_release_packaging_uses_single_source_version_and_excludes_local_env():
    script = Path("tools/package_release.sh").read_text(encoding="utf-8")
    dockerignore = Path(".dockerignore").read_text(encoding="utf-8")

    assert 'from basswiesn import __version__' in script
    assert 'ARCHIVE="$STAGE_ROOT/basswiesn-docker-release-${VERSION}.tar.gz"' in script
    assert 'cp -n "$ARCHIVE" "$DIST/$(basename "$ARCHIVE")"' in script
    assert 'rm -f "$ARCHIVE" "$DIST/' not in script
    assert "!.env.example" in dockerignore
    assert ".env\n" in dockerignore


def test_container_includes_public_feature_documentation():
    dockerfile = Path("Dockerfile").read_text(encoding="utf-8")
    assert "COPY FEATURES.md RELEASE_CHECKLIST.md ./" in dockerfile


def test_release_docs_expose_portable_runtime_protected_device_contract():
    checklist = Path("RELEASE_CHECKLIST.md").read_text(encoding="utf-8")
    env_example = Path(".env.example").read_text(encoding="utf-8")
    config_source = Path("basswiesn/app/config.py").read_text(encoding="utf-8")

    assert "basswiesn-docker-release-1.5.0.tar.gz" not in checklist
    assert f"basswiesn-docker-release-{__version__}.tar.gz" in checklist
    assert "Do not push, tag or create a GitHub release" in checklist
    assert "while a critical gate is failed or\nunverified" in checklist
    assert "PROTECTED_DEVICE_IPS=" in env_example
    assert "PROTECTED_DEVICE_IDS=" in env_example
    assert "installation-specific radio identities" in config_source
    assert "192.168.50.25" not in env_example
    assert "CCDDEEFF0011" not in env_example
    assert "192.168.50.25" not in config_source
    assert "CCDDEEFF0011" not in config_source


def test_release_candidate_manifest_contract_is_versioned():
    manifest = Path("dist/manifest.json")
    archive = Path(f"dist/basswiesn-docker-release-{__version__}.tar.gz")
    if not archive.exists() or not manifest.exists():
        pytest.skip("release artifact is created after the software test gate")
    payload = json.loads(manifest.read_text(encoding="utf-8"))
    assert payload["version"] == __version__


def test_current_setup_guide_discloses_presentation_prerequisites():
    guide = Path("SETUP_READ_HERE.md").read_text(encoding="utf-8")
    assert f"BASSWIESN {__version__}" in guide
    assert "Normal" in guide and "With patches" in guide
    for mode in ("No patches", "Choose patches", "Restore original"):
        assert f"**{mode}**" in guide
    assert "pinned root SSH" in guide
    assert "display and boot-lettering" in guide
    assert "firmware-change acknowledgement" in guide
    assert "An adopted pre-existing patch remains installed" in guide
    assert "not protected by a login" in guide
    assert "SSH remains a separate expert path" not in guide
    assert "- firmware flashing or patching;" not in guide


@pytest.mark.parametrize('stage,expected', [
    ('stable', 'Stable Release'), ('candidate', 'Release Candidate'),
    ('unknown', 'Release Candidate'),
])
def test_release_channel_does_not_invent_publication_metadata(monkeypatch, stage, expected):
    from basswiesn.app.routers import system_api

    monkeypatch.setattr(system_api, '__release_stage__', stage)
    monkeypatch.setattr(system_api, 'publication_info', lambda db, version: {})
    with TestClient(create_web_app()) as client:
        response = client.get('/api/version').json()
    assert response['build_type'] == expected
    assert not response.get('published_at')


def test_stable_quick_install_matches_versioned_archive():
    readme = Path('README.md').read_text()
    install_block = readme.split('## Quick Install', 1)[1].split('## Installation', 1)[0]
    assert f'release=https://github.com/Zimbo88/BASSWIESN/releases/download/v{__version__}' in install_block
    assert f'archive=basswiesn-docker-release-{__version__}.tar.gz' in install_block
    assert '$release/$archive' in install_block and '$release/SHA256SUMS' in install_block
    assert './install.sh --no-updater' in install_block
    assert 'sha256sum -c SHA256SUMS' in install_block
    assert '3.0.2' not in install_block
    path = f'docs/releases/{__version__}/RELEASE_NOTES_{__version__}.md'
    assert path in readme
    assert path in Path('tools/package_release.sh').read_text()
    notes = Path(path).read_text()
    assert f'BASSWIESN {__version__}' in notes
    assert f'basswiesn-docker-release-{__version__}.tar.gz' in notes
    assert 'sha256sum -c SHA256SUMS' in notes
    assert 'LAB' in notes and 'Known limitations' in notes
