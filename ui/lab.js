"use strict";
const el=id=>document.getElementById(id), ctx=document.querySelector("canvas").getContext("2d");
const tile=12, cols=40, rows=22, people=new Map(), obstacles=new Set(), tasks=new Map();
const owners=new Map();
const team={
 orchestrator:["Ada","Dispatch","#f1b96c",4,6,"◆"],planner:["Pip","Planner","#8cd8ba",12,6,"="],
 architect:["Iris","Architect","#ba9beb",20,6,"Δ"],reviewer:["Rue","Review","#e09fb0",28,6,"?"],
 integrator:["Hex","Integration","#85b5ea",36,6,"+"],qa:["Kit","Test bench","#eed37f",29,16,"✓"],
 asset:["Moss","Studio","#a9cb80",21,16,"*"]
};
function role(id){
 if(id.startsWith("implementer-")){const n=Number(id.split("-")[1]);return ["Dev "+n,"Code desk",["#84c9cf","#ed9a79","#a8b8f5"][(n-1)%3],4+8*((n-1)%2),16,"<>"];}
 return team[id]||["Git","Publisher","#c7a8d9",36,16,"↑"];
}
function rect(x,y,w,h,c){ctx.fillStyle=c;ctx.fillRect(x|0,y|0,w,h);}
function label(text,x,y,c="#dfe9dd"){ctx.fillStyle=c;ctx.font="7px monospace";ctx.fillText(text,x|0,y|0);}
function bench(x,y,w=4){for(let i=0;i<w;i++)for(let j=0;j<2;j++)obstacles.add((x+i)+","+(y+j));}
for(const x of [2,10,18,26,34]){bench(x,3);bench(x,13);}
function route(x,y,tx,ty){
 const key=(a,b)=>a+","+b,queue=[[x,y]],prev=new Map([[key(x,y),null]]);
 for(let i=0;i<queue.length;i++){const [a,b]=queue[i];if(a===tx&&b===ty){let k=key(a,b),p=[];while(prev.get(k)){p.push(k.split(",").map(Number));k=prev.get(k);}return p.reverse();}
 for(const [dx,dy] of [[1,0],[-1,0],[0,1],[0,-1]]){const u=a+dx,v=b+dy,k=key(u,v);if(u>0&&u<cols-1&&v>4&&v<rows-1&&!prev.has(k)&&!obstacles.has(k)){prev.set(k,key(a,b));queue.push([u,v]);}}}return [];
}
function person(id){if(!people.has(id)){const [name,job,color,x,y,icon]=role(id);people.set(id,{name,job,color,x,y,icon,home:[x,y],path:[],state:"idle",bubble:"",until:0});const s=document.createElement("span"),d=document.createElement("i");d.className="dot";d.style.background=color;s.append(d,name+" · "+job);el("agents").append(s);}return people.get(id);}
Object.keys(team).concat(["implementer-1","implementer-2"]).forEach(person);
function furniture(x,y,type){
 const X=x*tile,Y=y*tile;rect(X+2,Y+8,48,18,"#354147");rect(X,Y+3,48,15,"#805f52");rect(X,Y,48,13,"#c19672");rect(X+2,Y+15,4,6,"#695454");rect(X+40,Y+15,4,6,"#695454");
 if(type==="board"){rect(X+1,Y-13,44,22,"#5b706b");rect(X+3,Y-11,40,17,"#d9e0c4");for(let i=0;i<3;i++)rect(X+7,Y-7+i*4,19-i*4,1,"#729183");rect(X+31,Y-7,7,6,"#e5b472");}
 else if(type==="rack"){rect(X+9,Y-17,28,30,"#273441");for(let i=0;i<4;i++){rect(X+11,Y-14+i*6,24,4,"#4e6069");rect(X+29,Y-13+i*6,3,2,"#8ee5ad");}}
 else if(type==="coffee"){rect(X+15,Y-12,16,20,"#536268");rect(X+18,Y-8,10,7,"#252e35");rect(X+20,Y+1,5,5,"#f0e7cb");}
 else{rect(X+9,Y-10,25,16,"#273440");rect(X+11,Y-8,21,11,type==="test"?"#a9c99f":"#8ab6b4");for(let i=0;i<3;i++)rect(X+14,Y-6+i*3,11-i*2,1,"#497783");rect(X+18,Y+6,6,3,"#41525b");rect(X+11,Y+10,20,2,"#6e7777");}
}
function draw(ms){const tick=Math.floor(ms/180);
 rect(0,0,480,264,"#626e72");for(let y=2;y<22;y++)for(let x=0;x<40;x++)rect(x*12,y*12,11,11,(x+y)%2?"#83908c":"#89968e");
 rect(0,0,480,24,"#475b60");rect(0,18,480,5,"#384b52");for(let x=14;x<480;x+=48){rect(x,3,24,10,"#829d9c");rect(x+1,4,22,2,"#b5c5b4");}
 rect(438,0,26,28,"#283941");rect(441,2,20,24,"#927761");rect(456,14,2,2,"#ffdc88");
 [2,10,18,26,34].forEach((x,i)=>furniture(x,3,["desk","board","desk","desk","rack"][i]));[2,10,18,26,34].forEach((x,i)=>furniture(x,13,["desk","desk","desk","test","coffee"][i]));
 const signs=["DISPATCH","PLANNING","SYSTEMS","REVIEW","SERVERS","DEV 01","DEV 02","STUDIO","TEST LAB","COFFEE"];
 for(let i=0;i<10;i++){const x=(2+8*(i%5))*12,y=i<5?88:208;rect(x,y,48,9,"#546966");label(signs[i],x+3,y+7,"#d9e2cd");}
 for(const [x,y] of [[6,45],[466,150],[10,236]]){rect(x,y,8,7,"#a87963");rect(x-2,y-6,12,6,"#587e66");rect(x+1,y-11,5,7,"#73967a");rect(x+6,y-8,4,5,"#a1b891");}
 for(const p of [...people.values()].sort((a,b)=>a.y-b.y)){
 const step=p.path[0];if(step){const dx=step[0]-p.x,dy=step[1]-p.y,dist=Math.hypot(dx,dy),speed=Math.min(.15,(ms-(p.last||ms))/150);if(dist<=speed){[p.x,p.y]=p.path.shift();}else if(dist){p.x+=speed*dx/dist;p.y+=speed*dy/dist;}}p.last=ms;
 const x=p.x*tile,y=p.y*tile+(p.state==="done"&&ms<p.until?-(tick%3):0),bob=step?tick%2:0;
 rect(x-5,y+3,11,3,"#697772");rect(x-4,y,3,4+bob,"#35404c");rect(x+2,y,3,5-bob,"#35404c");rect(x-5,y-7,11,9,p.color);if(p.state==="failed"){rect(x-7,y-10,3,8,p.color);rect(x+5,y-10,3,8,p.color);}rect(x-4,y-14,9,8,"#e2b898");rect(x-5,y-16,10,4,"#4c4142");rect(x+2,y-11,1,1,"#343638");
 if(p.job==="Planner"){rect(x-6,y-14,3,7,"#8d6649");rect(x-5,y-17,10,3,"#a27851");}
 if(p.job==="Architect"){rect(x-5,y-18,9,4,"#40515e");rect(x+3,y-16,4,2,p.color);}
 if(p.job==="Review"){rect(x+4,y-7,5,5,"#334047");rect(x+5,y-6,3,3,"#aacec5");rect(x+8,y-3,2,4,"#645247");}
 if(p.job==="Integration"){rect(x-5,y-17,11,4,p.color);rect(x-6,y-14,14,2,p.color);}
 if(p.job==="Test bench"){rect(x-4,y-12,10,2,"#454756");rect(x-3,y-12,2,2,"#acdce4");rect(x+2,y-12,2,2,"#acdce4");}
 if(p.job==="Studio"){rect(x-4,y-18,8,4,"#845c47");rect(x+4,y-16,3,6,"#845c47");}
 rect(x+5,y-6+(p.state==="working"?bob+tick%2:1),3,4,p.color);label(p.icon,x-3,y,p.state==="blocked"?"#b11128":"#33404b");
 label(p.name,x-p.name.length*2,y+13,"#202d32");
 const msg=p.state==="blocked"?"!":p.state==="failed"?"X":ms<p.until?p.bubble:p.state==="thinking"?[".","..","..."][tick%3]:p.state==="idle"&&tick%35<4?"☕":"";
 if(msg){const w=Math.min(92,msg.length*4.3+7),left=Math.max(1,Math.min(479-w,x-w/2));rect(left,y-32,w,12,"#303e44");rect(left+1,y-31,w-2,10,"#f6e8c8");label(msg,left+3,y-23,p.state==="failed"||p.state==="blocked"?"#a52c32":"#354049");}
 }requestAnimationFrame(draw);}
