"""Use synthetic records only: no firmware files in tests or distribution."""
import io
import tarfile

import pytest

from basswiesn.app.services.setup_rebuild import display_resources as oled
from tools.prepare_display_resources import archive

pytestmark = pytest.mark.unit


def _fixture() -> bytes:
    return b"".join(str(index).encode() + b" " + b"-" * 200 + b"\0" for index in range(1, 157))


def test_24_catalogues_leave_all_unrelated_records_untouched() -> None:
    names = [name for name in oled.ORIGINALS if name.endswith("Strings.txt")]
    assert len(names) == 24
    assert len(oled.ORIGINALS) == 32
    assert all(n.endswith("Strings.txt") or n.startswith("Download-Screen-") for n in oled.ORIGINALS)
    sample = _fixture()
    before = oled._records(sample)
    for name in names:
        result = oled._records(oled._catalogue(sample, oled.labels(name)))
        assert [i for i in result if result[i] != before[i]] == [
             1, 2, 11, 29, 30, 42, 69, 96, 97, 109, 110, 129, 131, 132, 138,
        ]
        assert b"BASSWIESN" in result[42]
        assert all(b"soundtouch" not in entry.lower() for entry in result.values())


@pytest.mark.parametrize("index,value", [(57, "changed"), (42, "a\0b"), (42, "%s"), (42, "a" * 201)])
def test_refuse_new_scope_and_invalid_prompts(index: int, value: str) -> None:
    with pytest.raises(ValueError):
        oled._catalogue(_fixture(), {**oled.labels("de"), index: value})


def test_no_fallback_or_repair_of_unknown_data() -> None:
    with pytest.raises(ValueError):
        oled.labels("unreviewed")
    for broken in [_fixture()[:-1], _fixture() + b"42 duplicate\0", b"42 text\0"]:
        with pytest.raises(ValueError):
            oled._records(broken)
    with pytest.raises(ValueError, match="SCREEN_UNKNOWN"):
        oled.candidates({}, b"not a screen")
    with pytest.raises(ValueError, match="FILE_SCOPE"):
        archive({"../update.html": b""})


def test_reproducible_archive_of_regular_data_only() -> None:
    files = {name: b"mock" for name in oled.ORIGINALS}
    raw = archive(files)
    assert raw == archive(dict(reversed(list(files.items()))))
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        assert tar.getnames() == sorted(files)
        assert all(m.isreg() and m.mode == 0o400 and m.mtime == 0 for m in tar)
