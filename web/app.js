const tg=window.Telegram?.WebApp;
tg?.ready();
tg?.expand();
tg?.setHeaderColor?.("#000000");
tg?.setBackgroundColor?.("#000000");

const initData=tg?.initData||"";
const $=id=>document.getElementById(id);
const read=(key,fallback=[])=>{try{return JSON.parse(localStorage.getItem("nexus_"+key))??fallback}catch{return fallback}};
let tasks=read("tasks"),notes=read("notes");
let history=[];
let geminiHistory=[];
let codexHistory=read("codex_history");
let activeProvider="gemini";
const save=()=>{
  localStorage.setItem("nexus_tasks",JSON.stringify(tasks));
  localStorage.setItem("nexus_notes",JSON.stringify(notes));
};
function toast(message){
  const el=$("toast");
  el.textContent=message;
  el.classList.add("show");
  clearTimeout(window.nexusToastTimer);
  window.nexusToastTimer=setTimeout(()=>el.classList.remove("show"),2200);
}
function go(view){
  document.querySelectorAll(".view").forEach(el=>el.classList.toggle("active",el.id==="view-"+view));
  document.querySelectorAll("[data-view]").forEach(el=>el.classList.toggle("active",el.dataset.view===view));
  document.body.classList.toggle("chat-open",view==="assistant");
  if(view==="tasks")renderTasks();
  if(view==="notes")renderNotes();
  if(view==="assistant")requestAnimationFrame(()=>$("chatInput").focus({preventScroll:true}));
  window.scrollTo({top:0,behavior:"smooth"});
}
document.querySelectorAll("[data-view]").forEach(el=>el.addEventListener("click",()=>go(el.dataset.view)));
document.querySelectorAll("[data-go]").forEach(el=>el.addEventListener("click",()=>go(el.dataset.go)));
$("chatBack").onclick=()=>go("home");

