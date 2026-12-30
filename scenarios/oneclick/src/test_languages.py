"""Check both languages offline, including mid-run changes, branches and scoring."""
import re
from playwright.sync_api import sync_playwright
from test_story import HTML, PLAY, route
from test_compact import LAYOUT

SIZES = [(345,435),(360,470),(400,554),(470,615),(980,710),(1366,768)]
CHECK=r"""() => {
 const issues=[];
 function check(id,root=main) {
   const text=root.innerText.replaceAll('한국어','');
   const problem=text.match(/.{0,30}(?:[가-힣]|undefined|《|》|\$\{).{0,30}/);
   if(problem) issues.push(id+' '+problem[0]);
   if(document.documentElement.scrollWidth>innerWidth+1) issues.push(id+' overflow');
 }
 const save=()=>JSON.stringify([scene?.id,historyLog,pending,selected,soundOn,
   $('#liveScore')?.textContent, $('#quizCount')?.textContent]);
 function swap(id) {
   const state=save();
   $('.language').click();
   $('.language').click();
   if(save()!==state || !english)issues.push(id+' state');
   check(id);
 }
 $('.language').click();
 check('poster');
 $('#start').click();
 check('howto');
 if($('#howto .language')) swap('howto');
 $('#begin').click();
 $('#actions .primary').click();
 for (const s of book.scenes) {
   show(s.id);
   swap(s.id);
   if(['04','05','06'].includes(s.id)){
     if(!$('.panel .guideName')||$('input,textarea'))issues.push(s.id+' unexpected controls');
   }
   if(s.id==='19') {
     if(!$('.caution').textContent.includes('Sophos') ||
        $('.caution').getBoundingClientRect().bottom>$('.wheel').getBoundingClientRect().top)
       issues.push('warning position');
   }
   if(s.id==='22'){
     $('#actions .choice').click();
     swap(s.id+' selection');
     $('#actions .primary').click();
     swap(s.id+' verdict');
   }
   for(const [i,o] of s.options.entries())if(o.feedback){
     show(s.id); pick(i); swap(s.id+' feedback '+i);
   }
 }
 for(const fn of [logView,()=>references(true),restart]){fn();check('dialog',modal);modal.close()}
 poster();
 return issues;
}"""


def check_offline_search(page):
    cues = {
        'ko': ('인터넷이 연결되지 않으면 검색을 건너뛰고 ‘다음 단계’를 누르세요.', '다음 단계'),
        'en': ('If you’re offline, skip the search and select Next.', 'Next'),
    }
    for lang, (message, next_label) in cues.items():
        page.evaluate("""lang => {
            if (english !== (lang === 'en')) toggleLanguage();
            show('05');
        }""", lang)
        assert page.locator('html').get_attribute('lang') == lang
        cue = page.locator('.dialogue').get_by_text(message, exact=True)
        assert cue.count() == 1 and cue.is_visible(), (lang, 'missing offline guidance')
        cue.scroll_into_view_if_needed()
        assert cue.evaluate("""el => {
            const rect = el.getBoundingClientRect();
            return rect.top >= 0 && rect.bottom <= innerHeight &&
                   rect.left >= 0 && rect.right <= innerWidth;
        }"""), (lang, 'offline guidance outside viewport')
        other = cues['en' if lang == 'ko' else 'ko'][0]
        assert page.locator('.dialogue').get_by_text(other, exact=True).count() == 0
        # No search page or network response is needed to continue the guide.
        # CSS adds a decorative arrow to the accessible name, not inner_text.
        next_button = page.locator('#actions').get_by_role(
            'button', name=re.compile(r'^' + re.escape(next_label) + r'(?:\s*→)?$'))
        assert next_button.inner_text() == next_label
        next_button.click()
        assert page.locator('article').get_attribute('data-id') == '06'
    page.evaluate('poster()')


def main():
    errors=[]
    with sync_playwright() as pw:
        br=pw.chromium.launch(channel='chrome', headless=True)
        for w,h in SIZES:
            p=br.new_page(viewport=dict(width=w,height=h), reduced_motion='reduce')
            p.on('pageerror',lambda exc:errors.append(str(exc)))
            for pattern in ('https://**/*','http://**/*'):
                p.route(pattern,lambda r:(errors.append(r.request.url),r.abort()))
            p.goto(HTML.as_uri())
            p.evaluate("async()=>{await document.fonts.ready;await document.querySelector('img').decode()}")
            issues=p.evaluate(CHECK)
            check_offline_search(p)
            if 360<=w<=470:
                issues.extend(p.evaluate(LAYOUT, {"scenes":True})['issues'])
            print(w, 'English issues', issues[:6], flush=True)
            errors.extend(issues)
            if w in (400,1366):
                p.evaluate(PLAY,route({18:1},sample=3,reroll=4))
                p.locator('summary').click()
                assert '90' in p.locator('#results .score').inner_text()
                assert not re.search('[가-힣]',p.locator('#results').inner_text())
                p.get_by_role('button',name='History',exact=True).click()
                assert not re.search('[가-힣]',p.locator('#modal').inner_text())
                p.locator('#modal .head button').click()
                p.locator('.language').click()
                assert p.locator('details').get_attribute('open') is not None
                assert '90' in p.locator('#results .score').inner_text()
                # Reopen just the ransom decision. The first five questions stay scored.
                p.locator('#results .item button').nth(5).click()
                assert p.locator('article').get_attribute('data-id')=='18'
                assert ''.join(p.locator('#liveScore').inner_text().split())=='50/100'
                p.locator('#actions .choice').nth(1).click()
                p.locator('.language').click()
                assert p.locator('.result').is_visible()
                assert ''.join(p.locator('#quizCount').inner_text().split())=='6/10'
                p.locator('#actions .primary').click()
                assert '4%' in p.locator('.caution').inner_text()
                p.evaluate('Math.random=()=>0.04')
                p.locator('#actions .primary').click()
                p.locator('.receipt').wait_for(timeout=3000)
                assert p.locator('.receipt .big').inner_text()=='96%'
                assert all(x in p.locator('.caution').inner_text()
                           for x in ['31%','80%','93%','Hiscox','Cybereason','CrowdStrike'])
                assert p.locator('#actions .primary').inner_text()=='Choose a response'
                p.locator('.language').click()
                assert p.locator('#actions .primary').inner_text()=='대응 방법 선택하기'
                p.locator('#actions .primary').click()
                assert p.locator('article').get_attribute('data-id')=='22'
            p.close()
        br.close()
    assert not errors,errors[:15]
    print("PASS bilingual instructions, offline search guidance, 34 scenes, feedback, history, scores, results and wheel")


if __name__=='__main__':
    main()
