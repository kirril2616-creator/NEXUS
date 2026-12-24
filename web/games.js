(()=>{"use strict";
const $=id=>document.getElementById(id);
const panels=[...document.querySelectorAll("[data-game-panel]")];
const tabs=[...document.querySelectorAll("[data-game]")];
let active="snake";
function selectGame(name){clearInterval(snakeLoop);clearInterval(blockLoop);active=name;tabs.forEach(b=>b.classList.toggle("active",b.dataset.game===name));panels.forEach(p=>p.classList.toggle("active",p.dataset.gamePanel===name));if(name==="snake")snakeDraw();else blocksDraw();if(name==="blocks"&&blocksState==="playing")blocksStartLoop();else if(name==="snake"&&snakeState==="playing")snakeStartLoop();}
tabs.forEach(b=>b.addEventListener("click",()=>selectGame(b.dataset.game)));
const getBest=k=>Number(localStorage.getItem("nexus_arcade_"+k)||0);
const setBest=(k,v)=>{if(v>getBest(k))localStorage.setItem("nexus_arcade_"+k,String(v));};
function overlay(id,title,desc,button,action){const el=$(id);el.querySelector("b").textContent=title;el.querySelector("p").textContent=desc;const b=el.querySelector("button");b.textContent=button;b.onclick=action;el.hidden=false;}
function hide(id){$(id).hidden=true;}
// Snake
const sc=$("snakeCanvas"),sx=sc.getContext("2d"),N=20,C=400;let snake=[],food={x:14,y:10},sd={x:1,y:0},next={x:1,y:0},snakeScore=0,snakeState="ready",snakeLoop=0,snakeLast=0;
function snakeBest(){ $("snakeBest").textContent=getBest("snake");}
function snakeReset(){snake=[{x:7,y:10},{x:6,y:10},{x:5,y:10}];sd={x:1,y:0};next={x:1,y:0};snakeScore=0;snakeState="playing";$("snakeScore").textContent="0";snakeBest();hide("snakeOverlay");snakePlaceFood();snakeDraw();snakeStartLoop();}
function snakePlaceFood(){do{food={x:Math.floor(Math.random()*N),y:Math.floor(Math.random()*N)}}while(snake.some(p=>p.x===food.x&&p.y===food.y));}
function snakeDir(x,y){if(snakeState!=="playing"||(x===-sd.x&&y===-sd.y)||(x===-next.x&&y===-next.y))return;next={x,y};}
function snakeTick(){sd=next;const h={x:snake[0].x+sd.x,y:snake[0].y+sd.y};if(h.x<0||h.y<0||h.x>=N||h.y>=N||snake.slice(0,-1).some(p=>p.x===h.x&&p.y===h.y)){snakeState="over";clearInterval(snakeLoop);setBest("snake",snakeScore);snakeBest();overlay("snakeOverlay","Раунд завершён","Счёт: "+snakeScore+" · Рекорд: "+getBest("snake"),"Ещё раунд",snakeReset);return;}snake.unshift(h);if(h.x===food.x&&h.y===food.y){snakeScore+=10;$("snakeScore").textContent=snakeScore;snakePlaceFood();}else snake.pop();snakeDraw();}
function snakeDraw(){if(!sx)return;sx.fillStyle="#090909";sx.fillRect(0,0,C,C);sx.strokeStyle="#ffffff0b";sx.lineWidth=1;for(let i=0;i<=N;i++){sx.beginPath();sx.moveTo(i*20,0);sx.lineTo(i*20,C);sx.stroke();sx.beginPath();sx.moveTo(0,i*20);sx.lineTo(C,i*20);sx.stroke();}sx.fillStyle="#fff";sx.shadowColor="#fff";sx.shadowBlur=13;sx.beginPath();sx.arc(food.x*20+10,food.y*20+10,6,0,Math.PI*2);sx.fill();sx.shadowBlur=0;snake.forEach((p,i)=>{sx.fillStyle=i?"#777":"#fff";sx.beginPath();sx.roundRect(p.x*20+2,p.y*20+2,16,16,4);sx.fill();});}
function snakeStartLoop(){clearInterval(snakeLoop);if(snakeState==="playing"&&active==="snake")snakeLoop=setInterval(snakeTick,115);}
function snakePause(){if(snakeState==="playing"){snakeState="paused";clearInterval(snakeLoop);overlay("snakeOverlay","Пауза","Игра остановлена","Продолжить",()=>{snakeState="playing";hide("snakeOverlay");snakeStartLoop();});}}
$("snakeStart").onclick=snakeReset;$("snakePause").onclick=snakePause;
document.querySelectorAll("[data-snake-dir]").forEach(b=>b.addEventListener("click",()=>{const d=b.dataset.snakeDir;snakeDir(d==="up"?0:d==="down"?0:d==="left"?-1:1,d==="up"?-1:d==="down"?1:0);}));
let st=null;sc.addEventListener("touchstart",e=>{const t=e.changedTouches[0];st=[t.clientX,t.clientY];},{passive:true});sc.addEventListener("touchend",e=>{if(!st)return;const t=e.changedTouches[0],dx=t.clientX-st[0],dy=t.clientY-st[1];if(Math.max(Math.abs(dx),Math.abs(dy))>20)snakeDir(Math.abs(dx)>Math.abs(dy)?(dx>0?1:-1):0,Math.abs(dx)>Math.abs(dy)?0:(dy>0?1:-1));st=null;},{passive:true});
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