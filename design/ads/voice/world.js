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
const scene=new THREE.Scene(),NIGHT=C("#050c18");scene.background=NIGHT;scene.fog=new THREE.FogExp2(NIGHT,.0135);
const cam=new THREE.PerspectiveCamera(50,W/H,.1,400);cam.setViewOffset(W,H,0,-110,W,H);
// a small studio of soft lights, for reflections
{const s=new THREE.Scene();s.background=C("#040a14");const box=(c,i,x,y,z,a,b)=>{const m=new THREE.Mesh(new THREE.PlaneGeometry(a,b),new THREE.MeshBasicMaterial({color:C(c).multiplyScalar(i),side:2}));m.position.set(x,y,z);m.lookAt(0,0,0);s.add(m)};
 box("#bfefff",4.5,0,9,2,9,3);box("#4FD8FF",7,-9,1,3,2,11);box("#2a7fd0",5,9,-1,-2,3,10);box("#ffffff",6,4,5,8,2,2);box("#F4C430",3,5,-7,4,5,1);box("#123c63",1.2,0,-11,0,26,26);box("#1b4f78",.9,-6,3,-11,18,18);box("#17456b",.9,12,-3,3,14,16);box("#4FD8FF",3,0,-2,-9,14,1.2);
 const p=new THREE.PMREMGenerator(R);scene.environment=p.fromScene(s,.02).texture}
const key=new THREE.DirectionalLight("#cfefff",1.6);key.position.set(4,8,6);scene.add(key);
const amp=(t,k="all")=>{if(!env)return .35+.35*Math.abs(Math.sin(t*9)*Math.sin(t*3.7));const a=env[k],x=t*60,i=Math.floor(x);return i<0||i+1>=a.length?0:mix(a[i],a[i+1],x-i)};
const glow=(c,i=1,o=1)=>new THREE.MeshBasicMaterial({color:C(c).multiplyScalar(i),transparent:true,opacity:o,blending:ADD,depthWrite:false});
const dotTex=(()=>{const c=document.createElement("canvas");c.width=c.height=64;const g=c.getContext("2d"),r=g.createRadialGradient(32,32,0,32,32,32);r.addColorStop(0,"#fff");r.addColorStop(.25,"rgba(255,255,255,.55)");r.addColorStop(1,"rgba(255,255,255,0)");g.fillStyle=r;g.fillRect(0,0,64,64);return new THREE.CanvasTexture(c)})();
const paint=(w,h,f)=>{const c=document.createElement("canvas");c.width=w;c.height=h;f(c.getContext("2d"),w,h);const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;t.anisotropy=8;return t};

// ---- dust everywhere: it streaks when the camera flies
{const n=5200,p=new Float32Array(n*3),c=new Float32Array(n*3);for(let i=0;i<n;i++){const a=rnd(i)*6.283,r=1.6+26*Math.sqrt(rnd(i+9e3));p.set([Math.cos(a)*r,Math.sin(a)*r*.8+1,14-rnd(i+2e4)*330],i*3);const k=.25+1.1*rnd(i+3e4)**3;c.set([.42*k,.8*k,1*k],i*3)}
 const g=new THREE.BufferGeometry();g.setAttribute("position",new THREE.BufferAttribute(p,3));g.setAttribute("color",new THREE.BufferAttribute(c,3));scene.add(new THREE.Points(g,new THREE.PointsMaterial({size:.13,map:dotTex,vertexColors:true,transparent:true,blending:ADD,depthWrite:false})))}

// ---- the voice: strands of light the whole film rides on
const strandMat=[];function strands(curve,n,rad,a,b,col="#4FD8FF",tw=5){for(let i=0;i<n;i++){const pts=[];for(let k=0;k<=150;k++){const u=k/150,p=curve.getPoint(u),q=i/n*6.283+u*tw,r=rad*Math.sin(Math.PI*Math.min(1,u*1.02))**.6;pts.push(V(p.x+Math.cos(q)*r,p.y+Math.sin(q)*r,p.z))}
 const m=new THREE.ShaderMaterial({transparent:true,blending:ADD,depthWrite:false,uniforms:{h:{value:0},t:{value:0},c:{value:C(col)},o:{value:1},s:{value:i*.37}},vertexShader:"varying float u;varying float d;void main(){u=uv.x;vec4 p=modelViewMatrix*vec4(position,1.);d=-p.z;gl_Position=projectionMatrix*p;}",
 fragmentShader:"varying float u;varying float d;uniform float h,t,o,s;uniform vec3 c;void main(){float on=smoothstep(h,h-.02,u);float head=exp(-pow((u-h)*26.,2.));float run=pow(.5+.5*sin(u*70.-t*11.+s*9.),10.);float f=exp(-d*.012);f*=smoothstep(.8,12.,d);gl_FragColor=vec4(c*(on*(.26+1.1*run)+head*3.)*f*o,1.);}"});
 const mesh=new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts),260,.028,6),m);mesh.frustumCulled=false;scene.add(mesh);strandMat.push({m,a,b})}}
