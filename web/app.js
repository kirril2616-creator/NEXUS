const tg=window.Telegram?.WebApp;
tg?.ready();
tg?.expand();
tg?.setHeaderColor?.("#000000");
tg?.setBackgroundColor?.("#000000");

const initData=tg?.initData||"";
const localDateTime=()=>{const d=new Date();return d.getFullYear()+"-"+String(d.getMonth()+1).padStart(2,"0")+"-"+String(d.getDate()).padStart(2,"0")+"T"+String(d.getHours()).padStart(2,"0")+":"+String(d.getMinutes()).padStart(2,"0")};
const $=id=>document.getElementById(id);
const read=(key,fallback=[])=>{try{return JSON.parse(localStorage.getItem("nexus_"+key))??fallback}catch{return fallback}};
let tasks=read("tasks"),notes=read("notes");
let history=[];
let activeChatId=null;
const chatIdsByProvider=(()=>{try{return {...{gemini:null,mistral:null,groq:null,vaaya:null},...JSON.parse(localStorage.getItem("nexus_active_chats")||"{}")}}catch{return {gemini:null,mistral:null,groq:null,vaaya:null}}})();
let chatList=[];
let speechCurrentText="";
let speechCurrentButton=null;
let speechAudio=null,speechAbortController=null,speechObjectUrl=null,speechMediaSource=null;
let geminiHistory=[];
let mistralHistory=[];
let groqHistory=[];
let vaayaHistory=[];
let selectedVaayaModel=localStorage.getItem("nexus_vaaya_model")||"deepseek/deepseek-v4.1-flash:free";
const identityChecks=new Map();
let codexHistory=read("codex_history");
let activeProvider="gemini";
let selectedImages=[];
let webSearchEnabled=false;
let autoSpeechEnabled=localStorage.getItem("nexus_auto_speech")==="true";
let voiceSocket=null,voiceStarting=false,voiceStream=null,voiceAudioContext=null,voiceProcessor=null,voiceGain=null,voiceSources=new Set(),voiceNextPlayTime=0;
let voiceTranscriptBuffer={user:"",assistant:""};
const save=()=>{
  localStorage.setItem("nexus_tasks",JSON.stringify(tasks));
  localStorage.setItem("nexus_notes",JSON.stringify(notes));
};
function setWebSearch(enabled){
  webSearchEnabled=!!enabled;
  const button=$("webSearchButton");
  button.classList.toggle("active",webSearchEnabled);
  button.setAttribute("aria-pressed",String(webSearchEnabled));
  button.setAttribute("aria-label",webSearchEnabled?"Выключить поиск в интернете":"Включить поиск в интернете");
  button.title=webSearchEnabled?"Поиск включён · нажми, чтобы выключить":"Поиск в интернете";
  toast(webSearchEnabled?"Поиск в интернете включён":"Поиск в интернете выключен");
}
$("webSearchButton").addEventListener("click",()=>setWebSearch(!webSearchEnabled));
function setAutoSpeech(enabled){
  autoSpeechEnabled=!!enabled;
  localStorage.setItem("nexus_auto_speech",String(autoSpeechEnabled));
  const button=$("autoSpeechButton");
  button.classList.toggle("active",autoSpeechEnabled);
  button.setAttribute("aria-pressed",String(autoSpeechEnabled));
  button.setAttribute("aria-label",autoSpeechEnabled?"Выключить автоозвучку":"Включить автоозвучку");
  button.title=autoSpeechEnabled?"Автоозвучка включена · нажми, чтобы выключить":"Автоозвучка выключена";
  toast(autoSpeechEnabled?"Автоозвучка включена":"Автоозвучка выключена");
}
$("autoSpeechButton").addEventListener("click",()=>setAutoSpeech(!autoSpeechEnabled));
function toast(message){
  const el=$("toast");
  el.textContent=message;
  el.classList.add("show");
  clearTimeout(window.nexusToastTimer);
  window.nexusToastTimer=setTimeout(()=>el.classList.remove("show"),2200);
}
function toggleTools(force){
  const drawer=$("toolsDrawer");
  if(!drawer)return;
  const open=typeof force==="boolean"?force:drawer.hidden;
  drawer.hidden=!open;
  document.body.classList.toggle("tools-open",open);
  $("workspaceMenu")?.setAttribute("aria-expanded",String(open));
  $("chatBack")?.setAttribute("aria-expanded",String(open));
  $("codexBack")?.setAttribute("aria-expanded",String(open));
}
function go(view){
  if(view!=="assistant")stopMessageSpeech();
  toggleTools(false);
  if(view!=="voice"&&voiceSocket)stopVoice();
  if(view!=="assistant"){ $("chatInput")?.blur(); closeModelPicker(); }
  if(view!=="codex")$("codexInput")?.blur();
  document.querySelectorAll(".view").forEach(el=>el.classList.toggle("active",el.id==="view-"+view));
  document.querySelectorAll("[data-view]").forEach(el=>el.classList.toggle("active",el.dataset.view===view));
  document.body.classList.toggle("chat-open",view==="assistant"||view==="codex");
  document.body.classList.toggle("voice-open",view==="voice");
  if(view==="calendar"){renderCalendar();loadCalendar();}
  if(view==="tasks")renderTasks();
  if(view==="notes")renderNotes();
  if(view==="codex"){showCodexRules();}
  
  document.querySelector(".workspace")?.scrollTo({top:0,behavior:"auto"});
}
document.querySelectorAll("[data-view]").forEach(el=>el.addEventListener("click",()=>go(el.dataset.view)));
document.querySelectorAll("[data-go]").forEach(el=>el.addEventListener("click",()=>go(el.dataset.go)));
$("chatBack").onclick=()=>toggleTools();
$("codexBack").onclick=()=>toggleTools();
$("workspaceMenu").onclick=()=>toggleTools();

function showCodexRules(message=""){
  const gate=$("codexRulesGate"),workspace=$("codexWorkspace");
  if(!gate||!workspace)return;
  gate.hidden=false;workspace.hidden=true;
  const status=$("codexGateStatus");
  if(status)status.textContent=message||"Нажимая кнопку ниже, ты подтверждаешь, что ознакомился с правилами.";
  const accept=$("codexRulesAccept");
  if(accept){accept.disabled=false;accept.textContent="Я ознакомился. Войти в Codex ↗";}
}
async function enterCodex(){
  const accept=$("codexRulesAccept"),status=$("codexGateStatus");
  if(accept)accept.disabled=true;
  if(status)status.textContent="Проверяю доступ по Telegram ID…";
  try{
    if(!initData)throw new Error("Открой NEXUS через Telegram, чтобы подтвердить аккаунт.");
    const response=await fetch("/api/codex/access",{headers:{"X-Telegram-Init-Data":initData},cache:"no-store"});
    const data=await response.json();
    if(!response.ok||!data.allowed){
      const ban=data.ban||data.detail?.ban||{};
      let message=data.detail?.message||"Доступ к Codex заблокирован.";
      if(ban.permanent)message="Доступ к Codex заблокирован навсегда для этого Telegram ID.";
      else if(ban.banned_until)message="Доступ к Codex временно заблокирован до "+new Date(ban.banned_until).toLocaleString("ru-RU")+".";
      if(status)status.textContent=message;
      return;
    }
    $("codexRulesGate").hidden=true;
    $("codexWorkspace").hidden=false;
    drawCodexWorkspace();loadCodexStatus();
    requestAnimationFrame(()=>$("codexInput")?.focus({preventScroll:true}));
  }catch(error){
    if(status)status.textContent=error.message||"Не удалось проверить доступ к Codex.";
  }finally{
    if(accept)accept.disabled=false;
  }
}
$("codexRulesAccept")?.addEventListener("click",enterCodex);

