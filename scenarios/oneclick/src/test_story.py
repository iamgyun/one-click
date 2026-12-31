"""Exercise the offline ONECLICK guide, including every ending and score replacement."""
from itertools import product
from pathlib import Path

from playwright.sync_api import sync_playwright

HTML = Path(__file__).resolve().parents[1] / "release" / "gamestart.html"
# Independent zero-based answers, including an intentionally unordered multi-selection.
BEST = {11: 2, 12: 1, 13: 2, 14: 2, 15: 0, 18: 0, 22: [2, 0, 1], 23: 2, 25: 1, 26: 2}


def route(edits=None, *, sample=3, reroll=None, stop=None, replay=False):
    answers = {**BEST, **(edits or {})}
    ending = (33 if answers.get(28) else 31 if answers[26] != 2 else
              32 if answers[14] != 2 else 30 if answers[23] != 2 else 29)
    outcome = sample if reroll is None else reroll
    wheel = [19, 20 if outcome < 4 else 21] if answers[18] == 1 else []
    plan = [*range(11 if replay else 1, 19), *wheel, *range(22, 29), ending, 34]
    correct = [n for n in BEST if (sorted(answers[n]) == [0, 1, 2] if n == 22 else answers[n] == BEST[n])]
    return dict(answers=answers, plan=plan, correct=correct, sample=sample, reroll=reroll,
                stop=stop, replay=replay, ending=ending)


# Batched DOM clicks also work inside the preview frame. No direct scene changes.
PLAY = r"""
async ({answers, plan, correct, sample, reroll, stop, replay, ending}) => {
    const one = s => document.querySelector(s);
    const all = s => [...document.querySelectorAll(s)];
    const assert = (ok, note) => {
        if (!ok) throw Error(note + ' / ' + one('main').textContent.slice(0, 250));
    };
    const click = (sel, i=0) => {
        const b = all(sel)[i];
        assert(b && !b.disabled, 'Unavailable ' + sel + ' #' + i);
        b.click();
    };
    const id = n => String(n).padStart(2,'0');
    const text = sel => one(sel)?.textContent.replace(/\s+/g, '') ?? '';
    const isEnglish = document.documentElement.lang === 'en';
    let score=0, count=0;
    const meter = () => {
        for (const [sel, value] of [['#liveScore', score+'/100'], ['#quizCount', count+'/10']]) {
            const el=one(sel);
            assert(el?.getClientRects().length && text(sel)===value, sel+' expected '+value+' got '+text(sel));
        }
        assert(all('#meter .pips .correct').length===score/10 &&
               all('#meter .pips .incorrect').length===count-score/10, 'Wrong score marks');
    };
    const check = n => {
        const code=id(n);
        assert(one('article')?.dataset.id===code, 'Expected scene '+code);
        assert(text('footer').includes((isEnglish?'Scene':'장면')+code), 'Footer '+code);
        assert(!/undefined|《|》/.test(text('.dialogue')), 'Missing dialogue '+code);
        assert(!one('main input,main textarea,main [contenteditable="true"],main form,main a[href]'), 'Unexpected entry or link');
        assert(!one('.published') || n===9, 'Premature group chat');
        assert(!one('.arrivals') || n===8, 'Premature sign-in alert');
        if ([1,2,4,5,6,16,17].includes(n)) {
            const guideAction=n===16?(isEnglish?'Simulatefilelock':'가상잠금실행'):(isEnglish?'Next':'다음단계');
            assert(all('#actions button').length===1 && text('#actions')===guideAction, 'Manual guide '+code);
        }
        if (n===3 || n===17) assert(text('.wry').includes(n===3?'keylogger':'ransomware'), 'Filename '+code);
        if (n===8) assert(['22:35','22:38'].every(t=>text('.arrivals').includes(t)), 'Sign-in times');
        const secret=isEnglish?'Ididn’tgettheretwentyminutesearlyeverydayforthebirds.':'내가매일스무분먼저온건,새때문이아니었다.';
        if (n<7) assert(!text('.dialogue').includes(secret),'Early disclosure '+code);
        if (n===7 || n===9) assert(text(n===7?'.draftLine':'.published').includes(secret), 'Story-only sentence '+code);
        if (n===13) assert(!one('.caution'), 'Hint must wait until the answer');
        if (n===6) assert(one('.safetyLine'), 'Missing safety warning '+code);
        if (n===19) {
            const note=one('.legend .bad + .oddsExplanation');
            assert(note && note.textContent.includes('96%'), 'Missing adjacent wheel explanation');
            assert(isEnglish ? /survey.*only part.*game.*Money lost/.test(note.textContent)
                             : /조사.*부분 복구.*게임.*돈만 잃음/.test(note.textContent), 'Survey versus fictional outcome');
        }
        meter();
    };
    const spin = async value => {
        const random = Math.random;
        try {
            Math.random=()=>value/100;
            click('#actions .primary');
            assert(!one('#actions button:enabled'), 'Double spin allowed');
            for(let i=0; i<100 && !one('.receipt'); i++) await new Promise(r=>setTimeout(r,30));
            check(value<4 ? 20 : 21);
            assert(text('.receipt .big')===(value<4?'4%':'96%'), 'Wrong wheel result');
        } finally { Math.random=random; }
    };
    if (replay) {
        one('#results details').open=true;
        click('#results .item button',0);
    } else {
        assert(text('#start')==='GAMESTART','Title');
        click('#start');
        assert(one('#howto') && !one('article[data-id]'), 'Missing instructions');
        assert(all('#howto li').length===3 && text('#howto .howSafe'), 'Missing guide or safety warning');
        click('#begin');
    }
    for (const n of plan) {
        check(n);
        if (n===stop) return n;
        const answer=answers[n] ?? 0;
        if (n===19) {
            await spin(sample);
            if (reroll!==null) {
                click('footer .previous');
                check(19);
                await spin(reroll);
            }
            continue;
        }
        if (n===22) {
            assert(one('#actions .primary').disabled, 'Empty puzzle enabled');
            for(const i of answer) click('#actions .choice', i);
            meter();
            click('#actions .primary');
        } else click('#actions button',answer);
        if (n in answers && n!==28) {
            count++;
            if (correct.includes(n)) score+=10;
            assert(one('#actions .result'), 'Missing feedback '+id(n));
            if (n===13) assert(text('.caution').includes('98.6%'),'Missing feedback source');
            meter();
        }
        if (one('#actions .result')) click('#actions .primary');
    }
    assert(count===10 && score===correct.length*10, 'Incorrect question count');
    assert(text('#results .score')===score+'/100', 'Result score');
    assert(all('#results .item').length===10, 'Duplicate or missing decisions');
    const first=correct.filter(n=>n<=15).length*10;
    const totals=all('#results .stats b').map(b=>b.textContent.replace(/\s+/g,''));
    assert(totals.join()===[first+'/50',(score-first)+'/50'].join(), 'Category totals');
    assert(text('#results h1').includes('END'+id(ending-28)), 'Wrong ending');
    return plan;
}
"""


