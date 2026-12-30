"""Protect the author's approved wording without needing private source files."""
from hashlib import sha256
import json
from pathlib import Path

import pytest
from basswiesn.app.routers.media import WEB_LANGUAGE_CODES

pytestmark = pytest.mark.unit


def test_german_about_statement_preserves_approved_original():
    source = Path("basswiesn/app/static/js/about.js").read_text(encoding="utf-8")
    about = json.loads(source.split("window.BasswiesnAbout = ", 1)[1].rstrip(";\n"))
    blocks = about["stories"]["de"]
    assert len(blocks) == 32
    # Paragraph boundaries and prose are fixed; HTML styling is deliberately not.
    text = "\n\n".join(block["text"] for block in blocks)
    assert sha256(text.encode()).hexdigest() == "da5f0a1a478caf0c623a2574fe0ea3b1fd5672cd7048e88ca55080cfbd0cdda0"
    assert len(about["stories"]["en"]) == len(blocks)
    assert {block["kind"] for block in blocks} == {"heading", "paragraph"}


def test_acknowledgement_has_native_copy_for_every_web_language():
    source = Path("basswiesn/app/static/js/about.js").read_text(encoding="utf-8")
    about = json.loads(source.split("window.BasswiesnAbout = ", 1)[1].rstrip(";\n"))
    thanks = about["acknowledgements"]
    assert "asOf" not in thanks  # The version date belongs to the package, not the translation.
    assert thanks["projectUrl"] == "https://github.com/opencloudtouch/opencloudtouch"
    assert set(thanks["locales"]) == set(WEB_LANGUAGE_CODES)
    for code, copy in thanks["locales"].items():
        assert set(copy) == {"dateLabel", "heading", "text"}
        assert all(isinstance(value, str) and value.strip() for value in copy.values())
        assert all(name in copy["text"] for name in ("Christian", "@scheilch", "OpenCloudTouch", "BASSWIESN"))
        assert "<" not in copy["text"]
        if code != "en":
            assert copy["text"] != thanks["locales"]["en"]["text"]


def test_stories_cover_every_web_language_without_replacing_the_original():
    root = Path("basswiesn/app/static/js")
    source = (root / "about.js").read_text(encoding="utf-8")
    originals = json.loads(source.split("window.BasswiesnAbout = ", 1)[1].rstrip(";\n"))["stories"]
    stories = {code: [block["text"] for block in blocks] for code, blocks in originals.items()}
    for path in (root / "about-stories").glob("*.json"):
        assert path.stem not in stories
        stories[path.stem] = json.loads(path.read_text(encoding="utf-8"))
    assert set(stories) == set(WEB_LANGUAGE_CODES)
    assert len({tuple(lines) for lines in stories.values()}) == len(stories)
    for code, lines in stories.items():
        assert len(lines) == 32, code
        assert all(isinstance(s, str) and s.strip() and "<" not in s for s in lines), code
        assert lines[16] == "AirPlay 2" and lines[-1] == "Mathias Zimmermann", code
        assert all(word in " ".join(lines) for word in ("BASSWIESN", "SoundTouch", "Bose")), code


def test_about_project_info_is_complete_independently_of_the_story_fallback():
    source = Path("basswiesn/app/static/js/about.js").read_text(encoding="utf-8")
    about = json.loads(source.split("window.BasswiesnAbout = ", 1)[1].rstrip(";\n"))
    assert set(about["labels"]) == set(about["fallbackNotices"]) == set(WEB_LANGUAGE_CODES)
    for language, copy in about["labels"].items():
        assert copy.keys() == about["labels"]["en"].keys()
        assert all(isinstance(value, str) and value.strip() and "<" not in value for value in copy.values())
        assert all(name in copy["disclaimer"] for name in ("Bose", "Apple", "SoundTouch", "AirPlay"))
        assert "SoundTouch" in copy["intro"]
        assert "GitHub" in copy["help"] and "GitHub" in copy["checkDate"]
        assert "LAB" in copy["lab"] and "AirPlay 2" in copy["lab"]
        assert "27.0.x" not in str(copy)
        if language != "en":
            for key in ("intro", "help", "lab", "story", "checkDate", "dateSuccess", "dateFailure", "disclaimer"):
                assert copy[key] != about["labels"]["en"][key], (language, key)
