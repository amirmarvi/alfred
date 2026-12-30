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
const TX=[[.25,3.9,"Almost done."],[4.15,8.2,"Limit reached."],[8.7,12.2,"Not with Alfred.","He has more than one brain."],[12.5,18.9,"Pick any brain."],[19.2,20.4,"You choose."],[22.95,24.0,"And he's back."],[24.1,27.8,"He keeps<br>the thread."],[28.1,31.0,"Picks up where<br>you stopped."],[31.3,35.4,"Done."]];
TX.forEach(x=>{const h=document.createElement("div");h.className="box d h";h.innerHTML=x[2];$("texts").append(h);x.h=h;if(x[3]){const s=document.createElement("div");s.className="box sb";s.textContent=x[3];$("texts").append(s);x.s=s}});
window.seek=async t=>{
 world(t);
 for(const x of TX){show(x.h,t,x[0]<.3?-1:x[0],x[1]);if(x.s)show(x.s,t,x[0]+.5,x[1],24)}
 $("veil").style.opacity=t<END?1:0;
 show($("busy"),t,-1,4.0);$("busy").querySelector("em").textContent=`${Math.round(mix(86,97,cl(t/3.9)))}%`;$("busy").querySelector("u").style.background="#4FD8FF";
 show($("lim"),t,4.25,8.2,50);
 show($("ok"),t,18.75,20.3,90);const a=20.0;$("ok").querySelector(".y").style.filter=t>=a?"brightness(1.2)":"";$("ok").querySelector(".y").textContent=t>=a+.05?"Switching…":"Use this";
 const e=$("t1");e.style.opacity=io((t-a+.25)/.15)*(1-io((t-a-.12)/.15));e.style.transform=`translateY(${(1-out((t-a+.25)/.25))*60}px) scale(${1.15-.25*io((t-a+.07)/.08)})`;
 show($("fix"),t,31.5,35.4,50);
 $("end").style.display=t>=END?"":"none";$("sky").style.zIndex=t>=END?5:"";
 if(t>=END){for(const e of $("end").children){e.style.scale=1+.012*(t-END)}const u=t-END,b=io((u-.05)/.45),dm=out((u-.25)/.5),lift=io((u-.7)/.25);g[0].style.opacity=io((u-.35)/.3);
  for(const i of[1,2]){g[i].style.opacity=b;g[i].style.transformOrigin="256px 324px";g[i].style.transform=`scaleX(${b})`}
  for(const i of[3,4]){g[i].style.opacity=io((u-.25)/.2);g[i].style.transform=`translateY(${-130*(1-dm)+14*(1-lift)}px)`}
  g[5].style.opacity=io((u-.7)/.15);const kn=spring((u-.75)/.8);for(const i of[6,7]){g[i].style.transformOrigin="256px 148px";g[i].style.transform=`scale(${Math.max(0,kn)})`}
  [...$("word").children].forEach((e,i)=>show(e,u,.55+i*.05,0,60));show($("line"),u,.85,0,30);show($("url"),u,1.0,0,30);show($("fine"),u,1.15,0,30)}
};
await seek(0);window.ready=true;
if(!location.search.includes("render")){const s=performance.now();(async function f(){await seek((performance.now()-s)/1000%T);requestAnimationFrame(f)})()}
