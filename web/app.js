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
let mistralHistory=[];
let codexHistory=read("codex_history");
let activeProvider="gemini";
let selectedImages=[];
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
async function loadHistory(provider=activeProvider){
  if(!initData||provider==="codex")return;
  try{
    const response=await fetch("/api/assistant/history?provider="+encodeURIComponent(provider),{
      headers:{"X-Telegram-Init-Data":initData}
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Некорректный ответ сервера")}
    if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    const loaded=(data.messages||[]).map(item=>({text:item.text,from:item.role==="user"?"user":"bot"}));
    if(provider==="gemini")geminiHistory=loaded; else if(provider==="mistral")mistralHistory=loaded;
    if(activeProvider===provider){history=loaded;drawHistory()}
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
    const bubble=document.createElement("div");bubble.className="message "+(item.from==="user"?"user-message":"bot-message");
    if(item.text){const text=document.createElement("div");text.textContent=item.text;bubble.append(text)}
    (item.imagePreviews||[]).forEach(src=>{const image=document.createElement("img");image.src=src;image.alt="Прикреплённое изображение";image.className="message-image";bubble.append(image)});
    row.append(bubble);box.append(row);
  });
  box.scrollTop=box.scrollHeight;
}
function persistCodexHistory(){localStorage.setItem("nexus_codex_history",JSON.stringify(codexHistory.map(({imagePreviews,...item})=>item)))}
function switchProvider(provider){
  if(!["gemini","mistral","codex"].includes(provider))return;
  if(activeProvider===provider)return;
  if(activeProvider==="gemini")geminiHistory=history;
  else if(activeProvider==="mistral")mistralHistory=history;
  else{codexHistory=history;persistCodexHistory()}
  activeProvider=provider;
  history=provider==="gemini"?geminiHistory:provider==="mistral"?mistralHistory:codexHistory;
  if(provider!=="codex"&&!history.length)loadHistory(provider);
  document.querySelectorAll("[data-provider]").forEach(el=>el.classList.toggle("active",el.dataset.provider===provider));
  $("modelLabel").innerHTML=provider==="gemini"?"<i></i> GEMINI · FLASH LITE":provider==="mistral"?"<i></i> MISTRAL · SMALL":"<i></i> GEMINI · CODING AGENT";
  $("modelStatus").textContent=provider==="codex"?"CODE":"ONLINE";
  $("chatInput").placeholder=provider==="codex"?"Опиши задачу для Coding Agent...":"Напиши сообщение...";
  $("attachImage").disabled=provider==="mistral";
  $("attachImage").title=provider==="mistral"?"Вложения пока доступны в Gemini":"Прикрепить фото";
  document.querySelector(".suggestions").style.display=provider==="gemini"?"flex":"none";
  drawHistory();
}
document.querySelectorAll("[data-provider]").forEach(el=>el.addEventListener("click",()=>switchProvider(el.dataset.provider)));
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
async function sendMessage(value,images=[]){
  const message=value.trim();if(!message&&!images.length)return;
  const displayText=message||"Проанализируй прикреплённое изображение.";
  const pending={text:"Думаю…",from:"bot",pending:true};
  history.push({text:displayText,from:"user",imagePreviews:images.map(item=>item.preview)},pending);drawHistory();
  const input=$("chatInput"),send=$("chatForm").querySelector("button");
  input.disabled=true;send.disabled=true;
  if(!initData){pending.text="Открой NEXUS через Telegram-бота.";pending.pending=false;input.disabled=false;send.disabled=false;drawHistory();return}
  try{
    const isCodex=activeProvider==="codex";
    const provider=activeProvider;
    const previousContext=isCodex?history.slice(-8,-2).map(item=>(item.from==="user"?"User: ":"Codex: ")+item.text).join("\n").slice(-5000):"";
    const codexPrompt=previousContext?"Previous conversation context:\n"+previousContext+"\n\nCurrent task:\n"+message:message;
    const response=await fetch(isCodex?"/api/codex/run":"/api/assistant/chat",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify(isCodex?{prompt:codexPrompt,images:images.map(({mime_type,data})=>({mime_type,data}))}:{provider,message,images:images.map(({mime_type,data})=>({mime_type,data}))})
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
  if(activeProvider==="codex"){codexHistory=history;persistCodexHistory()}else if(activeProvider==="mistral")mistralHistory=history;else geminiHistory=history;
  drawHistory();input.focus({preventScroll:true});
}
$("chatForm").onsubmit=event=>{
  event.preventDefault();const input=$("chatInput"),value=input.value.trim(),images=selectedImages.slice();if(!value&&!images.length)return;
  input.value="";selectedImages=[];renderImagePreview();sendMessage(value,images);
};
$("clearChat").onclick=async()=>{
  if(activeProvider==="codex"){
    history.splice(0,history.length);codexHistory=history;persistCodexHistory();drawHistory();toast("История Codex очищена");return;
  }
  if(!initData){toast("Открой NEXUS через Telegram");return}
  const button=$("clearChat");button.disabled=true;
  try{
    const response=await fetch("/api/assistant/history?provider="+encodeURIComponent(activeProvider),{
      method:"DELETE",
      headers:{"X-Telegram-Init-Data":initData}
    });
    const raw=await response.text();let data;
    try{data=JSON.parse(raw)}catch{throw Error("Некорректный ответ сервера")}
    if(!response.ok)throw Error(data.detail||"HTTP "+response.status);
    history.splice(0,history.length);if(activeProvider==="mistral")mistralHistory=history;else geminiHistory=history;drawHistory();toast("История очищена");
  }catch(error){toast("Не удалось очистить историю: "+error.message)}
  finally{button.disabled=false}
};
document.querySelectorAll(".suggestion").forEach(el=>el.onclick=()=>sendMessage(el.textContent));
const user=tg?.initDataUnsafe?.user;if(user)$("helloName").textContent=user.first_name||"пользователь";
renderStats();renderTasks();renderNotes();loadHistory();

let generatedImageUrl=null;
$("imageForm").onsubmit=async event=>{
  event.preventDefault();
  const prompt=$("imagePrompt").value.trim();
  if(!prompt)return;
  if(!initData){toast("Открой NEXUS через Telegram");return}
  const button=$("generateImage"),result=$("imageResult");
  button.disabled=true;
  button.innerHTML="<span>◌</span> Генерируем... <b>…</b>";
  result.innerHTML="<div class='image-result-empty'><span>◌</span><b>Создаём изображение</b><small>Это может занять некоторое время. Не закрывай вкладку.</small></div>";
  try{
    const response=await fetch("/api/images/generate",{
      method:"POST",
      headers:{"Content-Type":"application/json","X-Telegram-Init-Data":initData},
      body:JSON.stringify({prompt,model:$("imageModel").value,aspect_ratio:$("imageRatio").value})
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
    image.style.aspectRatio=$("imageRatio").value.replace(":"," / ");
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
  }
};
