"""Incremental translations must leave user strings and unrelated cards intact."""

import pytest

from test_ui_consistency_browser import session

pytestmark = [pytest.mark.browser, pytest.mark.integration]


@pytest.mark.parametrize("engine", ["chromium", "webkit"])
def test_dynamic_translation_is_local_and_preserves_labels(engine):
    with session("en", engine) as (page, url):
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function("document.body.dataset.initialViewReady === 'true'")
        result = page.evaluate("""async () => {
            const panel = document.createElement('section');
            panel.innerHTML = '<button> </button><div data-authored-copy>Radio auswählen</div>'
              + '<select><option data-user-label>Radio auswählen</option></select>'
              + '<input type="text" value="Radio auswählen"><button aria-label="Radio auswählen"></button>';
            const sentinel = document.createElement('section');
            sentinel.textContent = 'Do not translate this sibling again';
            document.body.append(panel, sentinel);
            const settle = () => new Promise(resolve => setTimeout(resolve, 0));
            await settle();
            const t = BasswiesnI18n.dynamic;
            let unrelated = 0;
            BasswiesnI18n.dynamic = text => {
              if (text === sentinel.textContent) unrelated++;
              return t(text);
            };
            const input = panel.querySelector('input');
            input.placeholder = 'Radio auswählen';
            panel.firstChild.firstChild.nodeValue = 'Radio auswählen';
            updateClock();
            await settle();
            const button = document.createElement('input');
            button.type = 'submit';
            button.value = 'Radio auswählen';
            panel.append(button);
            await settle();
            BasswiesnI18n.dynamic = t;
            return {
              expected: t('Radio auswählen'), unrelated,
              localized: [input.placeholder, panel.firstChild.textContent,
                panel.querySelector('[aria-label]').ariaLabel, button.value],
              untouched: [input.value, panel.querySelector('div').textContent, panel.querySelector('option').textContent],
            };
        }""")
        assert result["expected"] != "Radio auswählen"
        assert result["localized"] == [result["expected"]] * 4
        assert result["untouched"] == ["Radio auswählen"] * 3
        assert result["unrelated"] == 0
