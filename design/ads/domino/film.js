import * as THREE from "three";
import {film} from "./world.js";
const $=i=>document.getElementById(i),cl=x=>Math.max(0,Math.min(1,x)),mix=(a,b,k)=>a+(b-a)*k;
const out=x=>1-(1-cl(x))**4, io=x=>{x=cl(x);return x*x*(3-2*x)}, spring=x=>x<=0?0:1-Math.exp(-7*x)*Math.cos(11*x);
const rnd=i=>{const x=Math.sin(i*127.1+3.7)*43758.5453;return x-Math.floor(x)};
const T=40, END=35.6;
for(const f of["600 40px Unbounded","500 40px Unbounded","500 40px Vazirmatn","600 40px Vazirmatn","700 40px Vazirmatn"])await document.fonts.load(f);
const env=await fetch("env.json").then(r=>r.ok?r.json():null).catch(()=>null);
function show(el,t,a,b,dy=46){const p=out((t-a)/.45),q=b?io((t-b+.18)/.18):0;el.style.opacity=t<a?0:p*(1-q);el.style.transform=`translateY(${(1-p)*dy-q*20}px)`}
$("word").innerHTML=[..."Alfred"].map(c=>`<i>${c}</i>`).join("");
$("mark").innerHTML=await (await fetch("/ui/mark.svg")).text();const g=$("mark").querySelector("svg>g").children;$("mark").querySelector("svg").style.overflow="visible";

const world=await film($("gl"),{cl,mix,io,out,rnd,env,END});
const TX=[[.25,3.5,"One small<br>request."],[3.9,6.6,"Right command.<br>Wrong cluster."],[7.3,11.6,"And everything<br>falls."],[12.95,15.8,"Luckily, that<br>never happened."],[16.4,19.2,"He stopped first."],[19.4,25.0,"Then he asks.","And shows you which cluster."],[25.2,26.7,"You said no."],[27.3,31.0,"Right cluster<br>this time."],[32.3,35.4,"Nothing else fell."]];
TX.forEach(x=>{const h=document.createElement("div");h.className="box d h";h.innerHTML=x[2];$("texts").append(h);x.h=h;if(x[3]){const s=document.createElement("div");s.className="box sb";s.textContent=x[3];$("texts").append(s);x.s=s}});
window.seek=async t=>{
 world(t);
 for(const x of TX){show(x.h,t,x[0]<.3?-1:x[0],x[1]);if(x.s)show(x.s,t,x[0]+.5,x[1],24)}
 $("veil").style.opacity=t<END?1:0;
 show($("busy"),t,.45,3.5);$("busy").querySelector("u").style.background="#4FD8FF";
 const DN=[[6.6,"Website"],[8.2,"Payments"],[9.65,"Orders"],[11.0,"Backups"]],di=DN.findLastIndex(x=>t>=x[0]);show($("down"),t,di<0?99:DN[di][0],11.75,di>0?18:50);if(di>=0)$("down").querySelector("span").textContent=DN[di][1];
 show($("ok"),t,19.7,25.15,90);const a=24.75,n=$("ok").querySelectorAll("div span")[0];n.style.background=t>=a?"#2b5475":"";
 const e=$("t1");e.style.opacity=io((t-a+.25)/.15)*(1-io((t-a-.12)/.15));e.style.transform=`translateY(${(1-out((t-a+.25)/.25))*60}px) scale(${1.15-.25*io((t-a+.07)/.08)})`;
 show($("fix"),t,27.7,31.0,50);const dn=t>29.75,c=dn?"#7FEBBE":"#4FD8FF",m=$("fix").querySelector("em");m.textContent=dn?"Deleted":"Cluster: test";m.style.color=c;$("fix").querySelector("u").style.background=c;
 $("end").style.display=t>=END?"":"none";$("sky").style.zIndex=t>=END?5:"";
 if(t>=END){for(const e of $("end").children){e.style.scale=1+.012*(t-END)}const u=t-END,b=io((u-.05)/.45),dm=out((u-.25)/.5),lift=io((u-.7)/.25);g[0].style.opacity=io((u-.35)/.3);
  for(const i of[1,2]){g[i].style.opacity=b;g[i].style.transformOrigin="256px 324px";g[i].style.transform=`scaleX(${b})`}
  for(const i of[3,4]){g[i].style.opacity=io((u-.25)/.2);g[i].style.transform=`translateY(${-130*(1-dm)+14*(1-lift)}px)`}
  g[5].style.opacity=io((u-.7)/.15);const kn=spring((u-.75)/.8);for(const i of[6,7]){g[i].style.transformOrigin="256px 148px";g[i].style.transform=`scale(${Math.max(0,kn)})`}
  [...$("word").children].forEach((e,i)=>show(e,u,.55+i*.05,0,60));show($("line"),u,.85,0,30);show($("url"),u,1.0,0,30);show($("fine"),u,1.15,0,30)}
};
await seek(0);window.ready=true;
if(!location.search.includes("render")){const s=performance.now();(async function f(){await seek((performance.now()-s)/1000%T);requestAnimationFrame(f)})()}
