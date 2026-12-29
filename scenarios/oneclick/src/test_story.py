"""Exercise the offline Korean guide, including every ending and score replacement."""
from itertools import permutations, product
from pathlib import Path

from playwright.sync_api import sync_playwright

HTML = Path(__file__).resolve().parents[1] / "release" / "gamestart.html"
# Independent zero-based answers, including an intentionally unordered multi-selection.
BEST = {4: 0, 8: [2, 0, 1], 9: 2, 11: 1, 12: 2, 23: 2, 24: 1, 25: 2, 26: 2, 27: 0}


def route(edits=None, *, sample=3, reroll=None, stop=None, replay=False):
    answers = {**BEST, **(edits or {})}
    ending = (33 if answers.get(28) else 31 if answers[12] != 2 else
              32 if answers[26] != 2 else 30 if answers[9] != 2 else 29)
    outcome = sample if reroll is None else reroll
    wheel = [5, 6 if outcome < 4 else 7] if answers[4] == 1 else []
    plan = [*range(4 if replay else 1, 5), *wheel, *range(8, 29), ending, 34]
    correct = [n for n in BEST if (sorted(answers[n]) == [0, 1, 2] if n == 8 else answers[n] == BEST[n])]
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
        assert(!one('.published') || n===21, 'Premature group chat');
        assert(!one('.arrivals') || n===20, 'Premature sign-in alert');
        if ([1,2,3,14,16,17,18].includes(n)) {
            assert(all('#actions button').length===1 && text('#actions')===(isEnglish?'Next':'다음단계'), 'Manual guide '+code);
        }
        if (n===3 || n===15) assert(text('.wry').includes(n===3?'ransomware':'keylogger'), 'Filename '+code);
        if (n===20) assert(['23:10','23:15'].every(t=>text('.arrivals').includes(t)), 'Sign-in times');
        if (n===19 || n===21) assert(text(n===19?'.draftLine':'.published'), 'Story-only sentence '+code);
        if (n===5) {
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
            check(value<4 ? 6 : 7);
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
        if (n===5) {
            await spin(sample);
            if (reroll!==null) {
                click('footer .previous');
                check(5);
                await spin(reroll);
            }
            continue;
        }
        if (n===8) {
            assert(one('#actions .primary').disabled, 'Empty puzzle enabled');
            for(const i of answer) click('#actions .choice', i);
            meter();
            click('#actions .primary');
        } else click('#actions button',answer);
        if (n in answers && n!==28) {
            count++;
            if (correct.includes(n)) score+=10;
            assert(one('#actions .result'), 'Missing feedback '+id(n));
            meter();
        }
        if (one('#actions .result')) click('#actions .primary');
    }
    assert(count===10 && score===correct.length*10, 'Incorrect question count');
    assert(text('#results .score')===score+'/100', 'Result score');
    assert(all('#results .item').length===10, 'Duplicate or missing decisions');
    const first=correct.filter(n=>n<=12).length*10;
    const totals=all('#results .stats b').map(b=>b.textContent.replace(/\s+/g,''));
    assert(totals.join()===[first+'/50',(score-first)+'/50'].join(), 'Category totals');
    assert(text('#results h1').includes('END'+id(ending-28)), 'Wrong ending');
    return plan;
}
"""


PUZZLE = r"""cases => {
    const one = s => document.querySelector(s);
    const all = s => [...document.querySelectorAll(s)];
    const assert = (ok, note) => { if (!ok) throw Error(note); };
    const click = (s, i=0) => {
        const button=all(s)[i];
        assert(button && !button.disabled, 'Unavailable '+s+' #'+i);
        button.click();
    };
    const en = () => document.documentElement.lang==='en';
    const setLanguage = language => { if(en()!==language) click('.language'); };
    const meter = (score, count) => {
        assert(one('#liveScore').textContent.replace(/\s/g,'')===score+'/100', 'Puzzle score');
        assert(one('#quizCount').textContent.replace(/\s/g,'')===count+'/10', 'Puzzle count');
    };
    const empty = () => {
        assert(one('article').dataset.id==='08', 'Back must return to scene 08');
        assert(!all('#actions .picked').length && one('#actions .primary').disabled,
               'Back must clear the previous selection');
        meter(10,1);
    };
    const choose = choices => {
        for(const [position, index] of choices.entries()) {
            click('#actions .choice',index);
            if(position===0) { click('.language'); click('.language'); }
        }
        assert(all('#actions .choice').every((button,index)=>
            (button.getAttribute('aria-pressed')==='true')===choices.includes(index)),
            'Language switch lost selected items');
        meter(10,1);
        click('#actions .primary');
    };
    const verdict = choices => {
        const correct=choices.length===3 && [0,1,2].every(i=>choices.includes(i));
        const feedback=one('.result').cloneNode(true);
        feedback.querySelector('b').remove();
        const body=feedback.textContent;
        assert(body.trim() && !/undefined/.test(body), 'Missing selection feedback');
        if(en()) assert(!/[가-힣]/.test(body), 'Untranslated selection feedback');
        if(!correct) {
            const missing=[0,1,2].filter(i=>!choices.includes(i));
            const names=en()?['Ethernet','Wi-Fi','External drive for experiments']:
                             ['유선망','와이파이','실험용 외장 저장장치'];
            for(const [index,name] of names.entries())
                assert(body.includes(name)===missing.includes(index), 'Wrong missing connection: '+name);
            assert(body.includes(en()?'Still connected:':'연결이 아직 남아 있습니다.')===Boolean(missing.length),
                   'Must not claim connections remain when all three were selected');
            assert(body.includes(en()?'There is no need to select the monitor.':'모니터는 분리 대상으로 고를 필요가 없습니다.')===choices.includes(3),
                   'Monitor explanation does not match selection');
        }
        meter(correct?20:10,2);
    };
    for(const {choices, english} of cases) {
        empty();
        setLanguage(english);
        choose(choices);
        verdict(choices);
        click('.language'); verdict(choices);
        click('.language'); verdict(choices);
        // Back while feedback is pending must undo the score and permit a fresh answer.
        click('footer .previous'); empty();
        choose([...choices].reverse()); verdict(choices);
        click('#actions .primary');
        assert(one('article').dataset.id==='09', 'All puzzle answers must keep the same branch');
        // Back from the following scene must remove the committed answer as well.
        click('footer .previous'); empty();
    }
    setLanguage(false);
    click('header nav button',all('header nav button').length-1);
    click('#modal .primary');
    assert(one('#poster'), 'Restore title screen for full routes');
    return cases.length;
}"""


def main():
    errors, seen, endings = [], set(), set()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel='chrome', headless=True)
        page = browser.new_page(reduced_motion='reduce')
        page.on('pageerror', lambda exc: errors.append(str(exc)))
        for pattern in ('http://**/*', 'https://**/*'):
            page.route(pattern, lambda r: (errors.append(r.request.url), r.abort()))
        page.goto(HTML.as_uri())

        # Every nonempty subset, every click order, and both starting languages.
        # Reach the puzzle using real buttons, with exactly one prior 10-point answer.
        assert page.evaluate(PLAY, route(stop=8)) == 8
        puzzle_cases = [dict(choices=list(choices), english=english)
                        for size in range(1,5) for choices in permutations(range(4),size)
                        for english in (False,True)]
        assert page.evaluate(PUZZLE, puzzle_cases) == 128

        def play(**kwargs):
            case = route(**kwargs)
            seen.update(page.evaluate(PLAY, case))
            endings.add(case['ending'])

        # All priority combinations, plus a deliberately wrong run and two fresh draws.
        for i, (late, unchecked, missed, extend) in enumerate(product((0, 1), repeat=4)):
            if i:
                page.locator('#results .primary').click()
            play(edits={9: 0 if late else 2, 12: 0 if unchecked else 2,
                        26: 0 if missed else 2, 28: extend})
        play(edits={4: 2, 8: [3], 9: 1, 11: 0, 12: 1, 23: 1, 24: 0, 25: 1, 26: 1, 27: 2}, replay=True)
        play(edits={4: 1, 8: [0]}, sample=3, reroll=4, replay=True)
        play(edits={4: 1}, sample=99, reroll=0, replay=True)
        play(replay=True)
        browser.close()
    assert seen == set(range(1,35)) and endings == set(range(29,34))
    assert not errors, errors
    print('PASS 34 scenes, 5 endings, 10 live scores, 0/100 and 100/100, redraws and replay; '
          '15 puzzle subsets in all click orders and both languages (128 cases), feedback, Back and scoring')


if __name__ == '__main__':
    main()
