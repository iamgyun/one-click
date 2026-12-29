"""Run with python -B src/test_compact.py. Tests only the local HTML in headless Chrome."""

import sys

from playwright.sync_api import sync_playwright

sys.dont_write_bytecode = True
from test_story import HTML, PLAY, route


SIZES = ((400, 554), (360, 470), (470, 615))

# Test the actual layout, including clicks obstructed by an overlay or a sticky bar.
# Check guide actions at their initial position before any other control is scrolled.
LAYOUT = r"""
({scenes}) => {
    const issues = [], bottoms = {};
    const root = document.documentElement;
    const one = s => document.querySelector(s);
    const many = s => [...document.querySelectorAll(s)];
    let id = 'poster';
    const error = message => issues.push(id + ' ' + message);
    const width = () => {
        const overflow = root.scrollWidth - root.clientWidth;
        if (overflow > 1) error('document overflow by ' + overflow + 'px');
        for (const el of many('#howto, #meter, header, nav, article, .panel, .dialogue, #actions, #results, dialog[open]')) {
            if (el.clientWidth && el.scrollWidth > el.clientWidth + 1)
                error((el.id || el.className || el.tagName) + ' overflow by ' +
                      (el.scrollWidth - el.clientWidth) + 'px');
        }
    };
    const hit = (button, label, allowScroll) => {
        if (!button) return error('missing ' + label);
        if (allowScroll) button.scrollIntoView({behavior:'instant', block:'center', inline:'nearest'});
        const r = button.getBoundingClientRect();
        if (!allowScroll) bottoms[id] = Math.ceil(r.bottom);
        const target = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        if (r.width < 1 || r.height < 1 || r.left < -1 || r.right > root.clientWidth + 1 ||
            r.top < -1 || r.bottom > innerHeight + 1 || !button.contains(target))
            error(label + (allowScroll ? ' unreachable ' : ' initially obscured ') +
                  JSON.stringify([r.left, r.top, r.right, r.bottom].map(Math.round)));
    };
    if (!scenes) {
        id = 'result';
        width();
        one('#results details').open = true;
        width();
        for (const b of many('#results button')) hit(b, b.textContent.trim(), true);
        return {issues, bottoms};
    }
    width();
    hit(one('#start'), 'GAME START', false);
    one('#start').click();
    id='instructions';
    width();
    hit(one('#begin'), 'begin', true);
    one('#begin').click();
    one('#actions .primary').click(); // Seed an actual completed scene for the history/footer.
    for (const s of book.scenes) {
        id = s.id;
        show(id);
        width();
        const guide = ['01','02','03','14','16','17','18'].includes(id);
        const actions = many('#actions button');
        if (guide) {
            if (actions.length !== 1 || actions[0].disabled || actions[0].textContent.trim() !== (root.lang==='en'?'Next':'다음 단계'))
                error('expected a single manual next button');
            hit(actions[0], 'next', false);
        }
        const nav = many('header button');
        if (nav.length < 4) error('missing top controls');
        for (const b of nav) hit(b, b.textContent.trim(), true);
        if (!actions.length) error('no actions');
        for (const b of actions) hit(b, b.textContent.trim().slice(0,25), true);
        if (!one('#liveScore') || !one('#quizCount')) error('missing live score or count');
        if (id==='08') {
            for (const index of [2,0,1]) many('#actions .choice')[index].click();
            width();
            hit(one('#actions .primary'), 'confirm', true);
        }
        if (id==='05') hit(one('.wheel'), 'wheel', true);
        if (s.options.some(o=>o.points!==null)) {
            if (id==='08') one('#actions .primary').click();
            else actions[0].click();
            width();
            hit(one('#actions .primary'), 'feedback', true);
        }
    }
    poster();
    return {issues, bottoms, count: new Set(book.scenes.map(s => s.id)).size};
}
"""


def check_page(page, index):
    page.set_default_timeout(4000)
    page.goto(HTML.as_uri() + "?compact=1")
    page.evaluate("async () => {await document.fonts.ready; await document.querySelector('#poster img').decode()}")
    layout = page.evaluate(LAYOUT, {"scenes": True})
    assert layout["count"] == 34, layout["count"]
    page.locator("#start").click()
    page.locator('#howto .howActions .subtle').click()
    page.locator("#start").click()
    page.locator("#begin").click()
    page.locator("#actions .primary").click()

    # Native Playwright clicks verify the modal controls, without following a source link.
    for text in ("기록", "자료", "처음"):
        page.locator("header").get_by_role("button", name=text, exact=True).click()
        modal = page.locator("dialog[open]")
        if modal.evaluate("m => m.scrollWidth > m.clientWidth + 1"):
            layout["issues"].append("Modal overflow " + text)
        modal.locator(".head button").click()
    sound = page.locator("header .sound")
    for value in ("true", "false"):
        sound.click()
        assert sound.get_attribute("aria-pressed") == value
    # The previous button undoes a scored choice without leaving stale totals.
    page.locator('#actions .primary').click()
    page.locator('#actions .primary').click()
    page.locator('#actions .choice').first.click()
    assert ''.join(page.locator('#liveScore').inner_text().split())=='10/100'
    page.locator('footer .previous').click()
    assert ''.join(page.locator('#liveScore').inner_text().split())=='0/100'
    assert ''.join(page.locator('#quizCount').inner_text().split())=='0/10'
    page.locator('#actions .choice').last.click()
    assert ''.join(page.locator('#quizCount').inner_text().split())=='1/10'
    page.locator('#actions .primary').click()
    page.locator('footer .previous').click()
    for key, value in [('liveScore','0/100'), ('quizCount','0/10')]:
        assert ''.join(page.locator('#'+key).inner_text().split())==value
    page.evaluate("poster()")

    case = route({4:1},sample=(3,4)[index]) if index<2 else route()
    page.evaluate(PLAY, case)
    layout["issues"].extend(page.evaluate(LAYOUT, {"scenes": False})["issues"])
    return layout


def main():
    failures = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True, args=["--mute-audio"])
        for index, (w, h) in enumerate(SIZES):
            name = f"{w}x{h}"
            page = browser.new_page(viewport={"width": w, "height": h}, reduced_motion="reduce")
            page.on("pageerror", lambda exc: failures.append(f"{name} JS error {exc}"))
            page.route("http://**/*", lambda r: (failures.append(r.request.url), r.abort()))
            page.route("https://**/*", lambda r: (failures.append(r.request.url), r.abort()))
            try:
                report = check_page(page, index)
                print(name, "34 scenes, initial button bottoms in px", report["bottoms"])
                failures.extend(f"{name} {msg}" for msg in report["issues"])
            except Exception as exc:
                failures.append(f"{name} {exc}")
            finally:
                page.close()
        browser.close()
    if failures:
        raise AssertionError("\n".join(failures[:30]) + f"\n{len(failures)} errors total")
    print("PASS compact layout, guide actions, menus, instructions, score rollback, roulette and results")


if __name__ == "__main__":
    main()
