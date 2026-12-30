"""Exercise the offline final page through the shipped guide's visible controls."""
from playwright.sync_api import sync_playwright

from test_story import HTML, PLAY, route


# Ending order 01–05. Distinct totals catch a stale previous run.
CASES = [
    ({}, 100, (400, 554)),
    ({23: 0}, 90, (360, 470)),
    ({26: 0, 11: 0}, 80, (345, 435)),
    ({14: 0, 12: 0, 13: 0}, 70, (470, 615)),
    ({28: 1, 11: 1, 12: 0, 13: 1, 14: 1, 15: 2,
      18: 2, 22: [3], 23: 1, 25: 0, 26: 1}, 0, (400, 554)),
]

LABELS = {
    "ko": ("예방·대응 수칙", ["키로거", "랜섬웨어"], ["예방", "대응"]),
    "en": ("Prevention & response", ["Keyloggers", "Ransomware"], ["Prevent", "Respond"]),
}


def marks(page):
    return page.locator("#results .score, #results .stats b").evaluate_all(
        r"els => els.map(el => el.textContent.replace(/\s+/g, ''))")


def check_safety(page, lang):
    title, cards, terms = LABELS[lang]
    root = page.locator("#safety")
    assert page.locator("html").get_attribute("lang") == lang
    assert root.is_visible() and not page.locator("#results").is_visible()
    assert root.locator("h1").inner_text() == title
    assert root.locator("h2").all_inner_texts() == cards
    assert root.locator("dt").all_inner_texts() == terms * 2
    assert len([v for v in root.locator("dd").all_inner_texts() if v.strip()]) == 4
    assert root.locator(".reportLine strong").inner_text() == "118"
    assert root.locator("#safetyBack").is_visible() and root.locator(".primary").is_visible()
    assert root.evaluate("""el => {
        const doc = document.documentElement;
        return !scrollY && doc.scrollWidth <= innerWidth + 1 && doc.scrollHeight <= innerHeight + 1
            && [...el.querySelectorAll("h1,h2,dt,dd,.reportLine,button")].every(tag => {
                const rect = tag.getBoundingClientRect();
                return rect.width > 0 && rect.height > 0 && rect.left >= -1 && rect.top >= -1
                    && rect.right <= innerWidth + 1 && rect.bottom <= innerHeight + 1
                    && tag.scrollWidth <= tag.clientWidth + 1
                    && (getComputedStyle(tag).overflowY === "visible" || tag.scrollHeight <= tag.clientHeight + 1);
            });
    }"""), (lang, page.viewport_size)


def exercise(page, ending, edits, score, lang):
    case = route(edits)
    assert case["ending"] == ending + 28
    if page.locator("html").get_attribute("lang") != lang:
        page.locator(".language").click()
    page.evaluate(PLAY, case)
    results = page.locator("#results")
    rows = results.locator(".item")
    heading = results.locator("h1").inner_text()
    totals = marks(page)
    choices = rows.all_text_contents()
    assert f"END0{ending}" in "".join(heading.split())
    assert totals[0] == f"{score}/100" and len(choices) == 10
    for expanded in (False, True):
        if expanded:
            results.locator("summary").click()
        # Record a real, nonzero position before leaving the results page.
        button = results.locator("#openSafety")
        y = button.evaluate("el => { el.scrollIntoView({block:'end'}); return scrollY; }")
        assert y > 0
        button.click()
        check_safety(page, lang)
        page.locator(".language").click()
        check_safety(page, "en" if lang == "ko" else "ko")
        page.locator(".language").click()
        check_safety(page, lang)
        page.locator("#safetyBack").click()
        assert abs(page.evaluate("scrollY") - y) <= 1
        assert results.locator("details").evaluate("el => el.open") == expanded
        assert results.locator("h1").inner_text() == heading
        assert marks(page) == totals and rows.all_text_contents() == choices
    results.locator("#openSafety").click()
    page.locator("#safety .primary").click()
    assert page.locator("#start").is_visible()
    assert page.locator("#results, #safety").count() == 0
    # The existing route checks for zero live points and zero answered questions.
    assert page.evaluate(PLAY, route(stop=1)) == 1


def main():
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(offline=True, reduced_motion="reduce")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.on("request", lambda request: errors.append(request.url)
                if request.url.startswith(("http:", "https:")) else None)
        for lang in LABELS:
            for ending, (edits, score, size) in enumerate(CASES, 1):
                page.set_viewport_size(dict(zip(("width", "height"), size)))
                page.goto(HTML.as_uri())
                page.evaluate("document.fonts.ready")
                exercise(page, ending, edits, score, lang)
            print("PASS", lang, "five endings, safety page, scores, choices, scroll and restart", flush=True)
        browser.close()
    assert not errors, errors[:5]
    print("PASS compact layout, language changes and offline operation")


if __name__ == "__main__":
    main()
