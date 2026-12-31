"""Regenerate the self-contained bilingual interactive story without any remote assets."""
from localize import translations
from pathlib import Path
import base64
import json
import runpy
base=Path(__file__).resolve().parent
root=base.parent
runpy.run_path(str(base/'story.py'),run_name='__main__')
book=json.loads((root/'build'/'oneclick'/'story.json').read_text('utf8'))
book['en']=translations(book)
book['demo_report']=(root/'release'/'props'/'report.txt').read_text('utf8')
out=root/'release'
out.mkdir(parents=True,exist_ok=True)
page=(base/'player.html').read_text('utf8')
for filename,key in [('sound.js','SOUND'),('submission.js','SUBMISSION'),('engine.js','ENGINE')]:
    page=page.replace('__'+key+'__',(base/filename).read_text('utf8'))
page=page.replace('__VIGNETTE__',(base/'capsule-art.svg').read_text('utf8').replace("'","&#39;").replace('\n',' '))
page=page.replace('__STORY__',json.dumps(book,ensure_ascii=False).replace('</','<\\/'))
for asset in ['night','alert','dawn','poster']:
    data=base64.b64encode((base/'art'/(asset+'.png')).read_bytes()).decode('ascii')
    page=page.replace('__'+asset.upper()+'__','data:image/png;base64,'+data)
# Keep the downloadable page byte-identical to the Windows WebView resource.
(out/'gamestart.html').write_text(page, encoding='utf8', newline='\r\n')
print('Built',len(page),'characters /',len(book['scenes']),'scenes')
