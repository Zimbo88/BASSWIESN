"""Only the private, reviewed SCM data package is eligible for cold activation."""
from __future__ import annotations

from collections.abc import Mapping
from hashlib import sha256
from pathlib import Path
import re

from .display_resources import ORIGINALS

OLED_NAME = "oled.private.tar"
OLED_SHA = "3145f3e89235ea1159203c2e1683b287ab1e8f7454176223f9a5e6fab0e03e82"
_CORE = frozenset({"control.sh", "rc.installed", "BoseApp.candidate", "splash.candidate"})
# Pin the reviewed outputs as well as the tar. A single altered mount must
# invalidate the readback even if the staged tar itself is still correct.
_AFTER = {
    "CzechStrings.txt": "27ab3c9d1e410c1a2c11155d7d02733d9c913d7ad8284f9ef672e2ad31179649",
    "DanishStrings.txt": "7302125aca3704b1cd9c002a8011ec4c242599fcbb0867a8d8816777ee3df82a",
    "Download-Screen-Chinese.png": "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b",
    "Download-Screen-Dutch.png": "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b",
    "Download-Screen-English.png": "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b",
    "Download-Screen-French.png": "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b",
    "Download-Screen-German.png": "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b",
    "Download-Screen-Italian.png": "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b",
    "Download-Screen-Japanese.png": "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b",
    "Download-Screen-Spanish.png": "0a4884cf2877981f582b325990888910b05a1eedabbcc225fa97628e32516d4b",
    "DutchStrings.txt": "b2ee8fc507609d832b1a00ad1a82ba63bd1aa26fd279fd89fc6d0210e5b36db3",
    "EnglishStrings.txt": "2953873ae077044ed9a065f873b0d9c819a0cc627343e82bf890e8140dc2afcb",
    "FinnishStrings.txt": "542093463dd5eb3e5e938f5cbff5f712c2fc92ea63bbb041af1444cbd46088e8",
    "FrenchStrings.txt": "567ebe0abca9bfb66b4102881ae0a53e20a484e1015b02ed30f7e4c430c53642",
    "GermanStrings.txt": "1cdf785e2c056aac4cfd3b24c9376ecf4c1241a537442347f955f5d96b0dd8c5",
    "GreekStrings.txt": "a673eecdbf325fef61908910349a4a2c3ab064dbd5edfcad5034f4f83210bd93",
    "HungarianStrings.txt": "503e0407d48fc5b81b098215dee3ec433b39b67642d69bf672b7e1cdcdf45628",
    "ItalianStrings.txt": "c5cb46ec5011dfd30c8a64179553700fed9b7e294d89d7880ff36c322a5434ad",
    "JapaneseStrings.txt": "2f5e4ba3b5b2922f70e7871499332afe88852abaf61c64edc5c93461d7deae00",
    "KoreanStrings.txt": "b6e14c16789ebd9609814184eb628772e074dc843368506248e4b4f59b1f18a4",
    "NorwegianStrings.txt": "29dc2fb50a858e7bd8f018b7df913b3d395a8be7573619a81adb2b9e9f57b1de",
    "PolishStrings.txt": "51a8720308298250a708e454687e534e5fced1aa19b16edf9ea1ce0cf8b4189b",
    "PortugueseStrings.txt": "7c15e01f8318689c4a18909dbb8b4034bae110fc621d95f7b0e4553cdb0fc874",
    "RomanianStrings.txt": "c6bdc6aff64d5c35950631ce43a3a6022644d6f947c69ef8daffc3acbd55a110",
    "RussianStrings.txt": "ebaff2cefa42400e66ebf102675f2a947815037f2e2c3b524822509a6cc2345c",
    "SimpChineseStrings.txt": "6940db9b0eb2c409976492eed907a843d27258a972a784d2e25b942792b54662",
    "SlovenianStrings.txt": "4835216f4ff9319a574d00d4e8528b10108455bc6fd731445b6dcd5dcbb6e4d3",
    "SpanishStrings.txt": "2a14f82f4d98127cd94a43efe6644ea54fc5cba55feb8f0a79cc4a3bf13caebb",
    "SwedishStrings.txt": "a51811e3511e3bac6af4718c9f3f5506f110d709f6da02aa72d7d6e959e8bfc5",
    "ThaiStrings.txt": "9b67b00187d9e58af82c463a34767aac04d17671aa668107cbd4f3f594d16bb2",
    "TradChineseStrings.txt": "c25bc34d539c6cffbb1d98a0c23851d8882d5865b2c59f6ed8e84e237d3ff293",
    "TurkishStrings.txt": "5ed97404b36b180b4aad3c5da1545f77e835c64221c686b7f08fdd13f74d4080",
}
_NAMES = " ".join(sorted(ORIGINALS))


