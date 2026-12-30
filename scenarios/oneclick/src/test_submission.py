"""Run the compact WebView submission flow in Chrome, with no API or native binary."""
import re

from playwright.sync_api import sync_playwright
from test_story import HTML, PLAY, route

URL = 'https://oneclick.invalid/?compact=1'
PREVIEW = 'https://preview.invalid/?compact=1'
BRIDGE = """
(() => {
    window.chrome ??= {};
    const bridge = new EventTarget();
    window.sent = [];
    bridge.postMessage = message => window.sent.push(structuredClone(message));
    window.chrome.webview = bridge;
})();
"""
# Independent v1 fixture. The Windows host supplies session metadata and the request key.
ANSWERS = {'11': [2], '12': [1], '13': [2], '14': [2], '15': [0], '18': [0],
           '22': [0, 1, 2], '23': [0], '25': [1], '26': [2]}


def open_game(browser, errors, *, bridge=True, url=URL, size=(400, 554)):
    page = browser.new_page(viewport={'width': size[0], 'height': size[1]}, reduced_motion='reduce',
                            offline=True, service_workers='block')
    page.set_default_timeout(4000)
    page.on('pageerror', lambda exc: errors.append(str(exc)))

    def intercept(request_route):
        request = request_route.request
        if request.url == url and request.resource_type == 'document':
            request_route.fulfill(body=HTML.read_bytes(), content_type='text/html; charset=utf-8')
        else:
            errors.append(request.url)
            request_route.abort()

    page.route('**/*', intercept)
    if bridge:
        page.add_init_script(BRIDGE)
    page.goto(url)
    return page


def status_text(page, state):
    panel = page.locator(f'.sessionPanel[data-state="{state}"]')
    assert panel.is_visible(), state
    status = panel.locator('#submissionStatus[role=status]').inner_text()
    assert status.strip() and 'undefined' not in status, status
    assert bool(re.search('[가-힣]', status)) == (page.locator('html').get_attribute('lang') == 'ko'), status
    assert panel.evaluate("""el => el.scrollWidth <= el.clientWidth + 1 &&
                            document.documentElement.scrollWidth <= innerWidth + 1"""), state
    return status


def receive(page, state, **fields):
    page.evaluate("""data => chrome.webview.dispatchEvent(new MessageEvent('message', {data}))""",
                  dict(type='session', state=state, **fields))
    return status_text(page, state)


def locked(page):
    for action in ('poster', 'restart', 'logView', 'rewind'):
        assert not page.locator(f'button[onclick^="{action}("]:enabled').count(), action
    assert not page.locator('#submitAnswers:enabled, #connectSession:enabled').count()
    assert page.locator('#results .item').count() == 10


def exercise(page, lang):
    if lang == 'en':
        page.locator('.language').click()
    pair = {'type': 'pair', 'lang': lang}
    page.locator('#start').click()
    messages = {status_text(page, 'offline')}
    assert not page.locator('#howto input, #howto textarea').count()
    for error in ('UNCONFIGURED', 'RATE_LIMITED', 'PAIRING_INVALID'):
        page.locator('#connectSession').click()
        status_text(page, 'pairing')
        assert not page.locator('#connectSession:enabled, #begin:enabled').count()
        messages.add(receive(page, 'offline', error=error))
    assert len(messages) == 4
    page.locator('#connectSession').click()
    receive(page, 'paired')
    assert not page.locator('#submitAnswers, #connectSession').count()
    page.locator('#howto .howActions button[onclick="poster()"]').click()

    # Pairing survives a trip to the title screen and replay. Neither sends answers.
    page.evaluate(PLAY, route({11: 0, 22: [3], 28: 1}))
    status_text(page, 'paired')
    page.evaluate(PLAY, route({23: 0}, replay=True))
    expected = [pair] * 4
    assert page.evaluate('sent') == expected
    submit = {'type': 'submit', 'answers': ANSWERS, 'final_choice': {'28': [0]}}
    page.locator('#submitAnswers').evaluate('b => { b.click(); b.click(); }')
    expected.append(submit)
    assert page.evaluate('sent') == expected
    status_text(page, 'sending')
    locked(page)
    receive(page, 'retry', error='NETWORK_ERROR')
    locked(page)
    page.locator('#retryAnswers').click()
    expected.append({'type': 'retry'})
    assert page.evaluate('sent') == expected

    # Deliberately differ from the local 90 / END 02 to check authoritative results.
    receive(page, 'submitted', ending_stage_id='32',
            score=dict(total=80, account_protection=30, ransomware_response=50))
    locked(page)
    page.locator('#openSafety').click()
    assert not page.locator('#safety button[onclick="poster()"]:enabled').count()
    page.locator('#safetyBack').click()
    page.locator('.language').click()
    page.evaluate("() => { rewind('11'); restart(); goBack(); logView(); poster(); }")
    locked(page)
    assert not page.locator('dialog[open], #retryAnswers:enabled').count()
    assert page.evaluate('sent') == expected
    assert 'END04' in ''.join(page.locator('#results h1').inner_text().split())
    assert page.locator('#results .score, #results .stats b').evaluate_all(
        r"els => els.map(el => el.textContent.replace(/\s+/g,''))") == ['80/100', '30/50', '50/50']

    page.reload()
    if lang == 'en':
        page.locator('.language').click()
    page.evaluate(PLAY, route({22: [3, 1], 23: 0, 28: 1}))
    page.locator('#connectSession').click()
    receive(page, 'paired')
    page.locator('#submitAnswers').click()
    assert page.evaluate('sent') == [pair, {'type': 'submit', 'answers': {**ANSWERS, '22': [1, 3]},
                                           'final_choice': {'28': [1]}}]
    receive(page, 'checkWeb', error='RECEIPT_TIMEOUT')
    locked(page)
    assert not page.locator('#retryAnswers:enabled').count()


def main():
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        for options in ({'bridge': False}, {'url': PREVIEW}):
            page = open_game(browser, errors, **options)
            page.evaluate(PLAY, route())
            assert not page.locator('.sessionPanel').count()
            assert not page.evaluate('window.sent || []')
            page.close()
        for lang, size in [('ko', (400, 554)), ('en', (345, 435))]:
            page = open_game(browser, errors, size=size)
            exercise(page, lang)
            page.close()
        browser.close()
    assert not errors, errors
    print('PASS KO/EN compact guide, offline fallback, pairing, v1 payloads, retry and final results')


if __name__ == '__main__':
    main()
