"""Check each real new-tab target with fake responses, without contacting a search site."""
from playwright.sync_api import sync_playwright
if __package__:
    from .test_exercise import walk_to_icon
else:
    from test_exercise import walk_to_icon

targets={'naver':'https://www.naver.com/','google':'https://www.google.com/','bing':'https://www.bing.com/'}
with sync_playwright() as pw:
    b=pw.chromium.launch(channel="chrome",headless=True)
    ctx=b.new_context(offline=True, viewport={'width':774,'height':684})
    requested=[]
    def mock(route):
        req=route.request
        requested.append((req.url,req.method,req.headers.get('referer'),req.post_data))
        route.fulfill(status=200, content_type='text/html', body='<title>Mock tab</title><p>Preview</p>')
    for pattern in ('http://**/*','https://**/*'):ctx.route(pattern,mock)
    pg=ctx.new_page()
    pg.set_default_timeout(6000)
    guide=walk_to_icon(pg)
    guide.evaluate("() => {for(let i=0;i<3;i++)document.querySelector('#actions .primary').click()}")
    assert guide.locator('article').get_attribute('data-id')=='17'
    pg.locator('#reader').click()
    frame=pg.frame_locator('#readerFrame')
    frame.locator('nav').wait_for()
    assert requested==[]
    for name,url in targets.items():
        with ctx.expect_page(timeout=14000) as new:
            frame.locator('a.'+name).click()
        popup=new.value
        popup.wait_for_load_state()
        assert popup.url==url and popup.title()=='Mock tab' and popup.evaluate('window.opener===null')
        assert requested[-1]==(url,'GET',None,None)
        popup.close()
        assert guide.locator('article').get_attribute('data-id')=='17'
    assert len(requested)==3
    print('PASS three clean homepage links, manual navigation only, no search string/referrer/opener, guide stayed on 17. Offline mock responses.')
    b.close()