def valid_members(hashes: Mapping[str, str]) -> bool:
    names = set(hashes)
    return (
        (names == _CORE or (names == _CORE | {OLED_NAME} and hashes[OLED_NAME] == OLED_SHA))
        and all(isinstance(h, str) and re.fullmatch(r"[a-f0-9]{64}", h) for h in hashes.values())
    )


def require_unmounted() -> str:
    """One pass over mountinfo; do not infer an empty table from a read failure."""
    paths = " ".join("/opt/Bose/" + n for n in sorted(ORIGINALS))
    return (
        f"awk -v paths=' {paths} ' "
        """'index(paths," " $2 " "){bad=1} END{exit (NR==0 || bad)}' /proc/mounts || exit 73\n"""
    )


def _checks() -> str:
    table = "\n".join(f"{n} {ORIGINALS[n]} {_AFTER[n]}" for n in sorted(ORIGINALS))
    source = Path(__file__).with_name("presentation_assets") / "oled.sh.in"
    return (source.read_text(encoding="ascii").replace("@OLED_SHA@", OLED_SHA)
            .replace("@OLED_NAMES@", _NAMES).replace("@OLED_TABLE@", table))


def render_controller(template: str, archive: bytes) -> str:
    if sha256(archive).hexdigest() != OLED_SHA or ORIGINALS.keys() != _AFTER.keys():
        raise ValueError("OLED_ARCHIVE_UNREVIEWED")
    hooks = {
        "DEFINITIONS": _checks(),
        "INTEGRITY": "oled_package || die OLED_ARCHIVE_INVALID",
        "BIND": "oled_bind || die OLED_COLD_BIND_FAILED",
        # A partial mount must not be handed to the app. Follow the
        # controller's existing emergency recovery path only for our binds.
        "RELEASE": (
            'if [ -n "$oled_held" ] && ! oled_release; then\n'
            "  printf 'OLED_UNDO_INCOMPLETE\\n' >&2\n"
            "  /opt/Bose/PlatformReset || :; while :; do sleep 30; done\n fi"
        ),
        "GUARD": "oled_check active || break",
    }
    for key, block in hooks.items():
        anchor = "# OPTIONAL_OLED_" + key
        if template.count(anchor) != 1:
            raise ValueError("OLED_CONTROLLER_TEMPLATE")
        template = template.replace(anchor, block)
    return template


def require_stock() -> str:
    """Verify all 32 live originals before staging a new optional display."""
    return "(\n" + _checks().split("# Cold only", 1)[0] + "oled_check stock\n) || exit 73\n"


def inspect_oled() -> str:
    """Never execute the installed controller as proof of its own assets."""
    return (
        _checks().split("# Cold only", 1)[0]
        + """(
if [ "$base" != none ] && { [ -e "$base/oled.private.tar" ] || [ -L "$base/oled.private.tar" ]; }; then
 BASE=$base
 if ! oled_package; then state=invalid
 elif oled_check active; then state=active
 elif oled_check stock; then state=stock
 else state=invalid; fi
else
 if (
""" + require_unmounted() + """
 ); then state=none; else state=invalid; fi
fi
printf 'oled=%s\\n' "$state"
)
"""
    )