function plural(n,one,few,many){
  const x=n%100, y=n%10;
  if(x>=11&&x<=14)return many;
  if(y===1)return one;
  if(y>=2&&y<=4)return few;
  return many;
}
function renderStats(){
  const taskText=tasks.length+" "+plural(tasks.length,"задача","задачи","задач");
  const noteText=notes.length+" "+plural(notes.length,"заметка","заметки","заметок");
  if($("taskCountLabel"))$("taskCountLabel").textContent=taskText;
  if($("noteCountLabel"))$("noteCountLabel").textContent=noteText;
  if($("taskCountLabel2"))$("taskCountLabel2").textContent=taskText;
  if($("noteCountLabel2"))$("noteCountLabel2").textContent=noteText;
}
function renderTasks(){
  const list=$("taskList");list.replaceChildren();
  if(!tasks.length){const empty=document.createElement("div");empty.className="empty-state";empty.textContent="Пока задач нет. Добавь первую выше.";list.append(empty)}
  tasks.forEach((task,index)=>{
    const row=document.createElement("div");row.className="entry"+(task.done?" done":"");
    const check=document.createElement("input");check.type="checkbox";check.checked=!!task.done;check.setAttribute("aria-label","Отметить задачу выполненной");
    check.onchange=()=>{tasks[index].done=check.checked;save();renderTasks()};
    const title=document.createElement("span");title.textContent=task.title;
    const remove=document.createElement("button");remove.type="button";remove.textContent="×";remove.setAttribute("aria-label","Удалить задачу");
    remove.onclick=()=>{tasks.splice(index,1);save();renderTasks();toast("Задача удалена")};
    row.append(check,title,remove);list.append(row);
  });
  renderStats();
}
function renderNotes(){
  const list=$("noteList");list.replaceChildren();
  if(!notes.length){const empty=document.createElement("div");empty.className="empty-state";empty.textContent="Здесь появятся твои заметки.";list.append(empty)}
  notes.forEach((note,index)=>{
    const card=document.createElement("article");card.className="note-entry";
    const title=document.createElement("b");title.textContent=note.title;
    const body=document.createElement("p");body.textContent=note.body;
    const remove=document.createElement("button");remove.type="button";remove.textContent="Удалить";
    remove.onclick=()=>{notes.splice(index,1);save();renderNotes();toast("Заметка удалена")};
    card.append(title,body,remove);list.append(card);
  });
  renderStats();
}
$("taskForm").onsubmit=event=>{
  event.preventDefault();const value=$("taskInput").value.trim();if(!value)return;
  tasks.unshift({title:value,done:false});$("taskInput").value="";save();renderTasks();toast("Задача добавлена");
};
$("noteForm").onsubmit=event=>{
  event.preventDefault();const title=$("noteTitle").value.trim(),body=$("noteBody").value.trim();
  if(!title&&!body)return;
  notes.unshift({title:title||"Без названия",body});$("noteTitle").value="";$("noteBody").value="";
  save();renderNotes();toast("Заметка сохранена");
};
function updateActiveChatHeader(chat){
  $("activeChatTitle").textContent=chat?.title||"Новый чат";
  $("activeChatMeta").textContent=chat?.message_count?chat.message_count+" сообщений · сохранено":"Новый диалог · сохранение включено";
}
function renderChatList(){
  const list=$("chatHistoryList");list.replaceChildren();
  if(!chatList.length){const empty=document.createElement("div");empty.className="chat-history-empty";empty.textContent="Пока нет сохранённых чатов.";list.append(empty);return}
  chatList.forEach(chat=>{
    const button=document.createElement("button");button.type="button";button.className="chat-history-item"+(Number(chat.id)===Number(activeChatId)?" active":"");
    const title=document.createElement("b");title.textContent=chat.title||"Новый чат";
    const preview=document.createElement("span");preview.textContent=chat.preview||"Пустой диалог";
    const meta=document.createElement("small");meta.textContent=(chat.message_count||0)+" сообщ. · "+new Date(chat.updated_at).toLocaleString("ru-RU",{day:"2-digit",month:"short",hour:"2-digit",minute:"2-digit"});
    button.append(title,preview,meta);button.onclick=()=>openChat(chat.id);list.append(button);
  });
}
async function loadChatList(provider=activeProvider,openLatest=false){
  if(!initData)return;
  try{
    const response=await fetch("/api/assistant/chats?provider="+encodeURIComponent(provider),{headers:{"X-Telegram-Init-Data":initData},cache:"no-store"});
    const data=await response.json();if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    if(activeProvider!==provider)return;
    chatList=data.chats||[];renderChatList();
    const remembered=chatIdsByProvider[provider];
    const target=chatList.find(chat=>Number(chat.id)===Number(remembered))||chatList[0];
    if(openLatest||!activeChatId||!chatList.some(chat=>Number(chat.id)===Number(activeChatId))){
      if(target)await openChat(target.id);else await createNewChat(false);
    }
  }catch(error){toast("Не удалось загрузить историю чатов: "+error.message)}
}
async function openChat(chatId){
  if(!initData)return;
  stopMessageSpeech();
  try{
    const response=await fetch("/api/assistant/chats/"+encodeURIComponent(chatId)+"/messages",{headers:{"X-Telegram-Init-Data":initData},cache:"no-store"});
    const data=await response.json();if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    if(data.chat.provider!==activeProvider)return;
    activeChatId=Number(data.chat.id);chatIdsByProvider[activeProvider]=activeChatId;localStorage.setItem("nexus_active_chats",JSON.stringify(chatIdsByProvider));
    history=(data.messages||[]).map(item=>({id:item.id,text:item.text,from:item.role==="user"?"user":"bot"}));
    if(activeProvider==="gemini")geminiHistory=history;else if(activeProvider==="mistral")mistralHistory=history;else if(activeProvider==="groq")groqHistory=history;else vaayaHistory=history;
    if(activeProvider==="vaaya"&&data.chat.model&&data.chat.model!==selectedVaayaModel){selectedVaayaModel=data.chat.model;localStorage.setItem("nexus_vaaya_model",selectedVaayaModel);document.querySelectorAll("[data-vaaya-model]").forEach(el=>el.classList.toggle("active",el.dataset.vaayaModel===selectedVaayaModel))}
    updateActiveChatHeader(data.chat);drawHistory();renderChatList();closeChatHistory();
  }catch(error){toast("Не удалось открыть чат: "+error.message)}
}
async function createNewChat(focus=true){
  if(!initData){toast("Открой NEXUS через Telegram");return}
  const button=$("newChatButton");if(button)button.disabled=true;
  try{
    const response=await fetch("/api/assistant/chats",{method:"POST",headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},body:JSON.stringify({provider:activeProvider,model:activeProvider==="vaaya"?selectedVaayaModel:null})});
    const data=await response.json();if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    const chat=data.chat;activeChatId=Number(chat.id);chatIdsByProvider[activeProvider]=activeChatId;localStorage.setItem("nexus_active_chats",JSON.stringify(chatIdsByProvider));history=[];
    if(activeProvider==="gemini")geminiHistory=history;else if(activeProvider==="mistral")mistralHistory=history;else if(activeProvider==="groq")groqHistory=history;else vaayaHistory=history;
    updateActiveChatHeader(chat);drawHistory();await loadChatList(activeProvider,false);
    if(focus)requestAnimationFrame(()=>$("chatInput").focus({preventScroll:true}));
  }catch(error){toast("Не удалось создать чат: "+error.message)}
  finally{if(button)button.disabled=false}
}
function closeChatHistory(){$("chatHistoryPanel").hidden=true;$("chatHistoryButton").setAttribute("aria-expanded","false")}
function toggleChatHistory(force){
  const panel=$("chatHistoryPanel"),open=typeof force==="boolean"?force:panel.hidden;
  panel.hidden=!open;$("chatHistoryButton").setAttribute("aria-expanded",String(open));
  if(open)loadChatList(activeProvider,false);
}
$("newChatButton").addEventListener("click",()=>createNewChat());
$("chatHistoryButton").addEventListener("click",()=>toggleChatHistory());
$("closeChatHistory").addEventListener("click",closeChatHistory);
document.addEventListener("keydown",event=>{if(event.key==="Escape")closeChatHistory()});
async function stopMessageSpeech(){
  if(speechAbortController){speechAbortController.abort();speechAbortController=null}
  if(speechAudio){speechAudio.pause();speechAudio.removeAttribute("src");speechAudio.load();speechAudio=null}
  if(speechObjectUrl){URL.revokeObjectURL(speechObjectUrl);speechObjectUrl=null}
  speechMediaSource=null;
  if(speechCurrentButton){speechCurrentButton.textContent="🔊 Озвучить";speechCurrentButton.classList.remove("speaking")}
  speechCurrentButton=null;speechCurrentText="";
}
async function speakMessage(text,button){
  if(speechCurrentText===text){stopMessageSpeech();return}
  stopMessageSpeech();
  speechCurrentText=text;speechCurrentButton=button;
  speechAbortController=new AbortController();
  button.textContent="… Подключаюсь";button.classList.add("speaking");
  try{
    const response=await fetch("/api/tts",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify({text:text.slice(0,4000)}),
      signal:speechAbortController.signal
    });
    if(!response.ok){let detail="Не удалось создать озвучивание";try{detail=(await response.json()).detail||detail}catch{}throw Error(detail)}
    if(speechAbortController?.signal.aborted||speechCurrentText!==text)return;

    const canStream=window.MediaSource&&MediaSource.isTypeSupported("audio/mpeg")&&response.body;
    if(canStream){
      const mediaSource=new MediaSource();
      speechMediaSource=mediaSource;
      speechObjectUrl=URL.createObjectURL(mediaSource);
      speechAudio=new Audio(speechObjectUrl);
      speechAudio.onended=()=>{if(speechCurrentText===text)stopMessageSpeech()};
      speechAudio.onerror=()=>{if(speechCurrentText===text){stopMessageSpeech();toast("Не удалось воспроизвести аудио")} };
      await new Promise((resolve,reject)=>{
        mediaSource.addEventListener("sourceopen",resolve,{once:true});
        mediaSource.addEventListener("error",()=>reject(Error("Не удалось открыть аудиопоток")),{once:true});
      });
      if(speechCurrentText!==text)return;
      const sourceBuffer=mediaSource.addSourceBuffer("audio/mpeg");
      const reader=response.body.getReader();
      let firstChunk=true;
      while(true){
        const {done,value}=await reader.read();
        if(done)break;
        if(speechCurrentText!==text)return;
        await new Promise((resolve,reject)=>{
          const onError=()=>reject(Error("Ошибка аудиопотока"));
          sourceBuffer.addEventListener("updateend",resolve,{once:true});
          sourceBuffer.addEventListener("error",onError,{once:true});
          try{sourceBuffer.appendBuffer(value)}catch(error){reject(error)}
        });
        if(firstChunk){
          firstChunk=false;
          button.textContent="■ Остановить";
          await speechAudio.play();
        }      }
      if(mediaSource.readyState==="open"&&!sourceBuffer.updating)mediaSource.endOfStream();
      if(firstChunk)throw Error("Сервис не вернул аудио");
    }else{
      const blob=await response.blob();
      if(speechAbortController?.signal.aborted||speechCurrentText!==text)return;
      speechObjectUrl=URL.createObjectURL(blob);
      speechAudio=new Audio(speechObjectUrl);
      speechAudio.onended=()=>{if(speechCurrentText===text)stopMessageSpeech()};
      speechAudio.onerror=()=>{if(speechCurrentText===text){stopMessageSpeech();toast("Не удалось воспроизвести аудио")} };
      button.textContent="■ Остановить";
      await speechAudio.play();
    }
  }catch(error){
    if(error.name!=="AbortError"&&speechCurrentText===text){stopMessageSpeech();toast("Озвучивание: "+error.message)}
  }
}
function drawHistory(){
  const box=$("chatMessages");box.replaceChildren();
  if(!history.length){
    const welcome=document.createElement("div");welcome.className="welcome-message";
    welcome.innerHTML="<div class='welcome-mark'>N</div><h2>На связи.</h2><p>Напиши сообщение, чтобы начать диалог.</p>";
    box.append(welcome);return;
  }
  history.forEach((item,index)=>{
    const row=document.createElement("div");row.className="message-row"+(item.from==="user"?" user-row":"");
    if(item.from!=="user"){const avatar=document.createElement("div");avatar.className="message-avatar";avatar.textContent="N";row.append(avatar)}
    const wrap=document.createElement("div");wrap.className="message-wrap";
    const bubble=document.createElement("div");bubble.className="message "+(item.from==="user"?"user-message":item.identity?"identity-message":"bot-message")+(item.searching?" search-pending":"");
    const text=document.createElement("div");text.className="message-text";text.textContent=item.text||"";bubble.append(text);
    (item.imagePreviews||[]).forEach(src=>{const image=document.createElement("img");image.src=src;image.alt="Прикреплённое изображение";image.className="message-image";bubble.append(image)});
    wrap.append(bubble);
    if(!item.pending&&item.text){
      const actions=document.createElement("div");actions.className="message-actions";
      const copy=document.createElement("button");copy.type="button";copy.textContent="Копировать";copy.onclick=async()=>{
        try{await navigator.clipboard.writeText(item.text);copy.textContent="Скопировано";setTimeout(()=>copy.textContent="Копировать",1400)}
        catch{const area=document.createElement("textarea");area.value=item.text;area.style.position="fixed";area.style.opacity="0";document.body.append(area);area.select();try{document.execCommand("copy");copy.textContent="Скопировано";setTimeout(()=>copy.textContent="Копировать",1400)}catch{toast("Не удалось скопировать текст")}area.remove()}
      };
      actions.append(copy);
      if(item.from==="bot"){
        const speak=document.createElement("button");speak.type="button";speak.textContent="🔊 Озвучить";
        speak.setAttribute("aria-label","Озвучить ответ");
        speak.onclick=()=>speakMessage(item.text,speak);
        actions.append(speak);
        const sourceUser=[...history.slice(0,index)].reverse().find(entry=>entry.from==="user");
        const hasImages=sourceUser&&((sourceUser.imagePreviews||[]).length||/\[Прикреплено изображений:\s*\d+\]/.test(sourceUser.text||""));
        if(sourceUser&&!hasImages){
          const retry=document.createElement("button");retry.type="button";retry.textContent="↻ Повторить";
          retry.setAttribute("aria-label","Повторить запрос и получить другой ответ");
          retry.title="Сгенерировать другой вариант ответа";
          retry.onclick=()=>{
            const sourceIndex=history.indexOf(sourceUser);
            if(sourceIndex<0)return;
            const snapshot=history.slice();
            sendMessage(sourceUser.text,[],{index:sourceIndex,messageId:sourceUser.id,snapshot});
          };
          actions.append(retry);
        }
      }
      if(item.from==="user"){
        const edit=document.createElement("button");edit.type="button";edit.textContent="Изменить";
        edit.onclick=()=>{
          const editor=document.createElement("textarea");editor.className="message-editor";editor.value=item.text;
          const controls=document.createElement("div");controls.className="message-edit-actions";
          const saveEdit=document.createElement("button");saveEdit.type="button";saveEdit.textContent="Изменить и отправить";
          saveEdit.onclick=()=>{const value=editor.value.trim();if(!value){toast("Сообщение не может быть пустым");return}const snapshot=history.slice();history.splice(index);sendMessage(value,[],{index,messageId:item.id,snapshot})};
          const cancel=document.createElement("button");cancel.type="button";cancel.textContent="Отмена";cancel.onclick=()=>drawHistory();
          controls.append(saveEdit,cancel);bubble.replaceChildren(editor,controls);editor.focus();editor.setSelectionRange(editor.value.length,editor.value.length);
        };
        actions.append(edit);
      }
      wrap.append(actions);
    }
    row.append(wrap);box.append(row);
  });
  box.scrollTop=box.scrollHeight;
}
function persistCodexHistory(){localStorage.setItem("nexus_codex_history",JSON.stringify(codexHistory.map(({imagePreviews,...item})=>item)))}
function switchProvider(provider,forceNewChat=false){
  stopMessageSpeech();
  if(!["gemini","mistral","groq","vaaya"].includes(provider))return;
  if(activeProvider===provider&&provider!=="vaaya")return;
  chatIdsByProvider[activeProvider]=activeChatId;localStorage.setItem("nexus_active_chats",JSON.stringify(chatIdsByProvider));
  activeProvider=provider;activeChatId=forceNewChat?null:chatIdsByProvider[provider];
  if(forceNewChat){chatIdsByProvider[provider]=null;localStorage.setItem("nexus_active_chats",JSON.stringify(chatIdsByProvider))}history=[];
  if(provider==="gemini")geminiHistory=history;else if(provider==="mistral")mistralHistory=history;else if(provider==="groq")groqHistory=history;else vaayaHistory=history;
  document.querySelectorAll("[data-provider]").forEach(el=>el.classList.toggle("active",el.dataset.provider===provider));
  const vaayaNames={"deepseek/deepseek-v4.1-flash:free":"DeepSeek Flash","openai/gpt-oss-20b:free":"GPT-OSS 20B","openai/gpt-oss-120b:free":"GPT-OSS 120B","google/gemma-4-26b-a4b-it:free":"Gemma 4"};
  const modelNames={gemini:"Gemini Flash",mistral:"Mistral Small",groq:"Groq · GPT-OSS 120B",vaaya:"Vaaya · "+(vaayaNames[selectedVaayaModel]||"DeepSeek Flash")};
  $("modelLabel").textContent=modelNames[provider];
  document.querySelectorAll("[data-vaaya-model]").forEach(el=>el.classList.toggle("active",el.dataset.vaayaModel===selectedVaayaModel));
  $("vaayaModelChoices").hidden=true;
  $("modelPickerMenu").querySelectorAll("[data-provider]").forEach(el=>el.hidden=false);
  $("modelStatus").textContent="● ONLINE";
  closeModelPicker();
  $("chatInput").placeholder="Напиши сообщение...";
  $("attachImage").disabled=provider==="mistral"||provider==="groq"||provider==="vaaya";
  $("webSearchButton").disabled=false;
  $("attachImage").title=(provider==="mistral"||provider==="groq"||provider==="vaaya")?"Вложения пока доступны в Gemini":"Прикрепить фото";
  document.querySelector(".suggestions").style.display=provider==="gemini"?"flex":"none";
  updateActiveChatHeader(null);drawHistory();if(forceNewChat)createNewChat(false);else loadChatList(provider,true);
}
document.querySelectorAll("[data-provider]").forEach(el=>el.addEventListener("click",()=>{
  if(el.dataset.provider==="vaaya"){
    $("modelPickerMenu").querySelectorAll("[data-provider]").forEach(item=>item.hidden=true);
    $("vaayaModelChoices").hidden=false;$("vaayaModelBack").focus();
    return;
  }
  switchProvider(el.dataset.provider);closeModelPicker();
}));
document.querySelectorAll("[data-vaaya-model]").forEach(el=>el.addEventListener("click",()=>{
  const changed=selectedVaayaModel!==el.dataset.vaayaModel;
  selectedVaayaModel=el.dataset.vaayaModel;
  localStorage.setItem("nexus_vaaya_model",selectedVaayaModel);
  switchProvider("vaaya",changed);
  closeModelPicker();
}));
$("vaayaModelBack").onclick=()=>{
  $("vaayaModelChoices").hidden=true;
  $("modelPickerMenu").querySelectorAll("[data-provider]").forEach(item=>item.hidden=false);
};
function openModelPicker(){
  $("modelPickerMenu").hidden=false;$("modelPickerBackdrop").hidden=false;
  $("modelPickerButton").setAttribute("aria-expanded","true");
  requestAnimationFrame(()=>$("modelPickerMenu").classList.add("open"));
}
function closeModelPicker(){
  if($("vaayaModelChoices"))$("vaayaModelChoices").hidden=true;
  $("modelPickerMenu")?.querySelectorAll("[data-provider]").forEach(item=>item.hidden=false);
  $("modelPickerMenu")?.classList.remove("open");
  if($("modelPickerMenu"))$("modelPickerMenu").hidden=true;
  if($("modelPickerBackdrop"))$("modelPickerBackdrop").hidden=true;
  $("modelPickerButton")?.setAttribute("aria-expanded","false");
}
$("modelPickerButton").onclick=()=>{$("modelPickerMenu").hidden?openModelPicker():closeModelPicker()};
$("modelPickerClose").onclick=closeModelPicker;
$("modelPickerBackdrop").onclick=closeModelPicker;
document.addEventListener("keydown",event=>{if(event.key==="Escape")closeModelPicker()});
async function prepareImage(file){
  if(!["image/jpeg","image/png","image/webp"].includes(file.type))throw Error("Поддерживаются JPG, PNG и WebP.");
  if(file.size>12*1024*1024)throw Error("Исходное фото слишком большое (максимум 12 МБ).");
  const bitmap=await createImageBitmap(file);
  const scale=Math.min(1,1600/Math.max(bitmap.width,bitmap.height));
  const canvas=document.createElement("canvas");
  canvas.width=Math.max(1,Math.round(bitmap.width*scale));
  canvas.height=Math.max(1,Math.round(bitmap.height*scale));
  canvas.getContext("2d").drawImage(bitmap,0,0,canvas.width,canvas.height);
  bitmap.close();
  const blob=await new Promise(resolve=>canvas.toBlob(resolve,"image/jpeg",0.82));
  if(!blob)throw Error("Не удалось обработать изображение.");
  if(blob.size>5*1024*1024)throw Error("Фото после обработки превышает 5 МБ.");
  const dataUrl=await new Promise((resolve,reject)=>{
    const reader=new FileReader();reader.onload=()=>resolve(reader.result);reader.onerror=()=>reject(Error("Не удалось прочитать фото."));reader.readAsDataURL(blob);
  });
  return {mime_type:"image/jpeg",data:dataUrl.split(",")[1],preview:dataUrl,name:file.name};
}
function renderImagePreview(){
  const box=$("imagePreview");box.replaceChildren();
  selectedImages.forEach((item,index)=>{
    const wrap=document.createElement("div");wrap.className="image-preview-item";
    const image=document.createElement("img");image.src=item.preview;image.alt=item.name;
    const remove=document.createElement("button");remove.type="button";remove.textContent="×";remove.setAttribute("aria-label","Убрать фото");
    remove.onclick=()=>{selectedImages.splice(index,1);renderImagePreview()};
    wrap.append(image,remove);box.append(wrap);
  });
  box.classList.toggle("visible",selectedImages.length>0);
}
$("attachImage").onclick=()=>$("imageInput").click();
$("imageInput").onchange=async event=>{
  const files=Array.from(event.target.files||[]);event.target.value="";
  if(selectedImages.length+files.length>3){toast("Можно прикрепить не больше 3 фото");return}
  const button=$("attachImage");button.disabled=true;
  try{
    for(const file of files)selectedImages.push(await prepareImage(file));
    renderImagePreview();
  }catch(error){toast(error.message)}
  finally{button.disabled=false}
};
async function sendMessage(value,images=[],editMeta=null){
  const message=value.trim();if(!message&&!images.length)return;
  const displayText=message||"Проанализируй прикреплённое изображение.";
  const pending={text:webSearchEnabled?"Ищу, отъебись нахуй, заебал…":"Думаю…",from:"bot",pending:true,searching:webSearchEnabled};
  if(editMeta)history.splice(editMeta.index);
  history.push({text:displayText,from:"user",imagePreviews:images.map(item=>item.preview),id:editMeta?.messageId},pending);drawHistory();
  const input=$("chatInput"),send=$("sendMessage");
  input.disabled=true;send.disabled=true;
  if(!initData){pending.text="Открой NEXUS через Telegram-бота.";pending.pending=false;input.disabled=false;send.disabled=false;drawHistory();return}
  const searchPhrases=["Ищу, отъебись нахуй, заебал…","Роюсь в интернете. Не мешай, блядь…","Проверяю источники, секунду…","Собираю факты, а не слухи…","Ещё немного. Интернет, как обычно, тормозит…"];
  let searchPhraseIndex=0;
  const searchTimer=pending.searching?setInterval(()=>{searchPhraseIndex=(searchPhraseIndex+1)%searchPhrases.length;pending.text=searchPhrases[searchPhraseIndex];const status=$("chatMessages").querySelector(".message-row:last-child .message-text");if(status&&pending.pending)status.textContent=pending.text},1900):null;
  try{
    const provider=activeProvider;
    const response=await fetch("/api/assistant/chat",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify({provider,model:provider==="vaaya"?selectedVaayaModel:undefined,chat_id:activeChatId,message,local_now:localDateTime(),edit_message_id:editMeta?.messageId,web_search:webSearchEnabled,images:images.map(({mime_type,data})=>({mime_type,data}))})
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Сервер вернул некорректный ответ (HTTP "+response.status+")")}
    if(!response.ok)throw Error(data.detail||"Ошибка HTTP "+response.status);
    pending.text=data.reply||"Пустой ответ от AI.";
    if(data.chat_id){activeChatId=Number(data.chat_id);chatIdsByProvider[provider]=activeChatId;localStorage.setItem("nexus_active_chats",JSON.stringify(chatIdsByProvider))}
    if(data.user_message_id)history[history.length-2].id=data.user_message_id;
    updateActiveChatHeader({title:history.find(item=>item.from==="user")?.text?.slice(0,58)||"Новый чат",message_count:history.length});
    loadChatList(provider,false);
  }catch(error){
    if(editMeta){history=editMeta.snapshot;pending.text="Не удалось пересоздать ответ: "+error.message;history.push(pending)}
    else pending.text="Ошибка: "+error.message;
  }
  if(searchTimer)clearInterval(searchTimer);
  pending.pending=false;pending.searching=false;input.disabled=false;send.disabled=false;
  if(activeProvider==="mistral")mistralHistory=history;else if(activeProvider==="groq")groqHistory=history;else if(activeProvider==="vaaya")vaayaHistory=history;else geminiHistory=history;
  drawHistory();input.blur();
  if(autoSpeechEnabled&&!pending.text.startsWith("Ошибка:")&&!pending.text.startsWith("Не удалось")){
    const actions=$("chatMessages").lastElementChild?.querySelector(".message-actions");
    const speakButton=actions?.querySelector('button[aria-label="Озвучить ответ"]');
    if(speakButton)speakMessage(pending.text,speakButton);
  }
}
$("chatForm").onsubmit=event=>{
  event.preventDefault();const input=$("chatInput"),value=input.value.trim(),images=selectedImages.slice();if(!value&&!images.length)return;
  input.value="";selectedImages=[];renderImagePreview();input.blur();sendMessage(value,images);
};
document.querySelectorAll("#view-assistant .suggestion").forEach(el=>el.onclick=()=>sendMessage(el.textContent));
const user=tg?.initDataUnsafe?.user;if(user&&$("helloName"))$("helloName").textContent=user.first_name||"пользователь";
renderStats();renderTasks();renderNotes();loadChatList(activeProvider,true);

let generatedImageUrl=null;
let imageQuotaTimer=null,imageQuotaResetAt=null;
function formatQuotaCountdown(){
  if(!imageQuotaResetAt)return "";
  const seconds=Math.max(0,Math.floor((imageQuotaResetAt-Date.now())/1000));
  const hours=Math.floor(seconds/3600),minutes=Math.floor((seconds%3600)/60),secs=seconds%60;
  return [hours,minutes,secs].map(v=>String(v).padStart(2,"0")).join(":");
}
function renderImageQuota(data){
  const el=$("imageQuota");
  if($("imageModel").value!=="lightcanvasai/z-image-turbo"){el.hidden=true;return}
  el.hidden=false;
  if(data){
    imageQuotaResetAt=new Date(data.reset_at).getTime();
    el.dataset.remaining=String(data.remaining);
    $("generateImage").disabled=data.remaining<=0;
    el.textContent=(data.remaining<=0?"Лимит исчерпан":"Осталось "+data.remaining+" из 10")+" · сброс через "+formatQuotaCountdown()+" UTC";
  }else{
    el.textContent="Проверяем дневной лимит LightCanvas…";
  }
}
async function loadImageQuota(){
  if($("imageModel").value!=="lightcanvasai/z-image-turbo"){renderImageQuota(null);return}
  renderImageQuota(null);
  try{
    const response=await fetch("/api/images/quota",{headers:{"X-Telegram-Init-Data":initData}});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||"Не удалось проверить лимит");
    renderImageQuota(data);
  }catch(error){
    $("imageQuota").hidden=false;
    $("imageQuota").textContent="Лимит недоступен: "+error.message;
  }
}
function onImageModelChange(){
  const lightcanvas=$("imageModel").value==="lightcanvasai/z-image-turbo";
  $("imageRatio").disabled=lightcanvas;
  if(lightcanvas)$("imageRatio").value="1:1";
  loadImageQuota();
}
$("imageModel").addEventListener("change",onImageModelChange);
imageQuotaTimer=setInterval(()=>{
  if($("imageModel").value==="lightcanvasai/z-image-turbo"&&imageQuotaResetAt){
    const remaining=Number($("imageQuota").dataset.remaining||0);
    $("imageQuota").textContent=(remaining<=0?"Лимит исчерпан":"Осталось "+remaining+" из 10")+" · сброс через "+formatQuotaCountdown()+" UTC";
    if(Date.now()>=imageQuotaResetAt)loadImageQuota();
  }
},1000);
$("imageForm").onsubmit=async event=>{
  event.preventDefault();
  const prompt=$("imagePrompt").value.trim();
  if(!prompt)return;
  if(!initData){toast("Открой NEXUS через Telegram");return}
  const button=$("generateImage"),result=$("imageResult"),model=$("imageModel").value;
  if(model==="lightcanvasai/z-image-turbo"&&Number($("imageQuota").dataset.remaining||0)<=0){toast("Дневной лимит LightCanvas исчерпан");return}
  button.disabled=true;
  button.innerHTML="<span>◌</span> Генерируем... <b>…</b>";
  result.innerHTML="<div class='image-result-empty'><span>◌</span><b>Создаём изображение</b><small>Это может занять некоторое время. Не закрывай вкладку.</small></div>";
  try{
    const response=await fetch("/api/images/generate",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify({prompt,model,aspect_ratio:$("imageRatio").value})
    });
    if(!response.ok){
      const raw=await response.text();let data;
      try{data=JSON.parse(raw)}catch{data={detail:"Сервер вернул ошибку HTTP "+response.status}}
      throw Error(data.detail||"Ошибка HTTP "+response.status);
    }
    const blob=await response.blob();
    if(!blob.type.startsWith("image/"))throw Error("Сервис вернул файл неизвестного формата.");
    if(generatedImageUrl)URL.revokeObjectURL(generatedImageUrl);
    generatedImageUrl=URL.createObjectURL(blob);
    result.replaceChildren();
    const image=document.createElement("img");image.src=generatedImageUrl;image.alt=prompt;
    image.style.aspectRatio=model==="lightcanvasai/z-image-turbo"?"1 / 1":$("imageRatio").value.replace(":"," / ");
    const actions=document.createElement("div");actions.className="image-result-actions";
    const send=document.createElement("button");send.type="button";send.textContent="↗ Отправить изображение в Telegram";
    send.onclick=async()=>{
      send.disabled=true;send.textContent="Отправляем...";
      try{
        const bytes=new Uint8Array(await blob.arrayBuffer());
        let binary="";
        const chunk=0x8000;
        for(let offset=0;offset<bytes.length;offset+=chunk)binary+=String.fromCharCode(...bytes.subarray(offset,offset+chunk));
        const response=await fetch("/api/images/send-to-chat",{
          method:"POST",
          headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
          body:JSON.stringify({mime_type:blob.type||"image/jpeg",data:btoa(binary)})
        });
        const raw=await response.text();let data={};
        try{data=raw?JSON.parse(raw):{}}catch{}
        if(!response.ok)throw Error(data.detail||"Ошибка отправки HTTP "+response.status);
        send.textContent="✓ Отправлено в Telegram";
        toast("Изображение отправлено в чат с ботом");
      }catch(error){
        send.disabled=false;send.textContent="↗ Отправить изображение в Telegram";
        toast("Не удалось отправить: "+error.message);
      }
    };
    actions.append(send);result.append(image,actions);
    toast("Изображение готово");
  }catch(error){
    result.innerHTML="";
    const message=document.createElement("div");message.className="image-result-error";message.textContent="Не удалось создать изображение: "+error.message;
    result.append(message);toast(error.message);
  }finally{
    button.disabled=false;
    button.innerHTML="<span>✳</span> Создать изображение <b>↗</b>";
    if(model==="lightcanvasai/z-image-turbo")await loadImageQuota();
  }
};
onImageModelChange();