def main():
    errors, seen, endings = [], set(), set()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(reduced_motion='reduce')
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        for pattern in ('http://**/*', 'https://**/*'):
            page.route(pattern, lambda r: (errors.append(r.request.url), r.abort()))
        page.goto(HTML.as_uri())

        def play(**kwargs):
            case = route(**kwargs)
            seen.update(page.evaluate(PLAY, case))
            endings.add(case['ending'])

        # All priority combinations, plus a deliberately wrong run and two fresh draws.
        for i, (late, unchecked, missed, extend) in enumerate(product((0, 1), repeat=4)):
            if i:
                page.locator('#openSafety').click()
                assert page.locator('#safety .rule').count()==2
                page.locator('#safety .primary').click()
            play(edits={23: 0 if late else 2, 26: 0 if unchecked else 2,
                        14: 0 if missed else 2, 28: extend})
        play(edits={11: 1, 12: 0, 13: 1, 14: 1, 15: 2, 18: 2, 22: [3], 23: 1, 25: 0, 26: 1}, replay=True)
        play(edits={18: 1, 22: [0]}, sample=3, reroll=4, replay=True)
        play(edits={18: 1}, sample=99, reroll=0, replay=True)
        play(replay=True)
        browser.close()
    assert seen == set(range(1,35)) and endings == set(range(29,34))
    assert not errors, errors
    print('PASS 34 scenes, 5 endings, 10 live scores, 0/100 and 100/100, redraws and replay')


if __name__ == '__main__':
    main()
