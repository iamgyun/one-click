"""Offline regression tests for the ONECLICK disconnect exercise, grading and endings.

Run with python -B -X utf8 src/test_review.py from the ONECLICK directory.
"""
import json
from itertools import permutations
from pathlib import Path

from playwright.sync_api import sync_playwright

from test_story import HTML, PLAY, route


# Exercise the actual buttons, including Back from a pending and a committed answer.
DISCONNECT = r"""({orders,explanations}) => {
    const names = {
        ko: ['유선망', '와이파이', '실험용 외장 저장장치', '모니터'],
        en: ['Ethernet', 'Wi-Fi', 'External drive for experiments', 'Monitor']
    };
    const decisions = {
        ko: {missed:'분리 누락', extra:'불필요한 선택', disconnect:'분리 선택', leave:'그대로 두기'},
        en: {missed:'Missed', extra:'Unnecessary', disconnect:'Disconnect', leave:'Leave connected'}
    };
    const node = s => document.querySelector(s);
    const nodes = s => Array.from(document.querySelectorAll(s));
    const lang = () => document.documentElement.lang;
    const choices = '#actions .choice', submit = '#actions .primary';
    const back = 'footer .previous';
    const seen = new Map(), reviewed = new Set();
    let order = [];
    const check = (ok, reason) => {
        if (!ok) throw Error('22 ' + lang() + ' [' + order + '] ' + reason);
    };
    const click = (selector, index=0) => {
        const b = nodes(selector)[index];
        check(b && !b.disabled, 'Unavailable ' + selector + ' #' + index);
        b.click();
    };
    const swap = () => {
        const target = lang() === 'ko' ? 'en' : 'ko';
        click('.language');
        check(lang() === target, 'Language did not switch to ' + target);
    };
    const meter = (count, score) => {
        for (const [s, expected] of [['#liveScore', score+'/100'], ['#quizCount', count+'/10']])
            check(node(s).textContent.replace(/\s/g, '') === expected, s + ' expected ' + expected);
        check(nodes('.pips .correct').length === score/10 &&
              nodes('.pips .incorrect').length === count-score/10, 'Incorrect meter marks');
    };
    const selection = indices => {
        check(node('article').dataset.id === '22', 'Expected scene 22');
        const buttons = nodes(choices);
        check(buttons.length === 4 && !node('#actions .result'), 'Expected four options');
        buttons.forEach((b,i) => {
            check(b.querySelector('span').textContent === names[lang()][i], 'Unexpected label ' + i);
            check(b.getAttribute('aria-pressed') === String(indices.includes(i)) &&
                  b.classList.contains('picked') === indices.includes(i), 'Wrong selection ' + i);
        });
        check(node(submit).disabled === !indices.length, 'Empty submission guard');
        meter(6,60);
    };
    // Verify both views independently, then compare their visible judgments and explanations.
    const inspect = root => {
        const sections = root.querySelectorAll('.connectionReview');
        check(sections.length === 1, 'Expected one connection review');
        const rows = sections[0].querySelectorAll('.connectionRow');
        check(rows.length === 4, 'All four items need individual feedback');
        const entries = [];
        for (const [i, name] of names[lang()].entries()) {
            const row = sections[0].querySelector('.connectionRow[data-item="'+i+'"]');
            const state = i === 3 ? (order.includes(i) ? 'extra' : 'ok')
                                  : (order.includes(i) ? 'ok' : 'missed');
            check(row?.dataset.state === state, name + ' expected ' + state + ', got ' + row?.dataset.state);
            const field = selector => {
                const el = row.querySelector(selector);
                const value = el?.innerText.trim();
                check(el?.getClientRects().length && value && !/undefined|《|》|\$\{/.test(value),
                      name + ' has no visible ' + selector);
                check(/[가-힣]/.test(value) === (lang() === 'ko'), name + ' wrong language: ' + value);
                return value;
            };
            check(field('.connectionName') === name, 'Incorrect connection name ' + i);
            const decision = field('.decision'), reason = field('.reason');
            const expected = state === 'ok' ? (i === 3 ? 'leave' : 'disconnect') : state;
            check(decision === decisions[lang()][expected], name + ' wrong decision: ' + decision);
            check(reason === explanations[lang()][i][state], name + ' wrong reason: ' + reason);
            entries.push({name,state,decision,reason});
        }
        check(new Set(entries.map(entry => entry.reason)).size === 4, 'Repeated item explanation');
        return JSON.stringify(entries);
    };
    const verify = () => {
        const en = lang() === 'en';
        const sorted = [...order].sort();
        const label = sorted.map(i => names[lang()][i]).join(' + ');
        const missing = [0,1,2].filter(i => !order.includes(i));
        const monitor = order.includes(3);
        const correct = !missing.length && !monitor;
        const result = node('#actions .result');
        const title = result?.querySelector(':scope > b')?.innerText.trim().replace(/\s+/g,' ');
        const verdict = en ? (correct ? 'Correct' : 'Incorrect') : (correct ? '정답' : '오답');
        const points = (correct ? '+10' : '0') + (en ? ' pts' : '점');
        check(title === verdict + ' ' + points + ' / ' + label, 'Incorrect choice summary: ' + title);
        const text = inspect(result);
        const key = lang() + '/' + sorted.join('');
        if (seen.has(key)) check(seen.get(key) === text, 'Feedback depends on click order');
        seen.set(key,text);
        meter(7,correct ? 70 : 60);
    };
    const review = () => {
        const sorted = [...order].sort();
        const key = lang() + '/' + sorted.join('');
        const correct = sorted.join('') === '012';
        const label = sorted.map(i => names[lang()][i]).join(' + ');
        const answer = nodes('#results .item')[6];
        check(answer?.querySelector('b').textContent.startsWith('22'), 'Missing scene 22 review');
        check(answer.querySelector('p').textContent.endsWith(label), 'Wrong final selection');
        check(inspect(answer) === seen.get(key), 'Review feedback changed');
        reviewed.add(key);
        check(node('#results .score').textContent.replace(/\s/g,'') === (correct ? '100/100' : '90/100'),
              'Wrong final score');
    };
    let count=0, reviews=0;
    for (const language of ['ko','en']) {
        if (lang() !== language) swap();
        check(lang() === language, 'Language did not switch');
        selection([]);
        click(choices,3); click(choices,3); selection([]);
        click(choices,0); click(choices,3); click('#actions .subtle'); selection([]);
        for (order of orders) {
            for (const [k,i] of order.entries()) {
                click(choices,i);
                if (!k) {
                    swap(); selection([i]); swap();
                }
                selection(order.slice(0,k+1));
            }
            click(submit); verify();
            swap(); verify(); swap(); verify();
            click(back); selection([]);
            for (const i of [...order].reverse()) click(choices,i);
            click(submit); verify(); click(submit);
            check(node('article').dataset.id === '23', 'Unexpected branch');
            meter(7,[...order].sort().join('') === '012' ? 70 : 60);
            click(back); selection([]);
            // Finish one representative order per subset and replay from its results row.
            if (order.join('') === [...order].sort().join('')) {
                order.forEach(i => click(choices,i)); click(submit); click(submit);
                for (const [id,i] of [[23,2],[24,0],[25,1],[26,2],[27,0],[28,0],[29,0],[34,0]]) {
                    check(node('article')?.dataset.id === String(id), 'Expected scene ' + id);
                    click('#actions button',i);
                    if (node('#actions .result')) click(submit);
                }
                node('#results details').open = true;
                review(); swap(); review(); swap(); review();
                reviews++;
                click('#results .item button',6); selection([]);
            }
            count++;
        }
    }
    check(seen.size === 30 && reviewed.size === 30, 'Expected 15 subsets per language in both views');
    return {count,reviews};
}"""


