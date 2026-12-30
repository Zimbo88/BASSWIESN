"""Offline browser: explicit actions, bounded profiles, no automatic retries."""
from pathlib import Path
import re

from playwright.sync_api import expect, sync_playwright
import pytest

from basswiesn.app.services.airplay_bridge.timed_volume import TimedVolume

pytestmark = [pytest.mark.browser, pytest.mark.integration]


def _simulated_curve():
    generation = (1, 1)
    rooms = [TimedVolume(generation, level) for level in (18, 8)]
    for room in rooms:
        assert room.offer(generation, 0, -15.0)
    levels = []
    for position in range(101):
        for room in rooms:
            assert room.offer(generation, position + 1, (position - 100) * .3)
            change = room.next_write()
            if change is not None:
                assert room.complete(change, *change.target)
        levels.append([room.current[0] for room in rooms])
    return levels


def test_offline_preview_matches_radio_curve_and_never_touches_a_profile():
    static = Path('basswiesn/app/static')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': 393, 'height': 852})
        calls, errors = [], []
        page.on('pageerror', lambda error: errors.append(str(error)))

        def intercept(route):
            if route.request.url == 'https://example.invalid/':
                return route.fulfill(content_type='text/html', body=(
                    '<html lang="de"><body class="lab-mode"><section class="airplay-readiness-panel">'
                    '</section></body></html>'))
            calls.append(route.request.url)
            return route.abort()

        page.route('**/*', intercept)
        page.goto('https://example.invalid/')
        page.add_style_tag(path=static / 'app.css')
        for name in ('api', 'translations', 'language-extension', 'locale-301'):
            page.add_script_tag(path=static / 'js' / f'{name}.js')
        page.evaluate('BasswiesnI18n.setLanguage("de")')
        page.add_script_tag(path=static / 'js' / 'airplay-runtime.js')
        box = page.locator('#airplay-volume-preview')
        slider = box.get_by_role('slider')
        expect(box.locator('summary')).to_contain_text('offline simulieren')
        expect(slider).to_be_hidden()
        box.locator('summary').click()
        expect(box).to_contain_text('kein Gerätezugriff')
        expect(slider).to_have_value('50')
        expect(box.locator('strong')).to_have_text(['18', '8'])
        expect(page.locator('#airplay-runtime h3')).to_contain_text('MP3')
        assert box.evaluate('el => el.scrollWidth <= el.clientWidth')
        curve = slider.evaluate("""input => Array.from({length: 101}, (_, n) => {
            input.value = String(n);
            input.dispatchEvent(new Event('input', {bubbles:true}));
            return [...input.closest('details').querySelectorAll('strong')].map(el => Number(el.textContent));
        })""")
        assert curve == _simulated_curve()
        assert curve[25] == [9, 4] and curve[60] == [28, 18]
        box.get_by_role('button', name='Beispiel zurücksetzen').click()
        slider.press('ArrowRight')
        expect(box.locator('strong')).to_have_text(['19', '9'])
        mute = box.get_by_role('button', name='Stream stumm')
        mute.click()
        expect(mute).to_have_attribute('aria-pressed', 'true')
        expect(slider).to_be_disabled()
        expect(box.locator('strong')).to_have_text(['19', '9'])
        page.evaluate('BasswiesnI18n.setLanguage("en")')
        expect(box.get_by_role('status')).to_contain_text('Stream muted')
        box.get_by_role('button', name='Mute stream').click()
        expect(slider).to_be_enabled()
        expect(slider).to_have_value('51')
        page.evaluate('BasswiesnI18n.setLanguage("ja")')
        expect(box).to_contain_text('Offline volume simulation')
        for mode in ('standard-mode', 'easy-mode'):
            page.evaluate('mode => document.body.className = mode', mode)
            expect(box).to_be_hidden()
        assert not calls and not errors
        browser.close()


