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
RESULT_LABELS = {
    'offline': ('임시 결과 · 미제출', 'Local result · Not submitted'),
    'paired': ('임시 결과 · 미제출', 'Local result · Not submitted'),
    'pairing': ('임시 결과 · 연결 중', 'Local result · Connecting'),
    'sending': ('임시 결과 · 제출 중', 'Local result · Submitting'),
    'retry': ('임시 결과 · 제출 미확인', 'Local result · Unconfirmed'),
    'checkWeb': ('임시 결과 · 제출 미확인', 'Local result · Unconfirmed'),
    'submitted': ('서버 확정 결과', 'Server-confirmed result'),
}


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
    lang = page.locator('html').get_attribute('lang')
    assert bool(re.search('[가-힣]', status)) == (lang == 'ko'), status
    if page.locator('#results').is_visible():
        label = page.locator(f'#results .kicker .resultStatus[data-state="{state}"]')
        assert label.is_visible(), state
        ko, en = RESULT_LABELS[state]
        assert label.text_content().strip() == (ko if lang == 'ko' else en), state
    assert panel.evaluate("""el => el.scrollWidth <= el.clientWidth + 1 &&
                            document.documentElement.scrollWidth <= innerWidth + 1"""), state
    return status


def dispatch(page, state, **fields):
    page.evaluate("""data => chrome.webview.dispatchEvent(new MessageEvent('message', {data}))""",
                  dict(type='session', state=state, **fields))


def receive(page, state, **fields):
    dispatch(page, state, **fields)
    return status_text(page, state)


def locked(page):
    for action in ('poster', 'restart', 'logView', 'rewind'):
        assert not page.locator(f'button[onclick^="{action}("]:enabled').count(), action
    assert not page.locator('#submitAnswers:enabled, #connectSession:enabled, #reconnectSession:enabled').count()
    assert page.locator('#results .item').count() == 10


def exercise(page, lang):
    expected = []

    def start_pair(*, reconnect):
        page.locator('#reconnectSession' if reconnect else '#connectSession').click()
        expected.append({'type': 'pair', 'lang': lang})
        status_text(page, 'pairing')
        assert not page.locator('.sessionPanel button:enabled, #begin:enabled').count()
        assert page.evaluate('sent') == expected

    def pair(*, reconnect=False, error=None):
        start_pair(reconnect=reconnect)
        message = receive(page, 'offline' if error else 'paired', error=error)
        assert page.evaluate('sent') == expected
        assert not page.locator('#reconnectSession' if error else '#connectSession').count()
        return message

    def cancel_reconnect():
        original = status_text(page, 'paired')
        start_pair(reconnect=True)
        # Cancelling the native dialog returns the existing status without a new claim.
        restored = receive(page, 'paired')
        assert restored == original and page.locator('#reconnectSession').is_enabled()
        assert page.evaluate('sent') == expected

    if lang == 'en':
        page.locator('.language').click()
    page.locator('#start').click()
    messages = {status_text(page, 'offline')}
    assert not page.locator('#howto input, #howto textarea').count()
    for error in ('UNCONFIGURED', 'RATE_LIMITED', 'PAIRING_INVALID'):
        messages.add(pair(error=error))
    assert len(messages) == 4
    pair()
    cancel_reconnect()
    assert page.locator('#begin').is_enabled()
    assert not page.locator('#submitAnswers').count()
    page.locator('#howto .howActions button[onclick="poster()"]').click()

    # Pairing survives a trip to the title screen and replay. Neither sends answers.
    page.evaluate(PLAY, route({11: 0, 22: [3], 28: 1}))
    status_text(page, 'paired')
    page.evaluate(PLAY, route({23: 0}, replay=True))
    # Re-pairing at the results cannot submit or clear the replayed choices.
    choices = page.locator('#results .item').all_text_contents()
    assert len(choices) == 10
    pair(reconnect=True, error='PAIRING_INVALID')
    assert not page.locator('#submitAnswers:enabled').count()
    pair()
    pair(reconnect=True)
    # Cancel on the paired results screen, then submit the original ten answers and final choice.
    cancel_reconnect()
    assert page.locator('#results .item').all_text_contents() == choices
    assert page.locator('#submitAnswers').is_enabled()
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
    status_text(page, 'sending')
    assert page.evaluate('sent') == expected

    # Deliberately differ from the local 90 / END 02 to check authoritative results.
    receive(page, 'submitted', ending_stage_id='32',
            score=dict(total=80, account_protection=30, ransomware_response=50))
    locked(page)
    page.locator('#openSafety').click()
    assert not page.locator('#safety button[onclick="poster()"]:enabled').count()
    page.locator('#safetyBack').click()
    page.locator('.language').click()
    status_text(page, 'submitted')
    page.evaluate("() => { rewind('11'); restart(); goBack(); logView(); poster(); }")
    locked(page)
    assert not page.locator('dialog[open], #retryAnswers:enabled').count()
    assert page.evaluate('sent') == expected
    assert 'END04' in ''.join(page.locator('#results h1').inner_text().split())
    assert page.locator('#results .score, #results .stats b').evaluate_all(
        r"els => els.map(el => el.textContent.replace(/\s+/g,''))") == ['80/100', '30/50', '50/50']

    page.reload()
    expected.clear()
    if lang == 'en':
        page.locator('.language').click()
    page.evaluate(PLAY, route({22: [3, 1], 23: 0, 28: 1}))
    status_text(page, 'offline')
    pair()
    submit = {'type': 'submit', 'answers': {**ANSWERS, '22': [1, 3]}, 'final_choice': {'28': [1]}}
    page.locator('#submitAnswers').click()
    expected.append(submit)
    # A first 401 can also mean the session ended. Check it before suggesting a new code.
    notice = receive(page, 'offline', error='SUBMISSION_AUTH_REQUIRED')
    guidance = ('웹에서 회차 상태를 확인하고, 아직 진행 중이면 새 코드로 다시 연결하세요.' if lang == 'ko'
                else 'Check your session on the web. If it’s still active, reconnect with a new code.')
    assert guidance in notice, notice
    assert not page.locator('#submitAnswers:enabled, #reconnectSession:enabled').count()
    pair()
    page.locator('#submitAnswers').click()
    expected.append(submit)
    assert page.evaluate('sent') == expected

    # A 401 after an uncertain attempt cannot establish whether the first POST succeeded.
    receive(page, 'retry', error='NETWORK_ERROR')
    page.locator('#retryAnswers').click()
    expected.append({'type': 'retry'})
    dispatch(page, 'offline', error='SUBMISSION_AUTH_REQUIRED')
    locked(page)
    assert guidance not in receive(page, 'checkWeb', error='SUBMISSION_AUTH_REQUIRED')
    locked(page)
    assert not page.locator('#retryAnswers:enabled').count()
    assert page.evaluate('sent') == expected


def main():
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        for options in ({'bridge': False}, {'url': PREVIEW}):
            page = open_game(browser, errors, **options)
            page.evaluate(PLAY, route())
            assert not page.locator('.sessionPanel, .resultStatus').count()
            page.locator('.language').click()
            assert not page.locator('.sessionPanel, .resultStatus').count()
            assert not page.evaluate('window.sent || []')
            page.close()
        for lang, size in [('ko', (400, 554)), ('en', (345, 435))]:
            page = open_game(browser, errors, size=size)
            exercise(page, lang)
            page.close()
        browser.close()
    assert not errors, errors
    print('PASS KO/EN compact guide, offline fallback, re-pairing, v1 payloads, 401, retry and final results')


if __name__ == '__main__':
    main()
