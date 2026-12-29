from pathlib import Path
import re
from playwright.sync_api import sync_playwright
root=Path(__file__).resolve().parents[1]
build=root/'build'/'oneclick'
with sync_playwright() as pw:
    browser=pw.chromium.launch(channel='chrome',headless=True)
    failures=[]
    for w,h in [(1150,750),(774,684),(532,830),(360,645)]:
        pg=browser.new_page(viewport={'width':w,'height':h},reduced_motion="reduce")
        pg.on("pageerror",lambda e:failures.append(str(e)))
        pg.set_default_timeout(7000)
        pg.route('http://**/*',lambda route:(failures.append(route.request.url),route.abort()))
        pg.route('https://**/*',lambda route:(failures.append(route.request.url),route.abort()))
        pg.goto((root/'release'/'preview.html').as_uri())
        guide=pg.frame_locator('#guide')
        def save(name):pg.screenshot(path=build/f'pre-{w}-{name}.png')
        def check_anchor():
            area=pg.locator('main').bounding_box()
            box=pg.locator('main > section').bounding_box()
            gap=6 if area['width']<=520 else 14
            assert abs(area['width']-box['x']-box['width']-gap)<1,box
            assert abs(box['y']-area['y']-gap)<1,box
            assert box['x']>=0 and box['y']+box['height']<=area['height'],box
            assert pg.locator('#size').count()==0
            assert pg.locator('#move button').count()==2
            return box
        guide.locator('#start').wait_for()
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        original=check_anchor()
        bar=pg.locator('#move')
        bar.dblclick(position={'x':53,'y':16})
        assert check_anchor()==original
        pg.mouse.move(original['x']+80,original['y']+15)
        pg.mouse.down()
        pg.mouse.move(max(1,original['x']-65),original['y']+90,steps=5)
        pg.mouse.up()
        assert check_anchor()==original
        save('poster')
        guide.locator('#start').click()
        guide.locator('#howto').wait_for()
        assert guide.locator('#begin').is_enabled()
        assert check_anchor()==original
        save('howto')
        guide.locator('#begin').click()
        guide.locator('article[data-id="01"]').wait_for()
        assert guide.locator('html').evaluate('() => book.scenes.length')==34
        for control, numbers in [('#liveScore', ['0','100']), ('#quizCount', ['0','10'])]:
            meter = guide.locator(control)
            assert meter.is_visible() and re.findall(r'[0-9]+',meter.inner_text())==numbers
        for id,term in [('paper','04:17~04:18'),('one','열 수 없습니다'),('paper','열 수 없습니다'),('two',None),('paper','열 수 없습니다')]:
            pg.locator('#'+id).click()
            if id=='two':
                assert not pg.locator('dialog').is_visible() and len(pg.context.pages)==1
                assert '장면 01' in guide.locator('footer').inner_text()
                continue
            pg.frame_locator('#prop').get_by_text(term,exact=False).first.wait_for()
            if id=='paper' and '~' in term: save('paper')
            pg.locator('#close').click()
        pg.locator('#restore').click()
        pg.locator('#editor').click()
        editor=pg.frame_locator('#editorFrame')
        reader=pg.frame_locator('#readerFrame')
        draft=editor.locator('#draft')
        draft.wait_for()
        assert pg.evaluate("document.documentElement.scrollWidth <= innerWidth")
        assert editor.locator('html').evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        note='주말에 뭐 하지?\n오랜만에 영화 보러 갈까?'
        draft.fill(note)
        draft.press('Control+s')
        editor.get_by_text("저장됨",exact=True).wait_for()
        save('notes')
        pg.locator('#readerTab').click()
        links=reader.locator('a[href]')
        links.first.wait_for()
        assert links.count()>=3
        assert reader.locator('input,textarea,form').count()==0
        assert reader.locator('html').evaluate("el=>el.scrollWidth<=el.clientWidth+1")
        if w>=748:
            assert pg.locator('#workspace').bounding_box()['x']+pg.locator('#workspace').bounding_box()['width']<=pg.locator('#guide').bounding_box()['x']
        if pg.locator('#expand').is_visible():
            pg.locator('#expand').click()
            assert pg.locator('#workspace.wide').is_visible()
            assert check_anchor()==original
            pg.locator('#expand').click()
            assert not pg.locator('#workspace.wide').count()
        save('read')
        pg.locator('#workClose').click()
        pg.locator('#editorButton').click()
        assert draft.input_value()==note
        draft.fill(note+'\n토요일 3시쯤!')
        editor.locator('#save').click()
        with pg.expect_download(timeout=4500) as item:
            editor.locator('#export').click()
        txt=item.value
        assert txt.suggested_filename=='memo.txt'
        assert txt.path().read_text('utf-8-sig')==draft.input_value()
        pg.locator('#readerTab').click()
        links.first.wait_for()
        pg.locator('#return').click()
        assert not pg.locator('#workspace').is_visible()
        assert '장면 01' in guide.locator('footer').inner_text()
        pg.locator('#min').click()
        assert not pg.locator('#guide').is_visible()
        pg.set_viewport_size({'width':334 if w>520 else 1080,'height':568})
        pg.locator('#guideButton').click()
        check_anchor()
        pg.set_viewport_size({'width':w,'height':h})
        assert check_anchor()==original
        assert '장면 01' in guide.locator('footer').inner_text()
        guide.locator('#actions .primary').click()
        guide.locator('.previous').click()
        assert '장면 01' in guide.locator('footer').inner_text()
        pg.locator('#hide').click()
        assert not pg.locator('#guide').is_visible()
        pg.locator('#menu').click()
        assert check_anchor()==original
        guide.locator('#actions .primary').click()
        guide.get_by_role("button",name='기록',exact=True).click()
        guide.locator('#info button').first.click()
        assert '장면 01' in guide.locator('footer').inner_text()
        save('guide')
        print(w,h,'OK')
        pg.close()
    browser.close()
    assert not failures,failures