const c1=new THREE.CatmullRomCurve3([V(0,0,-1),V(0,-.4,-16),V(1,.3,-38),V(-1,-.3,-62),V(0,0,-93)]);strands(c1,6,1.1,3.2,9.0);
const wave=[];for(let i=0;i<61;i++){const m=new THREE.Mesh(new THREE.CapsuleGeometry(.036,1,4,8),glow("#4FD8FF",1.25));m.position.set((i-30)*.105,0,0);scene.add(m);wave.push(m)}

// ---- hearing: a tunnel that moves with the sound
const NR=34,NB=56,bars=new THREE.InstancedMesh(new THREE.BoxGeometry(.07,1,.07),new THREE.MeshBasicMaterial({transparent:true,blending:ADD,depthWrite:false}),NR*NB);bars.frustumCulled=false;scene.add(bars);bars.instanceColor=new THREE.InstancedBufferAttribute(new Float32Array(NR*NB*3),3);
const hoops=[];for(let i=0;i<NR;i++){const m=new THREE.Mesh(new THREE.TorusGeometry(4.6,.022,6,90),glow("#4FD8FF",1));m.position.set(...c1.getPoint(.08+i/NR*.84).toArray());scene.add(m);hoops.push(m)}
const word=(s,z,x,y,sz=1)=>{const tx=paint(1024,256,(g,w,h)=>{g.font="600 150px Unbounded";g.textAlign="center";g.textBaseline="middle";g.fillStyle="#fff";g.shadowColor="#4FD8FF";g.shadowBlur=14;g.fillText(s,w/2,h/2)}),m=new THREE.Mesh(new THREE.PlaneGeometry(5.2*sz,1.3*sz),new THREE.MeshBasicMaterial({map:tx,transparent:true,blending:ADD,depthWrite:false,fog:false}));m.position.set(x,y,z);scene.add(m);return m};
const words=[word("check",-27,-.6,-.9),word("servers",-42,1.2,.2),word("send",-57,-1.3,-.6),word("report",-71,-.2,.4)];

// ---- the core: living mercury
const CORE=V(0,0,-97),ball=new THREE.Mesh(new THREE.SphereGeometry(3,150,110),new THREE.MeshPhysicalMaterial({color:"#8fd6f2",metalness:1,roughness:.07,envMapIntensity:1.05,clearcoat:.6}));ball.position.copy(CORE);scene.add(ball);const base=ball.geometry.attributes.position.array.slice();
const halo=new THREE.Sprite(new THREE.SpriteMaterial({map:dotTex,color:C("#1d7fb8").multiplyScalar(.3),blending:ADD,transparent:true,depthWrite:false}));halo.position.copy(CORE).add(V(0,0,-3));halo.scale.setScalar(20);scene.add(halo);
const orbits=[0,1,2].map(i=>{const g=new THREE.Group();g.position.copy(CORE);const m=new THREE.Mesh(new THREE.TorusGeometry(4.3+i*.55,.018+.008*i,8,200),glow("#4FD8FF",.9));g.add(m);for(let k=0;k<3;k++){const s=new THREE.Sprite(new THREE.SpriteMaterial({map:dotTex,color:C(i==1?"#F4C430":"#bff0ff").multiplyScalar(i==1?1:2),blending:ADD,transparent:true,depthWrite:false}));s.scale.setScalar(.6);const a=k*2.09+i;s.position.set(Math.cos(a)*(4.3+i*.55),Math.sin(a)*(4.3+i*.55),0);g.add(s)}scene.add(g);return g});
const card=(a,b)=>{const tx=paint(960,250,(g,w,h)=>{g.beginPath();g.moveTo(4,4);g.lineTo(w-34,4);g.lineTo(w-4,34);g.lineTo(w-4,h-4);g.lineTo(34,h-4);g.lineTo(4,h-34);g.closePath();g.fillStyle="rgba(8,24,40,.93)";g.fill();g.strokeStyle="rgba(110,220,255,.85)";g.lineWidth=5;g.stroke();g.fillStyle="#8CC6DE";g.font="500 50px Vazirmatn";g.fillText(a,50,92);g.fillStyle="#fff";g.font="700 68px Vazirmatn";g.fillText(b,50,182)}),m=new THREE.Mesh(new THREE.PlaneGeometry(3.95,1.03),new THREE.MeshBasicMaterial({map:tx,transparent:true,depthTest:false,fog:false,toneMapped:false}));m.renderOrder=5;scene.add(m);return m};
const cards=[card("Reports","Always as a PDF"),card("Your computers","Home, office, cloud"),card("You like","Short answers")];

