"""Check the complete fictional XOR run in the bundled player, without a VM."""

import hashlib
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_story import HTML, PLAY, route


REPORT = Path(__file__).resolve().parents[1] / 'release' / 'props' / 'report.txt'


def state(page):
    return page.evaluate("""() => ({
        phase: fakeFiles.phase(),
        original: Array.from(new TextEncoder().encode(book.demo_report)),
        current: Array.from(fakeFiles.bytes('report.txt')),
        readable: fakeFiles.read('report.txt'),
    })""")


def check_bytes(page, locked):
    data = state(page)
    expected = [byte ^ 0xFF for byte in data['original']] if locked else data['original']
    assert len(expected) > 1000 and data['current'] == expected
    assert (data['readable'] is None) == locked
    if not locked:
        assert data['readable'] == REPORT.read_text('utf8')
    return data['phase']


def main():
    initial_hash = hashlib.sha256(REPORT.read_bytes()).hexdigest()
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(viewport={'width': 400, 'height': 554}, reduced_motion='reduce', offline=True)
        page.on('pageerror', lambda error: errors.append(str(error)))
        page.goto(HTML.as_uri())
        page.evaluate(PLAY, route(stop=16))
        assert check_bytes(page, False) == 'ready'
        page.locator('.mockDesktop summary').click()
        page.locator('.mockFile').first.click()
        assert '도시 소음과 참새' in page.locator('.mockPreview').inner_text()
        page.locator('#modal .head button').click()

        page.locator('#actions .primary').click()  # Explicit fictional lock at scene 16.
        assert page.locator('article').get_attribute('data-id') == '17'
        assert page.locator('body.simLocked .mockDesktop[data-file-state=locked]').count() == 1
        assert check_bytes(page, True) == 'locked'
        page.locator('.mockDesktop summary').click()
        page.locator('.mockFile').first.click()
        assert 'XOR 255' in page.locator('#info').inner_text()
        assert '도시 소음과 참새' not in page.locator('.mockPreview').inner_text()
        page.locator('#modal .head button').click()
        page.locator('.language').click()
        assert check_bytes(page, True) == 'locked'  # Language redraw keeps the transformed bytes.
        page.locator('.language').click()

        page.locator('#actions .primary').click()  # 18
        page.locator('#actions .choice').nth(1).click()  # Fictional payment branch.
        page.locator('#actions .primary').click()  # 19
        page.evaluate('Math.random = () => 0.01')
        page.locator('#actions .primary').click()
        page.locator('article[data-id="20"]').wait_for()
        assert check_bytes(page, False) == 'unverified'
        assert not page.locator('body.simLocked').count()
        page.locator('footer .previous').click()  # Rewind the lucky outcome.
        assert page.locator('article').get_attribute('data-id') == '19'
        assert check_bytes(page, True) == 'locked'
        page.evaluate("rewind('16')")
        assert check_bytes(page, False) == 'ready'
        page.evaluate('poster()')
        assert check_bytes(page, False) == 'ready'
        page.close()

        page = browser.new_page(viewport={'width': 400, 'height': 554}, reduced_motion='reduce', offline=True)
        page.goto(HTML.as_uri())
        page.evaluate(PLAY, route(stop=26))
        assert page.locator('article').get_attribute('data-id') == '26'
        assert page.locator('.mockChecks span').count() == 3
        assert '표 7 추가 대조 필요' not in page.locator('.mockChecks').inner_text()
        page.close()

        for answers, warnings in [({}, 0), ({22: [3], 23: 0, 25: 0, 26: 1}, 4)]:
            page = browser.new_page(viewport={'width': 400, 'height': 554}, reduced_motion='reduce', offline=True)
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(HTML.as_uri())
            page.evaluate(PLAY, route(edits=answers, stop=27))
            assert page.locator('article').get_attribute('data-id') == '27'
            assert check_bytes(page, False) == 'restored'
            assert page.locator('.mockChecks [data-ok=false]').count() == warnings
            page.evaluate('poster()')
            assert check_bytes(page, False) == 'ready'
            page.close()
        browser.close()
    assert not errors, errors
    assert hashlib.sha256(REPORT.read_bytes()).hexdigest() == initial_hash
    print('PASS fictional report full-byte XOR 255, black screen, rewind, recovery and fresh-run isolation')


if __name__ == '__main__':
    main()
