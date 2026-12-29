"""Walk the shortened guide and its simulated desktop with fictional text only."""
from playwright.sync_api import sync_playwright

if __package__:
    from .test_story import HTML, PLAY, route
else:
    from test_story import HTML, PLAY, route


def walk_to_icon(page):
    """Use the same opening and backup route as the standalone game."""
    page.goto(HTML.with_name('preview.html').as_uri())
    guide = page.locator('#guide').element_handle().content_frame()
    guide.locator('#start').wait_for()
    assert guide.locator('#poster > button').count()==1
    assert guide.evaluate(PLAY, route(stop=14))==14
    assert ''.join(guide.locator('#liveScore').inner_text().split())=='50/100'
    assert ''.join(guide.locator('#quizCount').inner_text().split())=='5/10'
    page.locator('#two.cue').click()
    page.locator('#two.selected').wait_for()
    assert len(page.context.pages)==1 and not page.locator('dialog').is_visible()
    assert not page.locator('#workspace').is_visible()
    return guide


def exercise(pw):
    browser=pw.chromium.launch(channel='chrome',headless=True)
    failures=[]
    for w,h in [(1290,756),(774,684),(365,660)]:
        pg=browser.new_page(viewport={'width':w,'height':h},reduced_motion='reduce')
        pg.set_default_timeout(7000)
        pg.on('pageerror',lambda error: failures.append(str(error)[:140]))
        for pattern in ('http://**/*','https://**/*'):
            pg.route(pattern,lambda r:(failures.append(r.request.url),r.abort()))
        g=walk_to_icon(pg)

        def scene(key):
            assert g.locator('article').get_attribute('data-id')==key,key
            assert ('장면 '+key) in g.locator('footer').inner_text(),key

        def nextpage(): g.locator('#actions .primary').click()
        def close_small():
            if w<748:pg.locator('#return').click()

        scene('14')
        nextpage()
        scene('15')
        assert 'keylogger' in g.locator('.wry').inner_text()
        nextpage()
        scene('16')
        pg.locator('#editorButton').click()
        editor=pg.locator('#editorFrame').element_handle().content_frame()
        draft=editor.locator('#draft')
        note='내년 오늘도 같이 커피 마시기.\n\n내가 먼저 도착하면 네 커피도 사 둘게.\n그때도 얼음 많이, 맞지?'
        draft.fill(note)
        draft.press('Control+s')
        editor.get_by_text("저장됨",exact=True).wait_for()
        editor.locator('#notice').filter(has_text='memo').wait_for()
        close_small()
        nextpage()
        scene('17')
        pg.locator('#readerTab' if w>=748 else '#readerButton').click()
        reader=pg.locator('#readerFrame').element_handle().content_frame()
        links=reader.locator('a[href]')
        links.first.wait_for()
        assert links.count()>=3 and reader.locator('input,form').count()==0
        assert draft.input_value()==note
        close_small()
        if w>=748:pg.locator('#return').click()
        nextpage()
        scene('18')
        pg.locator('#editorButton').click()
        editor.locator('#add').click()
        blank=editor.locator('#single textarea')
        blank.wait_for()
        assert editor.locator('#export').is_hidden()
        assert blank.get_attribute('maxlength') is None and blank.get_attribute('pattern') is None
        fake='가나다-AB!#무작위_테스트'+('a!?-ㅂ3*_%&+'*32)
        blank.fill(fake)
        editor.locator('#discard').click()
        editor.locator('#cancel').click()
        blank.press('Enter')
        blank.press('x')
        editor.locator('#discard').click()
        editor.locator('#confirm').click()
        assert blank.count()==0
        assert draft.input_value()==note
        editor.locator('#add').click()
        assert blank.evaluate('el=>el.textLength===0')
        editor.locator('#discard').click()
        editor.locator('#confirm').click()
        pg.locator('#return').click()
        nextpage()
        scene('19')
        secret=g.locator('.draftLine').inner_text()
        assert '무작위_테스트' not in secret and '면접 답변보다' in secret
        assert g.locator('.published').count()==0
        nextpage()
        scene('20')
        arrivals=g.locator('.arrivals').inner_text()
        assert all(t in arrivals for t in ['23:10','23:15'])
        assert g.locator('.published').count()==0
        nextpage()
        scene('21')
        assert '면접 답변보다' in g.locator('.published').inner_text()
        assert '무작위_테스트' not in g.locator('main').inner_text()
        nextpage()
        scene('22')
        g.locator('.language').click()
        nextpage()
        assert g.locator('article').get_attribute('data-id')=='23'
        assert 'Scene 23' in g.locator('footer').inner_text()
        assert g.locator('#actions .choice').count()==3
        g.get_by_role('button',name='Restart',exact=True).click()
        g.locator('#modal[open] .primary').click()
        g.locator('#start').click()
        g.locator('#begin').click()
        assert 'Scene 01' in g.locator('footer').inner_text()
        assert ''.join(g.locator('#liveScore').inner_text().split())=='0/100'
        assert ''.join(g.locator('#quizCount').inner_text().split())=='0/10'
        assert g.locator('footer .previous').count()==0
        g.get_by_role('button',name='History',exact=True).click()
        assert 'No completed scenes yet.' in g.locator('#modal[open]').inner_text()
        print(w,h,'normal start, notes, browser links, story-only reveal and reset passed')
        pg.close()
    browser.close()
    assert not failures,failures


if __name__=='__main__':
    with sync_playwright() as pw:
        exercise(pw)
