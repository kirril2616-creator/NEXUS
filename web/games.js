(()=>{"use strict";
const $=id=>document.getElementById(id);
const panels=[...document.querySelectorAll("[data-game-panel]")];
const tabs=[...document.querySelectorAll("[data-game]")];
let active="snake";
function selectGame(name){clearInterval(snakeLoop);clearInterval(blockLoop);active=name;tabs.forEach(b=>b.classList.toggle("active",b.dataset.game===name));panels.forEach(p=>p.classList.toggle("active",p.dataset.gamePanel===name));if(name==="snake")snakeDraw();else if(name==="blocks")blocksDraw();if(name==="blocks"&&blocksState==="playing")blocksStartLoop();else if(name==="snake"&&snakeState==="playing")snakeStartLoop();}
tabs.forEach(b=>b.addEventListener("click",()=>selectGame(b.dataset.game)));
const getBest=k=>Number(localStorage.getItem("nexus_arcade_"+k)||0);
const setBest=(k,v)=>{if(v>getBest(k))localStorage.setItem("nexus_arcade_"+k,String(v));};
function overlay(id,title,desc,button,action){const el=$(id);el.querySelector("b").textContent=title;el.querySelector("p").textContent=desc;const b=el.querySelector("button");b.textContent=button;b.onclick=action;el.hidden=false;}
function hide(id){$(id).hidden=true;}
// Snake
const sc=$("snakeCanvas"),sx=sc.getContext("2d"),N=20,C=400;let snake=[],food={x:14,y:10},sd={x:1,y:0},next={x:1,y:0},snakeScore=0,snakeState="ready",snakeLoop=0,snakeLast=0;
function snakeBest(){ $("snakeBest").textContent=getBest("snake");}
function snakeReset(){snake=[{x:7,y:10},{x:6,y:10},{x:5,y:10}];sd={x:1,y:0};next={x:1,y:0};snakeScore=0;snakeState="playing";snakeSpeedFactor=1;snakeSpeedUntil=0;snakeInvulnerableUntil=0;snakeBonusLength=0;snakeBombs=[];snakeExtraFood=[];snakeTripleUntil=0,snakeSpeedUntil=0;challengeActive=false;challengeTarget=[];challengeProgress=0;clearInterval(challengeClock);challengeScheduleNext();$("snakeScore").textContent="0";snakeBest();hide("snakeOverlay");snakePlaceFood();snakeDraw();snakeStartLoop();}
function snakePlaceFood(){do{food={x:Math.floor(Math.random()*N),y:Math.floor(Math.random()*N)}}while(snake.some(p=>p.x===food.x&&p.y===food.y));}
function snakeDir(x,y){if(snakeState!=="playing"||(x===-sd.x&&y===-sd.y)||(x===-next.x&&y===-next.y))return;next={x,y};}
function snakeTick(){const now=Date.now();if(snakeSpeedUntil&&now>=snakeSpeedUntil){snakeSpeedUntil=0;snakeSpeedFactor=1;snakeRestartSpeed();}if(now>=snakeTripleUntil)snakeExtraFood=[];if(now>=snakeBombUntil)snakeBombs=[];sd=next;const h={x:(snake[0].x+sd.x+N)%N,y:(snake[0].y+sd.y+N)%N};if(Date.now()<snakeBombUntil&&snakeBombs.some(p=>p.x===h.x&&p.y===h.y)){snakeState="over";clearInterval(snakeLoop);setBest("snake",snakeScore);snakeBest();overlay("snakeOverlay","Бум!","Счёт: "+snakeScore,"Ещё раунд",snakeReset);return;}if(Date.now()>=snakeBombUntil)snakeBombs=[];if(snake.slice(0,-1).some(p=>p.x===h.x&&p.y===h.y)&&Date.now()>=snakeInvulnerableUntil){snakeState="over";clearInterval(snakeLoop);setBest("snake",snakeScore);snakeBest();overlay("snakeOverlay","Раунд завершён","Счёт: "+snakeScore+" · Рекорд: "+getBest("snake"),"Ещё раунд",snakeReset);return;}challengeVisit(h);snake.unshift(h);const extraIndex=snakeExtraFood.findIndex(p=>p.x===h.x&&p.y===h.y);const ate=h.x===food.x&&h.y===food.y||extraIndex>=0;if(h.x===food.x&&h.y===food.y){snakeScore+=10;$("snakeScore").textContent=snakeScore;snakePlaceFood();}else if(extraIndex>=0){snakeScore+=10;$("snakeScore").textContent=snakeScore;snakeExtraFood.splice(extraIndex,1);}if(Date.now()>=snakeTripleUntil)snakeExtraFood=[];if(!ate){if(snakeBonusLength>0)snakeBonusLength--;else snake.pop();}snakeDraw();}
function snakeDraw(){if(!sx)return;sx.fillStyle="#090909";sx.fillRect(0,0,C,C);sx.strokeStyle="#ffffff0b";sx.lineWidth=1;for(let i=0;i<=N;i++){sx.beginPath();sx.moveTo(i*20,0);sx.lineTo(i*20,C);sx.stroke();sx.beginPath();sx.moveTo(0,i*20);sx.lineTo(C,i*20);sx.stroke();}
 const now=Date.now();const activeEffects=[];if(snakeSpeedUntil>now)activeEffects.push((snakeSpeedFactor<1?"SLOW":"RUSH")+" · "+Math.ceil((snakeSpeedUntil-now)/1000)+"с");if(snakeInvulnerableUntil>now)activeEffects.push("ЩИТ · "+Math.ceil((snakeInvulnerableUntil-now)/1000)+"с");if(snakeTripleUntil>now)activeEffects.push("×3 ЯБЛОКА · "+Math.ceil((snakeTripleUntil-now)/1000)+"с");if(snakeBlindUntil>now)activeEffects.push("ОБЗОР 3×3 · "+Math.ceil((snakeBlindUntil-now)/1000)+"с");if(snakeBombUntil>now)activeEffects.push("БОМБЫ · "+Math.ceil((snakeBombUntil-now)/1000)+"с");if(activeEffects.length){sx.save();sx.font="bold 10px sans-serif";sx.textAlign="left";sx.fillStyle="#fff";activeEffects.forEach((label,i)=>{sx.fillText(label,9,challengeActive?31+i*13:16+i*13);});sx.restore();}
 if(challengeActive){const left=Math.max(0,Math.ceil((challengeDeadline-Date.now())/1000));sx.save();sx.font="bold 11px sans-serif";sx.textAlign="left";sx.fillStyle="#fff";sx.fillText("NEXUS CHALLENGE  ·  "+left+"s  ·  "+challengeProgress+"/"+challengeTarget.length,9,16);challengeTarget.forEach((p,i)=>{sx.fillStyle=i<challengeProgress?"#ffffff25":"#ffffff55";sx.strokeStyle=i===challengeProgress?"#fff":"#ffffff99";sx.lineWidth=i===challengeProgress?2:1;sx.fillRect(p.x*20+3,p.y*20+3,14,14);sx.strokeRect(p.x*20+3,p.y*20+3,14,14);if(i===challengeProgress){sx.fillStyle="#fff";sx.font="bold 8px sans-serif";sx.textAlign="center";sx.fillText("▶",p.x*20+10,p.y*20+13);}});sx.restore();}
 sx.fillStyle="#fff";sx.shadowColor="#fff";sx.shadowBlur=13;sx.beginPath();sx.arc(food.x*20+10,food.y*20+10,6,0,Math.PI*2);sx.fill();sx.shadowBlur=0;snakeExtraFood.forEach(p=>{sx.fillStyle="#fff";sx.beginPath();sx.arc(p.x*20+10,p.y*20+10,5,0,Math.PI*2);sx.fill();});if(Date.now()<snakeBlindUntil){const h=snake[0];sx.save();sx.beginPath();sx.rect(Math.max(0,h.x-1)*20,Math.max(0,h.y-1)*20,Math.min(3,N-Math.max(0,h.x-1))*20,Math.min(3,N-Math.max(0,h.y-1))*20);sx.clip();}snake.forEach((p,i)=>{sx.fillStyle=i?"#777":"#fff";sx.beginPath();if(typeof sx.roundRect==="function")sx.roundRect(p.x*20+2,p.y*20+2,16,16,4);else sx.rect(p.x*20+2,p.y*20+2,16,16);sx.fill();});if(Date.now()<snakeBlindUntil)sx.restore();if(Date.now()<snakeBombUntil){sx.fillStyle="#fff";snakeBombs.forEach(p=>{sx.fillRect(p.x*20+4,p.y*20+4,12,12);sx.clearRect(p.x*20+8,p.y*20+8,4,4);});}}
function snakeStartLoop(){clearInterval(snakeLoop);if(snakeState==="playing"&&active==="snake")snakeLoop=setInterval(snakeTick,Math.max(55,115/snakeSpeedFactor));}
function snakePause(){if(snakeState==="playing"){snakeState="paused";clearInterval(snakeLoop);overlay("snakeOverlay","Пауза","Игра остановлена","Продолжить",()=>{snakeState="playing";hide("snakeOverlay");snakeStartLoop();});}}
$("snakeStart").onclick=snakeReset;$("snakePause").onclick=snakePause;
document.querySelectorAll("[data-snake-dir]").forEach(b=>b.addEventListener("click",()=>{const d=b.dataset.snakeDir;snakeDir(d==="up"?0:d==="down"?0:d==="left"?-1:1,d==="up"?-1:d==="down"?1:0);}));
let st=null;sc.addEventListener("touchstart",e=>{const t=e.changedTouches[0];st=[t.clientX,t.clientY];},{passive:true});sc.addEventListener("touchend",e=>{if(!st)return;const t=e.changedTouches[0],dx=t.clientX-st[0],dy=t.clientY-st[1];if(Math.max(Math.abs(dx),Math.abs(dy))>20)snakeDir(Math.abs(dx)>Math.abs(dy)?(dx>0?1:-1):0,Math.abs(dx)>Math.abs(dy)?0:(dy>0?1:-1));st=null;},{passive:true});

// NEXUS CHALLENGES — trace the pattern with the Snake itself
let challengeSchedule=0,challengeClock=0,challengeDeadline=0;
let challengeTarget=[],challengeProgress=0,challengeActive=false;
let snakeSpeedFactor=1,snakeSpeedUntil=0,snakeInvulnerableUntil=0,snakeBlindUntil=0,snakeBonusLength=0;
let snakeBombs=[],snakeBombUntil=0,snakeExtraFood=[],snakeTripleUntil=0;
const challengeRand=(a,b)=>Math.floor(Math.random()*(b-a+1))+a;
function challengeMake(){
 if(challengeActive||snakeState!=="playing"||snake.length<10)return;
 const occupied=new Set(snake.map(p=>p.x+","+p.y));
 // Простые ломаные с прямыми углами: «Г» и «П».
 const patterns=[
  [[0,0],[1,0],[2,0],[3,0],[4,0],[4,1],[4,2],[4,3]],
  [[0,0],[0,1],[0,2],[0,3],[1,3],[2,3],[3,3],[3,2],[3,1],[3,0]]
 ];
 const base=patterns[challengeRand(0,patterns.length-1)];
 const turns=challengeRand(0,3),mirror=challengeRand(0,1);
 const transformed=base.map(([x,y])=>{
  if(mirror)x=-x;
  for(let i=0;i<turns;i++)[x,y]=[-y,x];
  return [x,y];
 });
 const minX=Math.min(...transformed.map(p=>p[0]));
 const maxX=Math.max(...transformed.map(p=>p[0]));
 const minY=Math.min(...transformed.map(p=>p[1]));
 const maxY=Math.max(...transformed.map(p=>p[1]));
 const headStart={x:(snake[0].x+sd.x*2+N*2)%N,y:(snake[0].y+sd.y*2+N*2)%N};
 const candidates=[];
 for(let ox=0;ox<N;ox++)for(let oy=0;oy<N;oy++){
  const path=transformed.map(([x,y])=>({x:(ox+x-minX+N*2)%N,y:(oy+y-minY+N*2)%N}));
  const keys=path.map(p=>p.x+","+p.y);
  if(new Set(keys).size!==path.length||path.some(p=>occupied.has(p.x+","+p.y)))continue;
  const distance=Math.abs(path[0].x-headStart.x)+Math.abs(path[0].y-headStart.y);
  candidates.push({path,distance});
 }
 if(!candidates.length)return challengeScheduleNext();
 candidates.sort((a,b)=>a.distance-b.distance);
 const near=candidates.filter(c=>c.distance<=candidates[0].distance+3);
 challengeTarget=near[challengeRand(0,near.length-1)].path;
 challengeProgress=0;challengeActive=true;
 challengeDeadline=Date.now()+challengeRand(10,15)*1000;
 challengeClock=setInterval(()=>{if(Date.now()>=challengeDeadline)challengeFinish(false);},200);
 snakeDraw();
}
function challengeScheduleNext(){
 clearTimeout(challengeSchedule);
 challengeSchedule=setTimeout(()=>{
  if(snakeState==="playing"&&snake.length>=10)challengeMake();
  else if(snakeState==="playing")challengeScheduleNext();
 },challengeRand(5000,42000));
}
function challengeVisit(head){
 if(!challengeActive)return;
 const key=head.x+","+head.y;
 const next=challengeTarget[challengeProgress];
 if(next&&next.x===head.x&&next.y===head.y){
  challengeProgress++;
  if(challengeProgress>=challengeTarget.length)challengeFinish(true);
  return;
 }
 // Touching a later segment out of order restarts the trace at the beginning.
 if(challengeTarget.some((p,i)=>i>challengeProgress&&p.x===head.x&&p.y===head.y)){
  challengeProgress=key===challengeTarget[0].x+","+challengeTarget[0].y?1:0;
 }
}
function challengeFinish(success){
 if(!challengeActive)return;
 challengeActive=false;clearInterval(challengeClock);challengeTarget=[];challengeProgress=0;
 if(success){
  const effects=[
   ["SLOW","Скорость ×0.5 · 20 сек.",()=>{snakeSpeedFactor=.5;snakeSpeedUntil=Date.now()+20000;snakeRestartSpeed();}],
   ["SCORE","+30 очков",()=>{snakeScore+=30; $("snakeScore").textContent=snakeScore;}],
   ["TRIPLE","×3 яблока · 7 сек.",()=>{snakeTripleUntil=Date.now()+7000;snakeExtraFood=[];for(let i=0;i<2;i++){let p;do{p={x:challengeRand(0,N-1),y:challengeRand(0,N-1)}}while(snake.some(s=>s.x===p.x&&s.y===p.y)||p.x===food.x&&p.y===food.y||snakeExtraFood.some(q=>q.x===p.x&&q.y===p.y));snakeExtraFood.push(p);}snakeDraw();}],
   ["SHIELD","Неуязвимость · 15 сек.",()=>{snakeInvulnerableUntil=Date.now()+15000;}],
   ["RUSH","Скорость ×1.5 · 15 сек.",()=>{snakeSpeedFactor=1.5;snakeSpeedUntil=Date.now()+15000;snakeRestartSpeed();}],
   ["HALF","Половина очков",()=>{snakeScore=Math.floor(snakeScore/2);$("snakeScore").textContent=snakeScore;}],
   ["GROW","+6 клеток",()=>{snakeBonusLength+=6;}],
   ["BLIND","Обзор 3×3 · 15 сек.",()=>{snakeBlindUntil=Date.now()+15000;}],
   ["BOMBS","Бомбы на поле · 15 сек.",()=>{snakeBombs=Array.from({length:Math.min(7,Math.max(1,Math.floor(N*N/40)))},()=>({x:challengeRand(0,N-1),y:challengeRand(0,N-1)}));snakeBombUntil=Date.now()+15000;}]
  ];
  const effect=effects[challengeRand(0,effects.length-1)];effect[2]();
  const toast=document.createElement("div");toast.className="challenge-result";toast.innerHTML="<b>"+effect[0]+"</b><span>"+effect[1]+"</span>";
  $("snakeCanvas").parentElement.append(toast);setTimeout(()=>toast.remove(),2400);
 }
 snakeDraw();challengeScheduleNext();
}
function snakeRestartSpeed(){if(snakeState==="playing"){clearInterval(snakeLoop);snakeLoop=setInterval(snakeTick,Math.max(55,115/snakeSpeedFactor));}}

// Blocks
const bc=$("blocksCanvas"),bx=bc.getContext("2d"),BW=10,BH=20,cell=24,colors=["#f2f2f2","#bdbdbd","#8e8e8e","#dedede","#a5a5a5","#777","#ccc"];
const shapes=[[[1,1,1,1]],[[1,1],[1,1]],[[0,1,0],[1,1,1]],[[1,0,0],[1,1,1]],[[0,0,1],[1,1,1]],[[0,1,1],[1,1,0]],[[1,1,0],[0,1,1]]];
let grid,piece,bag=[],blockScore=0,blockLines=0,blockLevel=1,blocksState="ready",blockLoop=0,dropAt=0;
function newPiece(){if(!bag.length)bag=shapes.map((_,i)=>i).sort(()=>Math.random()-.5);const id=bag.pop(),shape=shapes[id].map(r=>r.slice());return {shape,x:Math.floor((BW-shape[0].length)/2),y:0,color:colors[id]};}
function blockReset(){grid=Array.from({length:BH},()=>Array(BW).fill(0));piece=newPiece();blockScore=0;blockLines=0;blockLevel=1;blocksState="playing";$("blocksScore").textContent="0";$("blocksBest").textContent=getBest("blocks");$("blocksLevel").textContent="1";hide("blocksOverlay");blocksDraw();blocksStartLoop();}
function collide(p,dx=0,dy=0,shape=p.shape){return shape.some((row,y)=>row.some((v,x)=>v&&(p.x+x+dx<0||p.x+x+dx>=BW||p.y+y+dy>=BH||(p.y+y+dy>=0&&grid[p.y+y+dy][p.x+x+dx]))));}
function merge(){piece.shape.forEach((row,y)=>row.forEach((v,x)=>{if(v&&piece.y+y>=0)grid[piece.y+y][piece.x+x]=piece.color;}));let cleared=0;grid=grid.filter(row=>{if(row.every(Boolean)){cleared++;return false;}return true;});while(grid.length<BH)grid.unshift(Array(BW).fill(0));if(cleared){blockLines+=cleared;blockScore+=[0,100,300,500,800][cleared]*blockLevel;blockLevel=1+Math.floor(blockLines/10);$("blocksScore").textContent=blockScore;$("blocksLevel").textContent=blockLevel;}piece=newPiece();if(collide(piece)){blocksState="over";clearInterval(blockLoop);setBest("blocks",blockScore);$("blocksBest").textContent=getBest("blocks");overlay("blocksOverlay","Игра окончена","Счёт: "+blockScore+" · Линии: "+blockLines,"Сыграть снова",blockReset);}}
function blockStep(){if(blocksState!=="playing")return;if(!collide(piece,0,1)){piece.y++;}else merge();blocksDraw();}
function rotate(){const sh=piece.shape[0].map((_,i)=>piece.shape.map(r=>r[i]).reverse());if(!collide(piece,0,0,sh))piece.shape=sh;blocksDraw();}
function blockMove(dx){if(!collide(piece,dx,0))piece.x+=dx;blocksDraw();}
function hardDrop(){while(!collide(piece,0,1))piece.y++;merge();blocksDraw();}
function blocksDraw(){if(!bx||!grid)return;bx.fillStyle="#090909";bx.fillRect(0,0,240,480);bx.strokeStyle="#ffffff0c";for(let y=0;y<BH;y++)for(let x=0;x<BW;x++){const v=grid[y][x];if(v){bx.fillStyle=v;bx.fillRect(x*cell+1,y*cell+1,cell-2,cell-2);}}if(piece)piece.shape.forEach((r,y)=>r.forEach((v,x)=>{if(v&&piece.y+y>=0){bx.fillStyle=piece.color;bx.fillRect((piece.x+x)*cell+1,(piece.y+y)*cell+1,cell-2,cell-2);}}));bx.strokeStyle="#ffffff12";for(let x=0;x<=BW;x++){bx.beginPath();bx.moveTo(x*cell,0);bx.lineTo(x*cell,480);bx.stroke();}for(let y=0;y<=BH;y++){bx.beginPath();bx.moveTo(0,y*cell);bx.lineTo(240,y*cell);bx.stroke();}}
function blocksStartLoop(){clearInterval(blockLoop);if(blocksState==="playing"&&active==="blocks")blockLoop=setInterval(blockStep,Math.max(90,650-(blockLevel-1)*45));}
function blocksPause(){if(blocksState==="playing"){blocksState="paused";clearInterval(blockLoop);overlay("blocksOverlay","Пауза","Игра остановлена","Продолжить",()=>{blocksState="playing";hide("blocksOverlay");blocksStartLoop();});}}
$("blocksStart").onclick=blockReset;$("blocksPause").onclick=blocksPause;
$("blockLeft").onclick=()=>blockMove(-1);$("blockRight").onclick=()=>blockMove(1);$("blockRotate").onclick=rotate;$("blockDown").onclick=()=>blockStep();$("blockDrop").onclick=hardDrop;
document.addEventListener("keydown",e=>{if(!document.getElementById("view-games")?.classList.contains("active"))return;if(active==="snake"){const m={ArrowUp:[0,-1],w:[0,-1],ArrowDown:[0,1],s:[0,1],ArrowLeft:[-1,0],a:[-1,0],ArrowRight:[1,0],d:[1,0]};const v=m[e.key]||m[e.key.toLowerCase()];if(v){e.preventDefault();snakeDir(...v);}}else{const k=e.key;if(["ArrowLeft","ArrowRight","ArrowDown","ArrowUp"," "].includes(k)){e.preventDefault();if(k==="ArrowLeft")blockMove(-1);if(k==="ArrowRight")blockMove(1);if(k==="ArrowDown")blockStep();if(k==="ArrowUp")rotate();if(k===" ")hardDrop();}}});
$("snakeBest").textContent=getBest("snake");$("blocksBest").textContent=getBest("blocks");snakeDraw();selectGame("snake");
})();