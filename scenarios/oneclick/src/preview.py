"""Build a portable rehearsal desktop. Its guide is the same self-contained game as the app."""
import json, html
from pathlib import Path
src=Path(__file__).resolve().parent
out=src.parent/'release'
page=(src/'preview.html').read_text('utf-8').replace('__DESKTOP_CSS__',(src/'desktop.css').read_text('utf8'))
game=(out/'gamestart.html').read_text('utf-8')
paper=(out/'props'/'report.txt').read_text('utf-8-sig')
paper='''<!doctype html><html lang="ko"><head><meta charset="utf-8">
<style>*{box-sizing:border-box}body{background:#f6f9fc;color:#142338;margin:0;padding:clamp(14px,4vw,32px);font:16px/1.75 "Malgun Gothic",sans-serif;word-break:keep-all}h2{font-size:20px}p{margin:1em 0}pre{margin:1em 0;font:clamp(10px,2.65vw,16px)/1.8 Consolas,monospace;overflow:auto;background:#e7eef7;padding:10px 5px}b{color:#125791}small{color:#49617c}</style></head><body>'''+''.join((
  '<small>'+html.escape(part)+'</small>' if i==0 else
  '<h2>'+html.escape(part.splitlines()[0])+'</h2>'+html.escape(' · '.join(part.splitlines()[1:])) if i==1 else
  '<pre>'+html.escape(part)+'</pre>' if part.startswith('시각') else
  '<p><b>'+html.escape(part.splitlines()[0])+'</b><br>'+html.escape(' '.join(part.splitlines()[1:]))+'</p>' if part.startswith('[') else
  '<small>'+html.escape(part.splitlines()[-1])+'</small>') for i,part in enumerate(paper.strip().split('\n\n')) )+'</body></html>'
props={'paper':paper, 'editor':(src/'notepad.html').read_text('utf8'),
       'reader':(src/'library.html').read_text('utf8')}
for name,filename in [('one','ransomware')]:
    props[name]=(out/'props'/(filename+'.html')).read_text('utf8')
    assert '<script' not in props[name]
page=page.replace('__PROPS__',json.dumps(props,ensure_ascii=False).replace('</','<\\/')).replace('__GAME__',html.escape(game,quote=True))
dest=out/'preview.html'
dest.write_text(page,encoding='utf-8',newline='\n')
print('Portable preview ready:',dest.stat().st_size)
