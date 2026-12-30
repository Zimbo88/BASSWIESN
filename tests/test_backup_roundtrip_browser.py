"""Exercise browser backup creation AND preview with real SQLite/ZIP on temporary storage."""
from pathlib import Path
import sqlite3

import httpx
import pytest
from playwright.sync_api import expect
from test_ui_consistency_browser import session

from basswiesn.app import db as app_db
from basswiesn.app.config import get_settings
from basswiesn.app.services import backup_restore

pytestmark = [pytest.mark.browser, pytest.mark.integration, pytest.mark.slow]


@pytest.mark.parametrize(("engine", "large"), [("webkit", False), ("chromium", True)])
def test_real_lab_backup_can_verify_its_own_output(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                  engine: str, large: bool) -> None:
    db_path = Path(str(app_db.engine.url.database))
    assert db_path.parent == tmp_path
    settings = get_settings().model_copy(update={"data_dir": tmp_path, "database_url": str(app_db.engine.url)})
    monkeypatch.setattr(backup_restore, "get_settings", lambda: settings)
    if large:
        with sqlite3.connect(db_path) as db:
            db.execute("CREATE TABLE history_fixture (content BLOB)")
            db.execute("INSERT INTO history_fixture VALUES(zeroblob(?))", (129 * 1024**2,))
        db.close()
    with session("de", engine, width=430) as (page, url):
        httpx.post(url + "/api/system/settings", json={"ui_mode": "lab"}).raise_for_status()
        page.goto(url, wait_until="networkidle")
        page.locator("#mobile-pages").select_option("lab")
        button = page.locator("#local-backup-create")
        page.once("dialog", lambda dialog: dialog.accept())
        with page.expect_response(url + "/api/restore/preview", timeout=60000) as verification:
            button.click()
        result = verification.value.json()
        assert result["ok"], result.get("error")
        expect(page.locator("#local-backup-result")).to_contain_text("Sicherung geprüft")
        archives = list(backup_restore.backup_root().glob("*.zip"))
        assert len(archives) == 1
        expect(page.locator("#local-backup-result")).to_contain_text(archives[0].name)
        assert not (archives[0].parent / "restore-pending.zip").exists()
