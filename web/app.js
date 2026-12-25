const tg=window.Telegram?.WebApp;
tg?.ready();
tg?.expand();
tg?.setHeaderColor?.("#000000");
tg?.setBackgroundColor?.("#000000");

const initData=tg?.initData||"";
const $=id=>document.getElementById(id);
const read=(key,fallback=[])=>{try{return JSON.parse(localStorage.getItem("nexus_"+key))??fallback}catch{return fallback}};
let tasks=read("tasks"),notes=read("notes");
const history=[];
const codexHistory=[];
let codexLoaded=false;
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
  document.body.classList.toggle("chat-open",view==="assistant"||view==="codex");
  if(view==="tasks")renderTasks();
  if(view==="notes")renderNotes();
  if(view==="assistant")requestAnimationFrame(()=>$("chatInput").focus({preventScroll:true}));
  if(view==="codex"){if(!codexLoaded)loadCodexHistory();requestAnimationFrame(()=>$("codexInput").focus({preventScroll:true}));}
  window.scrollTo({top:0,behavior:"smooth"});
}
document.querySelectorAll("[data-view]").forEach(el=>el.addEventListener("click",()=>go(el.dataset.view)));
document.querySelectorAll("[data-go]").forEach(el=>el.addEventListener("click",()=>go(el.dataset.go)));
$("chatBack").onclick=()=>go("home");
$("codexBack").onclick=()=>go("home");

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
    history.splice(0,history.length,...(data.messages||[]).map(item=>({
      text:item.text,from:item.role==="user"?"user":"bot"
    })));
    drawHistory();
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
async function sendMessage(value){
  const message=value.trim();if(!message)return;
  const pending={text:"Думаю…",from:"bot",pending:true};
  history.push({text:message,from:"user"},pending);drawHistory();
  const input=$("chatInput"),send=$("chatForm").querySelector("button");
  input.disabled=true;send.disabled=true;
  if(!initData){pending.text="Открой NEXUS через Telegram-бота.";pending.pending=false;input.disabled=false;send.disabled=false;drawHistory();return}
  try{
    const response=await fetch("/api/assistant/chat",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify({message})
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Сервер вернул некорректный ответ (HTTP "+response.status+")")}
    if(!response.ok)throw Error(data.detail||"Ошибка HTTP "+response.status);
    pending.text=data.reply||"Пустой ответ от Gemini.";
  }catch(error){pending.text="Ошибка: "+error.message}
  pending.pending=false;input.disabled=false;send.disabled=false;drawHistory();input.focus({preventScroll:true});
}
$("chatForm").onsubmit=event=>{
  event.preventDefault();const input=$("chatInput"),value=input.value.trim();if(!value)return;
  input.value="";sendMessage(value);
};
$("clearChat").onclick=async()=>{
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
    history.splice(0,history.length);drawHistory();toast("История очищена");
  }catch(error){toast("Не удалось очистить историю: "+error.message)}
  finally{button.disabled=false}
};
document.querySelectorAll(".suggestion").forEach(el=>el.onclick=()=>sendMessage(el.textContent));
const user=tg?.initDataUnsafe?.user;if(user)$("helloName").textContent=user.first_name||"пользователь";
renderStats();renderTasks();renderNotes();loadHistory();


async function loadCodexStatus(){
  if(!initData){$("codexStatus").textContent="OPEN VIA TELEGRAM";return}
  try{
    const response=await fetch("/api/codex/status",{headers:{"X-Telegram-Init-Data":initData}});
    const data=await response.json();
    if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    $("codexStatus").textContent=data.configured?"ONLINE":"SETUP REQUIRED";
    $("codexStatus").title=data.configured?"Codex CLI connected":"Missing API key or Codex CLI";
  }catch(error){$("codexStatus").textContent="OFFLINE"}
}
async function loadCodexHistory(){
  if(!initData){
    codexHistory.splice(0,codexHistory.length,{text:"Открой NEXUS через Telegram-бота, чтобы использовать Codex.",from:"bot"});
    drawCodexHistory();return;
  }
  try{
    const response=await fetch("/api/codex/history",{headers:{"X-Telegram-Init-Data":initData}});
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Некорректный ответ сервера")}
    if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    codexHistory.splice(0,codexHistory.length,...(data.messages||[]).map(item=>({
      text:item.text,from:item.role==="user"?"user":"bot"
    })));
    codexLoaded=true;drawCodexHistory();
  }catch(error){
    toast("Codex: не удалось загрузить историю: "+error.message);
  }
}
function drawCodexHistory(){
  const box=$("codexMessages");box.replaceChildren();
  if(!codexHistory.length){
    const welcome=document.createElement("div");welcome.className="welcome-message";
    welcome.innerHTML="<div class='welcome-mark codex-mark'>⌘</div><h2>Codex на связи.</h2><p>Отдельный чат для кода, анализа и сложных задач.</p>";
    box.append(welcome);return;
  }
  codexHistory.forEach(item=>{
    const row=document.createElement("div");row.className="message-row"+(item.from==="user"?" user-row":"");
    if(item.from!=="user"){const avatar=document.createElement("div");avatar.className="message-avatar codex-avatar";avatar.textContent="⌘";row.append(avatar)}
    const bubble=document.createElement("div");bubble.className="message "+(item.from==="user"?"user-message":"bot-message");bubble.textContent=item.text;
    row.append(bubble);box.append(row);
  });
  box.scrollTop=box.scrollHeight;
}
async function sendCodexMessage(value){
  const message=value.trim();if(!message)return;
  const pending={text:"Codex обрабатывает запрос…",from:"bot",pending:true};
  codexHistory.push({text:message,from:"user"},pending);drawCodexHistory();
  const input=$("codexInput"),send=$("codexForm").querySelector("button");
  input.disabled=true;send.disabled=true;
  if(!initData){pending.text="Открой NEXUS через Telegram-бота.";pending.pending=false;input.disabled=false;send.disabled=false;drawCodexHistory();return}
  try{
    const response=await fetch("/api/codex/chat",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify({message})
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Сервер вернул некорректный ответ (HTTP "+response.status+")")}
    if(!response.ok)throw Error(data.detail||"Ошибка HTTP "+response.status);
    pending.text=data.reply||"Codex вернул пустой ответ.";
  }catch(error){pending.text="Ошибка Codex: "+error.message}
  pending.pending=false;input.disabled=false;send.disabled=false;drawCodexHistory();input.focus({preventScroll:true});
}
$("codexForm").onsubmit=event=>{
  event.preventDefault();const input=$("codexInput"),value=input.value.trim();if(!value)return;
  input.value="";sendCodexMessage(value);
};
$("clearCodexChat").onclick=async()=>{
  if(!initData){toast("Открой NEXUS через Telegram");return}
  const button=$("clearCodexChat");button.disabled=true;
  try{
    const response=await fetch("/api/codex/history",{
      method:"DELETE",
      headers:{"X-Telegram-Init-Data":initData}
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Некорректный ответ сервера")}
    if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    codexHistory.splice(0,codexHistory.length);drawCodexHistory();toast("История Codex очищена");
  }catch(error){toast("Не удалось очистить Codex: "+error.message)}
  finally{button.disabled=false}
};
document.querySelectorAll(".codex-suggestion").forEach(el=>el.onclick=()=>sendCodexMessage(el.textContent));
loadCodexStatus();
