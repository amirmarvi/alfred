// One world, one camera, no cuts. Everything is a function of time.
import * as THREE from "three";
import {RoundedBoxGeometry} from "three/addons/geometries/RoundedBoxGeometry.js";
import {EffectComposer} from "three/addons/postprocessing/EffectComposer.js";
import {TexturePass} from "three/addons/postprocessing/TexturePass.js";
import {UnrealBloomPass} from "three/addons/postprocessing/UnrealBloomPass.js";
import {ShaderPass} from "three/addons/postprocessing/ShaderPass.js";
import {OutputPass} from "three/addons/postprocessing/OutputPass.js";
import {FullScreenQuad} from "three/addons/postprocessing/Pass.js";
const W=1080,H=1920,V=(x,y,z)=>new THREE.Vector3(x,y,z),C=c=>new THREE.Color(c),ADD=THREE.AdditiveBlending;
export async function film(canvas,{cl,mix,io,out,rnd,env,END}){
const R=new THREE.WebGLRenderer({canvas,antialias:false,preserveDrawingBuffer:true,powerPreference:"high-performance"});R.setPixelRatio(1);R.setSize(W,H,false);R.toneMapping=THREE.ACESFilmicToneMapping;R.toneMappingExposure=1.0;
const scene=new THREE.Scene(),NIGHT=C("#050c18");scene.background=NIGHT;scene.fog=new THREE.FogExp2(NIGHT,.0065);
const cam=new THREE.PerspectiveCamera(50,W/H,.1,400);cam.setViewOffset(W,H,0,-110,W,H);
// a small studio of soft lights, for reflections
{const s=new THREE.Scene();s.background=C("#040a14");const box=(c,i,x,y,z,a,b)=>{const m=new THREE.Mesh(new THREE.PlaneGeometry(a,b),new THREE.MeshBasicMaterial({color:C(c).multiplyScalar(i),side:2}));m.position.set(x,y,z);m.lookAt(0,0,0);s.add(m)};
 box("#bfefff",4.5,0,9,2,9,3);box("#4FD8FF",7,-9,1,3,2,11);box("#2a7fd0",5,9,-1,-2,3,10);box("#ffffff",6,4,5,8,2,2);box("#F4C430",3,5,-7,4,5,1);box("#123c63",1.2,0,-11,0,26,26);box("#1b4f78",.9,-6,3,-11,18,18);box("#17456b",.9,12,-3,3,14,16);box("#4FD8FF",3,0,-2,-9,14,1.2);
 const p=new THREE.PMREMGenerator(R);scene.environment=p.fromScene(s,.02).texture}
const amp=(t,k="all")=>{if(!env)return .35+.35*Math.abs(Math.sin(t*9)*Math.sin(t*3.7));const a=env[k],x=t*60,i=Math.floor(x);return i<0||i+1>=a.length?0:mix(a[i],a[i+1],x-i)};
const glow=(c,i=1,o=1)=>new THREE.MeshBasicMaterial({color:C(c).multiplyScalar(i),transparent:true,opacity:o,blending:ADD,depthWrite:false});
const dotTex=(()=>{const c=document.createElement("canvas");c.width=c.height=64;const g=c.getContext("2d"),r=g.createRadialGradient(32,32,0,32,32,32);r.addColorStop(0,"#fff");r.addColorStop(.25,"rgba(255,255,255,.55)");r.addColorStop(1,"rgba(255,255,255,0)");g.fillStyle=r;g.fillRect(0,0,64,64);return new THREE.CanvasTexture(c)})();
const paint=(w,h,f)=>{const c=document.createElement("canvas");c.width=w;c.height=h;f(c.getContext("2d"),w,h);const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;t.anisotropy=8;return t};



// ---- time: it falls, it is played backwards, and then what really happened
const TAP=3.55, BLACK=11.8, REW=12.4, REAL=15.8, HOLD=16.35, NO=25.0, TEST=29.0, UP=30.6;
const sim=t=>t<REW?Math.min(t,12):12-8.6*io((t-REW)/(REAL-REW));
const RR=15,LEG=26,ARC=Math.PI*RR,LEN=LEG*2+ARC;
// the line runs in the shape of Alfred's arch
const path=s=>{if(s<LEG)return{x:-RR,z:LEG-s,a:Math.PI};if(s<LEG+ARC){const f=(s-LEG)/RR;return{x:-Math.cos(f)*RR,z:-Math.sin(f)*RR,a:Math.PI-f}}return{x:RR,z:s-LEG-ARC,a:0}};
const names={0:"Old app",20:"Website",38:"Payments",55:"Orders"},D=[];{let s=0;for(let i=0;s<LEN-3.4;i++){const n=names[i];if(n&&i)s+=1.0;D.push({s,n,w:n?(i?5:3.8):3.2,h:n?(i?5.6:4.2):3+1.1*s/LEN,th:n?.75:.46,d:n?.55:.36,rest:n?1.22:1.2});s+=i==0?2.3:n?2.1:1.27}D.push({s:LEN,n:"Backups",w:6,h:11,th:1.1,d:1.0,rest:1.53})}
const N=D.length;D.forEach((d,i)=>{d.t=i?3.95+6.9*Math.pow(d.s/LEN,.8):TAP;d.p=path(d.s);if(i==0)d.d=.62});
const front=q=>LEN*Math.pow(cl((q-3.95)/6.9),1.25);
const tip=(d,q)=>{const u=(q-d.t)/d.d;if(u<=0)return 0;if(u<1)return d.rest*Math.pow(u,1.9);return d.rest*(1-.07*Math.exp(-(u-1)*4)*Math.abs(Math.sin((u-1)*7)))};
const lean=t=>{const u=(t-15.95)/(HOLD-15.95);return u<=0?0:t<NO?.265*(u<1?u**1.9:1-.16*Math.exp(-(u-1)*2.2)*Math.abs(Math.sin((u-1)*5))):.265*(1-io((t-NO)/.7))};
const ang=(i,t)=>t<REAL?tip(D[i],sim(t)):i==0?lean(t):0;

const key=new THREE.DirectionalLight("#d8f1ff",2.4);key.position.set(8,18,12);scene.add(key);const warm=new THREE.PointLight("#ffcf7a",500,90,1.6);warm.position.set(-30,12,-14);scene.add(warm);const hot=new THREE.PointLight("#ff4a38",0,30,1.5);scene.add(hot);const cool=new THREE.PointLight("#4FD8FF",0,30,1.5);scene.add(cool);
const body=new THREE.MeshStandardMaterial({color:"#33475a",metalness:.92,roughness:.27}),unit=new RoundedBoxGeometry(1,1,1,3,.035),flatB=new THREE.BoxGeometry(1,1,1);
const led=paint(256,256,(g,w,h)=>{g.clearRect(0,0,w,h);for(let y=0;y<7;y++){g.fillStyle="rgba(255,255,255,.16)";g.fillRect(18,22+y*32,220,3);for(let x=0;x<11;x++)if(rnd(x*7+y*31)>.42){g.fillStyle=`rgba(255,255,255,${.35+.65*rnd(x+y*13)})`;g.fillRect(24+x*19,32+y*32,10,9)}}});
const both=new THREE.BufferGeometry();{const a=new THREE.PlaneGeometry(.9,.84),b=a.clone().rotateY(Math.PI);a.translate(0,-.02,.512);b.translate(0,-.02,-.512);const m=k=>new Float32Array([...a.attributes[k].array,...b.attributes[k].array]);both.setAttribute("position",new THREE.BufferAttribute(m("position"),3));both.setAttribute("uv",new THREE.BufferAttribute(m("uv"),2));both.setIndex([...a.index.array,...[...b.index.array].map(x=>x+4)])}
const real=new THREE.Group(),mir=new THREE.Group();mir.scale.y=-1;scene.add(real,mir);
const NT=N+1,mk=(g,m)=>{const a=new THREE.InstancedMesh(g,m,NT),b=new THREE.InstancedMesh(g,m,NT);b.instanceMatrix=a.instanceMatrix;a.frustumCulled=b.frustumCulled=false;real.add(a);mir.add(b);return[a,b]};
const [B]=mk(unit,body),[K1,K2]=mk(flatB,new THREE.MeshBasicMaterial({color:"#fff"})),[L1,L2]=mk(both,new THREE.MeshBasicMaterial({map:led,transparent:true,blending:ADD,depthWrite:false}));for(let i=0;i<NT;i++){K1.setColorAt(i,C("#fff"));L1.setColorAt(i,C("#fff"))}K2.instanceColor=K1.instanceColor;L2.instanceColor=L1.instanceColor;
// the harmless one, standing by itself in the middle
const T1={s:-1,n:"Test app",w:3.8,h:4.2,th:.75,d:.75,rest:1.53,p:{x:0,z:5,a:.25}},ALL=[...D,T1];
const sign=(txt,w,h)=>{const tx=paint(768,Math.round(768*h/w),(g,W0,H0)=>{g.fillStyle="#0b1b2b";g.fillRect(0,0,W0,H0);g.strokeStyle="rgba(120,220,255,.75)";g.lineWidth=9;g.strokeRect(14,14,W0-28,H0-28);g.textAlign="center";g.fillStyle="#fff";let z=150;const ls=txt.split(" ").length>1?txt.split(" "):[txt];g.font=`600 ${z}px Unbounded`;while(ls.some(l=>g.measureText(l).width>W0-110))g.font=`600 ${z-=4}px Unbounded`;ls.forEach((l,i)=>g.fillText(l,W0/2,H0*.5+z*.36+(i-(ls.length-1)/2)*z*1.12))});return new THREE.Mesh(new THREE.PlaneGeometry(w*.94,h*.94),new THREE.MeshBasicMaterial({map:tx,color:C("#fff").multiplyScalar(.85)}))};
ALL.forEach((d,i)=>{if(!d.n)return;d.f=[];for(const sd of(i==0?[-1]:[1]))for(const g of[real,mir]){const m=sign(d.n,d.w,d.h);m.matrixAutoUpdate=false;g.add(m);d.f.push([m,sd])}});
const floor=new THREE.Mesh(new THREE.PlaneGeometry(320,320),new THREE.ShaderMaterial({transparent:true,depthWrite:false,uniforms:{f:{value:new THREE.Vector3()},c:{value:C("#ff3a28")},o:{value:0},w:{value:0},wo:{value:0}},vertexShader:"varying vec3 w0;void main(){vec4 q=modelMatrix*vec4(position,1.);w0=q.xyz;gl_Position=projectionMatrix*viewMatrix*q;}",fragmentShader:"varying vec3 w0;uniform vec3 f,c;uniform float o,w,wo;void main(){vec2 g=abs(fract(w0.xz/4.)-.5);vec2 a=fwidth(w0.xz/4.);float l=max(smoothstep(.5-a.x*1.4,.5,g.x),smoothstep(.5-a.y*1.4,.5,g.y));float d=length(w0.xz-f.xz);float r=length(w0.xz-f.xz);float ring=exp(-pow((r-w)*.9,2.))*wo;float fade=exp(-length(w0.xz-cameraPosition.xz)*.018);gl_FragColor=vec4(vec3(.05,.34,.6)*l*.34*fade+c*(exp(-d*.24)*(.10+.9*l)*o+ring*(.25+l))+vec3(.004,.010,.02),.84);}"}));floor.rotation.x=-Math.PI/2;scene.add(floor);floor.renderOrder=1;
real.traverse(m=>m.renderOrder=2);
{const n=2600,p=new Float32Array(n*3),c=new Float32Array(n*3);for(let i=0;i<n;i++){p.set([(rnd(i)-.5)*110,.4+24*rnd(i+4e3)**1.5,(rnd(i+9e3)-.5)*110],i*3);const k=.15+.8*rnd(i+3e4)**3;c.set([.45*k,.8*k,k],i*3)}const g=new THREE.BufferGeometry();g.setAttribute("position",new THREE.BufferAttribute(p,3));g.setAttribute("color",new THREE.BufferAttribute(c,3));const m=new THREE.Points(g,new THREE.PointsMaterial({size:.11,map:dotTex,vertexColors:true,transparent:true,blending:ADD,depthWrite:false}));m.renderOrder=3;scene.add(m)}
// sparks where each one lands
const SP=9,sN=N*SP,sP=new Float32Array(sN*3).fill(-99),sC=new Float32Array(sN*3),sG=new THREE.BufferGeometry();sG.setAttribute("position",new THREE.BufferAttribute(sP,3));sG.setAttribute("color",new THREE.BufferAttribute(sC,3));const sparks=new THREE.Points(sG,new THREE.PointsMaterial({size:.24,map:dotTex,vertexColors:true,transparent:true,blending:ADD,depthWrite:false}));sparks.frustumCulled=false;sparks.renderOrder=4;scene.add(sparks);
// Alfred's hand: a disc of light in the gap
const shield=new THREE.Mesh(new THREE.CircleGeometry(3.5,96),new THREE.ShaderMaterial({transparent:true,side:2,blending:ADD,depthWrite:false,uniforms:{t:{value:0},o:{value:0},h:{value:0}},vertexShader:"varying vec2 p;void main(){p=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",fragmentShader:"varying vec2 p;uniform float t,o,h;float hx(vec2 q){q=abs(q);return max(dot(q,vec2(.5,.866)),q.x);}void main(){float r=length(p)/3.5;vec2 s=vec2(1.,1.732),q=p*2.2;vec2 a=mod(q,s)-s*.5,b=mod(q-s*.5,s)-s*.5;vec2 g=dot(a,a)<dot(b,b)?a:b;float e=smoothstep(.42,.5,hx(g));float rim=smoothstep(.93,.985,r)*(1.-smoothstep(.985,1.,r));float wv=exp(-pow((r-h)*9.,2.))*(1.-h);float open=step(r,o*1.02);gl_FragColor=vec4(vec3(.31,.85,1.)*(rim*1.5+e*(.16+.5*wv+.1*sin(t*2.-r*7.))+.035+wv*.35)*open*o,1.);}"}));
{const p=path(1.72);shield.position.set(p.x,2.3,p.z);shield.renderOrder=5;scene.add(shield)}
const halo=new THREE.Mesh(new THREE.TorusGeometry(3.4,.045,10,140),glow("#4FD8FF",1.3));halo.rotation.x=Math.PI/2;halo.position.set(0,.06,5);halo.renderOrder=5;scene.add(halo);const halo2=halo.clone();halo2.material=glow("#4FD8FF",.7);halo2.scale.setScalar(1.18);scene.add(halo2);
// what is only seen from above: the bar and the gold knob
const bar=new THREE.Mesh(new THREE.BoxGeometry(1,.12,.42),glow("#7fe4ff",1.5));bar.position.set(0,.3,8.6);bar.renderOrder=6;scene.add(bar);const knob=new THREE.Mesh(new THREE.SphereGeometry(2.5,48,36),new THREE.MeshStandardMaterial({color:"#F4C430",metalness:.3,roughness:.28,emissive:"#F4C430",emissiveIntensity:1.1,fog:false}));scene.add(knob);

// ---- camera: with the fall, ahead of it and looking back; later by hand
const lerp=(a,b,k)=>a.map((x,i)=>mix(x,b[i],k));
const along=s=>{if(s<=LEN){const p=path(s);return[p.x,p.z,Math.sin(p.a),Math.cos(p.a)]}return[RR,LEG+(s-LEN),0,1]};
const chase=q=>{const f=front(q),p=along(f+6),l=along(Math.max(0,f-2.6)),k=q-3;
 const A=[-10.2+.35*k,5-.15*k,36.6-.5*k,-14.1,1.7,23.5],inw=[-p[3],p[2]],B1=[p[0]+inw[0]*11,8.6,p[1]+inw[1]*11,l[0],1.0,l[1]];
 const E1=[RR-5.2,2.2,LEG+18.5,RR-.6,4.6,LEG];let r=lerp(A,B1,io((q-3.9)/1.7));return lerp(r,E1,io((q-9.0)/1.5))};
const K=[[REAL,...chase(3.4)],[17.2,-7.6,3.5,32.4,-14.6,1.9,24.6],[24.8,-6.3,3.0,30.0,-14.7,1.8,24.6],[25.9,-7.2,3.5,31.6,-14.8,2,25],[27.7,4.2,5.4,20,0,1.7,5.2],[30.4,2.2,4.9,19.2,0,1.5,5.4],[32.6,0,100,.6,0,0,-1],[36.4,0,95,.6,0,0,-1]];
const tan=(i,c)=>{if(i<1||i>=K.length-1)return 0;const a=(K[i][c]-K[i-1][c])/(K[i][0]-K[i-1][0]),b=(K[i+1][c]-K[i][c])/(K[i+1][0]-K[i][0]);return a*b<=0?0:2*a*b/(a+b)};
const at=(t,c)=>{let i=0;while(i<K.length-2&&t>=K[i+1][0])i++;const d=K[i+1][0]-K[i][0],u=cl((t-K[i][0])/d),a=K[i][c],b=K[i+1][c],u2=u*u,u3=u2*u;return a*(2*u3-3*u2+1)+b*(3*u2-2*u3)+d*(tan(i,c)*(u3-2*u2+u)+tan(i+1,c)*(u3-u2))};


const place=(t,tt)=>{const q=sim(t),v=t<REAL?chase(q):[1,2,3,4,5,6].map(c=>at(t,c));let sh=0;if(t<REW)for(const d of D)if(d.n&&d.t+d.d<q)sh+=(d.n=="Backups"?0:.16)*Math.exp(-(q-d.t-d.d)*6);if(t>HOLD)sh+=.07*Math.exp(-(t-HOLD)*7);if(t>TEST)sh+=.05*Math.exp(-Math.max(0,t-TEST-.75)*7)*(t>TEST+.75);
 cam.position.set(v[0]+sh*Math.sin(t*83),v[1]+sh*Math.sin(t*71),v[2]);cam.up.set(0,1,0);cam.lookAt(v[3],v[4],v[5]);cam.updateProjectionMatrix()};
const CY=C("#4FD8FF"),RD=C("#ff3a28"),GR=C("#7FEBBE"),cc=new THREE.Color(),m0=new THREE.Matrix4(),m1=new THREE.Matrix4(),m2=new THREE.Matrix4(),m3=new THREE.Matrix4();
function slow(t){const q=sim(t);scene.environmentIntensity=.85;warm.intensity=500;const f=along(front(q)),on=t<REAL?io((q-3.7)/.3):0;hot.position.set(f[0],3.2,f[1]);hot.intensity=260*on;const u=floor.material.uniforms;
 if(t<REAL){u.f.value.set(f[0],0,f[1]);u.c.value.set("#ff3a28");u.o.value=on;u.wo.value=0}else if(t<27){u.f.value.set(-RR,0,LEG-1.7);u.c.value.set("#4FD8FF");u.o.value=.55*io((t-16)/.3)*(1-io((t-26)/.8));u.w.value=(t-HOLD)*13;u.wo.value=t>HOLD?.9*Math.exp(-(t-HOLD)*1.5):0}else{u.f.value.set(0,0,5);u.c.value.set("#4FD8FF");u.o.value=.4*io((t-27)/.6)*(1-io((t-31.2)/.8));u.w.value=(t-TEST-.75)*12;u.wo.value=t>TEST+.75?.8*Math.exp(-(t-TEST-.75)*1.6):0}
 cool.position.set(t<27?-RR+2.5:2,4.2,t<27?LEG-1:9);cool.intensity=150*(io((t-16)/.4)*(1-io((t-26)/.6))+io((t-27)/.6)*(1-io((t-31)/1)));
 shield.material.uniforms.t.value=t;shield.visible=t>15.7&&t<26.4;shield.material.uniforms.o.value=out((t-15.85)/.4)*(1-io((t-25.6)/.5));shield.material.uniforms.h.value=t>HOLD?cl((t-HOLD)/.9):1;
 const th=t>REAL&&t<33?io((t-26.4)/.6)*(1-io((t-31.4)/.8)):0;halo.visible=halo2.visible=th>0;halo.material.opacity=th;halo2.material.opacity=th*.7;const ok=io((t-TEST-.7)/.3);halo.material.color.copy(CY).lerp(GR,ok).multiplyScalar(1.3);
 const b=out((t-32.5)/.7);bar.visible=t>32.5&&t<END+1;bar.scale.x=Math.max(.01,41*b);knob.visible=t>32.2}
function fast(t){place(t);const q=sim(t),top=io((t-31.5)/.9);
 for(let i=0;i<NT;i++){const d=ALL[i],test=i==N,a=test?(()=>{const u=(t-TEST)/d.d;return u<=0?0:u<1?d.rest*u**1.9:d.rest*(1-.05*Math.exp(-(u-1)*4)*Math.abs(Math.sin((u-1)*7)))})():ang(i,t),vis=test&&(t<16||t>31.9)?.0001:1;
  m0.makeRotationY(d.p.a);m0.setPosition(d.p.x,0,d.p.z);m1.makeTranslation(0,0,d.th/2);m0.multiply(m1);m1.makeRotationX(a);m0.multiply(m1);m1.makeTranslation(0,d.h/2+.02,-d.th/2);m0.multiply(m1);
  m2.copy(m0).multiply(m1.makeScale(d.w*vis,d.h*vis,d.th*vis));B.setMatrixAt(i,m2);
  m2.copy(m0).multiply(m1.makeTranslation(0,d.h/2+.03,0)).multiply(m1.makeScale(d.w*mix(.9,1.12,top)*vis,.05*vis,d.th*mix(.62,1.35,top)*vis));K1.setMatrixAt(i,m2);
  m2.copy(m0).multiply(m1.makeScale(d.w*vis*(d.n?.0001:1),d.h*vis,d.th*vis));L1.setMatrixAt(i,m2);
  const k=t<REAL?cl(a/.35):i==0?cl(a/.3)*.0:0,run=t>32.9?Math.exp(-Math.pow((d.s-(t-32.9)*75)*.12,2))*1.6+.55*io(((t-32.9)*75-d.s)/12):0;cc.copy(CY).lerp(test?GR:RD,test?cl(a):k);K1.setColorAt(i,cc.clone().multiplyScalar(1.0+.5*k+run));L1.setColorAt(i,cc.multiplyScalar(.62+.5*k+run*.3));
  if(d.f)for(const[m,sd]of d.f){m.visible=vis==1;m.matrix.copy(m0).multiply(m1.makeTranslation(0,0,sd*(d.th/2+.03)));if(sd<0)m.matrix.multiply(m1.makeRotationY(Math.PI))}}
 B.instanceMatrix.needsUpdate=K1.instanceMatrix.needsUpdate=L1.instanceMatrix.needsUpdate=K1.instanceColor.needsUpdate=L1.instanceColor.needsUpdate=true;
 sparks.visible=t<REAL;if(sparks.visible){for(let i=0;i<N;i++){const d=D[i],u=q-d.t-d.d*.8,dir=[Math.sin(d.p.a),Math.cos(d.p.a)];for(let k=0;k<SP;k++){const j=i*SP+k,a=rnd(j)*6.283,v=2+5*rnd(j+5e3);if(u<0||u>1.1){sP[j*3+1]=-99;continue}sP[j*3]=d.p.x+dir[0]*d.h*.8+Math.cos(a)*v*u;sP[j*3+1]=Math.max(.05,.6+(3+6*rnd(j+8e3))*u-9*u*u);sP[j*3+2]=d.p.z+dir[1]*d.h*.8+Math.sin(a)*v*u;const e=1.5*(1-u/1.1);sC[j*3]=e*1.6;sC[j*3+1]=e*.62;sC[j*3+2]=e*.28}}sG.attributes.position.needsUpdate=sG.attributes.color.needsUpdate=true}
 const kb=cl((t-32.2)/.8);knob.position.set(0,2.5+26*(1-kb)**2,-RR-6.4)}
// ---- film: average several moments, then glow, vignette and a little grain
const one=new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType,samples:4}),acc=new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType,depthBuffer:false}),SUB=8;
const addQ=new FullScreenQuad(new THREE.ShaderMaterial({transparent:true,blending:THREE.CustomBlending,blendSrc:THREE.OneFactor,blendDst:THREE.OneFactor,depthTest:false,depthWrite:false,toneMapped:false,uniforms:{m:{value:one.texture},w:{value:1/SUB}},vertexShader:"varying vec2 u;void main(){u=uv;gl_Position=vec4(position.xy,0.,1.);}",fragmentShader:"varying vec2 u;uniform sampler2D m;uniform float w;void main(){gl_FragColor=vec4(min(texture2D(m,u).rgb,vec3(12.))*w,w);}"}));
const comp=new EffectComposer(R,new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType}));comp.addPass(new TexturePass(acc.texture));comp.addPass(new UnrealBloomPass(new THREE.Vector2(W,H),.34,.6,1.0));
const grade=new ShaderPass({uniforms:{tDiffuse:{value:null},t:{value:0},k:{value:1}},vertexShader:"varying vec2 u;void main(){u=uv;gl_Position=vec4(position.xy,0.,1.);}",fragmentShader:"varying vec2 u;uniform sampler2D tDiffuse;uniform float t,k;void main(){vec2 d=u-.5;float r=dot(d,d);vec3 c=vec3(texture2D(tDiffuse,u+d*r*.012).r,texture2D(tDiffuse,u).g,texture2D(tDiffuse,u-d*r*.012).b);c*=1.-.85*r;float n=fract(sin(dot(u*vec2(1080.,1920.)+t*61.,vec2(12.9898,78.233)))*43758.5453)-.5;c+=n*.005;gl_FragColor=vec4(max(c,0.)*k,1.);}"});comp.addPass(grade);comp.addPass(new OutputPass());
return t=>{
 if(t>END+.6){R.setRenderTarget(null);R.setClearColor("#0D1726",1);R.clear();return}
 slow(t);R.setRenderTarget(acc);R.setClearColor(0,0);R.clear();const auto=R.autoClear;
 for(let i=0;i<SUB;i++){fast(Math.max(0,t+(i/SUB-.5)*.55/30));R.autoClear=true;R.setRenderTarget(one);R.render(scene,cam);R.autoClear=false;R.setRenderTarget(acc);addQ.render(R)}
 R.autoClear=auto;R.setRenderTarget(null);grade.uniforms.t.value=t%7;grade.uniforms.k.value=(1-io((t-END+.35)/.5))*(1-(t<REW+.45?io((t-BLACK)/.12)*(1-io((t-REW)/.45)):0));comp.render();
}}
