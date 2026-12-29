'use strict';
const $=s=>document.querySelector(s), main=$('main'), modal=$('#modal'),bg=$('#bg');
const all=Object.fromEntries(book.scenes.map(s=>[s.id,s]));
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const pad=n=>String(n).padStart(2,'0');
let scene, historyLog=[], pending, selected=[], soundOn=false, roll=null, spinning=false;
// All choices, score and branching state stay in the original language.
let english=false;
const t=(ko,en)=>english?en:ko;
const tr=value=>english?(book.en[value]??value):value;
const tx=value=>esc(tr(value));
function labelText(value){
  if(!english)return esc(value);
  return esc(book.en[value]??value.split(/( \+ | → )/).map(tr).join(''));
}
function langButton(){
  const name=t('English','한국어');
  return `<button type="button" class="language" title="${name}" aria-label="${name}" lang="${t('en','ko')}" onclick="toggleLanguage()"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><circle cx="12" cy="12" r="9.5"/><ellipse cx="12" cy="12" rx="4.4" ry="9.5"/><path d="M2.5 12h19"/></svg><span>${name}</span></button>`;
}
function toggleLanguage(){
  if(spinning || modal.open)return;
  const y=scrollY, fromKey=document.activeElement?.matches('.language');
  english=!english;
  document.documentElement.lang=t('ko','en');
  document.title='ONECLICK  |  '+tr('보내지 않은 문장');
  $('#modal .head button').textContent=t('닫기 ×','Close ×');
  if($('#poster'))poster();
  else if($('#howto'))howTo();
  else if($('#results')){
    const expanded=$('#results details').open;
    results();
    $('#results details').open=expanded;
  } else {
    show(scene.id,true);
  }
  if(fromKey) $('.language').focus({preventScroll:true});
  scrollTo(0,y);
}
const get=id=>historyLog.find(r=>r.id===id);
const hit=id=>get(id)?.points===10;
const audio=effect=>{if(soundOn)storyAudio.play(effect)};
const soundLabel=()=>soundOn?t('소리 켜짐','Sound on'):t('소리 꺼짐','Sound off');
function toggleSound(){
  soundOn=!soundOn;storyAudio.enable(soundOn);
  document.querySelectorAll('.sound').forEach(b=>{b.textContent=soundLabel();b.setAttribute('aria-pressed',soundOn)});
  if(soundOn)audio('coffee');
}
const soundButton=()=>`<button class="sound" aria-pressed="${soundOn}" onclick="toggleSound()">${soundLabel()}</button>`;
function poster(){
  if(spinning)return;
  modal.close();bg.className='';document.body.className='';scene=null;historyLog=[];pending=null;roll=null;
  main.innerHTML=`<div id="poster"><img src="__POSTER__" alt="ONECLICK. One click can change everything."><button id="start" class="primary" onclick="playStart()">GAME START</button><div class="settings">${langButton()}${soundButton()}</div><p>${tx('실제 아이디와 비밀번호는 입력하지 마세요.')}</p></div>`;
  scrollTo(0,0);
}
function playStart(){
 audio('start');
 howTo();
}
function howTo(){
 const block=(n,title,text)=>`<li><span>${n}</span><div><strong>${title}</strong><p>${text}</p></div></li>`;
 main.innerHTML=`<section id="howto">
 <div class="howNav"><span class="brand">ONE<b>CLICK</b></span>${langButton()}${soundButton()}</div>
 <div class="howMain"><div class="howKicker">${t('체험 안내','QUICK GUIDE')} <i></i> ${t('약 8~12분','8–12 MIN')}</div>
 <h1>${t('플레이 방법','How to play')}</h1><ol>
 ${block('01',t('오른쪽 위의 안내를 따라가세요','Follow the guide at the top right'),t('파일 이름이 나오면 바탕화면에서 직접 눌러 보세요. 이 창은 잠시 최소화해도 돼요.','Select the named file on the desktop. You can minimize this window.'))}
 ${block('02',t('체험을 마치면 이 창으로 돌아오세요','Come back after each task'),t('작업 표시줄의 편지 아이콘을 누르고 ‘다음 단계’로 넘어가세요.','Select the envelope on the taskbar, then choose Next.'))}
 ${block('03',t('퀴즈 10문제, 한 문제당 10점','10 questions, 10 points each'),t('점수는 화면 위에 보여요. ‘이전’으로 돌아가면 그때부터 다시 채점해요.','See your score at the top. Going Back resets answers from that point.'))}
 </ol><p class="howSafe"><span aria-hidden="true">!</span>${t('실제 아이디, 비밀번호, 개인정보는 입력하지 마세요.','Never use real IDs, passwords or personal details.')}</p>
 <div class="howActions"><button class="subtle" onclick="poster()">← ${t('이전','Back')}</button><button id="begin" class="primary" onclick="show('01')">${t('체험 시작','Begin')}</button></div></div></section>`;
 scrollTo(0,0);
}
function situation(){
 return {open:hit('12')?0:1, warned:hit('26'),receipt:hit('26')?'6/6':'5/6'};
}
function route(s,i){
 if(s.id==='28'){
   const {open,warned}=situation();
   return i===1?'33':open?'31':!warned?'32':hit('09')?'29':'30';
 }
 if(s.id==='05')return roll<4?'06':'07';
 return s.options[i].target;
}
function meter(){
 const graded=(pending?[...historyLog,pending]:historyLog).filter(r=>r.points!=null);
 const score=graded.reduce((sum,r)=>sum+r.points,0);
 const bars=Array.from({length:10},(_,i)=>`<i class="${!graded[i]?'':graded[i].points?'correct':'incorrect'}"></i>`).join('');
 return `<span>${t('퀴즈','Quiz')} <b id="quizCount">${graded.length} / 10</b></span><div class="pips" aria-hidden="true">${bars}</div><span>${t('점수','Score')} <b id="liveScore">${score} / 100</b></span>`;
}
function header(){
 return `<header><div class="brand">ONE<b>CLICK</b></div><span class="flag">${t('보내지 않은 문장　 /　체험 진행 안내','The Unsent Message　 /　Guide')}</span>
 <nav>${langButton()}${soundButton()}<button onclick="logView()">${t('기록','History')}</button><button onclick="references(true)">${t('자료','Sources')}</button><button onclick="restart()">${t('처음','Restart')}</button></nav></header>`;
}
function restart(){
 if(spinning)return;
 popup(t('처음으로 돌아갈까요?','Return to the title screen?'),`<p>${t('현재 회차의 선택과 점수가 초기화됩니다.','This will clear your choices and score for this run.')}</p><button class="primary" onclick="poster()">${t('처음으로','Start over')}</button>`);
}
function popup(title,html){
 if(spinning)return;
 $('#caption').textContent=title;$('#info').innerHTML=html;
 if(!modal.open) modal.showModal();
 modal.scrollTop=0;
}
function references(full){
 const cards=book.sources.filter(x=>full||scene.refs.includes(x.id)).map(x=>`<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${x.id}　${tx(x.title)} ↗</a><p>${tx(x.body)}</p>`).join('');
 popup(full?t('참고 자료와 출처','Sources'):t('이 장면의 참고 자료','Sources for this scene'),`<p><small>${t('내용은 오프라인으로 읽을 수 있습니다. 제목을 누르면 인터넷에서 원문을 엽니다. 조사는 각각 대상과 질문이 다릅니다.','Read the summaries offline. Select a title to open the original online. The surveys asked different groups different questions.')}</small></p>${cards}`);
}
function logView(){
 popup(t('이번 회차의 기록','Your history'),`<small>${t('장면을 선택하면 그때로 돌아갑니다. 이후의 선택과 점수는 초기화됩니다.','Choose a scene to return to it. Your choices and points from that scene onward will be cleared.')}</small>`+
 (historyLog.length?[...historyLog].reverse().map(r=>`<button onclick="rewind('${r.id}')"><b class="num">${r.id}</b><span>${tx(all[r.id].title)}<br><small>${labelText(r.label)}</small></span><span class="go">↶</span></button>`).join(''):t('<p>아직 마친 장면이 없습니다.</p>','<p>No completed scenes yet.</p>')));
}
function goBack(){
 if(spinning)return;
 if(pending){show(scene.id);return}
 if(historyLog.length)rewind(historyLog.at(-1).id);
}
function rewind(id){
 if(spinning)return;
 let i=historyLog.findIndex(r=>r.id===id);if(i<0)return;
 historyLog=historyLog.slice(0,i);modal.close();audio('rewind');show(id);
}
function graph(){
 return `<svg viewBox="0 0 300 110" role="img" aria-label="${t('4시 17분에 선이 끊긴 그래프','A graph with a gap at 04:17')}"><path fill="none" stroke="#adc8ed44" d="M10 15H290 M10 45H290 M10 75H290"/><path fill="none" stroke="#88ecd3" stroke-width="3" d="M10 51L34 22L58 33L84 14L113 45L131 30 M169 44L184 35L215 54L242 24L267 45L290 22"/><path stroke="#fcc279" stroke-dasharray="3 4" d="M131 12V82 M169 12V82"/><text fill="#ffd092" x="150" y="30" text-anchor="middle">?</text><g fill="#c7d9ef" font-family="Consolas,monospace" font-size="12"><text x="10" y="101">04:16</text><text x="133" y="101">04:17</text><text x="254" y="101">04:18</text></g></svg>`
}
function panel(s){
 const box=(title,body)=>`<aside class="panel"><h3>${title}</h3>${body}</aside>`;
 const lists=(title,...items)=>box(title,items.map(item=>`<p>${item}</p>`).join(''));
 const id=s.id;
 if(id==='20'){
   const terminal='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M12 17v4m-5 0h10"/></svg>';
   const unusual='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2 1 21h22L12 2ZM12 9v5m0 3v.3"/></svg>';
   return '<aside class="panel arrivals"><h3>'+t('학회 로그인 기록　·　극 중 화면','Conference sign-ins　·　Fiction')+'</h3>'+
    '<div>'+terminal+'<time>23:10</time><b>'+t('408호 PC','Room 408 PC')+'</b><span>'+t('로그인 완료','Signed in')+'</span></div>'+
    '<div>'+unusual+'<time>23:15</time><b>'+t('새 기기','New device')+'</b><span>'+t('로그인 완료','Signed in')+'</span></div></aside>';
 }
 if(id==='34')return '<aside class="panel memento"><div class="picture">__VIGNETTE__</div><div>'+t('아아 두 잔. 얼음 많이.','Two iced Americanos. Extra ice.')+'</div></aside>';
 if(s.mode==='guide'){
   const everyday=['16','17','18'].includes(id);
   const caption=everyday?t('VM 바탕화면','VM desktop'):t('VM 바탕화면　 /　','VM desktop　 /　')+tx(s.task);
   const cue=s.cue?'<p>'+tx(s.cue)+'</p>':'';
   const go=everyday?t('실제 계정 정보와 개인정보는 입력하지 마세요.','Never enter real account details or personal data.'):t('체험 후 이 창에서 ‘다음 단계’를 눌러 주세요.','When you’re done, return here and select Next.');
   const name=id==='18'?t('메모장 · 새 메모','New note'):tx(s.item);
   return box(caption,'<div class="guideName">'+name+'</div>'+cue+'<small>'+go+'</small>');
 }
 switch(s.mode){
 case 'unsaved':return lists(t('재하의 메모장　 /　극 중 장면','Jaeha’s Notepad　 /　Story'),t('저장하시겠습니까?','Save this document?'),'<small>'+t('새 문서　 /　0자 남음','New document　 /　0 characters')+'</small>');
 case 'clear':return box(t('복원본　 /　report.txt','Restored　 /　report.txt'),graph()+'<p>'+t('열기 완료　 ✓','File opened　 ✓')+'</p><small>'+t('04:17　측정값 없음','04:17　No reading')+'</small>');
 case 'final':return lists(t('23:57　 /　학회 접수 현황','23:57　 /　Submission status'),situation().open?t('원고 대조　미완료','Proof check　Pending'):t('원고 대조　완료','Proof check　Complete'),t('수신 확인　','Replies　')+situation().receipt,t('학교 계정　보호 조치 완료','University account secured'));
 case 'lock':return box(t('407호 PC　 /　파일 열기 실패','Room 407　 /　File error'),'<p><b class="big">14 / 14</b>'+t('문서 잠김','documents locked')+'</p>');
 case 'spin':return `<aside class="panel spinPanel">${notice(s)}<div class="odds"><div class="wheel" aria-hidden="true"><div class="disc"></div></div><div class="legend"><h3>${t('돌림판　 /　가상 결과','Wheel　 /　Fictional outcomes')}</h3><p class="win"><b>4%</b>${t('논문 잠금 해제','Paper unlocked')}</p><p class="bad"><b>96%</b>${t('돈만 잃음','Money lost')}</p><p class="oddsExplanation">${t('조사의 나머지 96%는 부분 복구입니다. 이 게임에서는 ‘돈만 잃음’으로 연출합니다.','The other 96% in the survey recovered only part of their data. This game portrays them as “Money lost”.')}</p></div></div></aside>`;
 case 'receipt':return `<aside class="panel receipt ${id==='06'?'success':''}"><span class="big">${id==='06'?'4%':'96%'}</span><div><h3>${t('가상 결과','Simulation')}　/　−₩3,000,000</h3><strong>${id==='06'?t('해커가 논문의 잠금을 풀어 줬습니다.','The attacker unlocked your paper.'):t('돈만 잃고 논문은 여전히 잠겨 있습니다.','Your money is gone. The paper is still locked.')}</strong></div></aside>`;
 case 'case':return lists(t('보안팀　 /　기기 안내','Security　 /　Lab PCs'),t('407호　·　격리 중','Room 407　·　Isolated'),t('408호　·　점검한 예비 PC','Room 408　·　Checked spare PC'));
 }
 return '';
}
function notice(s){
 if(!s.notice)return '';
 const [headline,body,credit]=s.notice;
 return `<div class="caution" role="note"><div><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-linecap="round" stroke-width="2" aria-hidden="true"><path d="M12 3 1 21h22Z M12 10v4 M12 17v.2"/></svg><strong>${tx(headline)}</strong></div><p>${tx(body).replace(/(98\.6|31|93|80|83|4)%/g,'<b>$1%</b>').replaceAll('\n','</p><p>')}</p><button onclick="references(false)">${tx(credit)} ↗</button></div>`;
}
function updateMore(){
 const footer=$('footer'), actions=$('#actions');
 if(!footer || !actions)return;
 footer.classList.toggle('moreBelow',actions.getBoundingClientRect().bottom>footer.getBoundingClientRect().top+2);
}
window.addEventListener('scroll',updateMore,{passive:true});
window.addEventListener('resize',updateMore);
function show(id,refresh=false){
 scene=all[id];
 if(!refresh){selected=[];pending=null;if(id==='05')roll=null}
 const s=scene;
 const art=s.art||(['01'].includes(id)||s.chapter===0||s.chapter===2||s.chapter===3||s.chapter===5?'night':'alert');
 bg.className=art;document.body.className=art==='alert'?'danger':art==='dawn'?'morning':'';
 const lines=s.lines.map(([v,t])=>`<div class="row ${t.includes('실제 아이디와 비밀번호는')?'safetyLine':t.includes('정직하게')?'wry':t.startsWith('[윤재하]')?'published':t.startsWith('[가상 학회 알림]')?'alertLine':id==='19'&&t.includes('면접 답변보다')?'draftLine':''}"><span class="voice ${v==='나'?'me':v==='미상'?'warn':v==='서윤'?'you':''}">${tx(v)}</span><span>${tx(t)}</span></div>`).join('');
 const ch=book.chapters[s.chapter];
 main.innerHTML=header()+'<div id="meter" role="status">'+meter()+'</div>'+(s.mode==='spin'?'':panel(s))+`<article data-id="${s.id}" data-mode="${s.mode}"><div class="kicker">${pad(s.chapter+1)} 　${tx(ch.title)}　 /　<span class="time">${tx(s.time)}</span></div>
 <h1>${tx(s.title)}</h1><div class="dialogue">${lines}</div>${s.mode==='spin'?panel(s):s.id==='25'?'':notice(s)}<div id="actions" aria-live="polite"></div></article>
 <footer><div class="auth">${historyLog.length?`<button class="previous" aria-label="${t('이전 장면','Previous scene')}" onclick="goBack()">← ${t('이전','Back')}</button>`:''}${s.refs.length?`<button onclick="references(false)">${t('자료 카드','Sources')}　↗</button>`:''}</div><div class="track">${book.chapters.map((c,i)=>`<i class="${i<=s.chapter?'on':''}"></i>`).join('')}</div><span>${t('장면','Scene')} ${id}<span class="footBrand">　 /　ONECLICK ${t('체험 안내','Guide')}</span></span><button class="moreHint" onclick="scrollBy(0, innerHeight * .6)">${t('더 보기','More')} ↓</button></footer>`;
 if(pending)feedback();else actions();
 requestAnimationFrame(updateMore);
 if(refresh)return;
 scrollTo(0,0);
 const sound={'02':'paper','03':'lock','09':'ping','13':'paper','20':'ping','21':'send','24':'ping','27':'ping','29':'send','30':'send','31':'send','32':'send','33':'send','34':'coffee'}[id];
 if(sound)audio(sound);
}

