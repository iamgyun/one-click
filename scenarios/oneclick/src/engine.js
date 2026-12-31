'use strict';
const $=s=>document.querySelector(s), main=$('main'), modal=$('#modal'),bg=$('#bg');
const all=Object.fromEntries(book.scenes.map(s=>[s.id,s]));
const esc=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const pad=n=>String(n).padStart(2,'0');
let scene, historyLog=[], pending, selected=[], soundOn=false, roll=null, spinning=false;
// These are fixed fictional strings bundled into the player. No desktop file is read or changed.
const fakeDocuments=[
 {name:'report.txt',content:book.demo_report},
 {name:'observations.csv',content:'time,call_count,note\n04:16,2,recorded\n04:17,,no reading\n04:18,3,recorded\n'},
 {name:'review-notes.txt',content:'ONECLICK fictional review notes\nCheck the missing 04:17 reading against the paper copy.\n'},
];
const fakeFiles=(()=>{
 const encoder=new TextEncoder(),decoder=new TextDecoder('utf-8',{fatal:true});
 const files=fakeDocuments.map(file=>({name:file.name,original:encoder.encode(file.content),bytes:null}));
 let phase='ready';
 function reset(){for(const file of files)file.bytes=file.original.slice();phase='ready'}
 function lock(){
  if(phase==='locked')return;
  for(const file of files)for(let i=0;i<file.bytes.length;i++)file.bytes[i]^=0xFF;
  phase='locked';
 }
 function restore(next='restored'){
  if(phase==='locked')for(const file of files)for(let i=0;i<file.bytes.length;i++)file.bytes[i]^=0xFF;
  if(files.some(file=>file.bytes.length!==file.original.length||file.bytes.some((byte,i)=>byte!==file.original[i])))throw Error('Fictional file restore mismatch');
  phase=next;
 }
 function find(name){return files.find(file=>file.name===name)}
 reset();
 return {reset,lock,restore,phase:()=>phase,
  read:name=>{const file=find(name);return file&&phase!=='locked'?decoder.decode(file.bytes):null},
  preview:name=>{const file=find(name);return file?Array.from(file.bytes.slice(0,32),byte=>byte.toString(16).padStart(2,'0').toUpperCase()).join(' '):''},
  bytes:name=>{const file=find(name);return file?file.bytes.slice():null},
 };
})();
function syncFakeFiles(id){
 fakeFiles.reset();
 for(const record of historyLog){
  if(record.id==='16')fakeFiles.lock();
  if(record.id==='20')fakeFiles.restore('unverified');
  if(record.id==='26')fakeFiles.restore('restored');
 }
 if(id==='20')fakeFiles.restore('unverified');
 if(Number(id)>=27)fakeFiles.restore('restored');
}
function openFakeFile(name){
 const file=fakeDocuments.find(item=>item.name===name);
 if(!file)return;
 const locked=fakeFiles.phase()==='locked';
 popup(file.name,locked
  ?`<p>${t('가상 파일이 잠겨 내용을 읽을 수 없습니다. 아래는 전체 내용을 메모리에서 XOR 255로 바꾼 뒤 앞부분만 보여 주는 연출입니다.','This fictional file is locked. All bytes were transformed in memory with XOR 255; only a preview is shown.')}</p><pre class="mockPreview">${fakeFiles.preview(name)}</pre>`
  :`<p>${t('체험 앱에 내장된 가상 문서입니다. 실제 파일은 열지 않습니다.','This fictional document is bundled in the player. No disk file is opened.')}</p><pre class="mockPreview">${esc(fakeFiles.read(name))}</pre>`);
}
function fakeFileList(id){
 const phase=fakeFiles.phase(),locked=phase==='locked';
 const status=phase==='ready'?t('읽기 가능','Readable'):locked?t('잠김 · XOR 255 연출','Locked · XOR 255 simulation'):phase==='unverified'?t('잠금 해제 · 검증 전','Unlocked · Unverified'):t('복구본 확인','Recovered copy');
 const warnings=Number(id)<26?[]:[
   [hit('22'),t('연결 분리 완료','Connections isolated'),t('연결 분리 확인 필요','Check isolation')],
   [hit('23'),t('발생 시각 기록 완료','Incident time recorded'),t('신고 기록 보완 필요','Complete incident notes')],
   [hit('25'),t('분리 백업 확인','Offline backup checked'),t('백업 출처 재확인 필요','Recheck backup source')],
   ...(id==='26'?[]:[[hit('26'),t('표 7 대조 완료','Table 7 verified'),t('표 7 추가 대조 필요','Verify Table 7')]]),
 ];
 return `<details class="mockDesktop" data-file-state="${phase}"><summary class="mockBar" title="${status}"><span>${t('가상 문서 3개','3 fictional files')}</span><b>${phase==='ready'?t('읽기 가능','Readable'):locked?t('잠김','Locked'):phase==='unverified'?t('검증 전','Unverified'):t('복구됨','Restored')}</b></summary><div class="mockFiles">${fakeDocuments.map(file=>`<button type="button" class="mockFile" onclick="openFakeFile('${file.name}')"><span>${esc(file.name)}</span><small>${locked?t('잠김','Locked'):t('열기','Open')}</small></button>`).join('')}</div>${locked?`<code class="mockBytes">${fakeFiles.preview('report.txt')}</code>`:''}</details>${warnings.length?`<div class="mockChecks">${warnings.map(([ok,yes,no])=>`<span data-ok="${ok}">${ok?yes:no}</span>`).join('')}</div>`:''}<small>${t('앱 안의 가짜 데이터만 변합니다. 실제 문서와 Windows 배경은 바뀌지 않습니다.','Only fictional in-app data changes. No real file or Windows wallpaper changes.')}</small>`;
}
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
  document.title='ONECLICK  |  '+tr('새보다 먼저 온 이유');
  $('#modal .head button').textContent=t('닫기 ×','Close ×');
  if($('#poster'))poster();
  else if($('#howto'))howTo();
  else if($('#safety'))safetyPage();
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
const soundTrace = [4,8,15,7,19,30,11,6,15,42,23,10,18,8,4].map((height,i) => `<i style="height:${height}px;--beat:${i*65}ms"></i>`).join('');
function poster(){
  if(spinning||submission.locked())return;
  modal.close();bg.className='';document.body.className='';scene=null;historyLog=[];pending=null;roll=null;fakeFiles.reset();
  main.innerHTML=`<div id="poster"><img src="__POSTER__" alt="ONECLICK. One click can change everything."><div class="episode"><div aria-hidden="true">${soundTrace}</div><span>${tx(book.subtitle)}</span><div aria-hidden="true">${soundTrace}</div></div><button id="start" class="primary" onclick="playStart()">GAME START</button><div class="settings">${langButton()}${soundButton()}</div><p>${tx('실제 아이디와 비밀번호는 입력하지 마세요.')}</p></div>`;
  scrollTo(0,0);
}
function playStart(){
 audio('start');
 howTo();
}
function howTo(){
 const disabled=submission.busy()?'disabled':'';
 const block=(n,title,text)=>`<li><span>${n}</span><div><strong>${title}</strong><p>${text}</p></div></li>`;
 main.innerHTML=`<section id="howto">
 <div class="howNav"><span class="brand">ONE<b>CLICK</b></span>${langButton()}${soundButton()}</div>
 <div class="howMain"><div class="howKicker">${t('체험 안내','GUIDE')} <i></i> ${t('약 8~12분','8–12 MIN')}</div>
 <h1>${t('플레이 방법','How to play')}</h1><ol>
 ${block('01',t('407호 재하와 408호 서윤을 도와주세요','Help Jaeha in 407 and Seoyun in 408'),t('가상 문서 목록에서 원고를 열고 장면별 안내를 따라가세요.','Open the fictional paper in the file list and follow each scene.'))}
 ${block('02',t('활동을 마치면 안내 창으로 돌아오세요','Return to the guide after each task'),t('작업 표시줄의 편지 아이콘을 누르고 ‘다음 단계’로 넘어가세요.','Select the envelope on the taskbar, then choose Next.'))}
 ${block('03',t('퀴즈 10문제, 한 문제당 10점','10 questions, 10 points each'),t('점수는 화면 위에 보여요. ‘이전’으로 돌아가면 그때부터 다시 채점해요.','See your score at the top. Going Back resets answers from that point.'))}
 </ol><p class="howSafe"><span aria-hidden="true">!</span>${t('실제 아이디, 비밀번호, 개인정보는 입력하지 마세요.','Never use real IDs, passwords or personal details.')}</p>
 ${submission.panel()}
 <div class="howActions"><button class="subtle" onclick="poster()" ${disabled}>← ${t('이전','Back')}</button><button id="begin" class="primary" onclick="show('01')" ${disabled}>${t('체험 시작','Begin')}</button></div></div></section>`;
 scrollTo(0,0);
}
function situation(){
 return {open:hit('26')?0:1, warned:hit('14'),receipt:hit('14')?'6/6':'5/6'};
}
function route(s,i){
 if(s.id==='28'){
   const {open,warned}=situation();
   return i===1?'33':open?'31':!warned?'32':hit('23')?'29':'30';
 }
 if(s.id==='19')return roll<4?'20':'21';
 return s.options[i].target;
}
function meter(){
 const graded=(pending?[...historyLog,pending]:historyLog).filter(r=>r.points!=null);
 const score=graded.reduce((sum,r)=>sum+r.points,0);
 const bars=Array.from({length:10},(_,i)=>`<i class="${!graded[i]?'':graded[i].points?'correct':'incorrect'}"></i>`).join('');
 return `<span>${t('퀴즈','Quiz')} <b id="quizCount">${graded.length} / 10</b></span><div class="pips" aria-hidden="true">${bars}</div><span>${t('점수','Score')} <b id="liveScore">${score} / 100</b></span>`;
}
function header(){
 const locked=submission.locked();
 return `<header><div class="brand">ONE<b>CLICK</b></div><span class="flag">${t('새보다 먼저 온 이유　 /　체험 진행 안내','Why I Got Here Before the Birds　 /　Guide')}</span>
 <nav>${langButton()}${soundButton()}${locked?'':`<button onclick="logView()">${t('기록','History')}</button>`}<button onclick="references(true)" ${submission.busy()?'disabled':''}>${t('자료','Sources')}</button>${locked?'':`<button onclick="restart()">${t('처음','Restart')}</button>`}</nav></header>`;
}
function restart(){
 if(spinning||submission.locked())return;
 popup(t('처음으로 돌아갈까요?','Return to the title screen?'),`<p>${t('현재 회차의 선택과 점수가 초기화됩니다.','This will clear your choices and score for this run.')}</p><button class="primary" onclick="poster()">${t('처음으로','Start over')}</button>`);
}
function popup(title,html){
 if(spinning)return;
 $('#caption').textContent=title;$('#info').innerHTML=html;
 if(!modal.open) modal.showModal();
 modal.scrollTop=0;
}
function references(full,ids){
 const cards=book.sources.filter(x=>full||(ids||scene.refs).includes(x.id)).map(x=>`<a href="${esc(x.url)}" target="_blank" rel="noopener noreferrer">${x.id}　${tx(x.title)} ↗</a><p>${tx(x.body)}</p>`).join('');
 popup(full?t('참고 자료와 출처','Sources'):t('이 장면의 참고 자료','Sources for this scene'),`<p><small>${t('내용은 오프라인으로 읽을 수 있습니다. 제목을 누르면 인터넷에서 원문을 엽니다. 조사는 각각 대상과 질문이 다릅니다.','Read the summaries offline. Select a title to open the original online. The surveys asked different groups different questions.')}</small></p>${cards}`);
}
function logView(){
 if(submission.locked())return;
 popup(t('이번 회차의 기록','Your history'),`<small>${t('장면을 선택하면 그때로 돌아갑니다. 이후의 선택과 점수는 초기화됩니다.','Choose a scene to return to it. Your choices and points from that scene onward will be cleared.')}</small>`+
 (historyLog.length?[...historyLog].reverse().map(r=>`<button onclick="rewind('${r.id}')"><b class="num">${r.id}</b><span>${tx(all[r.id].title)}<br><small>${labelText(r.label)}</small></span><span class="go">↶</span></button>`).join(''):t('<p>아직 마친 장면이 없습니다.</p>','<p>No completed scenes yet.</p>')));
}
function goBack(){
 if(spinning||submission.locked())return;
 if(pending){show(scene.id);return}
 if(historyLog.length)rewind(historyLog.at(-1).id);
}
function rewind(id){
 if(spinning||submission.locked())return;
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
 if(id==='08'){
   const terminal='<svg viewBox="0 0 24 24" aria-hidden="true"><rect x="2" y="3" width="20" height="14" rx="2"/><path d="M12 17v4m-5 0h10"/></svg>';
   const unusual='<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2 1 21h22L12 2ZM12 9v5m0 3v.3"/></svg>';
   return '<aside class="panel arrivals"><h3>'+t('학회 로그인 기록　·　극 중 화면','Conference sign-ins　·　Fiction')+'</h3>'+
    '<div>'+terminal+'<time>22:35</time><b>'+t('407호 PC','Room 407 PC')+'</b><span>'+t('로그인 완료','Signed in')+'</span></div>'+
    '<div>'+unusual+'<time>22:38</time><b>'+t('새 기기','New device')+'</b><span>'+t('로그인 완료','Signed in')+'</span></div></aside>';
 }
 if(id==='34')return '<aside class="panel memento"><div class="picture">__VIGNETTE__</div><div>'+t('아아 두 잔. 얼음 많이.','Two iced Americanos. Extra ice.')+'</div></aside>';
 if(s.mode==='guide'){
   const everyday=['04','05','06'].includes(id);
   const inApp=['01','16','17'].includes(id);
   const caption=inApp?t('가상 바탕화면　 /　','Simulated desktop　 /　')+tx(s.task):everyday?t('VM 바탕화면','VM desktop'):t('VM 바탕화면　 /　','VM desktop　 /　')+tx(s.task);
   const cue=s.cue?'<p>'+tx(s.cue)+'</p>':'';
   const go=id==='16'?t('가상 문서를 확인한 뒤 ‘가상 잠금 실행’을 눌러 주세요.','Inspect the fictional files, then select Simulate file lock.'):inApp?t('가상 화면을 확인한 뒤 ‘다음 단계’를 눌러 주세요.','Inspect the simulated screen, then select Next.'):everyday?t('실제 계정 정보와 개인정보는 입력하지 마세요.','Never enter real account details or personal data.'):t('체험 후 이 창에서 ‘다음 단계’를 눌러 주세요.','When you’re done, return here and select Next.');
   const name=id==='06'?t('메모장 · 새 메모','New note'):tx(s.item);
   const files=['01','16','17'].includes(id)?fakeFileList(id):'';
   return box(caption,'<div class="guideName">'+name+'</div>'+cue+files+'<small>'+go+'</small>');
 }
 if(['25','26'].includes(id))return box(t('가상 파일 상태','Fictional file status'),fakeFileList(id));
 switch(s.mode){
 case 'unsaved':return lists(t('재하의 메모장　 /　극 중 장면','Jaeha’s Notepad　 /　Story'),t('저장하시겠습니까?','Save this document?'),'<small>'+t('새 문서　 /　0자 남음','New document　 /　0 characters')+'</small>');
 case 'clear':return box(t('논문 복원본　 /　표 7','Restored paper　 /　Table 7'),graph()+'<p>'+t('열기 완료　 ✓','File opened　 ✓')+'</p><small>'+t('04:17　측정값 없음','04:17　No reading')+'</small>'+fakeFileList(id));
 case 'final':return lists(t('23:57　 /　학회 접수 현황','23:57　 /　Submission status'),situation().open?t('원고 대조　미완료','Proof check　Pending'):t('원고 대조　완료','Proof check　Complete'),t('수신 확인　','Replies　')+situation().receipt,hit('23')?t('경고 화면　기록 완료','Warning　Documented'):t('경고 화면　추가 확인 필요','Warning　Follow-up needed'));
 case 'lock':return box(t('408호　 /　극 중 경고','Room 408　 /　Story'),'<p><b class="big">'+t('논문','Paper')+'</b>'+t('잠김','Locked')+'</p>'+fakeFileList(id));
 case 'spin':return `<aside class="panel spinPanel">${notice(s)}<div class="odds"><div class="wheel" aria-hidden="true"><div class="disc"></div></div><div class="legend"><h3>${t('돌림판　 /　가상 결과','Wheel　 /　Fictional outcomes')}</h3><p class="win"><b>4%</b>${t('논문 잠금 해제','Paper unlocked')}</p><p class="bad"><b>96%</b>${t('돈만 잃음','Money lost')}</p><p class="oddsExplanation">${t('조사의 나머지 96%는 부분 복구입니다. 이 게임에서는 ‘돈만 잃음’으로 연출합니다.','The other 96% in the survey recovered only part of their data. This game portrays them as “Money lost”.')}</p></div></div></aside>`;
 case 'receipt':return `<aside class="panel receipt ${id==='20'?'success':''}"><span class="big">${id==='20'?'4%':'96%'}</span><div><h3>${t('가상 결과','Simulation')}　/　−₩3,000,000</h3><strong>${id==='20'?t('해커가 논문의 잠금을 풀어 줬습니다.','The attacker unlocked your paper.'):t('돈만 잃고 논문은 여전히 잠겨 있습니다.','Your money is gone. The paper is still locked.')}</strong></div></aside>`;
 case 'case':return lists(t('보안팀　 /　기기 안내','Security　 /　Lab PCs'),t('407호　·　격리 중','Room 407　·　Isolated'),t('408호　·　격리 중','Room 408　·　Isolated'));
 }
 return '';
}
function notice(s){
 if(!s.notice)return '';
 const [headline,body,credit]=s.notice;
 return `<div class="caution" role="note"><div><svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-linejoin="round" stroke-linecap="round" stroke-width="2" aria-hidden="true"><path d="M12 3 1 21h22Z M12 10v4 M12 17v.2"/></svg><strong>${tx(headline)}</strong></div><p>${tx(body).replace(/(98\.6|31|93|80|83|4)%/g,'<b>$1%</b>').replaceAll('\n','</p><p>')}</p><button data-refs="${s.refs.join(',')}" onclick="references(false,this.dataset.refs.split(','))">${tx(credit)} ↗</button></div>`;
}
function updateMore(){
 const footer=$('footer'), actions=$('#actions');
 if(!footer || !actions)return;
 footer.classList.toggle('moreBelow',actions.getBoundingClientRect().bottom>footer.getBoundingClientRect().top+2);
}
window.addEventListener('scroll',updateMore,{passive:true});
window.addEventListener('resize',updateMore);
function show(id,refresh=false){
 if(submission.locked())return;
 if(!refresh)syncFakeFiles(id);
 scene=all[id];
 if(!refresh){selected=[];pending=null;if(id==='19')roll=null}
 const s=scene;
 const art=s.art||(['01'].includes(id)||s.chapter===0||s.chapter===2||s.chapter===3||s.chapter===5?'night':'alert');
 bg.className=art;document.body.className=(art==='alert'?'danger':art==='dawn'?'morning':'')+(fakeFiles.phase()==='locked'?' simLocked':'');
 const lines=s.lines.map(([v,t])=>`<div class="row ${t.includes('실제 아이디와 비밀번호는')?'safetyLine':t.includes('정직하게')?'wry':t.startsWith('[윤재하]')?'published':t.startsWith('[가상 학회 알림]')?'alertLine':id==='07'&&t.includes('스무 분 먼저')?'draftLine':''}"><span class="voice ${v==='나'?'me':v==='미상'?'warn':v==='서윤'?'you':''}">${tx(v)}</span><span>${tx(t)}</span></div>`).join('');
 const ch=book.chapters[s.chapter];
 const room=Number(id)<=10?t('407호 · 재하','407 · Jaeha'):Number(id)<=15?t('재하 · 보안팀','Jaeha · Security'):Number(id)<=23?t('408호 · 서윤','408 · Seoyun'):Number(id)<=27?t('보안팀','Security'):id==='34'?t('옥상','Rooftop'):t('두 사람','Together');
 main.innerHTML=header()+'<div id="meter" role="status">'+meter()+'</div>'+(s.mode==='spin'?'':panel(s))+`<article data-id="${s.id}" data-mode="${s.mode}"><div class="kicker"><span class="room">${room}</span><span class="chapterText">${tx(ch.title)}</span><span class="time">${tx(s.time)}</span></div>
 <h1>${tx(s.title)}</h1><div class="dialogue">${lines}</div>${s.mode==='spin'?panel(s):s.id==='13'?'':notice(s)}<div id="actions" aria-live="polite"></div></article>
 <footer><div class="auth">${historyLog.length?`<button class="previous" aria-label="${t('이전 장면','Previous scene')}" onclick="goBack()">← ${t('이전','Back')}</button>`:''}${s.refs.length?`<button onclick="references(false)">${t('자료 카드','Sources')}　↗</button>`:''}</div><div class="track">${book.chapters.map((c,i)=>`<i class="${i<=s.chapter?'on':''}"></i>`).join('')}</div><span>${t('장면','Scene')} ${id}<span class="footBrand">　 /　${t('체험 안내','Guide')}</span></span><button class="moreHint" onclick="scrollBy(0, innerHeight * .6)">${t('더 보기','More')} ↓</button></footer>`;
 if(pending)feedback();else actions();
 requestAnimationFrame(updateMore);
 if(refresh)return;
 scrollTo(0,0);
 const sound={'01':'paper','07':'tap','08':'ping','09':'send','12':'ping','14':'paper','15':'ping','17':'lock','27':'paper','29':'send','30':'send','31':'send','32':'send','33':'send','34':'bird'}[id];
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
 if(o.notices||choices)scrollTo(0,0);
 else $('#actions').scrollIntoView({block:'nearest'});
 requestAnimationFrame(updateMore);
}
function connectionReview(s,record){
 return '<div class="connectionReview">'+s.items.map((name,i)=>{
   const chosen=record.selected.includes(i),needed=s.solution.includes(i);
   const state=chosen===needed?'ok':needed?'missed':'extra';
   const decision=state==='missed'?t('분리 누락','Missed')
     :state==='extra'?t('불필요한 선택','Unnecessary')
     :chosen?t('분리 선택','Disconnect'):t('그대로 두기','Leave connected');
   return `<div class="connectionRow" data-item="${i}" data-state="${state}"><span class="connectionName">${tx(name)}</span><span class="decision">${decision}</span><div class="reason">${tx(s.explanations[i][state])}</div></div>`;
 }).join('')+'</div>';
}
function feedback(){
 $('#meter').innerHTML=meter();
 const o=scene.options[pending.index];
 const multi=scene.mode==='multi'&&pending.selected;
 const notes=(o.notices||[]).map(info=>notice(info.reuse?all[info.reuse]:info)).join('');
 const detailed=multi||notes;
 const score=detailed?(o.points?t('정답　+10점','Correct　+10 pts'):t('오답　0점','Incorrect　0 pts')):
   o.points===null?t('그때의 대화','Conversation'):o.points?t('이번 선택　+10점','Your choice　+10 pts'):t('이번 선택　0점','Your choice　0 pts');
 const label=notes?t('분리해 둔 백업본 찾기','Try an offline backup'):
   multi?'<span class="chosenNames">'+labelText(pending.label)+'</span>':labelText(pending.label);
 const body=multi?connectionReview(scene,pending):notes?'<span class="fullReply">'+tx(o.feedback)+'</span>':tx(o.feedback);
 const verdict=notes?' correctAnswer backupAnswer':detailed?(o.points?' correctAnswer':' incorrectAnswer'):'';
 $('#actions').innerHTML=`<div class="result${verdict}"><b>${score}　 /　${label}</b>${body}</div>`+
   (scene.id==='13'?notice(scene):notes)+action('다음 단계','advance()');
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
 const locked=submission.locked(),receipt=submission.receipt;
 const score=receipt?.score??{total:sum(decisions),account_protection:sum(decisions.slice(0,5)),ransomware_response:sum(decisions.slice(5))};
 const group=(label,points)=>`<span>${label} <b>${points} / 50</b></span>`;
 const reflection=receipt?t('아래는 체험 중 선택한 답안과 연습용 해설입니다. 문항별 채점은 웹에서 확인하세요.','These are your choices and practice notes. Check the web for the server’s grading of each question.'):
 decisions.some(r=>!r.points)?t('점수를 놓친 장면에서 당시 선택과 다른 대응을 비교할 수 있습니다.','Review the decisions where you missed points and compare your choices with other responses.'):t('열 문제를 모두 맞혔습니다. 오늘의 결정을 실제 상황에서도 기억해 주세요.','All ten answers were correct. Remember those choices if this happens to you.');
 const entries=decisions.map(r=>{
 const s=all[r.id], right=s.options.find(o=>o.points);
 const replay=locked?'':`<button onclick="rewind('${r.id}')">${t("여기서 다시 시작","Replay from here")} ↶</button>`;
 const points=receipt?'':`　 /　${r.points}${t('점',' pts')}`;
 return `<div class="item"><b>${r.id}　${tx(s.title)}${points}</b><p>${t('내 선택','You chose')}　${labelText(r.label)}</p>${r.points?'':`<p>${t('다시 고른다면','Consider')}　${tx(right.label)}</p>`}${s.mode==='multi'&&r.selected?connectionReview(s,r):''}${replay}</div>`;
 }).join('');
 main.innerHTML=header()+`<section id="results"><div class="kicker">ONECLICK　 /　${submission.resultLabel()}</div><h1>${tx(all[receipt?.ending_stage_id??ending.id].title)}</h1>
 <div class="score">${score.total} <small>/ 100</small></div><div class="stats">${group(t('키로거와 계정 보호','Keyloggers and account safety'),score.account_protection)}${group(t('랜섬웨어 대응','Ransomware response'),score.ransomware_response)}</div>
 ${submission.panel(true)}
 <h2>${t('내일을 위한 한 가지','One thing for tomorrow')}</h2><p>${t('오늘 잃어버리면 가장 곤란할 파일을 마지막으로 백업에서 직접 열어 본 건 언제인가요?','Think of the file you’d hate most to lose today. When did you last open a copy of it from your backup?')}</p>
 <p style="margin:18px 0">${t('의심되는 PC의 사용을 멈추고 네트워크와 외장 저장장치를 분리하세요. 다른 기기로 보안팀에 알리고 안전한 기기에서 계정을 보호하세요. 국내 해킹·개인정보침해 상담은 국번 없이 <b>118</b>입니다.','Stop using the affected PC. Disconnect it from the network and external storage. Notify security from another device and secure your accounts from a trusted one. In South Korea, call <b>118</b> for help with hacking or privacy incidents.')}</p>
 <p>${reflection}</p><details><summary>${t('내 선택 10개 확인하기','Review all 10 choices')}</summary>${entries}</details>
 ${locked?'':`<div class="tools"><button class="subtle" onclick="rewind('02')">${t('첫 번째 클릭부터','First click')}</button><button class="subtle" onclick="rewind('14')">${t('수신자 경고부터','Warn recipients')}</button><button class="subtle" onclick="rewind('18')">${t('몸값 요구부터','Ransom decision')}</button><button class="subtle" onclick="rewind('28')">${t('제출 결정부터','Submission decision')}</button></div>`}
 <button class="primary" id="openSafety" onclick="safetyPage()" ${submission.busy()?'disabled':''}>${t('예방·대응 수칙 보기','Prevention & response')}</button></section>`;
 scrollTo(0,0);
}
// Final reference page. Keep the scored run intact when returning to the results.
let resultsView;
function safetyPage(){
 if(submission.busy())return;
 const review=$('#results details');
 if(review)resultsView={expanded:review.open,y:scrollY};
 const icon=path=>`<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round">${path}</svg>`;
 const shield=icon('<path d="M12 2 3.5 5.2v6.1c0 5.3 4.3 8.6 8.5 10.7 4.2-2.1 8.5-5.4 8.5-10.7V5.2Z"/><path d="m8 11.7 2.8 2.8 5.6-5.6"/>');
 const keyboard=icon('<rect x="1.5" y="5" width="21" height="14" rx="2.5"/><path d="M5.7 9h.1m4 0h.1m4 0h.1m4 0h.1M5.7 12.1h.1m4 0h.1m4 0h.1m4 0h.1M8 15.2h8"/>');
 const lock=icon('<rect x="4" y="10" width="16" height="12" rx="2"/><path d="M7 10V7a5 5 0 0 1 10 0v3m-5 5v2"/><circle cx="12" cy="15" r=".8"/>');
 const phone=icon('<path d="m6.1 3 3 4.7c.3.5.2 1.1-.2 1.5L7.4 11a17 17 0 0 0 5.6 5.6l1.8-1.5c.4-.4 1-.5 1.5-.2l4.7 3c.5.3.6 1 .3 1.5-1.1 1.9-3 2.8-5.1 2.2C9.2 19.7 4.3 14.8 2.4 7.8c-.6-2.1.3-4 2.2-5.1.5-.3 1.2-.2 1.5.3Z"/>');
 const card=(kind,glyph,title,prevention,response)=>`
 <div class="rule ${kind}"><h2>${glyph}${title}</h2>
 <dl><dt>${t('예방','Prevent')}</dt><dd>${prevention}</dd>
 <dt>${t('대응','Respond')}</dt><dd>${response}</dd></dl></div>`;
 main.innerHTML=header()+`<section id="safety" aria-labelledby="safetyHeading">
 <div class="safetyTitle">${shield}<h1 id="safetyHeading" tabindex="-1">${t('예방·대응 수칙','Prevention & response')}</h1></div>
 <div class="rules">
 ${card('keys',keyboard,t('키로거','Keyloggers'),
 t('프로그램은 공식 사이트에서 받고, 계정마다 2단계 인증을 켜세요.','Use official app stores and turn on two-factor authentication.'),
 t('<strong>입력을 멈추세요.</strong> 다른 안전한 기기에서 비밀번호를 바꾸고 모든 기기에서 로그아웃하세요.','<strong>Stop typing.</strong> Use a clean device to change exposed passwords and sign out everywhere.'))}
 ${card('files',lock,t('랜섬웨어','Ransomware'),
 t('백업한 외장하드는 분리해 두고, 주기적으로 파일을 복원해 보세요.','Keep backups offline and test that you can restore your files.'),
 t('<strong>랜선을 뽑고 Wi-Fi를 끄세요.</strong> 몸값을 보내지 말고, 감염을 제거한 뒤 안전한 백업으로 복원하세요.','<strong>Unplug Ethernet and turn off Wi-Fi.</strong> Don’t pay. Remove the malware before restoring a clean backup.'))}
 </div>
 <div class="reportLine"><b>${t('의심되면 즉시 보안팀에 알리세요.','Alert your security team now.')}</b><span>${t('국내 해킹 상담','Korea helpline')} ${phone}<strong>118</strong></span></div>
 <div class="safetyActions"><button id="safetyBack" class="subtle" onclick="returnToResults()">← ${t('결과표','Results')}</button>${submission.locked()?'':action('처음 화면으로','poster()')}</div>
 </section>`;
 scrollTo(0,0);
 $('#safetyHeading').focus({preventScroll:true});
}
function returnToResults(){
 results();
 $('#results details').open=resultsView.expanded;
 scrollTo(0,resultsView.y);
 $('#openSafety').focus({preventScroll:true});
}
poster();
