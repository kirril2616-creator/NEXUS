(()=>{"use strict";
const $=id=>document.getElementById(id);
const tg=window.Telegram?.WebApp;
tg?.ready();tg?.expand();
const initData=tg?.initData||"";
let selectedUser=null,users=[];
async function api(path){if(!initData)throw new Error("Открой страницу из Telegram Mini App.");const r=await fetch(path,{headers:{"X-Telegram-Init-Data":initData,"Cache-Control":"no-store"}});const data=await r.json().catch(()=>({}));if(!r.ok)throw new Error(data.detail||("HTTP "+r.status));return data;}
function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
function showError(target,error){target.replaceChildren(el("div","empty",error.message||String(error)));}
async function loadUsers(){const box=$("users");box.replaceChildren(el("div","empty","Загрузка…"));try{const data=await api("/api/admin/users");users=data.users||[];box.replaceChildren();if(!users.length){box.append(el("div","empty","Пока нет зарегистрированных пользователей."));return;}
users.forEach(user=>{const b=el("button","user"+(selectedUser===user.telegram_user_id?" active":""), "");b.type="button";b.append(el("div","uid","Telegram ID: "+user.telegram_user_id),el("div","meta",(user.message_count||0)+" сохранённых сообщений"));b.addEventListener("click",()=>{selectedUser=user.telegram_user_id;document.querySelectorAll(".user").forEach(x=>x.classList.remove("active"));b.classList.add("active");loadHistory();});box.append(b);});
if(selectedUser===null){selectedUser=users[0].telegram_user_id;box.querySelector(".user")?.classList.add("active");await loadHistory();}
}catch(e){showError(box,e);}}
async function loadHistory(){const box=$("messages");if(selectedUser===null){box.replaceChildren(el("div","empty","Выбери пользователя."));return;}box.replaceChildren(el("div","empty","Загрузка диалога…"));$("historyTitle").textContent="ИСТОРИЯ · "+selectedUser;try{const provider=$("provider").value;const data=await api("/api/admin/history?user_id="+encodeURIComponent(selectedUser)+"&provider="+encodeURIComponent(provider)+"&limit=200");box.replaceChildren();if(!data.messages?.length){box.append(el("div","empty","Для этой модели сохранённых сообщений нет."));return;}data.messages.forEach(m=>{const wrap=el("article","msg "+(m.role==="user"?"user":"assistant"));wrap.append(el("div","role",m.role==="user"?"ПОЛЬЗОВАТЕЛЬ":"ИИ"),el("div","",m.text||""),el("div","time",new Date(m.created_at).toLocaleString("ru-RU")));box.append(wrap);});}catch(e){showError(box,e);}}
$("provider").addEventListener("change",loadHistory);$("refresh").addEventListener("click",()=>{loadUsers();if(selectedUser!==null)loadHistory();});
loadUsers();
})();