# Every verdict is first produced by a real choice in the game. Recombine those
# records to check the production router and results page without 4096 full plays.
MATRIX = r"""() => {
    const ids = ['11','12','13','14','15','18','22','23','25','26'];
    const right = [2,1,2,2,0,0,[1,2,0],2,1,2];
    const wrong = [0,0,0,0,1,2,[3],0,0,0];
    const trim = el => el.textContent.replace(/\s/g,'');
    const totals = [0,0,0,0,0];
    let runs = 0, mask = 0, submit = 0;
    const check = (ok, note) => {
        if (!ok) throw Error([document.documentElement.lang,mask,submit,note].join(' / '));
    };
    for (const language of ['ko','en']) {
        poster();
        if (document.documentElement.lang !== language) document.querySelector('.language').click();
        check(document.documentElement.lang === language, 'Language switch');
        const samples = ids.map((id,k) => [wrong[k],right[k]].map((answer,correct) => {
            show(id);
            const click = i => document.querySelectorAll('#actions .choice')[i].click();
            if (id === '22') {
                answer.forEach(click);
                document.querySelector('#actions .primary').click();
            } else click(answer);
            check(pending?.id === id && pending.points === 10*correct, 'Answer key ' + id);
            return pending;
        }));
        for (mask=0; mask<1024; mask++) {
            const hit = k => (mask >> k) & 1;
            const scores = ids.map((id,k) => 10*hit(k));
            const first = scores.slice(0,5).reduce((a,b)=>a+b);
            const second = scores.slice(5).reduce((a,b)=>a+b);
            for (submit=0; submit<2; submit++) {
                pending = null;
                historyLog = samples.map((pair,k) => pair[hit(k)]);
                const expected = submit ? 33 : !hit(9) ? 31 : !hit(3) ? 32 : hit(7) ? 29 : 30;
                const target = route(all['28'],submit);
                check(target === String(expected), 'Expected ending ' + expected + ', got ' + target);
                historyLog.push({id:target,points:null});
                results();
                const root = document.querySelector('#results');
                check(trim(root.querySelector('h1')).startsWith('END0'+(expected-28)), 'Ending title');
                check(trim(root.querySelector('.score')) === (first+second)+'/100', 'Score');
                check([...root.querySelectorAll('.stats b')].map(trim).join() ===
                      [first+'/50',second+'/50'].join(), 'Category marks');
                const rows = root.querySelectorAll('.item');
                check(rows.length === 10, 'Question count');
                rows.forEach((row,k) => {
                    const title = trim(row.querySelector('b'));
                    check(title.startsWith(ids[k]) && title.endsWith('/'+scores[k]+(language==='ko'?'점':'pts')),
                          'Item score ' + ids[k]);
                    check(row.querySelectorAll(':scope > p').length === 2-hit(k), 'Review hint ' + ids[k]);
                    if (ids[k] === '22') {
                        const states = [...row.querySelectorAll('.connectionReview .connectionRow')]
                            .sort((a,b) => a.dataset.item - b.dataset.item)
                            .map(item => item.dataset.state);
                        check(states.join() === (hit(k) ? 'ok,ok,ok,ok' : 'missed,missed,missed,extra'),
                              'Connection review states ' + states);
                    } else {
                        check(!row.querySelector('.connectionReview'), 'Unrelated review ' + ids[k]);
                    }
                });
                totals[expected-29]++;
                runs++;
            }
        }
    }
    return {runs,totals};
}"""


