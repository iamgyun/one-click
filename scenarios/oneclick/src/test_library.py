"""Headless offline checks for the bilingual new-tab page. No external link is followed."""
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


LIBRARY = Path(__file__).resolve().with_name("library.html")
SIZES = [(334, 440), (400, 554), (470, 615), (760, 590)]
LINKS = {"NAVER": "https://www.naver.com/", "Google": "https://www.google.com/",
         "Bing": "https://www.bing.com/"}


def check(frame):
    q = frame.locator
    expect(q("input,textarea,form,iframe,[contenteditable],script[src],img,link")).to_have_count(0)
    expect(q("a")).to_have_count(len(LINKS))
    expect(q("button")).to_have_count(1)
    expect(q("#lang")).to_have_text("English")
    for lang in ("ko", "en", "ko"):
        expect(q("html")).to_have_attribute("lang", lang)
        expect(q("h1:visible")).to_have_text("오늘은 뭐가 궁금하세요?" if lang == "ko"
                                             else "What are you curious about?")
        expect(q(".advice p:visible")).to_contain_text("비밀번호" if lang == "ko" else "passwords")
        expect(q(".offline:visible")).to_contain_text("건너뛰어도" if lang == "ko" else "skip")
        assert q("html").evaluate("root => root.scrollWidth <= root.clientWidth + 1")
        for name, url in LINKS.items():
            link = frame.get_by_role("link", name=name, exact=True)
            expect(link).to_have_attribute("href", url)
            expect(link).to_have_attribute("target", "_blank")
            assert set(link.get_attribute("rel").split()) == {"noopener", "noreferrer"}
            assert link.get_attribute("onclick") is None
            # Hit-test without clicking, changing focus or following the destination.
            assert link.evaluate("""el => {
                const b = el.getBoundingClientRect();
                const center = document.elementFromPoint(b.x + b.width/2, b.y + b.height/2);
                return b.width > 44 && b.height > 44 && b.left >= 0 && b.top >= 0 &&
                       b.bottom <= innerHeight && b.right <= innerWidth && el.contains(center);
            }"""), (lang, name)
        frame.locator("#lang").click()


def main():
    problems = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        for w, h in SIZES:
            page = browser.new_page(offline=True, viewport={"width": w, "height": h})
            page.set_default_timeout(3000)
            page.on("pageerror", lambda e: problems.append(str(e)))
            page.on("popup", lambda _: problems.append("unexpected popup"))
            page.on("request", lambda r: problems.append("unexpected network request")
                    if r.url != LIBRARY.as_uri() else None)
            page.goto(LIBRARY.as_uri())
            page.set_content('<!doctype html><style>body{margin:0}iframe{display:block;border:0}</style>'
                             f'<iframe width="{w}" height="{h}" '
                             'sandbox="allow-scripts allow-popups allow-popups-to-escape-sandbox"></iframe>')
            page.locator("iframe").evaluate("(frame, html) => {frame.srcdoc = html}",
                                           LIBRARY.read_text(encoding="utf-8"))
            check(page.frame_locator("iframe"))
            page.close()
            print(f"PASS {w}x{h} Korean and English, all three homepage links in view")
        browser.close()
    assert not problems, problems
    print("PASS offline checks; no external request or popup")


if __name__ == "__main__":
    main()