// ---- every server, on a dark mirror
const FLOOR=-5,racks=[],rackMat=()=>new THREE.ShaderMaterial({uniforms:{t:{value:0},on:{value:0},bad:{value:0},s:{value:0},dim:{value:1},hit:{value:0},fc:{value:NIGHT}},vertexShader:"varying vec3 p;varying vec3 n;varying float d;varying vec3 vw;void main(){p=position;n=normal;vec4 w=modelMatrix*vec4(position,1.);vec4 m=viewMatrix*w;d=length(m.xyz);vw=normalize(cameraPosition-w.xyz);gl_Position=projectionMatrix*m;}",
 fragmentShader:`varying vec3 p;varying vec3 n;varying float d;varying vec3 vw;uniform float t,on,bad,s,dim,hit;uniform vec3 fc;float h(vec2 q){return fract(sin(dot(q,vec2(127.1,311.7))+s)*43758.5);}
 void main(){vec3 cy=vec3(.05,.55,1.),gr=vec3(.12,1.,.55),rd=vec3(1.,.09,.04);vec3 st=mix(mix(vec3(.05,.13,.22),mix(cy,gr,.55),on),rd,bad);
 vec3 c=vec3(.012,.022,.038);float a=abs(n.y)>.5?0.:1.;vec2 q=vec2(abs(n.x)>.5?p.z:p.x,p.y);float edge=max(smoothstep(1.16,1.2,abs(q.x)),smoothstep(3.42,3.5,abs(q.y)));
 float row=floor(q.y*3.2),fy=fract(q.y*3.2);float slab=smoothstep(.06,.12,fy)*smoothstep(.94,.88,fy)*step(abs(q.x),1.05);c+=a*slab*vec3(.016,.03,.05);
 vec2 g=vec2(floor((q.x+1.)*9.),row);float led=step(.45,h(g))*step(-.95,q.x)*step(q.x,.35)*smoothstep(.32,.4,fy)*smoothstep(.68,.6,fy)*smoothstep(.12,.25,fract((q.x+1.)*9.))*smoothstep(.88,.75,fract((q.x+1.)*9.));float bl=.35+.65*step(.4,fract(h(g+3.)*7.+t*(1.+3.*h(g+7.))));
 c+=a*led*bl*st*(1.6+bad*1.5);c+=a*slab*step(.55,q.x)*step(q.x,.95)*smoothstep(.4,.45,fy)*smoothstep(.6,.55,fy)*st*1.4;
 c+=edge*st*(.55+bad*(.8+.8*sin(t*8.)));c+=hit*cy*(1.5*exp(-pow((p.y+3.5-7.*(1.-hit))*1.4,2.))+.25);c+=step(.5,n.y)*st*.25;
 float f=1.-exp(-pow(d*.0135,2.));gl_FragColor=vec4(mix(c*dim,fc,f),1.);}`});
const rg=new THREE.BoxGeometry(2.4,7,2.4);for(let r=0;r<6;r++)for(const x of[-12.4,-4.9,4.9,12.4]){const i=racks.length,m=rackMat(),w=rackMat();const a=new THREE.Mesh(rg,m),b=new THREE.Mesh(rg,w);a.position.set(x,FLOOR+3.5,-136-r*11);b.position.set(x,FLOOR-3.5,-136-r*11);b.scale.y=-1;w.side=2;w.uniforms.dim.value=.3;m.uniforms.s.value=w.uniforms.s.value=i*3.1;scene.add(a,b);racks.push({a,m:[m,w],at:15.3+r*.5+Math.abs(x)*.03,bad:i==18})}
const BAD=racks[18].a.position;
const floor=new THREE.Mesh(new THREE.PlaneGeometry(90,110),new THREE.ShaderMaterial({transparent:true,depthWrite:false,uniforms:{t:{value:0}},vertexShader:"varying vec3 w;void main(){vec4 q=modelMatrix*vec4(position,1.);w=q.xyz;gl_Position=projectionMatrix*viewMatrix*q;}",fragmentShader:"varying vec3 w;uniform float t;void main(){vec2 g=abs(fract(w.xz/2.5)-.5);float l=smoothstep(.485,.5,max(g.x,g.y));float z=-w.z-122.;float s=(t-15.)*24.;float k=exp(-pow((z-s)*.35,2.))+.25*smoothstep(s,s-30.,z)*step(z,s);float f=exp(-length(w.xz-cameraPosition.xz)*.03);gl_FragColor=vec4(vec3(.06,.55,1.)*(l*(.10+1.2*k)+k*.16)*f+vec3(.004,.01,.02),.62);}"}));floor.rotation.x=-Math.PI/2;floor.position.set(0,FLOOR,-165);scene.add(floor);
const beams=racks.map((r,i)=>{const e=V(r.a.position.x,FLOOR+7.1,r.a.position.z),c=new THREE.CubicBezierCurve3(V(0,0,-100),V(0,11,-112),V(e.x*.5,10,mix(-112,e.z,.75)),e);strands(c,1,.001,r.at-1.1,r.at,"#4FD8FF",0);return c});
strands(new THREE.CatmullRomCurve3([V(BAD.x,FLOOR+3,BAD.z-1.3),V(3,-1,-203),V(.6,-.2,-218),V(0,0,-232)]),4,.35,22.3,24.0,"#ff8a5c",4);