requestAnimationFrame(draw);
let paused=false;const history=[];el("pause").onclick=()=>{paused=!paused;el("pause").textContent=paused?"Resume feed":"Pause feed";if(!paused)feed();};
function feed(){el("feed").replaceChildren(...history.map(e=>{const li=document.createElement("li"),time=document.createElement("time"),b=document.createElement("b"),s=document.createElement("span");time.textContent=new Date(e.ts*1000).toLocaleTimeString();b.textContent=person(e.agent).name+" · "+e.kind.replaceAll("_"," ");s.textContent=(e.detail.message||e.detail.feedback||e.detail.state||e.detail.output||e.task).slice(0,220);li.append(time,b,s);return li;}));}
const stream=new EventSource("/events");stream.onopen=()=>el("link").textContent="● Connected";stream.onerror=()=>el("link").textContent="○ Reconnecting";
stream.onmessage=({data})=>{const e=JSON.parse(data),p=person(e.agent),d=e.detail;
 history.unshift(e);history.length=Math.min(70,history.length);if(!paused)feed();
 if(e.kind==="completed"){for(const member of people.values()){member.state="done";member.bubble="Passed";member.until=performance.now()+3800;}}
 if(e.kind==="run_started")el("idea").textContent=d.message;
 if(e.kind==="task_state"){const old=tasks.get(e.task);tasks.set(e.task,{title:!old||d.state==="pending"?d.message:old.title,state:d.state,depends:d.depends||[]});el("tasks").replaceChildren(...[...tasks].map(([id,t])=>{const div=document.createElement("div"),b=document.createElement("b");div.className="task";b.textContent=t.state.replaceAll("_"," ");div.append(id+" · "+t.title+(t.depends.length?"  ← "+t.depends.join(", "):""),b);return div;}));el("done").textContent=[...tasks.values()].filter(t=>t.state==="done").length+" / "+tasks.size;}
 p.state=d.state||({model_started:"thinking",queued:"thinking",error:"failed",completed:"done",step_finished:"idle"})[e.kind]||"working";p.bubble=(d.message||e.kind.replaceAll("_"," ")).slice(0,19);p.until=performance.now()+3000;
 if(e.kind==="assigned"||e.kind==="task_state"&&d.state==="in_progress")owners.set(e.task,e.agent);
 if(d.state==="in_review"&&owners.has(e.task)){const owner=person(owners.get(e.task));owner.path=route(Math.round(owner.x),Math.round(owner.y),27,7);}
 let target=e.kind==="commit"?role("reviewer").slice(3,5):p.home;
 if(e.kind==="test_started"&&owners.has(e.task)){const home=person(owners.get(e.task)).home;target=[home[0]+1,home[1]+1];}
 if(e.kind==="step_finished"&&e.agent==="planner"){target=[36,16];p.state="idle";}
 p.path=route(Math.round(p.x),Math.round(p.y),...target);el("clock").textContent=new Date(e.ts*1000).toLocaleTimeString();};

