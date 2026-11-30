const $=id=>document.getElementById(id);
let state=null,busy=false,poll=null;
function node(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
function error(text){$('error').textContent=text||'';$('error').hidden=!text;}
function lock(value){busy=value;document.querySelectorAll('button').forEach(b=>b.disabled=value);$('material').disabled=value;if(state&&!state.generation_enabled)$('generate').disabled=true;}
function render(next,focus=false){
  state=next;const stage=next.status;const generating=stage==='GENERATING';
  $('loading').hidden=!generating;
  for(const [id,status] of [['input-view','INPUT'],['question-view','QUESTION'],['result-view','RESULT']])$(id).hidden=stage!==status;
  $('reset').hidden=stage==='INPUT'||generating;
  ['step1','step2','step3'].forEach((id,i)=>$(id).classList.toggle('active',i===(stage==='RESULT'?2:stage==='INPUT'?0:1)));
  $('demo-text').textContent=next.demo_text;
  const rules=next.mode==='rules';
  $('fill-definitions').hidden=!rules;
  $('limits').textContent=rules?'До 6000 символов · от 5 определений':'500–6000 символов · от 80 слов';
  $('material').placeholder=rules?'Например: Экосистема — совокупность живых организмов и среды…':'Вставь сюда фрагмент лекции или свои заметки…';
  $('privacy').textContent=rules?'Напиши не менее пяти определений, каждое с новой строки: «Термин — определение». Внешний API не используется.':next.mode==='ollama'?'Текст обрабатывает модель на том же компьютере, где работает сайт.':next.generation_enabled?`Для создания теста текст отправляется в ${next.mode==='gigachat'?'GigaChat':'OpenAI'}. Не добавляй личные или закрытые данные.`:'';
  $('availability').textContent=rules?'Режим без ИИ: вопросы проверяют знание терминов из твоего конспекта.':next.mode==='ollama'?'Режим локальной модели: можно вставить обычный учебный текст.':next.generation_enabled?'Можно использовать свой текст.':'Сейчас доступен готовый пример.';
  if(stage==='QUESTION'){
    $('question-number').textContent=`Вопрос ${next.answered+1} из 5`;
    $('demo-label').textContent=next.demo?'Учебный пример':'';
    $('progress').value=next.answered;
    $('topic').textContent=next.question.topic;
    $('question').textContent=next.question.question;
    $('options').replaceChildren();
    next.question.options.forEach((text,i)=>{const b=node('button','option');b.type='button';b.append(node('span','letter',String.fromCharCode(65+i)),node('span','',text));b.addEventListener('click',()=>send('/api/answer',{quiz_id:next.quiz_id,index:next.answered,option:i}));$('options').append(b);});
    if(focus)$('question').focus();
  }
  if(stage==='RESULT'){
    const r=next.result;$('score').textContent=r.score;
    $('result-caption').textContent=r.errors.length?'Посмотри, где возникли трудности, и вернись к этим фрагментам.':'В этом тесте всё верно. Можно переходить к новому материалу.';
    $('review-topics').replaceChildren();$('reviews').replaceChildren();
    if(r.topics.length){$('review-topics').append(node('h2','','Стоит повторить'));const chips=node('div','chips');r.topics.forEach(t=>chips.append(node('span','chip',t)));$('review-topics').append(chips);}
    for(const q of r.errors){const card=node('article','review');card.append(node('div','eyebrow',`ВОПРОС ${q.number} · ${q.topic}`),node('h2','',q.question),node('p','wrong',`Твой ответ: ${q.options[q.selected_answer]}`),node('p','correct',`Верный ответ: ${q.options[q.correct_answer]}`),node('p','explanation',q.explanation),node('h3','','В исходном тексте'),node('blockquote','',q.source_quote));$('reviews').append(card);}
    if(focus)$('result-title').focus();
  }
  if(generating&&!poll)poll=setTimeout(recover,1000);
}
async function recover(){poll=null;try{const response=await fetch('/api/session');if(!response.ok)throw Error();render(await response.json());lock(state.status==='GENERATING');}catch{lock(false);error('Нет связи с сервером. Обнови страницу, чтобы восстановить сессию.');}}
async function send(url,data){
  if(busy)return;error('');lock(true);
  if(url==='/api/quiz'){$('input-view').hidden=true;$('loading').hidden=false;}
  try{const response=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const value=await response.json();if(!response.ok)throw Error(value.error||'Не удалось выполнить действие.');render(value,true);window.scrollTo({top:0,behavior:'smooth'});}
  catch(e){error(e.message||'Нет связи с сервером.');await recover();}
  finally{$('loading').hidden=state?.status!=='GENERATING';lock(state?.status==='GENERATING');}
}
$('material').addEventListener('input',()=>{$('counter').textContent=`${$('material').value.length} / 6000`;});
$('fill-definitions').addEventListener('click',()=>{if(!state?.definitions_example)return;$('material').value=state.definitions_example;$('material').dispatchEvent(new Event('input'));$('material').focus();});
$('material-form').addEventListener('submit',e=>{e.preventDefault();const text=$('material').value.trim();const rules=state?.mode==='rules';if(!text||text.length>6000||(!rules&&(text.length<500||text.split(/\s+/).filter(Boolean).length<80))){error(rules?'Добавь от пяти определений в формате «Термин — определение», до 6000 символов.':'Добавь 500–6000 символов и не менее 80 слов учебного текста.');$('material').focus();return;}send('/api/quiz',{text});});
$('demo').addEventListener('click',()=>send('/api/quiz',{sample:true}));
function reset(){if(state?.status==='QUESTION')$('reset-dialog').showModal();else send('/api/reset',{}).then(()=>{$('material').value='';$('counter').textContent='0 / 6000';});}
$('reset').addEventListener('click',reset);$('new-material').addEventListener('click',reset);
$('cancel-reset').addEventListener('click',()=>$('reset-dialog').close());
$('confirm-reset').addEventListener('click',()=>{$('reset-dialog').close();send('/api/reset',{}).then(()=>{$('material').value='';$('counter').textContent='0 / 6000';});});
lock(true);recover();