function plural(n,one,few,many){
  const x=n%100, y=n%10;
  if(x>=11&&x<=14)return many;
  if(y===1)return one;
  if(y>=2&&y<=4)return few;
  return many;
}
function renderStats(){
  $("taskCountLabel").textContent=tasks.length+" "+plural(tasks.length,"задача","задачи","задач");
  $("noteCountLabel").textContent=notes.length+" "+plural(notes.length,"заметка","заметки","заметок");
  $("taskCountLabel2").textContent=tasks.length+" "+plural(tasks.length,"задача","задачи","задач");
  $("noteCountLabel2").textContent=notes.length+" "+plural(notes.length,"заметка","заметки","заметок");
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
async function loadHistory(){
  if(!initData)return;
  try{
    const response=await fetch("/api/assistant/history",{
      headers:{"X-Telegram-Init-Data":initData}
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Некорректный ответ сервера")}
    if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    geminiHistory=(data.messages||[]).map(item=>({
      text:item.text,from:item.role==="user"?"user":"bot"
    }));
    if(activeProvider==="gemini"){history=geminiHistory;drawHistory()}
  }catch(error){
    toast("Не удалось загрузить историю: "+error.message);
  }
}
function drawHistory(){
  const box=$("chatMessages");box.replaceChildren();
  if(!history.length){
    const welcome=document.createElement("div");welcome.className="welcome-message";
    welcome.innerHTML="<div class='welcome-mark'>N</div><h2>На связи.</h2><p>Напиши сообщение, чтобы начать диалог.</p>";
    box.append(welcome);return;
  }
  history.forEach(item=>{
    const row=document.createElement("div");row.className="message-row"+(item.from==="user"?" user-row":"");
    if(item.from!=="user"){const avatar=document.createElement("div");avatar.className="message-avatar";avatar.textContent="N";row.append(avatar)}
    const bubble=document.createElement("div");bubble.className="message "+(item.from==="user"?"user-message":"bot-message");bubble.textContent=item.text;
    row.append(bubble);box.append(row);
  });
  box.scrollTop=box.scrollHeight;
}
function persistCodexHistory(){localStorage.setItem("nexus_codex_history",JSON.stringify(codexHistory))}
function switchProvider(provider){
  if(provider!=="gemini"&&provider!=="codex")return;
  if(activeProvider===provider)return;
  if(activeProvider==="gemini")geminiHistory=history;
  else{codexHistory=history;persistCodexHistory()}
  activeProvider=provider;
  history=provider==="gemini"?geminiHistory:codexHistory;
  document.querySelectorAll("[data-provider]").forEach(el=>el.classList.toggle("active",el.dataset.provider===provider));
  $("modelLabel").innerHTML=provider==="gemini"?"<i></i> GEMINI · FLASH LITE":"<i></i> CODEX · AGENT";
  $("modelStatus").textContent=provider==="gemini"?"ONLINE":"CODE";
  $("chatInput").placeholder=provider==="gemini"?"Напиши сообщение...":"Опиши задачу для Codex...";
  document.querySelector(".suggestions").style.display=provider==="gemini"?"flex":"none";
  drawHistory();
}
document.querySelectorAll("[data-provider]").forEach(el=>el.addEventListener("click",()=>switchProvider(el.dataset.provider)));
async function sendMessage(value){
  const message=value.trim();if(!message)return;
  const pending={text:"Думаю…",from:"bot",pending:true};
  history.push({text:message,from:"user"},pending);drawHistory();
  const input=$("chatInput"),send=$("chatForm").querySelector("button");
  input.disabled=true;send.disabled=true;
  if(!initData){pending.text="Открой NEXUS через Telegram-бота.";pending.pending=false;input.disabled=false;send.disabled=false;drawHistory();return}
  try{
    const isCodex=activeProvider==="codex";
    const previousContext=isCodex?history.slice(-8,-2).map(item=>(item.from==="user"?"User: ":"Codex: ")+item.text).join("\\n").slice(-5000):"";
    const codexPrompt=previousContext?"Previous conversation context:\\n"+previousContext+"\\n\\nCurrent task:\\n"+message:message;
    const response=await fetch(isCodex?"/api/codex/run":"/api/assistant/chat",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify(isCodex?{prompt:codexPrompt}:{message})
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Сервер вернул некорректный ответ (HTTP "+response.status+")")}
    if(!response.ok)throw Error(data.detail||"Ошибка HTTP "+response.status);
    pending.text=data.reply||(activeProvider==="codex"?"Codex не вернул текстовый ответ.":"Пустой ответ от Gemini.");
    if(activeProvider==="codex"&&data.changed_files){
      pending.text+="\n\nИзменённые файлы:\n"+data.changed_files;
      if(data.diff_stat)pending.text+="\n\n"+data.diff_stat;
      if(data.diff)pending.text+="\n\nDIFF:\n"+data.diff.slice(0,12000);
      if(data.ok===false)pending.text+="\n\nCodex завершился с ошибкой (код "+data.exit_code+").";
    }
  }catch(error){pending.text="Ошибка: "+error.message}
  pending.pending=false;input.disabled=false;send.disabled=false;
  if(activeProvider==="codex"){codexHistory=history;persistCodexHistory()}
  drawHistory();input.focus({preventScroll:true});
}
$("chatForm").onsubmit=event=>{
  event.preventDefault();const input=$("chatInput"),value=input.value.trim();if(!value)return;
  input.value="";sendMessage(value);
};
$("clearChat").onclick=async()=>{
  if(activeProvider==="codex"){
    history.splice(0,history.length);codexHistory=history;persistCodexHistory();drawHistory();toast("История Codex очищена");return;
  }
  if(!initData){toast("Открой NEXUS через Telegram");return}
  const button=$("clearChat");button.disabled=true;
  try{
    const response=await fetch("/api/assistant/history",{
      method:"DELETE",
      headers:{"X-Telegram-Init-Data":initData}
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Некорректный ответ сервера")}
    if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    history.splice(0,history.length);geminiHistory=history;drawHistory();toast("История очищена");
  }catch(error){toast("Не удалось очистить историю: "+error.message)}
  finally{button.disabled=false}
};
document.querySelectorAll(".suggestion").forEach(el=>el.onclick=()=>sendMessage(el.textContent));
const user=tg?.initDataUnsafe?.user;if(user)$("helloName").textContent=user.first_name||"пользователь";
renderStats();renderTasks();renderNotes();loadHistory();