// ---- the gate: nothing passes without you
const GZ=-235,gate=new THREE.Group();gate.position.z=GZ;scene.add(gate);const steel=new THREE.MeshStandardMaterial({color:"#8d7a45",metalness:1,roughness:.28,envMapIntensity:1.3});
gate.add(new THREE.Mesh(new THREE.TorusGeometry(5.4,.42,24,140),steel));const lip=new THREE.Mesh(new THREE.TorusGeometry(4.92,.05,10,160),glow("#F4C430",1.5));lip.position.z=.3;gate.add(lip);
const cogs=new THREE.Group();gate.add(cogs);for(let i=0;i<36;i++){const m=new THREE.Mesh(new THREE.BoxGeometry(.28,i%3?.35:.8,.4),steel);const a=i/36*6.283;m.position.set(Math.cos(a)*6.1,Math.sin(a)*6.1,0);m.rotation.z=a-Math.PI/2;cogs.add(m)}
const NBL=9,blades=[];{const a=6.283/NBL,R0=5.1,sw=1.15,pt=(r,o)=>[Math.cos(o+sw*(r/R0)**.8)*r,Math.sin(o+sw*(r/R0)**.8)*r],sh=new THREE.Shape();sh.moveTo(0,0);for(let k=1;k<=24;k++)sh.lineTo(...pt(R0*k/24,0));for(let k=1;k<=12;k++)sh.lineTo(Math.cos(sw+a*k/12)*R0,Math.sin(sw+a*k/12)*R0);for(let k=23;k>=0;k--)sh.lineTo(...pt(R0*k/24,a));
 const g=new THREE.ExtrudeGeometry(sh,{depth:.12,bevelEnabled:true,bevelSize:.012,bevelThickness:.05,bevelSegments:3}),mat=new THREE.MeshStandardMaterial({color:"#a08d58",metalness:1,roughness:.36,envMapIntensity:.9}),edge=new THREE.CatmullRomCurve3(Array.from({length:20},(_,k)=>V(...pt(R0*k/19,0),.2)));
 for(let i=0;i<NBL;i++){const p=new THREE.Group();p.rotation.z=i*a;const s=new THREE.Group();const m=new THREE.Mesh(g,mat);m.rotation.x=.035;s.add(m);const l=new THREE.Mesh(new THREE.TubeGeometry(edge,50,.018,6),glow("#F4C430",1.7));s.add(l);p.add(s);p.position.z=i*.035;gate.add(p);blades.push({s,l})}}
const gl1=new THREE.PointLight("#ffd98a",130,40,1.6);gl1.position.set(-5,6,GZ+9);scene.add(gl1);const gl2=new THREE.PointLight("#fff1d0",70,40,1.6);gl2.position.set(7,-5,GZ+8);scene.add(gl2);
const lock=new THREE.Sprite(new THREE.SpriteMaterial({map:dotTex,color:C("#F4C430"),blending:ADD,transparent:true,depthWrite:false}));lock.position.z=.8;gate.add(lock);
const beyond=new THREE.Sprite(new THREE.SpriteMaterial({map:dotTex,color:C("#5fb8e0").multiplyScalar(.7),blending:ADD,transparent:true,depthWrite:false,fog:false}));beyond.position.set(0,0,GZ-9);scene.add(beyond);
const tail=[];for(let i=0;i<7;i++){const m=new THREE.Mesh(new THREE.TorusGeometry(5.2-i*.1,.03,8,120),glow(i%2?"#4FD8FF":"#F4C430",1.2));m.position.z=GZ-5-i*4.4;m.userData.far=1;scene.add(m);tail.push(m)}

