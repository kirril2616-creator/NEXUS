(()=>{"use strict";
const $=id=>document.getElementById(id);
const tg=window.Telegram?.WebApp;tg?.ready();tg?.expand();
const initData=tg?.initData||"";
const state={users:[],events:[],selectedUser:null,maintenance:false,overview:null};
const sleep=ms=>new Promise(resolve=>setTimeout(resolve,ms));
document.body.classList.add("booting");
const boot=$("boot");
const reduced=window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches;
window.setTimeout(()=>{boot?.classList.add("done");document.body.classList.remove("booting");document.body.classList.add("ready");},reduced?0:6000);
async function api(path,options={}){
 if(!initData)throw new Error("Открой страницу из Telegram Mini App.");
 const headers={"X-Telegram-Init-Data":initData,"Cache-Control":"no-store",...(options.headers||{})};
 if(options.body)headers["Content-Type"]="application/json";
 const response=await fetch(path,{...options,headers});
 const data=await response.json().catch(()=>({}));
 if(!response.ok)throw new Error(data.detail||("HTTP "+response.status));
 return data;
}
function el(tag,cls,text){const node=document.createElement(tag);if(cls)node.className=cls;if(text!==undefined)node.textContent=text;return node;}
function showError(target,error){target.replaceChildren(el("div","empty","Ошибка: "+(error.message||String(error))));}
function duration(seconds){seconds=Math.max(0,Number(seconds)||0);const d=Math.floor(seconds/86400),h=Math.floor(seconds%86400/3600),m=Math.floor(seconds%3600/60);return d?d+"д "+h+"ч":h?h+"ч "+m+"м":m+"м";}
function switchPage(name){
 document.querySelectorAll(".page").forEach(page=>page.classList.toggle("active",page.id==="page-"+name));
 document.querySelectorAll("[data-page]").forEach(button=>button.classList.toggle("active",button.dataset.page===name));
 if(name==="users"&&state.users.length===0)loadUsers();
 if(name==="events"&&state.events.length===0)refreshEvents();
 if(name==="system")renderSystemMetrics();
}
document.querySelectorAll("[data-page]").forEach(button=>button.addEventListener("click",()=>switchPage(button.dataset.page)));
function renderRenderUsage(info){
 const used=Number(info?.used_hours||0),limit=Number(info?.limit_hours||750),remaining=Number(info?.remaining_hours??Math.max(0,limit-used));
 $("renderUsageValue").textContent=used.toFixed(2)+" / "+limit.toFixed(0)+" ч";
 $("renderUsageFill").style.width=Math.min(100,Math.max(0,Number(info?.percent||0)))+"%";
 $("renderUsageUsed").textContent="Расход NEXUS: "+used.toFixed(2)+" ч";
 $("renderUsageRemaining").textContent="Расчётный остаток лимита: "+remaining.toFixed(2)+" ч";
 $("renderUsageNote").textContent=(info?.scope||"Оценка только сервиса NEXUS; лимит общий для Workspace.")+" Данные приблизительные: Render не предоставляет официальный счётчик Free Instance Hours через публичный API.";
}
function renderOverview(data){
 renderRenderUsage(data.render_usage);
 const cards=[
 ["СОСТОЯНИЕ",data.maintenance?.enabled?"MAINTENANCE":"ONLINE",data.maintenance?.enabled?"Доступ пользователей закрыт":"Сервис работает"],
 ["ПОЛЬЗОВАТЕЛИ",data.users_total??0,"Всего аккаунтов"],
 ["СООБЩЕНИЯ",data.messages_total??0,(data.messages_24h??0)+" за 24 часа"],
 ["RAM",Number(data.memory_mb||0).toFixed(1)+" MB","Пиковое значение процесса"],
 ["UPTIME",duration(data.uptime_seconds),"CPU "+Number(data.cpu_percent||0).toFixed(1)+"%"]
 ];
 const box=$("overviewCards");box.replaceChildren();
 cards.forEach(([label,value,note])=>{const card=el("div","stat");card.append(el("div","stat-label",label),el("div","stat-value",String(value)),el("div","stat-note",note));box.append(card);});
 $("activitySummary").textContent=(data.active_users_24h??0)+" активных пользователей · "+(data.messages_24h??0)+" сообщений · "+(data.calendar_events_total??0)+" событий календаря";
 $("systemDetails").textContent="Обновлено: "+new Date().toLocaleTimeString("ru-RU");
 state.maintenance=!!data.maintenance?.enabled;renderMaintenance(data.maintenance);
 state.overview=data;renderSystemMetrics();
}
async function refreshOverview(){try{const data=await api("/api/admin/overview");renderOverview(data);}catch(error){showError($("overviewCards"),error);showError($("systemMetrics"),error);}}
function renderMaintenance(info){
 const status=$("maintenanceStatus"),button=$("maintenanceToggle");
 status.replaceChildren(el("span","dot "+(state.maintenance?"warning":"online")),el("span","",state.maintenance?"ТЕХОБСЛУЖИВАНИЕ ВКЛЮЧЕНО":"NEXUS РАБОТАЕТ"));
 $("maintenanceHint").textContent=state.maintenance?(info?.message||"Пользователи временно не имеют доступа."):"Администратор сохраняет доступ к NEXUS.";
 button.disabled=false;button.textContent=state.maintenance?"Завершить обслуживание":"Включить техобслуживание";button.className="btn "+(state.maintenance?"primary":"danger");
}
async function refreshProviders(){
 const box=$("providers");try{const data=await api("/api/admin/providers");box.replaceChildren();
 const labels={gemini:"Gemini",mistral:"Mistral",groq:"Groq",vaaya:"Vaaya"};
 (data.providers||[]).forEach(provider=>{const row=el("div","provider"),left=el("div","");left.append(el("div","provider-name",labels[provider.id]||provider.id),el("div","provider-meta",(provider.messages??0)+" сообщений · "+(provider.users??0)+" пользователей"));row.append(left,el("div","provider-status",provider.configured?"КЛЮЧ НАСТРОЕН":"НЕ ПОДКЛЮЧЁН"));box.append(row);});
 if(!data.providers?.length)box.append(el("div","empty","Нет данных."));
 }catch(error){showError(box,error);}
}
async function checkProviders(){
 const button=$("checkProviders"),box=$("providerChecks");button.disabled=true;button.textContent="Проверяем…";
 try{const data=await api("/api/admin/providers/check",{method:"POST"});box.replaceChildren();
 const names={gemini:"Gemini",mistral:"Mistral",groq:"Groq",vaaya:"Vaaya"};
 const statuses={online:"ДОСТУПЕН",error:"ОШИБКА API",timeout:"ТАЙМАУТ",not_configured:"НЕ ПОДКЛЮЧЁН",configured:"КЛЮЧ НАСТРОЕН"};
 (data.checks||[]).forEach(item=>{const row=el("div","provider"),left=el("div","");left.append(el("div","provider-name",names[item.provider]||item.provider),el("div","provider-meta",item.http_status?"HTTP "+item.http_status:(item.note||"")));row.append(left,el("div","provider-status",(statuses[item.status]||item.status)+(item.latency_ms!=null?" · "+item.latency_ms+" мс":"")));box.append(row);});
 if(!data.checks?.length)box.append(el("div","empty","Нет результатов."));
 }catch(error){showError(box,error);}finally{button.disabled=false;button.textContent="Запустить проверку";}
}
async function refreshEvents(){
 const box=$("events");try{const data=await api("/api/admin/events?limit=100");state.events=data.events||[];renderEvents();}
 catch(error){showError(box,error);}
}
function renderEvents(){
 const box=$("events"),query=$("eventSearch").value.trim().toLowerCase();box.replaceChildren();
 const filtered=state.events.filter(event=>[event.category,event.message,event.level,event.telegram_user_id].some(value=>String(value??"").toLowerCase().includes(query)));
 $("eventCount").textContent=filtered.length+" / "+state.events.length;
 if(!filtered.length){box.append(el("div","empty",query?"Совпадений нет.":"Событий пока нет."));return;}
 filtered.forEach(event=>{const row=el("div","event"),left=el("div","");left.append(el("div","provider-name",(event.category||"EVENT")+" · "+(event.message||"Без описания")),el("div","event-meta",new Date(event.created_at).toLocaleString("ru-RU")+(event.telegram_user_id?" · Telegram ID "+event.telegram_user_id:"")));row.append(left,el("div","event-level",String(event.level||"info").toUpperCase()));box.append(row);});
}
async function loadUsers(){
 const box=$("users");box.replaceChildren(el("div","empty","Загрузка…"));
 try{const data=await api("/api/admin/users");state.users=data.users||[];renderUsers();
 if(state.selectedUser===null&&state.users.length){state.selectedUser=state.users[0].telegram_user_id;renderUsers();await loadHistory();}
 }catch(error){showError(box,error);}
}
function renderUsers(){
 const box=$("users"),query=$("userSearch").value.trim().toLowerCase();box.replaceChildren();
 const filtered=state.users.filter(user=>String(user.telegram_user_id).toLowerCase().includes(query));
 $("userCount").textContent=filtered.length+" / "+state.users.length;
 if(!filtered.length){box.append(el("div","empty","Пользователи не найдены."));return;}
 filtered.forEach(user=>{
  const button=el("button","user"+(state.selectedUser===user.telegram_user_id?" active":""));button.type="button";
  button.append(el("div","uid","TELEGRAM ID · "+user.telegram_user_id),el("div","meta",(user.message_count||0)+" сохранённых сообщений"),el("div","meta","Активность: "+(user.last_seen_at?new Date(user.last_seen_at).toLocaleString("ru-RU"):"нет данных")));
  button.addEventListener("click",()=>{state.selectedUser=user.telegram_user_id;renderUsers();loadHistory();});box.append(button);
 });
}
async function loadHistory(){
 const box=$("messages");if(state.selectedUser===null){box.replaceChildren(el("div","empty","Выбери пользователя."));return;}
 const provider=$("provider").value;box.replaceChildren(el("div","empty","Загрузка истории…"));
 $("historyTitle").textContent="ИСТОРИЯ ДИАЛОГА";$("selectedUserLabel").textContent="TELEGRAM ID · "+state.selectedUser;
 try{const data=await api("/api/admin/history?user_id="+encodeURIComponent(state.selectedUser)+"&provider="+encodeURIComponent(provider)+"&limit=200");box.replaceChildren();
 if(!data.messages?.length){box.append(el("div","empty","Для этой модели сохранённых сообщений нет."));return;}
 data.messages.forEach(message=>{const item=el("article","msg "+(message.role==="user"?"user":"assistant"));item.append(el("div","role",message.role==="user"?"ПОЛЬЗОВАТЕЛЬ":"ИИ"),el("div","",message.text||""),el("div","time",new Date(message.created_at).toLocaleString("ru-RU")));box.append(item);});
 }catch(error){showError(box,error);}
}
function renderSystemMetrics(){
 const box=$("systemMetrics");if(!state.overview){box.replaceChildren(el("div","empty","Нет данных."));return;}
 const data=state.overview,rows=[["Статус сервиса",data.maintenance?.enabled?"Техобслуживание":"Онлайн"],["Время работы",duration(data.uptime_seconds)],["Использование RAM",Number(data.memory_mb||0).toFixed(1)+" MB"],["CPU",Number(data.cpu_percent||0).toFixed(1)+"%"],["Пользователей всего",data.users_total??0],["Сообщений за 24 часа",data.messages_24h??0],["Активных пользователей за 24 часа",data.active_users_24h??0]];
 box.replaceChildren();rows.forEach(([key,value])=>{const row=el("div","system-kv");row.append(el("span","",key),el("span","",String(value)));box.append(row);});
}
function csvEscape(value){const text=String(value??"");return '"'+text.replace(/"/g,'""')+'"';}
function downloadCsv(filename,headers,rows){
 const content="\uFEFF"+[headers,...rows].map(row=>row.map(csvEscape).join(";")).join("\r\n");
 const blob=new Blob([content],{type:"text/csv;charset=utf-8"}),url=URL.createObjectURL(blob),link=document.createElement("a");
 link.href=url;link.download=filename;document.body.append(link);link.click();link.remove();URL.revokeObjectURL(url);
}
$("exportUsers").addEventListener("click",()=>downloadCsv("nexus-users.csv",["Telegram ID","Сообщения","Последняя активность"],state.users.map(user=>[user.telegram_user_id,user.message_count,user.last_seen_at])));
$("exportEvents").addEventListener("click",()=>downloadCsv("nexus-events.csv",["Уровень","Категория","Событие","Telegram ID","Дата"],state.events.map(event=>[event.level,event.category,event.message,event.telegram_user_id,event.created_at])));
$("userSearch").addEventListener("input",renderUsers);
$("eventSearch").addEventListener("input",renderEvents);
$("provider").addEventListener("change",loadHistory);
$("refreshHistory").addEventListener("click",loadHistory);
$("refreshEvents").addEventListener("click",refreshEvents);
$("checkProviders").addEventListener("click",checkProviders);
$("maintenanceToggle").addEventListener("click",async()=>{
 const enabled=!state.maintenance;
 const message=enabled?"Включить техобслуживание? Все пользователи, кроме администратора, потеряют доступ к NEXUS.":"Завершить техобслуживание и вернуть доступ пользователям?";
 if(!window.confirm(message))return;
 const button=$("maintenanceToggle");button.disabled=true;
 try{await api("/api/admin/maintenance",{method:"POST",body:JSON.stringify({enabled,message:"NEXUS находится на техническом обслуживании. Попробуйте позднее."})});await Promise.all([refreshOverview(),refreshEvents()]);}
 catch(error){window.alert(error.message);}finally{button.disabled=false;}
});
async function refreshAll(){
 const button=$("refreshAll");button.disabled=true;button.textContent="Обновление…";
 await Promise.all([refreshOverview(),refreshProviders(),refreshEvents(),loadUsers()]);
 if(state.selectedUser!==null)await loadHistory();
 button.disabled=false;button.textContent="↻ Обновить данные";
}
$("refreshAll").addEventListener("click",refreshAll);
async function init(){await Promise.all([refreshOverview(),refreshProviders(),refreshEvents(),loadUsers()]);}
init();
window.setInterval(()=>{refreshOverview();refreshProviders();refreshEvents();},30000);
})();