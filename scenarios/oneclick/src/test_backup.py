"""ONECLICK checks for the backup answer, its sources and the four connection explanations."""
from playwright.sync_api import sync_playwright
from test_story import HTML

CHECK = r"""language => {
    const one = sel => document.querySelector(sel);
    const list = sel => [...document.querySelectorAll(sel)];
    const ensure = (ok, label) => {
        if (!ok) throw Error(language+" "+innerWidth+"x"+innerHeight+" "+label);
    };
    const press = (sel,i=0) => list(sel)[i].click();
    const next = () => press('#actions .primary');
    const prev = () => press('footer .previous');
    const notes = () => list('.caution');
    const score = () => one('#liveScore').textContent.replace(/\s/g,'');
    const fit = label => {
        if (innerWidth < 360) return;
        const top = one('#meter').getBoundingClientRect().bottom;
        const end = one('footer').getBoundingClientRect().top;
        const bottom = Math.min(innerHeight, end);
        const start = one('#actions .result').getBoundingClientRect().top;
        const r = one('#actions .primary').getBoundingClientRect();
        ensure(start>=top-1 && r.bottom<=bottom+1, label+" clipped "+JSON.stringify([top,start,r.bottom,bottom]));
        ensure(document.documentElement.scrollWidth<=innerWidth+1, label+' overflow');
    };
    if (language !== document.documentElement.lang) toggleLanguage();
    poster();playStart();show('17');next();
    ensure(!notes().length && scene.id==='18', 'no warning before the choice');
    for (const alternative of [1,2]) {
        press('#actions .choice',alternative);
        ensure(!notes().length && score()==='0/100','no warning on other answers');
        prev();
    }
    press('#actions .choice',0);
    const verify = () => {
        const awards=one('#actions .result b').innerText;
        ensure(awards.includes(english?'Correct':'정답') && awards.includes('+10') && score()==='10/100','backup score');
        ensure(notes().length===2, 'expected two notes');
        const [recovery,theft]=notes();
        ensure(recovery.innerText.includes('1,107') && recovery.innerText.includes('4%') && recovery.innerText.includes('Sophos'), 'recovery note');
        ensure(['93%','83%','CrowdStrike',english?'Restoring files':'파일이 열려도 유출 위험은 남습니다.'].every(s=>theft.innerText.includes(s)), 'theft note');
        ensure(!one('.wheel'), 'no wheel for backup');
        for(const [i,refs] of [[0,['01']],[1,['03','05']]]){
           press('.caution button',i);
           const links=list('dialog[open] #info a').map(e=>e.textContent.slice(0,2));
           ensure(links.join()===refs.join(), 'wrong source in card '+i+' '+links);
           press('dialog .head button');
        }
        fit('backup');
    };
    verify(); toggleLanguage();verify();toggleLanguage();verify();
    prev();
    ensure(!notes().length && score()==='0/100', 'clean rollback');
    press('#actions .choice',1);next();
    ensure(scene.id==='19' && one('.wheel') && notes().length===1 && notes()[0].innerText.includes('4%'),'wheel notice');
    prev();press('#actions .choice',0);next();
    ensure(scene.id==='22' && score()==='10/100','backup skips payment');
    for(let mask=1;mask<=15;mask++){
        for(let i=0;i<4;i++) if(mask&(1<<i))press('#actions .choice',i);
        next();
        ensure(list('#actions .connectionRow').length===4, 'four rows');
        ensure(score()===(mask===7?'20/100':'10/100'),'score for '+mask);
        fit('22 mask '+mask);
        prev();
    }
    press('#actions .choice',0);next();next();
    press('#actions .choice',2);next();
    ensure(scene.id==='24' && !notes().length && !one('main').innerText.includes('93%'),'no warning in 24');
    next();
    press('#actions .choice',1);
    ensure(!notes().length && scene.id==='25','no repeat on restore');
    return 'PASS '+language+' '+innerWidth+'px, 18/19/22/24/25, source links, Back and all 15 layouts';
}"""

if __name__=='__main__':
    with sync_playwright() as pw:
        b=pw.chromium.launch(channel='chrome',headless=True)
        p=b.new_page(offline=True,reduced_motion='reduce')
        p.goto(HTML.as_uri()+'?compact=1')
        p.evaluate("async()=>{await document.fonts.ready;await document.querySelector('#poster img').decode()}")
        for w,h in [(400,554),(360,470),(345,435),(470,615),(980,710),(1366,768)]:
            p.set_viewport_size(dict(width=w,height=h))
            for lang in ['ko','en']:
                print(p.evaluate(CHECK,lang))
        b.close()
