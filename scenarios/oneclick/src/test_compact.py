"""Run with python -B src/test_compact.py. Tests only the local HTML in headless Chrome."""

import sys

from playwright.sync_api import sync_playwright

sys.dont_write_bytecode = True
from test_story import HTML, PLAY, route


SIZES = ((400, 554), (360, 470), (470, 615), (345, 435))
WIDE_SIZES = ((980, 710), (1366, 768))

# Test the actual layout, including clicks obstructed by an overlay or a sticky bar.
# Check guide goals and actions before any other control is scrolled; the smallest
# viewport may scroll, but must retain every goal and instruction.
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
        const guide = s.mode === 'guide';
        const actions = many('#actions button');
        if (guide) {
            const allowScroll = innerWidth < 360 || innerHeight < 470;
            hit(one('.panel .guideName'), 'activity name', allowScroll);
            if (s.cue) {
                const cue = one('.panel p');
                if (!cue || cue.textContent.trim() !== tr(s.cue)) error('missing activity goal text');
                hit(cue, 'activity goal', allowScroll);
            }
            for (const line of many('.dialogue .row > span:last-child')) {
                if (!line.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}))
                    error('hidden activity instruction');
            }
            const guideLabel = id === '16' ? (root.lang==='en' ? 'Simulate file lock' : '가상 잠금 실행') :
                               (root.lang==='en' ? 'Next' : '다음 단계');
            if (actions.length !== 1 || actions[0].disabled || actions[0].textContent.trim() !== guideLabel)
                error('expected a single manual next button');
            hit(actions[0], 'next', allowScroll);
        }
        const nav = many('header button');
        if (nav.length < 4) error('missing top controls');
        for (const b of nav) hit(b, b.textContent.trim(), true);
        if (!actions.length) error('no actions');
        for (const b of actions) hit(b, b.textContent.trim().slice(0,25), true);
        if (!one('#liveScore') || !one('#quizCount')) error('missing live score or count');
        if (id==='22') {
            for (const index of [2,0,1]) many('#actions .choice')[index].click();
            width();
            hit(one('#actions .primary'), 'confirm', true);
        }
        if (id==='19') {
            const allowScroll = innerWidth < 360 || innerHeight < 470;
            hit(one('#actions .primary'), 'spin', allowScroll);
            hit(one('.wheel'), 'wheel', allowScroll);
            hit(one('.oddsExplanation'), 'survey and fiction explanation', allowScroll);
        }
        if (s.options.some(o=>o.points!==null)) {
            if (id==='22') one('#actions .primary').click();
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
    page.evaluate("toggleLanguage()")
    english = page.evaluate(LAYOUT, {"scenes": True})
    assert english["count"] == 34, english["count"]
    layout["issues"].extend("English " + issue for issue in english["issues"])
    layout["english_bottoms"] = english["bottoms"]
    page.evaluate("toggleLanguage()")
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
    # Follow the unscored opening from scene 02 through 10 with normal actions.
    page.evaluate("() => {for(let n=2;n<=10;n++)document.querySelector('#actions .primary').click()}")
    assert page.locator('article').get_attribute('data-id')=='11'
    page.locator('#actions .choice').last.click()
    assert ''.join(page.locator('#liveScore').inner_text().split())=='10/100'
    page.locator('footer .previous').click()
    assert ''.join(page.locator('#liveScore').inner_text().split())=='0/100'
    assert ''.join(page.locator('#quizCount').inner_text().split())=='0/10'
    page.locator('#actions .choice').first.click()
    assert ''.join(page.locator('#quizCount').inner_text().split())=='1/10'
    page.locator('#actions .primary').click()
    page.locator('footer .previous').click()
    for key, value in [('liveScore','0/100'), ('quizCount','0/10')]:
        assert ''.join(page.locator('#'+key).inner_text().split())==value
    page.evaluate("poster()")

    case = route({18:1},sample=(3,4)[index]) if index<2 else route()
    page.evaluate(PLAY, case)
    layout["issues"].extend(page.evaluate(LAYOUT, {"scenes": False})["issues"])
    return layout


def check_wide_roulette(page):
    page.goto(HTML.as_uri())
    page.evaluate("async () => {await document.fonts.ready; await document.querySelector('#poster img').decode()}")
    for language in ("ko", "en"):
        page.evaluate("lang => {if(document.documentElement.lang !== lang) toggleLanguage(); show('19')}", language)
        panel = page.locator(".spinPanel").bounding_box()
        meter = page.locator("#meter").bounding_box()
        assert panel["y"] >= meter["y"] + meter["height"], (language, "panel obscured by score bar", panel)
        icon = page.locator(".caution svg").bounding_box()
        assert icon["width"] == 20 and icon["height"] == 20, (language, "oversized warning icon", icon)
        # A short desktop viewport may scroll, but the warning, explanation and
        # spin control must each be readable without being covered by a bar.
        for selector in (".caution > div", ".caution p", ".oddsExplanation", "#actions .primary"):
            element = page.locator(selector)
            element.scroll_into_view_if_needed()
            assert element.evaluate(r"""el => {
                const r = el.getBoundingClientRect();
                if (!el.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}) ||
                    r.width < 1 || r.height < 1 || r.top < 0 || r.bottom > innerHeight + 1) return false;
                return [r.top + 2, r.top + r.height / 2, r.bottom - 2].every(y =>
                    el.contains(document.elementFromPoint(r.left + r.width / 2, y)));
            }"""), (language, selector, "roulette content obscured")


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
                print(name, "English initial button bottoms in px", report["english_bottoms"])
                failures.extend(f"{name} {msg}" for msg in report["issues"])
            except Exception as exc:
                failures.append(f"{name} {exc}")
            finally:
                page.close()
        for w, h in WIDE_SIZES:
            name = f"{w}x{h}"
            page = browser.new_page(viewport={"width": w, "height": h}, reduced_motion="reduce")
            page.on("pageerror", lambda exc: failures.append(f"{name} JS error {exc}"))
            for pattern in ("http://**/*", "https://**/*"):
                page.route(pattern, lambda r: (failures.append(r.request.url), r.abort()))
            try:
                check_wide_roulette(page)
                print(name, "KO/EN roulette warning, explanation and spin button accessible")
            except Exception as exc:
                failures.append(f"{name} {exc}")
            finally:
                page.close()
        browser.close()
    if failures:
        raise AssertionError("\n".join(failures[:30]) + f"\n{len(failures)} errors total")
    print("PASS KO/EN compact layout, visible guide goals and actions, menus, instructions, score rollback, roulette and results")


if __name__ == "__main__":
    main()