@pytest.mark.parametrize('language,width', [('de', 393), ('en', 1440)])
def test_runtime_controls_do_not_start_on_load_or_repeat_uncertain_write(language, width):
    scripts = {name: Path(f'basswiesn/app/static/js/{name}.js').read_text()
               for name in ('api', 'translations', 'language-extension', 'locale-301', 'airplay-runtime')}
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page(viewport={'width': width, 'height': 852})
        calls, errors = [], []
        state = {'version': 1, 'available': True, 'maturity': 'LAB', 'hardware_acceptance': 'NOT_ESTABLISHED',
            'profiles': [{'id': 'single', 'targets': ['AP2-ONE'], 'consumed': False,
                          'volume_limit': 5, 'maximum_seconds': 600}], 'sessions': []}
        page.on('pageerror', lambda error: errors.append(str(error)))
        # A Raspberry Pi opened by its LAN address is not a secure context;
        # crypto.randomUUID is absent while getRandomValues is supported.
        origin = 'http://example.invalid' if language == 'de' else 'https://example.invalid'
        def route(r):
            path = r.request.url.removeprefix(origin)
            if path == '/':
                assets = ''.join(f'<script src="/{name}.js"></script>' for name in scripts if name != 'airplay-runtime')
                return r.fulfill(content_type='text/html; charset=utf-8', body=f'<html lang="{language}"><head><meta charset="utf-8"></head><body class="lab-mode"><section class="airplay-readiness-panel"></section>{assets}<script>BasswiesnI18n.setLanguage("{language}")</script><script src="/airplay-runtime.js"></script></body></html>')
            if path.endswith('.js') and path[1:-3] in scripts:
                return r.fulfill(content_type='application/javascript; charset=utf-8', body=scripts[path[1:-3]])
            calls.append((r.request.method, path))
            if path == '/api/airplay-bridge/runtime/status':
                return r.fulfill(json={'ok': True, 'result': state})
            if path == '/api/airplay-bridge/runtime/start':
                body = r.request.post_data_json
                assert re.fullmatch('[a-f0-9]{32}', body['request_id'])
                if body['profile'] == 'free':
                    return r.fulfill(status=202, json={})  # no explicit rejection or valid status
                assert body['profile'] == 'single'
                state['profiles'][0]['consumed'] = True
                state['sessions'] = [{'request_id': body['request_id'], 'state': 'WAITING',
                    'targets': state['profiles'][0]['targets'], 'receipt': {}}]
                return r.abort()  # submission accepted, response lost
            if path == '/api/airplay-bridge/runtime/stop':
                assert r.request.post_data_json['request_id'] == state['sessions'][0]['request_id']
                state['sessions'][0]['state'] = 'FINISHED'
                return r.fulfill(json={'ok': True, 'result': state})
            return r.abort()
        page.route('**/*', route)
        page.goto(origin)
        box = page.locator('#airplay-runtime')
        expect(box).to_be_visible()
        start = box.get_by_role('button', name='Sitzung starten' if language == 'de' else 'Start session')
        refresh = box.get_by_role('button', name='Status lesen' if language == 'de' else 'Read status')
        consent = box.locator('input[type=checkbox]')
        expect(start).to_be_disabled()
        expect(consent).to_be_disabled()
        assert not calls
        state['profiles'][0]['volume_limit'] = None
        refresh.click()
        expect(box.get_by_role('status')).to_contain_text(
            'Status nicht erreichbar' if language == 'de' else 'Status unavailable')
        expect(consent).to_be_disabled()
        state['profiles'][0]['volume_limit'] = 5
        refresh.click()
        expect(box.locator('select')).to_contain_text('AP2-ONE')
        consent.check()
        expect(start).to_be_enabled()
        # An administrator restarted the service with another room under
        # the same profile ID. The old consent cannot authorize the new set.
        state['profiles'][0].update(targets=['AP2-TWO'], volume_limit=8)
        refresh.click()
        expect(box.locator('select')).to_contain_text('AP2-TWO')
        expect(consent).not_to_be_checked()
        expect(start).to_be_disabled()
        assert not any(method == 'POST' for method, _ in calls)
        consent.check()
        start.click()
        expect(box.get_by_role('button', name='Sitzung starten' if language == 'de' else 'Start session')).to_be_disabled()
        expect(box.get_by_role("status")).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
        page.reload()
        expect(box.get_by_role("status")).to_contain_text("nicht bestätigt" if language == "de" else "not confirmed")
        assert sum(method == 'POST' for method, _ in calls) == 1
        box.get_by_role('button', name='Status lesen' if language == 'de' else 'Read status').click()
        box.get_by_role('button', name='Beenden und wiederherstellen' if language == 'de' else 'Stop and restore').click()
        box.get_by_role('button', name='Status lesen' if language == 'de' else 'Read status').click()
        expect(box).to_contain_text('Wiederherstellung bestätigt' if language == 'de' else 'restoration verified')
        assert sum(method == 'POST' for method, _ in calls) == 2
        page.evaluate('BasswiesnI18n.setLanguage("en")')
        expect(box.get_by_role('status')).to_contain_text('Local service reachable')
        expect(box.get_by_role('button', name='Start session')).to_be_disabled()
        # A new profile can share targets with an unresolved recovery. Keep
        # that profile locked even if it is marked unused, but allow a free room.
        state['profiles'][0]['consumed'] = False
        state['sessions'][0]['state'] = 'RECOVERY_REQUIRED'
        box.get_by_role('button', name='Read status').click()
        expect(box).to_contain_text('Restoration unresolved')
        expect(consent).to_be_disabled()
        expect(box.get_by_role('button', name='Start session')).to_be_disabled()
        state['profiles'].append(dict(state['profiles'][0], id='free', targets=['AP2-THREE']))
        box.get_by_role('button', name='Read status').click()
        expect(box.locator('select')).to_have_value('free')
        expect(box.locator('#airplay-profile-summary')).to_contain_text('AP2-THREE')
        expect(consent).to_be_enabled()
        expect(consent).not_to_be_checked()
        assert sum(method == 'POST' for method, _ in calls) == 2
        consent.check()
        box.get_by_role('button', name='Start session').click()
        expect(box.get_by_role('status')).to_contain_text('Request not confirmed')
        expect(consent).to_be_disabled()
        box.get_by_role('button', name='Read status').click()
        expect(box.get_by_role('status')).to_contain_text('Request not confirmed')
        expect(consent).to_be_disabled()
        assert sum(method == 'POST' for method, _ in calls) == 3
        assert not errors
        browser.close()