const action=(title,cmd,disabled=false)=>`<button class="primary" ${disabled?'disabled':''} onclick="${cmd}">${tx(title)}</button>`;
function actions(){
 const s=scene,area=$('#actions');
 if(s.mode==='guide'){
   area.innerHTML=action(s.options[0].label,'pick(0)');
   return;
 }
 if(s.mode==='multi'){
   area.innerHTML=`<span class="pickAll">${t('해당하는 항목을 모두 선택하세요.','Select all that apply.')}</span>`+
    s.items.map((name,i)=>{
      const on=selected.includes(i);
      return `<button class="choice ${on?'picked':''}" aria-pressed="${on}" onclick="toggle(${i})"><b>${on?'✓':'◇'}</b><span>${tx(name)}</span></button>`;
    }).join('')+`<div class="tools">${action('선택 확정','submitPuzzle()',!selected.length)}<button class="subtle" onclick="selected=[];actions()">${t('다시 고르기','Reset')}</button></div>`;
   return;
 }
  area.innerHTML=s.options.length===1?action(s.options[0].label,s.mode==='spin'?'spin()':'pick(0)'):
 s.options.map((o,i)=>`<button class="choice" onclick="pick(${i})"><b>${pad(i+1)}</b><span>${tx(o.label)}</span></button>`).join('');
}
function toggle(i){
 if(pending||spinning)return;
 if(!selected.includes(i))selected.push(i);
 else selected=selected.filter(n=>n!==i);
 audio('tap');actions();
}
function submitPuzzle(){
 if(!selected.length||scene.mode!=='multi')return;
 const guess=[...selected].sort((a,b)=>a-b);
 const index=String(guess)===String(scene.solution)?1:String(guess)===String(scene.fallback)?0:2;
 pick(index,guess.map(i=>scene.items[i]).join(' + '),guess);
}
function spin(){
 if(scene?.mode!=='spin'||spinning||pending)return;
 spinning=true;
 // Each press, including one after Back, starts a fresh draw.
 roll=Math.floor(Math.random()*100);
 const reduced=matchMedia('(prefers-reduced-motion: reduce)').matches;
 $('.disc').style.transform=`rotate(${360*6-(roll-1.5)*3.6}deg)`;
 audio('spin');
 $('#actions').innerHTML=t('<p>결과를 확인하고 있습니다…</p>','<p>Checking the outcome…</p>');
 document.querySelectorAll('main button').forEach(b=>b.disabled=true);
 setTimeout(()=>{spinning=false;pick(0)},reduced?180:2750);
}
function pick(index,detail,choices=null){
 if(pending||spinning)return;
 const s=scene,o=s.options[index];
 pending={id:s.id,index,label:detail||o.label,points:o.points,to:route(s,index),selected:choices?[...choices]:null};
 if(!o.feedback){advance();return}
 feedback();
 $('#actions').scrollIntoView({block:'nearest'});
 requestAnimationFrame(updateMore);
}
function feedbackText(){
 const o=scene.options[pending.index];
 if(scene.id!=='08'||!pending.selected||o.points)return tx(o.feedback);
 const missing=scene.solution.filter(i=>!pending.selected.includes(i));
 const notes=[];
 if(missing.length){
   const names=missing.map(i=>tr(scene.items[i])).join(', ');
   notes.push(t(`${names} 연결이 아직 남아 있습니다. 빠뜨린 연결도 분리해야 합니다.`,
     `Still connected: ${names}. Disconnect these remaining connections too.`));
 }
 if(pending.selected.includes(3))notes.push(t('모니터는 분리 대상으로 고를 필요가 없습니다. 모니터를 꺼도 네트워크와 저장장치 연결은 끊어지지 않습니다.',
   'There is no need to select the monitor. Turning it off does not disconnect the network or storage.'));
 return esc(notes.join(' '));
}
function feedback(){
 $('#meter').innerHTML=meter();
 const o=scene.options[pending.index];
 const score=o.points===null?t('그때의 대화','Conversation'):o.points?t('이번 선택　+10점','Your choice　+10 pts'):t('이번 선택　0점','Your choice　0 pts');
 $('#actions').innerHTML=`<div class="result"><b>${score}　 /　${labelText(pending.label)}</b>${feedbackText()}</div>`+(scene.id==='25'?notice(scene):'')+action('다음 단계','advance()');
}
function advance(){
 if(!pending||spinning)return;
 const target=pending.to;historyLog.push(pending);pending=null;
 if(scene.id==='34'){results();return}
 show(target);
}
function results(){
 const decisions=historyLog.filter(r=>r.points!==null),ending=historyLog.find(r=>Number(r.id)>=29&&Number(r.id)<=33);
 const sum=items=>items.reduce((n,r)=>n+r.points,0);
 const group=(label,a,b)=>`<span>${label} <b>${sum(decisions.slice(a,b))} / ${(b-a)*10}</b></span>`;
 const reflection=decisions.some(r=>!r.points)?t('점수를 놓친 장면에서 당시 선택과 다른 대응을 비교할 수 있습니다.','Review the decisions where you missed points and compare your choices with other responses.'):t('열 문제를 모두 맞혔습니다. 오늘의 결정을 실제 상황에서도 기억해 주세요.','All ten answers were correct. Remember those choices if this happens to you.');
 const entries=decisions.map(r=>{
 const s=all[r.id], right=s.options.find(o=>o.points);
 return `<div class="item"><b>${r.id}　${tx(s.title)}　 /　${r.points}${t('점',' pts')}</b><p>${t('내 선택','You chose')}　${labelText(r.label)}</p>${r.points?'':`<p>${t('다시 고른다면','Consider')}　${tx(right.label)}</p>`}<button onclick="rewind('${r.id}')">${t("여기서 다시 시작","Replay from here")} ↶</button></div>`;
 }).join('');
 main.innerHTML=header()+`<section id="results"><div class="kicker">ONECLICK　 /　${t('결과표','Results')}</div><h1>${tx(all[ending.id].title)}</h1>
 <div class="score">${sum(decisions)} <small>/ 100</small></div><div class="stats">${group(t('랜섬웨어 대응','Ransomware response'),0,5)}${group(t('키로거와 계정 보호','Keyloggers and account safety'),5,10)}</div>
 <h2>${t('내일을 위한 한 가지','One thing for tomorrow')}</h2><p>${t('오늘 잃어버리면 가장 곤란할 파일을 마지막으로 백업에서 직접 열어 본 건 언제인가요?','Think of the file you’d hate most to lose today. When did you last open a copy of it from your backup?')}</p>
 <p style="margin:18px 0">${t('의심되는 PC의 사용을 멈추고 네트워크와 외장 저장장치를 분리하세요. 다른 기기로 보안팀에 알리고 안전한 기기에서 계정을 보호하세요. 국내 해킹·개인정보침해 상담은 국번 없이 <b>118</b>입니다.','Stop using the affected PC. Disconnect it from the network and external storage. Notify security from another device and secure your accounts from a trusted one. In South Korea, call <b>118</b> for help with hacking or privacy incidents.')}</p>
 <p>${reflection}</p><details><summary>${t('내 선택 10개 확인하기','Review all 10 choices')}</summary>${entries}</details>
 <div class="tools"><button class="subtle" onclick="rewind('04')">${t('룰렛 갈림길로','The ransom decision')}</button><button class="subtle" onclick="rewind('09')">${t('연구실 경고부터','Warn the lab')}</button><button class="subtle" onclick="rewind('14')">${t('두 번째 클릭부터','The second click')}</button><button class="subtle" onclick="rewind('28')">${t('제출 결정부터','Submission decision')}</button></div>
 ${action('처음 화면으로','poster()')}</section>`;
 scrollTo(0,0);
}
poster();