def main():
    orders = [list(p) for size in range(1, 5) for p in permutations(range(4), size)]
    source = Path(__file__).resolve().parent
    scenes = json.loads((source / "story.json").read_text("utf-8-sig"))["scenes"]
    ko = next(s["explanations"] for s in scenes if s["id"] == "22")
    translations = {}
    for path in source.glob("en*.json"):
        translations.update(json.loads(path.read_text("utf-8-sig")))
    en = [{state: translations[text] for state, text in row.items()} for row in ko]
    assert len(ko) == 4 and all(set(row) == {"ok", "extra" if i == 3 else "missed"}
                                for i, row in enumerate(ko))
    errors = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(reduced_motion="reduce")
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        for pattern in ("http://**/*", "https://**/*"):
            page.route(pattern, lambda req: (errors.append(req.request.url), req.abort()))
        page.goto(HTML.as_uri())
        matrix = page.evaluate(MATRIX)
        assert matrix == {"runs": 4096, "totals": [256, 256, 1024, 512, 2048]}, matrix
        print("PASS 4096 grading and ending combinations, KO/EN", matrix, flush=True)
        page.reload()
        assert page.evaluate(PLAY, route(stop=22)) == 22
        checked = page.evaluate(DISCONNECT, {"orders": orders, "explanations": {"ko": ko, "en": en}})
        assert checked == {"count": 128, "reviews": 30}, checked
        browser.close()
    assert not errors, errors[:5]
    print("PASS scene 22, 128 KO/EN cases, 30 results, all four decisions and reasons, language switches, Back and reset")


if __name__ == "__main__":
    main()
