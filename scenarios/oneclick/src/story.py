"""Validate the shared ONECLICK script and generate input for app, PDF and DOCX."""
from pathlib import Path
import json
base = Path(__file__).resolve().parent
story = json.loads((base/'story.json').read_text(encoding='utf8'))
scenes = story['scenes']
ids = [s['id'] for s in scenes]
assert ids == [f'{n:02}' for n in range(1,35)]
assert len(story['chapters']) == 6
quizzes = [s for s in scenes if any(o['points'] is not None for o in s['options'])]
assert [s['id'] for s in quizzes] == '11 12 13 14 15 18 22 23 25 26'.split()
assert all(sorted(o['points'] for o in s['options']) == [0,0,10] for s in quizzes)
assert all(set(s['refs']) <= {r['id'] for r in story['sources']} for s in scenes)
assert all(o['target'] in ids for s in scenes if s['id'] not in ('19','28','34') for o in s['options'])
assert [s['item'] for s in scenes if s['mode']=='guide']==['report.txt','keylogger','메모장','브라우저','메모장','RansomwareDemo.exe','report.txt']
if __name__ == '__main__':
    dest = base.parent/'build'/'oneclick'
    dest.mkdir(parents=True,exist_ok=True)
    (dest/'story.json').write_text(json.dumps(story,ensure_ascii=False,indent=2),encoding='utf8')