// ---- the report, on the phone it is sent to
const PZ=-292,phone=new THREE.Group();phone.position.set(0,0,PZ);scene.add(phone);
const body=new THREE.Mesh(new RoundedBoxGeometry(9.4,18.6,.8,8,.38),new THREE.MeshPhysicalMaterial({color:"#1a2430",metalness:1,roughness:.22,envMapIntensity:1.7}));body.position.z=-.5;phone.add(body);
const ph1=new THREE.PointLight("#8fe0ff",500,60,1.5);ph1.position.set(-13,9,PZ+9);scene.add(ph1);const ph2=new THREE.PointLight("#F4C430",160,50,1.5);ph2.position.set(12,-8,PZ+6);scene.add(ph2);const rim=new THREE.Mesh(new RoundedBoxGeometry(9.7,18.9,.5,8,.24),new THREE.MeshStandardMaterial({color:"#b9d3e2",metalness:1,roughness:.18,envMapIntensity:1.6}));rim.position.z=-.55;phone.add(rim);
const rr=(g,x,y,w,h,r)=>{g.beginPath();g.roundRect(x,y,w,h,r)};
const screenTex=paint(1000,2040,(g,w,h)=>{g.beginPath();g.roundRect(0,0,w,h,90);g.clip();const b=g.createLinearGradient(0,0,0,h);b.addColorStop(0,"#0D1726");b.addColorStop(1,"#060C17");g.fillStyle=b;g.fillRect(0,0,w,h);g.fillStyle="#E3F5FF";g.font="600 54px Unbounded";g.textAlign="center";g.fillText("Alfred",w/2,150);g.textAlign="left";
 rr(g,190,300,740,230,40);g.fillStyle="#1C4A66";g.fill();g.fillStyle="#fff";g.font="500 58px Vazirmatn";g.fillText("Check my servers, and",240,392);g.fillText("send me a report.",240,472);
 rr(g,70,1440,800,250,40);g.fillStyle="#12263a";g.fill();g.fillStyle="#fff";g.fillText("23 healthy, 1 fixed.",120,1540);g.fillText("Here is your report.",120,1622);
 rr(g,70,1800,860,120,60);g.strokeStyle="rgba(79,216,255,.5)";g.lineWidth=4;g.stroke();g.fillStyle="#7FA9BE";g.font="500 48px Vazirmatn";g.fillText("Say something",130,1878)});
const screen=new THREE.Mesh(new THREE.PlaneGeometry(8.9,18.15),new THREE.MeshBasicMaterial({map:screenTex,transparent:true,toneMapped:false,fog:false}));screen.position.z=-.08;phone.add(screen);
const pageTex=paint(1000,1400,(g,w,h)=>{g.fillStyle="#F3FAFE";g.fillRect(0,0,w,h);g.fillStyle="#0D1726";g.fillRect(0,0,w,250);g.fillStyle="#4FD8FF";g.fillRect(0,250,w,10);g.fillStyle="#fff";g.font="600 74px Unbounded";g.fillText("Server report",70,125);g.fillStyle="#9CC3D8";g.font="500 44px Vazirmatn";g.fillText("24 servers checked",70,200);
 [["23","healthy","#1F9D68"],["1","fixed","#C78A00"],["0","need you","#48627A"]].forEach(([a,b,c],i)=>{const x=70+i*296;rr(g,x,310,268,210,26);g.fillStyle="#E1EFF7";g.fill();g.fillStyle=c;g.font="600 92px Unbounded";g.fillText(a,x+30,420);g.fillStyle="#35506A";g.font="600 42px Vazirmatn";g.fillText(b,x+30,488)});
 g.fillStyle="#0D1726";g.font="700 50px Vazirmatn";g.fillText("Disk space",70,620);[["home-01",.42],["office-03",.58],["office-07",.61],["cloud-02",.35],["cloud-05",.49]].forEach(([n,v],i)=>{const y=690+i*78;g.fillStyle="#35506A";g.font="500 42px Vazirmatn";g.fillText(n,70,y+14);rr(g,310,y-20,480,36,18);g.fillStyle="#D5E6F0";g.fill();rr(g,310,y-20,480*v,36,18);g.fillStyle=i==2?"#E0A100":"#1FA9D6";g.fill();g.fillStyle="#0D1726";g.fillText(Math.round(v*100)+"%",820,y+14)});
 g.fillStyle="#0D1726";g.font="700 50px Vazirmatn";g.fillText("What I did",70,1140);g.fillStyle="#35506A";g.font="500 42px Vazirmatn";["Cleared old logs on office-07,","after you said yes.","Disk went from 94% to 61%."].forEach((s,i)=>g.fillText(s,70,1208+i*60))});
