"""Verify the GitHub entry points without downloading or installing anything."""

from pathlib import Path
import re
import subprocess

import pytest

from basswiesn import __version__
from basswiesn.app.services.system_settings import WEB_LANGUAGES
from tools.check_package_links import LINK, prose

pytestmark = [pytest.mark.unit, pytest.mark.release]

ROOT = Path(__file__).resolve().parents[1]
GUIDES = ROOT / "docs" / "readme"
FLAGS = re.compile(r"\[([🇦-🇿]{2}) ([^\]\n]+)\]\(docs/readme/([a-zA-Z-]+)\.md\)")
SHELL = re.compile(r"^```bash\n(.*?)^```$", re.MULTILINE | re.DOTALL)


def _main() -> str:
    return (ROOT / "README.md").read_text(encoding="utf-8")


def _install_block() -> str:
    section = _main().split("## Quick Install\n", 1)[1].split("\n## ", 1)[0]
    block, = SHELL.findall(section)
    return block


def test_flag_navigation_matches_the_actual_interface_catalogue() -> None:
    main = _main()
    routes = FLAGS.findall(main.split("## Languages\n", 1)[1].split("\n## ", 1)[0])
    labels = {row["code"]: row["label"] for row in WEB_LANGUAGES}
    assert len(routes) == len(labels) == len({flag for flag, _, _ in routes})
    assert {code for _, _, code in routes} == labels.keys() == {p.stem for p in GUIDES.glob("*.md")}
    introductions = set()
    for flag, name, code in routes:
        assert labels[code] in name, code
        text = (GUIDES / f"{code}.md").read_text(encoding="utf-8")
        assert text.startswith(f"# BASSWIESN {__version__} · {flag} {name}\n"), code
        introductions.add(text.split("\n\n")[2])
    assert len(introductions) == len(routes)


def test_quick_install_checks_the_release_before_unpacking() -> None:
    commands = _install_block()
    # Parse only: never execute README commands, even on a developer machine.
    subprocess.run(["bash", "--noprofile", "--norc", "-n"], input=commands, text=True, check=True)
    assert f"release=https://github.com/Zimbo88/BASSWIESN/releases/download/v{__version__}\n" in commands
    assert f"archive=basswiesn-docker-release-{__version__}.tar.gz\n" in commands
    ordered = (
        "set -eu", f'mkdir "$HOME/basswiesn-{__version__}"', f'cd "$HOME/basswiesn-{__version__}"',
        '"$release/$archive"', '"$release/SHA256SUMS"', "sha256sum -c SHA256SUMS",
        'tar -xzf "$archive"', "cd basswiesn-release", "./install.sh --no-updater",
    )
    offsets = [commands.index(step) for step in ordered]
    assert offsets == sorted(offsets)


@pytest.mark.parametrize("code", [row["code"] for row in WEB_LANGUAGES])
def test_local_guide_has_working_navigation_and_same_safe_installer(code: str) -> None:
    page = GUIDES / f"{code}.md"
    text = page.read_text(encoding="utf-8")
    assert SHELL.findall(text) == [_install_block()]
    assert text.count("```") == 2 and "�" not in text
    visible = prose(text)
    assert not re.search(r"^\s*\|", visible, re.MULTILINE)  # No wide navigation tables on phones.
    assert all(term in visible for term in ("1328", "27.0.6.46330.5043500", "Easy", "Standard", "Multiroom"))
    assert any("LAB" in line and "AirPlay 2" in line for line in visible.splitlines())
    links = {item[1] for item in LINK.finditer(visible)}
    assert {
        "../../README.md#languages", "../../SETUP_READ_HERE.md#updating-an-existing-installation",
        "../DLNA_GUIDE.md", "../airplay-timed-runtime.md", "../../LICENSE",
        f"https://github.com/Zimbo88/BASSWIESN/releases/tag/v{__version__}",
    } <= links
    for target in links:
        if target.startswith("https://"):
            continue
        path, _, anchor = target.partition("#")
        destination = (page.parent / path).resolve()
        assert destination.is_relative_to(ROOT) and destination.is_file(), target
        if anchor:
            headings = re.findall(r"^## (.+)$", destination.read_text(encoding="utf-8"), re.MULTILINE)
            assert anchor in {heading.lower().replace(" ", "-") for heading in headings}, target