$("voiceLaunch").onclick=()=>go("voice");
$("voiceBack").onclick=()=>go("assistant");
$("voiceOrb").onclick=toggleVoice;

function setVoiceStatus(status,hint){
  $("voiceStatus").textContent=status;
  $("voiceHint").textContent=hint||"";
}
function addVoiceTranscript(role,text){
  const box=$("voiceTranscript");
  const empty=box.querySelector(".voice-empty");if(empty)empty.remove();
  const line=document.createElement("div");line.className="voice-line "+(role==="user"?"voice-line-user":"voice-line-ai");
  const label=document.createElement("small");label.textContent=role==="user"?"ТЫ":"NEXUS";
  const body=document.createElement("p");body.textContent=text;
  line.append(label,body);box.append(line);
  while(box.children.length>18)box.firstElementChild.remove();
  box.scrollTop=box.scrollHeight;
}
function collectVoiceTranscript(role,text){
  if(!text)return;
  const key=role==="user"?"user":"assistant";
  voiceTranscriptBuffer[key]=(voiceTranscriptBuffer[key]+" "+text).trim();
}
function flushVoiceTranscript(){
  for(const role of ["user","assistant"]){
    const text=voiceTranscriptBuffer[role].trim();
    if(text)addVoiceTranscript(role,text);
    voiceTranscriptBuffer[role]="";
  }
}
function resampleVoice(input,inputRate,outputRate){
  if(inputRate===outputRate)return input;
  const ratio=inputRate/outputRate;
  const length=Math.floor(input.length/ratio);
  const output=new Float32Array(length);
  for(let i=0;i<length;i++){
    const start=Math.floor(i*ratio),end=Math.min(Math.floor((i+1)*ratio),input.length);
    let sum=0;for(let j=start;j<end;j++)sum+=input[j];
    output[i]=sum/Math.max(1,end-start);
  }
  return output;
}
function pcmToBase64(floatSamples){
  const pcm=new Int16Array(floatSamples.length);
  for(let i=0;i<floatSamples.length;i++){
    const sample=Math.max(-1,Math.min(1,floatSamples[i]));
    pcm[i]=sample<0?sample*32768:sample*32767;
  }
  const bytes=new Uint8Array(pcm.buffer);  let binary="";for(let i=0;i<bytes.length;i+=0x8000)binary+=String.fromCharCode(...bytes.subarray(i,Math.min(i+0x8000,bytes.length)));
  return btoa(binary);
}
function playVoiceAudio(encoded,sampleRate=24000){
  if(!voiceAudioContext)return;
  const binary=atob(encoded),bytes=new Uint8Array(binary.length);
  for(let i=0;i<binary.length;i++)bytes[i]=binary.charCodeAt(i);
  const usable=bytes.byteLength-(bytes.byteLength%2);
  const pcm=new Int16Array(bytes.buffer,bytes.byteOffset,usable/2);
  const samples=new Float32Array(pcm.length);
  for(let i=0;i<pcm.length;i++)samples[i]=pcm[i]/32768;
  const buffer=voiceAudioContext.createBuffer(1,samples.length,sampleRate);
  buffer.copyToChannel(samples,0);
  const source=voiceAudioContext.createBufferSource();source.buffer=buffer;source.connect(voiceAudioContext.destination);
  voiceSources.add(source);source.onended=()=>voiceSources.delete(source);
  const startAt=Math.max(voiceAudioContext.currentTime,voiceNextPlayTime);
  source.start(startAt);voiceNextPlayTime=startAt+buffer.duration;
  $("voiceOrb").classList.add("is-speaking");
}
function clearVoicePlayback(){
  for(const source of voiceSources){try{source.stop()}catch{}}
  voiceSources.clear();voiceNextPlayTime=voiceAudioContext?.currentTime||0;
  $("voiceOrb").classList.remove("is-speaking");
}
async function cleanupVoice(){
  if(voiceProcessor){voiceProcessor.disconnect();voiceProcessor.onaudioprocess=null;voiceProcessor=null}
  if(voiceGain){voiceGain.disconnect();voiceGain=null}
  if(voiceStream){voiceStream.getTracks().forEach(track=>track.stop());voiceStream=null}
  clearVoicePlayback();
  if(voiceAudioContext){const ctx=voiceAudioContext;voiceAudioContext=null;try{await ctx.close()}catch{}}
  $("voiceOrb").classList.remove("is-active","is-speaking");
  voiceStarting=false;
  $("voiceOrb").disabled=false;
  $("voiceOrb").classList.remove("is-connecting");
  $("voiceOrb").setAttribute("aria-label","Начать голосовой разговор");
}
async function toggleVoice(){
  if(voiceSocket){await stopVoice();return}
  if(!voiceStarting)await startVoice();
}
async function stopVoice(){
  const socket=voiceSocket;voiceSocket=null;
  if(socket){
    try{if(socket.readyState===WebSocket.OPEN)socket.send(JSON.stringify({type:"stop"}));socket.close()}catch{}
  }
  await cleanupVoice();
  setVoiceStatus("НЕ ПОДКЛЮЧЕНО","Разговор завершён. Можешь начать новый сеанс.");
}
async function startVoice(){
  if(voiceSocket||voiceStarting)return;
  if(!initData){toast("Открой NEXUS через Telegram");return}
  if(!navigator.mediaDevices?.getUserMedia){toast("Браузер не поддерживает доступ к микрофону");return}
  voiceStarting=true;
  $("voiceOrb").disabled=true;
  $("voiceOrb").classList.add("is-connecting");
  $("voiceOrb").setAttribute("aria-label","Подключение к голосовому разговору");
  voiceTranscriptBuffer={user:"",assistant:""};
  setVoiceStatus("ЗАПУСКАЮ","Запрашиваем доступ к микрофону...");
  try{
    voiceStream=await navigator.mediaDevices.getUserMedia({audio:{channelCount:1,echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
    const AudioContextClass=window.AudioContext||window.webkitAudioContext;
    voiceAudioContext=new AudioContextClass();
    await voiceAudioContext.resume();
    const socketUrl=new URL("/api/voice",window.location.href);
    socketUrl.protocol=socketUrl.protocol==="https:"?"wss:":"ws:";
    const socket=new WebSocket(socketUrl.toString());voiceSocket=socket;
    await new Promise((resolve,reject)=>{
      socket.onopen=resolve;
      socket.onerror=()=>reject(Error("Не удалось подключиться к NEXUS Voice"));
      socket.onclose=event=>{if(event.code!==1000)reject(Error("Соединение закрыто (код "+event.code+")"))};
    });
    socket.send(JSON.stringify({type:"auth",init_data:initData}));
    const source=voiceAudioContext.createMediaStreamSource(voiceStream);
    voiceProcessor=voiceAudioContext.createScriptProcessor(4096,1,1);
    voiceGain=voiceAudioContext.createGain();voiceGain.gain.value=0;
    voiceProcessor.onaudioprocess=event=>{
      if(!voiceSocket||voiceSocket.readyState!==WebSocket.OPEN)return;
      const input=event.inputBuffer.getChannelData(0);
      const resampled=resampleVoice(input,voiceAudioContext.sampleRate,16000);
      if(resampled.length)voiceSocket.send(JSON.stringify({type:"audio",data:pcmToBase64(resampled)}));
    };
    source.connect(voiceProcessor);voiceProcessor.connect(voiceGain);voiceGain.connect(voiceAudioContext.destination);
    $("voiceOrb").classList.add("is-active");
    voiceStarting=false;
    $("voiceOrb").disabled=false;
    $("voiceOrb").classList.remove("is-connecting");
    $("voiceOrb").setAttribute("aria-label","Завершить голосовой разговор");
    socket.onmessage=event=>{
      let packet;try{packet=JSON.parse(event.data)}catch{return}
      if(packet.type==="status"){
        if(packet.status==="connected")setVoiceStatus("СЛУШАЮ","Говори свободно. NEXUS ответит голосом.");
        else setVoiceStatus("ПОДКЛЮЧАЮСЬ","Устанавливаем связь с Gemini Live...");
      }else if(packet.type==="transcript"){
        if(packet.text)collectVoiceTranscript(packet.role,packet.text);
      }else if(packet.type==="audio"){
        playVoiceAudio(packet.data,packet.sample_rate||24000);
      }else if(packet.type==="interrupted"){
        clearVoicePlayback();$("voiceOrb").classList.add("is-active");
      }else if(packet.type==="turn_complete"){
        flushVoiceTranscript();
        $("voiceOrb").classList.remove("is-speaking");
        setVoiceStatus("СЛУШАЮ","Можешь продолжать разговор.");
      }else if(packet.type==="error"){
        toast(packet.message||"Ошибка голосового режима");
        setVoiceStatus("ОШИБКА",packet.message||"Не удалось запустить голосовой режим.");
      }
    };
    socket.onclose=()=>{
      if(voiceSocket===socket){voiceSocket=null;cleanupVoice();setVoiceStatus("СЕАНС ЗАВЕРШЁН","Соединение закрыто. Начни новый разговор.");}
    };
    socket.onerror=()=>toast("Проблема с соединением голосового режима");
    $("voiceTranscript").replaceChildren();
    voiceTranscriptBuffer={user:"",assistant:""};
  }catch(error){
    if(voiceSocket){try{voiceSocket.close()}catch{}voiceSocket=null}
    await cleanupVoice();
    setVoiceStatus("НЕ УДАЛОСЬ ПОДКЛЮЧИТЬСЯ",error.message||"Проверь доступ к микрофону и попробуй снова.");
    toast(error.message||"Не удалось запустить голосовой режим");
  }finally{
    voiceStarting=false;
    $("voiceOrb").disabled=false;
    $("voiceOrb").classList.remove("is-connecting");
  }
}



// NEXUS Calendar
let calendarMonth=new Date();calendarMonth.setDate(1);
let calendarSelected=new Date();calendarSelected.setHours(0,0,0,0);
let calendarEvents=[];let editingCalendarEvent=null;
const calendarCache=new Map();let calendarLoadSequence=0;let calendarInFlight=new Map();
const localDate=date=>[date.getFullYear(),String(date.getMonth()+1).padStart(2,"0"),String(date.getDate()).padStart(2,"0")].join("-");
const calendarRequest=async(url,options={})=>{
  if(!initData)throw Error("Открой NEXUS через Telegram");
  const response=await fetch(url,{...options,headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData,...(options.headers||{})}});
  const raw=await response.text();let data;try{data=JSON.parse(raw)}catch{throw Error("Некорректный ответ сервера")};
  if(!response.ok)throw Error(data.detail||"HTTP "+response.status);return data;
};
async function loadCalendar(force=false){
  const year=calendarMonth.getFullYear(),month=calendarMonth.getMonth();
  const key=year+"-"+String(month+1).padStart(2,"0");
  const sequence=++calendarLoadSequence;
  const cached=calendarCache.get(key);
  if(cached){
    calendarEvents=cached.events;
    renderCalendar();
    if(!force&&Date.now()-cached.time<10000){setCalendarStatus("");return}
  }else{
    calendarEvents=[];
    renderCalendar();
  }
  if(!initData){setCalendarStatus("Открой NEXUS через Telegram.",false);return}
  setCalendarStatus("Загружаем события…",false);
  if(calendarInFlight.has(key)){
    try{
      await calendarInFlight.get(key);
      const latest=calendarCache.get(key);
      if(latest&&sequence===calendarLoadSequence){calendarEvents=latest.events;renderCalendar();setCalendarStatus("")}
    }catch(error){
      if(sequence===calendarLoadSequence)setCalendarStatus("Не удалось загрузить события: "+error.message,true);
    }
    return;
  }
  const first=new Date(year,month,1),last=new Date(year,month+1,1);
  const url="/api/calendar/events?start="+encodeURIComponent(localDate(first)+"T00:00")+"&end="+encodeURIComponent(localDate(last)+"T00:00");
  const request=(async()=>{
    const controller=new AbortController();
    const timer=setTimeout(()=>controller.abort(),20000);
    try{
      const response=await fetch(url,{headers:{"X-Telegram-Init-Data":initData},signal:controller.signal,cache:"no-store"});
      const raw=await response.text();
      let data;
      try{data=JSON.parse(raw)}catch{throw Error("Сервер вернул некорректный ответ (HTTP "+response.status+")")}
      if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
      if(!Array.isArray(data.events))throw Error("В ответе сервера отсутствует список событий");
      calendarCache.set(key,{events:data.events,time:Date.now()});
      if(sequence===calendarLoadSequence){calendarEvents=data.events;renderCalendar();setCalendarStatus("")}
    }finally{clearTimeout(timer)}
  })();
  calendarInFlight.set(key,request);
  try{await request}catch(error){
    if(sequence===calendarLoadSequence){
      const message=error.name==="AbortError"?"Сервер календаря не ответил за 20 секунд.":error.message;
      setCalendarStatus("Не удалось загрузить календарь: "+message,true);
    }
  }finally{
    if(calendarInFlight.get(key)===request)calendarInFlight.delete(key);
  }
}
function setCalendarStatus(message,retry=false){
  const status=$("calendarStatus");
  if(!status)return;
  status.hidden=!message;
  status.querySelector("span").textContent=message;
  status.querySelector("button").hidden=!retry;
}
function renderCalendar(){
  const monthName=new Intl.DateTimeFormat("ru-RU",{month:"long",year:"numeric"}).format(calendarMonth);
  $("calendarMonth").textContent=monthName.charAt(0).toUpperCase()+monthName.slice(1);  const grid=$("calendarGrid");grid.replaceChildren();
  const firstDay=(new Date(calendarMonth.getFullYear(),calendarMonth.getMonth(),1).getDay()+6)%7;
  const count=new Date(calendarMonth.getFullYear(),calendarMonth.getMonth()+1,0).getDate();
  const today=localDate(new Date()),selected=localDate(calendarSelected);
  for(let i=0;i<firstDay;i++){const blank=document.createElement("div");blank.className="calendar-cell calendar-blank";grid.append(blank)}
  for(let day=1;day<=count;day++){
    const date=new Date(calendarMonth.getFullYear(),calendarMonth.getMonth(),day),key=localDate(date);
    const cell=document.createElement("button");cell.type="button";cell.className="calendar-cell"+(key===today?" is-today":"")+(key===selected?" is-selected":"");
    const num=document.createElement("span");num.textContent=day;cell.append(num);
    const countEvents=calendarEvents.filter(event=>event.start_at.slice(0,10)===key).length;
    if(countEvents){const dots=document.createElement("i");dots.className="calendar-dots";dots.textContent="●".repeat(Math.min(countEvents,3));cell.append(dots)}
    cell.onclick=()=>{calendarSelected=date;renderCalendar()};
    grid.append(cell);
  }
  renderCalendarDay();
}
function renderCalendarDay(){
  const key=localDate(calendarSelected);
  $("calendarSelectedDate").textContent=new Intl.DateTimeFormat("ru-RU",{weekday:"long",day:"numeric",month:"long"}).format(calendarSelected);
  const list=$("calendarDayEvents");list.replaceChildren();
  const events=calendarEvents.filter(event=>event.start_at.slice(0,10)===key).sort((a,b)=>a.start_at.localeCompare(b.start_at));
  if(!events.length){const empty=document.createElement("div");empty.className="empty-state";empty.textContent="На этот день событий нет.";list.append(empty)}
  events.forEach(event=>{
    const row=document.createElement("button");row.type="button";row.className="calendar-event";
    const time=document.createElement("time");time.textContent=event.start_at.slice(11,16);
    const info=document.createElement("span");const title=document.createElement("b");title.textContent=event.title;
    const desc=document.createElement("small");desc.textContent=event.description||"";info.append(title,desc);
    row.append(time,info);row.onclick=()=>openCalendarForm(event);list.append(row);
  });
}
function openCalendarForm(event=null){
  editingCalendarEvent=event;
  $("calendarEventForm").hidden=false;$("calendarFormTitle").textContent=event?"Изменить событие":"Новое событие";
  $("calendarEventTitle").value=event?.title||"";$("calendarEventDate").value=event?.start_at.slice(0,10)||localDate(calendarSelected);
  $("calendarEventTime").value=event?.start_at.slice(11,16)||"12:00";$("calendarEventEnd").value=event?.end_at?.slice(11,16)||"";
  $("calendarEventDescription").value=event?.description||"";$("calendarDelete").hidden=!event;
  $("calendarEventTitle").focus();
}
function closeCalendarForm(){$("calendarEventForm").hidden=true;editingCalendarEvent=null}
$("calendarRetry").onclick=()=>loadCalendar(true);
$("calendarPrev").onclick=()=>{calendarMonth.setMonth(calendarMonth.getMonth()-1);loadCalendar()};
$("calendarNext").onclick=()=>{calendarMonth.setMonth(calendarMonth.getMonth()+1);loadCalendar()};
$("calendarToday").onclick=()=>{calendarMonth=new Date();calendarMonth.setDate(1);calendarSelected=new Date();calendarSelected.setHours(0,0,0,0);loadCalendar()};
$("calendarAdd").onclick=()=>openCalendarForm();
$("calendarCancel").onclick=closeCalendarForm;
$("calendarEventForm").onsubmit=async event=>{
  event.preventDefault();
  const wasEditing=!!editingCalendarEvent;
  const payload={title:$("calendarEventTitle").value.trim(),description:$("calendarEventDescription").value.trim(),start_at:$("calendarEventDate").value+"T"+$("calendarEventTime").value,end_at:$("calendarEventEnd").value?$("calendarEventDate").value+"T"+$("calendarEventEnd").value:null,clear_end:wasEditing&&!$("calendarEventEnd").value};
  try{
    if(editingCalendarEvent)await calendarRequest("/api/calendar/events/"+editingCalendarEvent.id,{method:"PATCH",body:JSON.stringify(payload)});
    else await calendarRequest("/api/calendar/events",{method:"POST",body:JSON.stringify(payload)});
    calendarSelected=new Date($("calendarEventDate").value+"T00:00:00");calendarMonth=new Date(calendarSelected.getFullYear(),calendarSelected.getMonth(),1);
    closeCalendarForm();await loadCalendar(true);toast(wasEditing?"Событие обновлено":"Событие добавлено");
  }catch(error){toast("Не удалось сохранить: "+error.message)}
};
$("calendarDelete").onclick=async()=>{
  if(!editingCalendarEvent)return;
  try{await calendarRequest("/api/calendar/events/"+editingCalendarEvent.id,{method:"DELETE"});closeCalendarForm();await loadCalendar(true);toast("Событие удалено")}
  catch(error){toast("Не удалось удалить: "+error.message)}
};

function appendCodexFormattedText(container,text){
  const source=String(text||"");
  const fence=/\x60\x60\x60([a-zA-Z0-9_+#.-]*)[ \t]*\n([\s\S]*?)\x60\x60\x60/g;
  let cursor=0,match;
  const appendPlain=value=>{if(value)container.append(document.createTextNode(value))};
  while((match=fence.exec(source))){
    appendPlain(source.slice(cursor,match.index));
    const language=(match[1]||"text").toLowerCase();
    const codeText=match[2].replace(/\n$/,"");
    const panel=document.createElement("section");panel.className="codex-code-panel";
    const header=document.createElement("div");header.className="codex-code-header";
    const label=document.createElement("span");label.className="codex-code-language";label.textContent=language;
    const copy=document.createElement("button");copy.type="button";copy.className="codex-code-copy";copy.textContent="⧉ Копировать";
    copy.onclick=async()=>{
      try{
        if(navigator.clipboard&&window.isSecureContext)await navigator.clipboard.writeText(codeText);
        else throw new Error("Clipboard API unavailable");
        copy.textContent="✓ Скопировано";
      }catch{
        const area=document.createElement("textarea");area.value=codeText;area.setAttribute("readonly","");
        area.style.position="fixed";area.style.left="-9999px";document.body.append(area);area.select();
        let copied=false;try{copied=document.execCommand("copy")}catch{}
        area.remove();copy.textContent=copied?"✓ Скопировано":"Ошибка копирования";
      }
      setTimeout(()=>copy.textContent="⧉ Копировать",1600);
    };
    header.append(label,copy);
    const pre=document.createElement("pre");pre.className="codex-code-pre";
    const code=document.createElement("code");code.className="codex-code";
    const tokenPattern=/(<!--[\s\S]*?-->|\/\*[\s\S]*?\*\/|\/\/[^\n]*|#[^\n]*|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\x60(?:\\.|[^\x60\\])*\x60|<\/?[A-Za-z][^>]*>|\b(?:const|let|var|function|return|if|else|for|while|class|new|async|await|import|from|export|default|try|catch|finally|throw|def|pass|True|False|None|print|public|private|static|void|int|string|bool|SELECT|FROM|WHERE|INSERT|UPDATE|DELETE|CREATE|TABLE)\b|\b\d+(?:\.\d+)?\b)/gi;
    let tokenCursor=0,token;
    while((token=tokenPattern.exec(codeText))){
      if(token.index>tokenCursor)code.append(document.createTextNode(codeText.slice(tokenCursor,token.index)));
      const span=document.createElement("span"),value=token[0];
      if(value.startsWith("//")||value.startsWith("#")||value.startsWith("/*")||value.startsWith("<!--"))span.className="tok-comment";
      else if(value.startsWith('"')||value.startsWith("'")||value.charCodeAt(0)===96)span.className="tok-string";
      else if(value.startsWith("<"))span.className="tok-tag";
      else if(/^\d/.test(value))span.className="tok-number";
      else span.className="tok-keyword";
      span.textContent=value;code.append(span);tokenCursor=tokenPattern.lastIndex;
    }
    if(tokenCursor<codeText.length)code.append(document.createTextNode(codeText.slice(tokenCursor)));
    pre.append(code);panel.append(header,pre);container.append(panel);
    cursor=fence.lastIndex;
  }
  appendPlain(source.slice(cursor));
}
function codexFormatBytes(bytes){
  const value=Number(bytes)||0;
  if(value<1024)return value+" Б";
  if(value<1024*1024)return (value/1024).toFixed(1)+" КБ";
  return (value/1024/1024).toFixed(1)+" МБ";
}
async function codexDownload(url,filename){
  if(!initData){toast("Открой NEXUS через Telegram.");return}
  try{
    const response=await fetch(url,{headers:{"X-Telegram-Init-Data":initData},cache:"no-store"});
    if(!response.ok){
      let detail="Не удалось скачать файл.";
      try{const data=await response.json();detail=typeof data.detail==="string"?data.detail:detail}catch{}
      throw Error(detail);
    }
    const blob=await response.blob(),objectUrl=URL.createObjectURL(blob);
    const link=document.createElement("a");link.href=objectUrl;link.download=filename;
    document.body.append(link);link.click();link.remove();
    setTimeout(()=>URL.revokeObjectURL(objectUrl),30000);
    toast("Файл подготовлен: "+filename);
  }catch(error){toast("Ошибка скачивания: "+error.message)}
}
function drawCodexWorkspace(){
  const box=$("codexMessages");if(!box)return;
  box.replaceChildren();
  if(!codexHistory.length){
    const welcome=document.createElement("div");welcome.className="welcome-message";
    welcome.innerHTML="<div class='welcome-mark codex-welcome-mark'>⌘</div><h2>Codex готов.</h2><p>Задавай задачи по коду в отдельной пустой рабочей среде.</p>";
    box.append(welcome);return;
  }
  codexHistory.forEach(item=>{
    const row=document.createElement("div");row.className="message-row"+(item.from==="user"?" user-row":"");
    if(item.from!=="user"){const avatar=document.createElement("div");avatar.className="message-avatar codex-avatar";avatar.textContent="⌘";row.append(avatar)}
    const wrap=document.createElement("div");wrap.className="message-wrap";
    const bubble=document.createElement("div");bubble.className="message "+(item.from==="user"?"user-message":"bot-message");
    if(item.from==="user")bubble.textContent=item.text;
    else appendCodexFormattedText(bubble,item.text);
    wrap.append(bubble);
    if(item.from!=="user"&&!item.pending&&Array.isArray(item.files)&&item.files.length){
      const files=document.createElement("section");files.className="codex-file-panel";
      const heading=document.createElement("div");heading.className="codex-file-heading";heading.textContent="СОЗДАННЫЕ ФАЙЛЫ";
      files.append(heading);
      item.files.forEach(file=>{
        const line=document.createElement("div");line.className="codex-file-row";
        const name=document.createElement("span");name.className="codex-file-name";name.textContent=file.path;
        const size=document.createElement("small");size.textContent=codexFormatBytes(file.size);
        const download=document.createElement("button");download.type="button";download.className="codex-file-download";download.textContent="↓";
        download.title="Скачать "+file.path;download.setAttribute("aria-label","Скачать "+file.path);
        download.onclick=()=>codexDownload("/api/codex/file?path="+encodeURIComponent(file.path),file.path.split("/").pop()||"codex-file");
        line.append(name,size,download);files.append(line);
      });
      const archive=document.createElement("button");archive.type="button";archive.className="codex-archive-download";
      archive.textContent="↓  Скачать весь проект · ZIP";
      archive.onclick=()=>codexDownload("/api/codex/archive","codex-project.zip");
      files.append(archive);wrap.append(files);
    }
    if(item.from!=="user"&&!item.pending&&item.text){
      const actions=document.createElement("div");actions.className="codex-copy-actions";
      const copy=document.createElement("button");copy.type="button";copy.className="codex-copy-button";copy.textContent="⧉  Копировать ответ";
      copy.onclick=async()=>{
        try{
          if(navigator.clipboard&&window.isSecureContext)await navigator.clipboard.writeText(item.text);
          else throw new Error("Clipboard API unavailable");
          copy.textContent="✓  Скопировано";
        }catch{
          const area=document.createElement("textarea");area.value=item.text;area.setAttribute("readonly","");
          area.style.position="fixed";area.style.left="-9999px";document.body.append(area);area.select();
          let copied=false;try{copied=document.execCommand("copy")}catch{}
          area.remove();copy.textContent=copied?"✓  Скопировано":"Не удалось скопировать";
        }
        setTimeout(()=>copy.textContent="⧉  Копировать ответ",1800);
      };
      actions.append(copy);wrap.append(actions);
    }
    row.append(wrap);box.append(row);
  });
  box.scrollTop=box.scrollHeight;
}
async function loadCodexStatus(){
  if(!initData){$("codexStatus").textContent="● OPEN VIA TELEGRAM";return}
  try{
    const response=await fetch("/api/codex/status",{headers:{"X-Telegram-Init-Data":initData}});
    const data=await response.json();
    if(!response.ok){
      const detail=data.detail;
      $("codexStatus").textContent="● CODEX BLOCKED";
      $("codexStatus").title=typeof detail==="string"?detail:(detail?.message||"Доступ к Codex заблокирован");
      return;
    }
    if(response.ok&&data.configured){
      $("codexStatus").textContent="● XINGCHI · ONLINE";
      $("codexStatus").title=data.message||"Codex готов к работе";
    }else{
      $("codexStatus").textContent="● CODEX NEEDS SETUP";
      $("codexStatus").title=data.message||"Проверь настройки Codex Worker";
    }
  }catch{$("codexStatus").textContent="● CODEX STATUS UNAVAILABLE";$("codexStatus").title="Не удалось получить статус Codex Worker"}
}
async function sendCodexWorkspaceMessage(value){
  const message=value.trim();if(!message)return;
  const pending={text:"Codex ставит задачу в очередь…",from:"bot",pending:true};
  codexHistory.push({text:message,from:"user"},pending);persistCodexHistory();drawCodexWorkspace();
  const input=$("codexInput"),send=$("codexSend");
  input.disabled=true;send.disabled=true;
  if(!initData){pending.text="Открой NEXUS через Telegram-бота.";pending.pending=false;input.disabled=false;send.disabled=false;drawCodexWorkspace();return}
  const prompt=message;
  const requestId=window.crypto?.randomUUID?.()||"xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g,c=>{const r=Math.random()*16|0;return(c==="x"?r:(r&3|8)).toString(16)});
  const pause=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  const readJson=async response=>{
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Некорректный ответ сервера (HTTP "+response.status+")")}
    if(!response.ok){
      const detail=data.detail;
      const error=new Error(typeof detail==="string"?detail:(detail?.message||"Ошибка HTTP "+response.status));
      error.code=detail&&typeof detail==="object"?detail.code:"";
      error.ban=detail&&typeof detail==="object"?detail.ban:null;
      throw error;
    }
    return data;
  };
  try{
    const started=await fetch("/api/codex/run",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify({prompt,request_id:requestId})
    });
    const job=await readJson(started);
    if(!job.job_id)throw Error("Сервер не вернул ID задачи Codex.");
    pending.jobId=job.job_id;
    pending.text="Codex выполняет задачу…";persistCodexHistory();drawCodexWorkspace();
    const deadline=Date.now()+620000;
    let networkFailures=0;
    while(Date.now()<deadline){
      await pause(1800);
      let status;
      try{
        const response=await fetch("/api/codex/jobs/"+encodeURIComponent(job.job_id),{
          headers:{"X-Telegram-Init-Data":initData},
          cache:"no-store"
        });
        status=await readJson(response);
        networkFailures=0;
      }catch(error){
        networkFailures++;
        pending.text="Задача продолжает выполняться. Восстанавливаю соединение…";
        persistCodexHistory();drawCodexWorkspace();
        if(networkFailures>=8)throw Error("Связь с NEXUS потеряна. Задача сохранена на сервере; обнови раздел Codex, чтобы проверить результат.");
        await pause(Math.min(1000*networkFailures,5000));
        continue;
      }
      if(status.status==="completed"){
        const data=status.result||{};
        pending.text=data.reply||"Codex не вернул текстовый ответ.";
        if(data.changed_files)pending.text+="\n\nИзменённые файлы:\n"+data.changed_files;
        if(data.diff_stat)pending.text+="\n\n"+data.diff_stat;
        if(data.diff)pending.text+="\n\nDIFF:\n\x60\x60\x60diff\n"+data.diff.slice(0,12000)+"\n\x60\x60\x60";
        pending.files=Array.isArray(data.files)?data.files:[];
        delete pending.jobId;
        $("codexStatus").textContent="● XINGCHI · ONLINE";
        break;
      }
      if(status.status==="failed")throw Error(status.error||"Задача Codex завершилась с ошибкой.");
      pending.text=status.status==="queued"?"Codex ожидает свободный слот…":"Codex работает над задачей…";
      persistCodexHistory();drawCodexWorkspace();
    }
    if(Date.now()>=deadline)throw Error("Codex выполняет задачу дольше 10 минут. Задача сохранена на сервере.");
  }catch(error){
    pending.text=error.code==="CODEX_POLICY_VIOLATION"?error.message:"Ошибка Codex: "+error.message;
    $("codexStatus").textContent=error.code==="CODEX_POLICY_VIOLATION"?"● ACCESS REVOKED":"● CODEX ERROR";
    if(error.code==="CODEX_POLICY_VIOLATION"||error.code==="CODEX_BANNED")showCodexRules(error.message);
  }
  pending.pending=false;persistCodexHistory();drawCodexWorkspace();
  input.disabled=false;send.disabled=false;input.focus({preventScroll:true});
}
$("codexForm").onsubmit=event=>{
  event.preventDefault();const input=$("codexInput"),value=input.value.trim();if(!value)return;
  input.value="";sendCodexWorkspaceMessage(value);
};
$("clearCodexChat").onclick=()=>{
  codexHistory=[];persistCodexHistory();drawCodexWorkspace();toast("История Codex очищена");
};
document.querySelectorAll(".codex-suggestions .suggestion").forEach(button=>button.addEventListener("click",()=>sendCodexWorkspaceMessage(button.textContent)));
drawCodexWorkspace();