const pageMat=(b)=>new THREE.ShaderMaterial({transparent:true,uniforms:{m:{value:pageTex},r:{value:0},b:{value:b}},vertexShader:"varying vec2 u;void main(){u=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",fragmentShader:"varying vec2 u;uniform sampler2D m;uniform float r,b;void main(){float y=1.-u.y;float e=r*1.15-.05;if(y>e)discard;vec3 c=texture2D(m,u).rgb;float g=exp(-pow((y-e)*38.,2.))*step(r,.995);gl_FragColor=vec4(c*b+vec3(.15,.9,1.4)*g,1.);}"});
const page=new THREE.Mesh(new THREE.PlaneGeometry(6.6,9.24),pageMat(.62));phone.add(page);
const N=2600,ink=new THREE.BufferGeometry(),inkP=new Float32Array(N*3);ink.setAttribute("position",new THREE.BufferAttribute(inkP,3));const inkM=new THREE.PointsMaterial({size:.12,map:dotTex,color:C("#7fe3ff").multiplyScalar(1.6),transparent:true,blending:ADD,depthWrite:false});const inkO=new THREE.Points(ink,inkM);inkO.frustumCulled=false;phone.add(inkO);
strands(new THREE.CatmullRomCurve3([V(0,0,GZ),V(1.5,1,-250),V(-2,2,-266),V(0,4.6,-283),V(0,4.7,PZ+.4)]),6,.8,27.6,30.6,"#4FD8FF",7);

// ---- the one camera move
const K=[[0,0,0,13.5,0,0,0],[2.6,.3,.1,11.6,0,0,0],[4.3,0,.5,1.5,0,0,-14],[6.2,.5,.2,-34,-.3,0,-54],[7.7,-1,0,-64,0,0,-88],[9.2,-5.5,1.6,-82,0,-1.2,-97],[11.5,3.5,2.2,-81,0,-2.3,-97],[13.5,10.5,5,-90,0,0,-100],[15,5,9.5,-111,0,-1,-146],[17.2,0,8.6,-124,0,-3.6,-164],[19.3,-1.2,3.6,-152,3,-2.4,-180],[20.7,-1.2,.2,-169,BAD.x,-1.8,BAD.z],[22.3,-.4,-.2,-171,BAD.x-.6,-1.8,BAD.z-2],[23.9,0,0,-211,0,-.4,GZ],[27.3,0,0,-214.5,0,-.4,GZ],[28.5,0,0,-233,0,0,-262],[29.9,0,.2,-268,0,0,PZ],[31.6,-3.2,.9,-275.2,0,.1,PZ],[33.8,2.8,-.4,-275.2,0,0,PZ],[35.7,0,0,-275.6,0,0,PZ],[38.2,-9,3,-257,0,2.6,PZ],[41,4,2,-254,0,2.6,PZ],[45,9,1,-250,0,2.6,PZ]];
const tan=(i,c)=>{if(i<1||i>=K.length-1)return 0;const a=(K[i][c]-K[i-1][c])/(K[i][0]-K[i-1][0]),b=(K[i+1][c]-K[i][c])/(K[i+1][0]-K[i][0]);return a*b<=0?0:2*a*b/(a+b)};
const at=(t,c)=>{let i=0;while(i<K.length-2&&t>=K[i+1][0])i++;const d=K[i+1][0]-K[i][0],u=cl((t-K[i][0])/d),a=K[i][c],b=K[i+1][c],u2=u*u,u3=u2*u;return a*(2*u3-3*u2+1)+b*(3*u2-2*u3)+d*(tan(i,c)*(u3-2*u2+u)+tan(i+1,c)*(u3-u2))};
const place=t=>{cam.position.set(at(t,1),at(t,2),at(t,3));cam.up.set(.16*Math.sin(t*.45)*io((t-3.4)/2)*(1-io((t-22.5)/1.2))+.1*Math.sin(t*.6)*io((t-30)/1),1,0);cam.lookAt(at(t,4),at(t,5),at(t,6));cam.fov=50+16*Math.exp(-(((t-5.4)/1.1)**2))+20*Math.exp(-(((t-28.7)/.7)**2));cam.updateProjectionMatrix()};

