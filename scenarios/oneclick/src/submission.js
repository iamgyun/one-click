'use strict';
// The native host owns the code dialog, credentials, network and immutable retry.
const submission=(()=>{
 const host=location.origin==='https://oneclick.invalid' && window.chrome?.webview;
 let state='offline', error='', receipt=null, retrying=false;
 const busy=()=>state==='pairing'||state==='sending';
 const locked=()=>state!=='offline'&&state!=='paired';

 // incident-response.v1 IDs are the original story option indices, never the
 // visible row order, translated labels or the outcome index of puzzle 22.
 function snapshot(){
   if(!get('34'))return null;
   const answers={};
   for(const id of ['11','12','13','14','15','18','23','25','26']){
     const index=get(id)?.index;
     if(![0,1,2].includes(index))return null;
     answers[id]=[index];
   }
   const items=get('22')?.selected, last=get('28')?.index;
   if(!Array.isArray(items)||!items.length||new Set(items).size!==items.length||
      !items.every(i=>[0,1,2,3].includes(i))||![0,1].includes(last))return null;
   answers['22']=[...items].sort((a,b)=>a-b);
   return {type:'submit',answers,final_choice:{'28':[last]}};
 }

 function update(next,reason=''){
   state=next;
   error=reason;
   const y=scrollY, expanded=$('#results details')?.open;
   if($('#howto'))howTo();
   else if($('#results')){
     results();
     $('#results details').open=expanded;
   }
   scrollTo(0,y);
   $('#submissionStatus')?.focus({preventScroll:true});
 }
 function request(button){
   if(!host||!button.isConnected||modal.open||(!$('#howto')&&!$('#results')))return;
   let message;
   if((state==='offline'&&button.id==='connectSession')||(state==='paired'&&button.id==='reconnectSession'))
     message={type:'pair',lang:t('ko','en')};
   else if(state==='paired'&&button.id==='submitAnswers'&&$('#results')){
     message=snapshot();
     if(!message)return update('paired','VALIDATION_ERROR');
   }else if(state==='retry'&&button.id==='retryAnswers'&&$('#results'))message={type:'retry'};
   else return;
   const previous=state;
   retrying=message.type==='retry';
   update(message.type==='pair'?'pairing':'sending');
   try{host.postMessage(message)}
   catch{update(previous,'NETWORK_ERROR')}
 }

 if(host)host.addEventListener('message',({data})=>{
   if(data?.type!=='session')return;
   // Only responses to an outstanding operation can change the session.
   if(state==='pairing'&&!['offline','paired'].includes(data.state))return;
   if(!busy())return;
   if(state==='sending'&&!['submitted','retry','checkWeb'].includes(data.state)){
     // A rejected first attempt can be corrected. A lost response can only be retried.
     if(retrying)return;
     if(!(data.state==='paired'&&data.error==='VALIDATION_ERROR')&&
        !(data.state==='offline'&&['SESSION_EXPIRED','SUBMISSION_AUTH_REQUIRED'].includes(data.error)))return;
   }
   if(data.state==='submitted'){
     const {score,ending_stage_id}=data;
     if(!['29','30','31','32','33'].includes(ending_stage_id)||
        ![score?.account_protection,score?.ransomware_response].every(n=>Number.isInteger(n)&&n>=0&&n<=50&&n%10===0)||
        score.total!==score.account_protection+score.ransomware_response)return update('checkWeb');
     receipt={score,ending_stage_id};
   }
   update(data.state,data.error);
 });

 function problem(){
   switch(error){
     case 'UNCONFIGURED':return t('운영자에게 연결 주소 설정을 요청해 주세요.','Ask the operator to configure the service address.');
     case 'PAIRING_INVALID':return t('코드를 확인하거나 웹에서 새 코드를 발급받으세요.','Check the code or request a new one on the web.');
     case 'PAIRING_SESSION_MISMATCH':return t('다른 회차의 코드입니다. 기존 회차의 새 코드를 입력하세요.','Different session. Use a new code for your original session.');
     case 'SUBMISSION_AUTH_REQUIRED':return t('답안은 유지됩니다. 웹에서 회차 상태를 확인하고, 아직 진행 중이면 새 코드로 다시 연결하세요.','Your answers are saved locally. Check your session on the web. If it’s still active, reconnect with a new code.');
     case 'RATE_LIMITED':return t('시도가 너무 많습니다. 잠시 후 다시 시도하세요.','Too many attempts. Please try again later.');
     case 'CONTRACT_NOT_PINNED':
     case 'CONTRACT_VERSION_MISMATCH':return t('버전이 맞지 않습니다. 운영자에게 문의하세요.','Version mismatch. Please contact the operator.');
     case 'SESSION_NOT_ACTIVE':
     case 'SESSION_EXPIRED':return t('웹에서 회차의 남은 시간을 확인해 주세요.','Check the remaining session time on the web.');
     case 'NETWORK_ERROR':
     case 'INVALID_RESPONSE':return state==='offline'
       ?t('연결을 확인할 수 없습니다. 웹에서 새 코드를 발급받으세요.','Connection unconfirmed. Request a new code on the web.')
       :t('연결을 확인하고 다시 시도하세요.','Check your connection and try again.');
     case 'VALIDATION_ERROR':return t('입력 내용을 확인하고 다시 시도하세요.','Check your selections and try again.');
     default:return t('웹에서 회차를 확인하고 다시 연결하세요.','Check your session on the web and reconnect.');
   }
 }
 function resultLabel(){
   if(!host)return t('결과표','Results');
   let label;
   switch(state){
     case 'pairing':label=t('임시 결과 · 연결 중','Local result · Connecting');break;
     case 'sending':label=t('임시 결과 · 제출 중','Local result · Submitting');break;
     case 'retry':
     case 'checkWeb':label=t('임시 결과 · 제출 미확인','Local result · Unconfirmed');break;
     case 'submitted':label=t('서버 확정 결과','Server-confirmed result');break;
     default:label=t('임시 결과 · 미제출','Local result · Not submitted');
   }
   return `<span class="resultStatus" data-state="${state}">${label}</span>`;
 }
 function panel(atResults=false){
   if(!host)return '';
   let title, description='', id, label;
   switch(state){
     case 'offline':
       title=atResults?t('미제출','Not submitted'):t('선택 사항','Optional');
       description=error?problem():t('웹에서 발급한 12자리 코드로 연결하세요.','Connect with the 12-character code from the web.');
       id='connectSession';label=t('회차 연결','Connect');break;
     case 'pairing':title=t('회차 연결 중…','Connecting…');break;
     case 'paired':
       title=t('회차 연결됨','Connected');
       description=error?problem():t('결과표에서 답안을 제출할 수 있습니다.','Submit your answers on the results screen.');
       if(atResults){
         if(!error)description=t('제출하면 답안을 바꿀 수 없습니다.','You cannot change your answers after submission.');
         id='submitAnswers';label=t('최종 제출','Submit answers');
       }
       break;
     case 'sending':title=t('답안 제출 중…','Submitting answers…');break;
     case 'retry':
       title=t('제출 확인 필요','Submission unconfirmed');
       description=t('같은 답안으로 다시 시도하거나 웹에서 결과를 확인하세요.','Retry with the same answers or check the result on the web.');
       id='retryAnswers';label=t('다시 시도','Retry');break;
     case 'checkWeb':
       title=t('웹에서 확인 필요','Check on the web');
       description=t('웹에서 제출 여부와 최종 점수를 확인하세요.','Check submission status and your final score on the web.');break;
     case 'submitted':
       title=t('제출 완료','Submitted');
       description=t('서버 채점 결과입니다. 웹에서 결과를 확인하고 체험을 종료하세요.','Server result. Review it on the web and end your session there.');break;
   }
   const button=(key,text)=>`<button type="button" class="subtle" id="${key}" onclick="submission.request(this)">${text}</button>`;
   const reconnect=state==='paired'?button('reconnectSession',t('다시 연결','Reconnect')):'';
   const primary=id?button(id,label):'';
   return `<div class="sessionPanel" data-state="${state}" ${error?'data-error':''}>
    <div id="submissionStatus" role="status" tabindex="-1"><b>${title}</b> ${description}</div>
    ${reconnect&&primary?`<div class="sessionActions">${reconnect}${primary}</div>`:reconnect||primary}</div>`;
 }
 return {panel,resultLabel,request,busy,locked,get receipt(){return receipt}};
})();