// ---- things that move
const M=new THREE.Matrix4(),Q=new THREE.Quaternion(),Zx=V(0,0,1),S=V(1,1,1),P=V(0,0,0),col=new THREE.Color();
const noise=(x,y,z,t)=>Math.sin(x*1.3+t*1.7)*Math.cos(y*1.6-t*1.2)+.6*Math.sin(z*2.1+t*2.1+x)+.35*Math.sin(y*3.1-t*2.6+z*1.7);
function slow(t){ // once per frame
 const a=amp(t),u=amp(t,"u1");
 wave.forEach((m,i)=>{const e=Math.exp(-(((i-30)/15)**2)),h=.05+e*(u*3.4+.28*(1-io((t-.3)/.4)))*(.35+.65*Math.abs(Math.sin(i*1.7+t*13)*Math.cos(i*.6-t*8)));m.scale.y=h;m.material.opacity=io((t+.6)/.5)*(1-io((t-4.1)/.5))});
 const vis=t<10.5;bars.visible=vis;hoops.forEach(h=>h.visible=vis);words.forEach(w=>w.visible=vis);
 if(vis){for(let r=0;r<NR;r++){const c=hoops[r].position,ph=(t-3.4)*13-r,pu=Math.exp(-((((ph%12)+12)%12-3)**2)*.35),on=io((t-3-r*.035)/.5);hoops[r].material.opacity=on*(.1+.5*pu);hoops[r].scale.setScalar(1+.05*pu);
   for(let b=0;b<NB;b++){const an=b/NB*6.283+r*.05,h=(.12+1.5*(.35+a)*Math.abs(Math.sin(b*.9+r*.7+t*5)*Math.cos(b*.37-t*3.3+r))*(.4+pu))*on;P.set(c.x+Math.cos(an)*(4.55-h/2),c.y+Math.sin(an)*(4.55-h/2),c.z);Q.setFromAxisAngle(Zx,an-Math.PI/2);S.set(1,h,1);M.compose(P,Q,S);bars.setMatrixAt(r*NB+b,M);col.setRGB(.05+.25*pu,.42+.5*pu,.85).multiplyScalar(on*(.2+.75*pu));bars.setColorAt(r*NB+b,col)}}bars.instanceMatrix.needsUpdate=true;bars.instanceColor.needsUpdate=true}
 if(t>5&&t<18){const p=ball.geometry.attributes.position,q=p.array,hit=.5*Math.exp(-Math.max(0,t-8.9)*2.2)*(t>8.9),k=.055+.12*a+.2*hit;for(let i=0;i<q.length;i+=3){const x=base[i],y=base[i+1],z=base[i+2],n=1+k*noise(x,y,z,t)+hit*.22*Math.sin(z*3.2-t*16);q[i]=x*n;q[i+1]=y*n;q[i+2]=z*n}p.needsUpdate=true;ball.geometry.computeVertexNormals()}
 ball.visible=halo.visible=t<18.5;
 // the page: ink gathers, then a line of light prints it
 const gather=(i)=>io((t-29.7-rnd(i+50)*1.3)/1.1),pr=cl((t-31)/2.2);if(t>28.5&&t<35){for(let i=0;i<N;i++){const g=gather(i),y=4.5-9*rnd(i+7),x=(rnd(i+8)-.5)*6.2,an=rnd(i)*20+t*1.6,r=4+9*rnd(i+3);inkP[i*3]=mix(Math.cos(an)*r,x*.88,g);inkP[i*3+1]=mix(Math.sin(an)*r+2,Math.round(y*4)/4*.88-.55,g);inkP[i*3+2]=mix(6+14*rnd(i+4),.12,g)}ink.attributes.position.needsUpdate=true}
 inkO.visible=t>28.5&&t<35;inkM.opacity=io((t-28.8)/.6)*(1-io((t-32.2)/1.1));
 page.material.uniforms.r.value=pr;page.visible=t>30.9;
}
function fast(t){ // several times per frame, for real motion blur
 place(t);
 for(const s of strandMat){const h=(t-s.a)/(s.b-s.a);s.m.uniforms.h.value=Math.min(1.1,h<0?-.2:h);s.m.uniforms.t.value=t;s.m.uniforms.o.value=s.a==27.6?1-io((t-35.8)/.9):1}
 words.forEach((w,i)=>{const d=cam.position.z-w.position.z;w.material.opacity=.85*cl((17-d)/4)*cl((d-4.5)/3.5)*io((t-4.2)/.4)});
 orbits.forEach((g,i)=>{const o=io((t-8.6-i*.18)/.6);g.rotation.set(1.15+.5*Math.sin(i*2+t*.35),.5*i+t*.35,t*(.7-.35*i));g.scale.setScalar(.4+.6*out((t-8.6-i*.18)/.9));g.children.forEach(c=>c.material.opacity=o*.85);g.visible=t>8.5&&t<18});
 const rt=V(1,0,0).applyQuaternion(cam.quaternion),up=V(0,1,0).applyQuaternion(cam.quaternion),fw=V(0,0,1).applyQuaternion(cam.quaternion);
 cards.forEach((c,i)=>{const k=out((t-10-i*.55)/.6),z=io((t-13.3-i*.08)/.5);c.visible=k>0&&z<1;c.material.opacity=k*(1-z);c.position.copy(CORE).addScaledVector(rt,[-.55,.6,-.35][i]+(1-k)*(i%2?5:-5)+.08*Math.sin(t*1.3+i)).addScaledVector(up,-1.75-i*1.14+.08*Math.sin(t*1.7+i*2)-z*2).addScaledVector(fw,3.4);c.quaternion.copy(cam.quaternion);c.rotateY((i%2?-1:1)*(.16+(1-k)*.8))});
 racks.forEach(r=>{const h=t-r.at,b=r.bad?io((t-18.7)/.5)*(1-io((t-27.6)/.4)):0;for(const m of r.m){const u=m.uniforms;u.t.value=t;u.on.value=io(h/.35);u.hit.value=h>0?Math.exp(-h*2.6):0;u.bad.value=b}});floor.material.uniforms.t.value=t;
 const o=io((t-27.15)/1.05),near=io((t-23.2)/.8);blades.forEach(b=>{b.s.position.set(Math.cos(1.5)*6.6*o,Math.sin(1.5)*6.6*o,0);b.s.rotation.z=.9*o;b.l.material.opacity=(1-o)*(.45+.4*Math.sin(t*4)**2)});cogs.rotation.z=-.12*t-1.6*o;lip.material.opacity=.6+.35*Math.sin(t*4);lip.material.color.set(t>27.05?"#4FD8FF":"#F4C430").multiplyScalar(1.5);
 lock.scale.setScalar((3.2+.8*Math.sin(t*4))*near*(1-o)+.001);lock.material.color.set("#F4C430").multiplyScalar(.45);beyond.scale.setScalar(.001+22*o*(1-io((t-28.5)/1.2)));beyond.material.opacity=.9;
 gate.visible=t<29.2;tail.forEach(m=>m.visible=t<30.4);screen.material.color.setScalar(mix(0,.8,io((t-35.9)/1.1)));
 // out of the phone: the page becomes the file in the chat
 const s=io((t-35.9)/1.3),tilt=io((t-36.2)/2);page.scale.setScalar(mix(.88,.42,s));page.position.set(mix(0,-1.9,s),mix(-.55,.25,s),mix(.25,.05,s));phone.rotation.set(-.05*tilt,(.28*Math.sin((t-36)*.55))*tilt,.05*Math.sin((t-36)*.7)*tilt);phone.position.y=.25*Math.sin((t-36)*1.1)*tilt;page.rotation.y=.05*Math.sin(t*1.3)*(1-s);
}
// ---- film: average several moments, then glow, vignette and a little grain
const one=new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType,samples:4}),acc=new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType,depthBuffer:false}),SUB=8;
const addQ=new FullScreenQuad(new THREE.ShaderMaterial({transparent:true,blending:THREE.CustomBlending,blendSrc:THREE.OneFactor,blendDst:THREE.OneFactor,depthTest:false,depthWrite:false,toneMapped:false,uniforms:{m:{value:one.texture},w:{value:1/SUB}},vertexShader:"varying vec2 u;void main(){u=uv;gl_Position=vec4(position.xy,0.,1.);}",fragmentShader:"varying vec2 u;uniform sampler2D m;uniform float w;void main(){gl_FragColor=vec4(min(texture2D(m,u).rgb,vec3(12.))*w,w);}"}));
const comp=new EffectComposer(R,new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType}));comp.addPass(new TexturePass(acc.texture));comp.addPass(new UnrealBloomPass(new THREE.Vector2(W,H),.34,.6,1.0));
const grade=new ShaderPass({uniforms:{tDiffuse:{value:null},t:{value:0},k:{value:1}},vertexShader:"varying vec2 u;void main(){u=uv;gl_Position=vec4(position.xy,0.,1.);}",fragmentShader:"varying vec2 u;uniform sampler2D tDiffuse;uniform float t,k;void main(){vec2 d=u-.5;float r=dot(d,d);vec3 c=vec3(texture2D(tDiffuse,u+d*r*.012).r,texture2D(tDiffuse,u).g,texture2D(tDiffuse,u-d*r*.012).b);c*=1.-.85*r;float n=fract(sin(dot(u*vec2(1080.,1920.)+t*61.,vec2(12.9898,78.233)))*43758.5453)-.5;c+=n*.005;gl_FragColor=vec4(max(c,0.)*k,1.);}"});comp.addPass(grade);comp.addPass(new OutputPass());
return t=>{
 if(t>END+.6){R.setRenderTarget(null);R.setClearColor("#0D1726",1);R.clear();return}
 slow(t);R.setRenderTarget(acc);R.setClearColor(0,0);R.clear();const auto=R.autoClear;
 for(let i=0;i<SUB;i++){fast(Math.max(0,t+(i/SUB-.5)*.55/30));R.autoClear=true;R.setRenderTarget(one);R.render(scene,cam);R.autoClear=false;R.setRenderTarget(acc);addQ.render(R)}
 R.autoClear=auto;R.setRenderTarget(null);grade.uniforms.t.value=t%7;grade.uniforms.k.value=1-io((t-END+.35)/.5);comp.render();
}}
