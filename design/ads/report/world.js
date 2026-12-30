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
const scene=new THREE.Scene(),NIGHT=C("#050c18");scene.background=NIGHT;scene.fog=new THREE.FogExp2(NIGHT,.012);
const cam=new THREE.PerspectiveCamera(50,W/H,.1,400);cam.setViewOffset(W,H,0,-110,W,H);
// a small studio of soft lights, for reflections
{const s=new THREE.Scene();s.background=C("#040a14");const box=(c,i,x,y,z,a,b)=>{const m=new THREE.Mesh(new THREE.PlaneGeometry(a,b),new THREE.MeshBasicMaterial({color:C(c).multiplyScalar(i),side:2}));m.position.set(x,y,z);m.lookAt(0,0,0);s.add(m)};
 box("#bfefff",4.5,0,9,2,9,3);box("#4FD8FF",7,-9,1,3,2,11);box("#2a7fd0",5,9,-1,-2,3,10);box("#ffffff",6,4,5,8,2,2);box("#F4C430",3,5,-7,4,5,1);box("#123c63",1.2,0,-11,0,26,26);box("#1b4f78",.9,-6,3,-11,18,18);box("#17456b",.9,12,-3,3,14,16);box("#4FD8FF",3,0,-2,-9,14,1.2);
 const p=new THREE.PMREMGenerator(R);scene.environment=p.fromScene(s,.02).texture}
const amp=(t,k="all")=>{if(!env)return .35+.35*Math.abs(Math.sin(t*9)*Math.sin(t*3.7));const a=env[k],x=t*60,i=Math.floor(x);return i<0||i+1>=a.length?0:mix(a[i],a[i+1],x-i)};
const glow=(c,i=1,o=1)=>new THREE.MeshBasicMaterial({color:C(c).multiplyScalar(i),transparent:true,opacity:o,blending:ADD,depthWrite:false});
const dotTex=(()=>{const c=document.createElement("canvas");c.width=c.height=64;const g=c.getContext("2d"),r=g.createRadialGradient(32,32,0,32,32,32);r.addColorStop(0,"#fff");r.addColorStop(.25,"rgba(255,255,255,.55)");r.addColorStop(1,"rgba(255,255,255,0)");g.fillStyle=r;g.fillRect(0,0,64,64);return new THREE.CanvasTexture(c)})();
const paint=(w,h,f)=>{const c=document.createElement("canvas");c.width=w;c.height=h;f(c.getContext("2d"),w,h);const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;t.anisotropy=8;return t};




// ---- time
const SAY=8.4, GO=11.2, LASTGO=17.0, PRESS=19.2, RISE=19.5, BARS=21.5, FOLD=25.0, FLY=26.6, LAND=30.3;
const key=new THREE.DirectionalLight("#dcefff",2.0);key.position.set(6,16,14);scene.add(key);const back=new THREE.PointLight("#4FD8FF",420,70,1.5);back.position.set(-8,16,-34);scene.add(back);const warm=new THREE.PointLight("#ffcf7a",80,60,1.6);warm.position.set(12,3,-16);scene.add(warm);const rl=new THREE.PointLight("#8fe4ff",0,34,1.5);rl.position.set(0,4,1.5);scene.add(rl);
const floor=new THREE.Mesh(new THREE.PlaneGeometry(400,400),new THREE.ShaderMaterial({transparent:true,depthWrite:false,uniforms:{f:{value:new THREE.Vector3(0,0,-24)},o:{value:.4},w:{value:0},wo:{value:0}},vertexShader:"varying vec3 w0;void main(){vec4 q=modelMatrix*vec4(position,1.);w0=q.xyz;gl_Position=projectionMatrix*viewMatrix*q;}",fragmentShader:"varying vec3 w0;uniform vec3 f;uniform float o,w,wo;void main(){vec2 g=abs(fract(w0.xz/4.)-.5);vec2 a=fwidth(w0.xz/4.);float l=max(smoothstep(.5-a.x*1.4,.5,g.x),smoothstep(.5-a.y*1.4,.5,g.y));float d=length(w0.xz-f.xz);float ring=exp(-pow((d-w)*.8,2.))*wo;float fade=exp(-length(w0.xz-cameraPosition.xz)*.022);gl_FragColor=vec4(vec3(.05,.34,.6)*l*.34*fade+vec3(.31,.85,1.)*(exp(-d*.2)*(.09+.7*l)*o+ring*(.25+l))+vec3(.004,.010,.02),.95);}"}));floor.rotation.x=-Math.PI/2;floor.position.y=-.02;scene.add(floor);
{const n=4200,p=new Float32Array(n*3),c=new Float32Array(n*3);for(let i=0;i<n;i++){p.set([(rnd(i)-.5)*70,.3+30*rnd(i+4e3)**1.4,-50+165*rnd(i+9e3)],i*3);const k=.15+.8*rnd(i+3e4)**3;c.set([.45*k,.8*k,k],i*3)}const g=new THREE.BufferGeometry();g.setAttribute("position",new THREE.BufferAttribute(p,3));g.setAttribute("color",new THREE.BufferAttribute(c,3));scene.add(new THREE.Points(g,new THREE.PointsMaterial({size:.1,map:dotTex,vertexColors:true,transparent:true,blending:ADD,depthWrite:false})))}

// ---- the paper storm: lists, tables, charts, notes
const sheetTex=k=>paint(300,420,(g,W0,H0)=>{g.fillStyle="#f3f6f8";g.fillRect(0,0,W0,H0);g.fillStyle="#26394a";g.fillRect(26,30,110+k*22,16);g.font="500 17px Vazirmatn";
 if(k==0)for(let y=0;y<14;y++){g.fillStyle="#8296a6";g.fillRect(26,74+y*23,70+rnd(y)*60,7);g.fillStyle="#26394a";g.textAlign="right";g.fillText((rnd(y+9)*9000).toFixed(0),272,84+y*23)}
 if(k==1){g.strokeStyle="#9db0be";for(let y=0;y<13;y++)for(let x=0;x<4;x++){g.strokeRect(26+x*62,72+y*24,62,24);g.fillStyle=y?"#3c5263":"#1d6c93";g.textAlign="center";g.fillText((rnd(x+y*5+3)*900).toFixed(0),57+x*62,90+y*24)}}
 if(k==2){for(let x=0;x<8;x++){const h=40+rnd(x+5)*130;g.fillStyle=x%3?"#4a90b0":"#c65b4e";g.fillRect(32+x*30,250-h,20,h)}for(let y=0;y<6;y++){g.fillStyle="#9aabb8";g.fillRect(26,280+y*20,240-rnd(y+30)*90,7)}}
 if(k==3)for(let y=0;y<15;y++){g.fillStyle="#8fa1af";g.fillRect(26,72+y*21,250-rnd(y+50)*120,7)}});
const NS=1100,per=NS/4,bent=new THREE.PlaneGeometry(1.5,2.1,5,6);{const p=bent.attributes.position;for(let i=0;i<p.count;i++)p.setZ(i,.16*Math.sin(p.getX(i)*1.7+p.getY(i)*.9)+.05*p.getY(i)**2);bent.computeVertexNormals()}

const sh=[0,1,2,3].map(k=>{const m=new THREE.InstancedMesh(bent,new THREE.MeshStandardMaterial({map:sheetTex(k),color:"#8fa4b3",roughness:.75,metalness:0,side:2,envMapIntensity:.5}),per);m.frustumCulled=false;for(let i=0;i<per;i++)m.setColorAt(i,C("#fff"));scene.add(m);return m});
const TC=V(0,0,-24),RC=V(0,4,0),STK=V(0,.1,8);
const S=Array.from({length:NS},(_,i)=>({r:2.6+11.5*Math.sqrt(rnd(i)),h:21*rnd(i+2e3),a:rnd(i+4e3)*6.283,v:.75+.5*rnd(i+6e3),sp:.5+2.2*rnd(i+8e3),ax:V(rnd(i+1e4)-.5,rnd(i+2e4)-.5,rnd(i+3e4)-.5).normalize(),go:GO+(LASTGO-GO)*Math.pow(rnd(i+5e3),.92)}));
{const o=[...S.keys()].sort((a,b)=>S[a].go-S[b].go);o.forEach((k,n)=>S[k].n=n)}
const wind=t=>{const k=io((t-1.6)/3);return 0.25*t+k*Math.max(0,t-1.6)*.95-.45*Math.max(0,t-SAY-.4)*io((t-SAY)/2)};
const storm=(s,t,o)=>{const g=io((t-1.8)/2.6),ph=wind(t)*s.v*(13/(s.r+4)),a=s.a+ph,h=(s.h+(t*(-.9*(1-g)+1.5*g)*s.v)%21+42)%21,r=s.r*mix(1.25,.45+.05*h,g);return o.set(TC.x+Math.cos(a)*r,h+.3,TC.z+Math.sin(a)*r)};

// ---- the ring that puts it in order
const ring=new THREE.Group();ring.position.copy(RC);scene.add(ring);const steel=new THREE.MeshStandardMaterial({color:"#7d92a2",metalness:1,roughness:.26}),brass=new THREE.MeshStandardMaterial({color:"#b08d4a",metalness:1,roughness:.27});
const rings=[[4.7,.2,steel],[5.35,.09,brass],[4.42,.05,glow("#4FD8FF",1.0)]].map(([r,w,m])=>{const o=new THREE.Mesh(new THREE.TorusGeometry(r,w,18,180),m);ring.add(o);return o});const teeth=new THREE.Group();ring.add(teeth);for(let k=0;k<48;k++){const a=k/48*6.283,o=new THREE.Mesh(new THREE.BoxGeometry(k%4?.1:.18,k%4?.3:.55,.3),k%4?steel:brass);o.position.set(Math.cos(a)*5.75,Math.sin(a)*5.75,0);o.rotation.z=a-Math.PI/2;teeth.add(o)}
const veil=new THREE.Mesh(new THREE.CircleGeometry(4.45,96),new THREE.ShaderMaterial({transparent:true,side:2,blending:ADD,depthWrite:false,uniforms:{t:{value:0},o:{value:0}},vertexShader:"varying vec2 p;void main(){p=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",fragmentShader:"varying vec2 p;uniform float t,o;void main(){float r=length(p)/4.45,a=atan(p.y,p.x);float w=.5+.5*sin(r*26.-t*7.+sin(a*3.+t)*1.4);float l=exp(-pow((p.y-3.8*sin(t*1.9))*2.2,2.));gl_FragColor=vec4(vec3(.31,.85,1.)*(.03+.10*w*r*r+.14*l+.4*smoothstep(.86,1.,r))*o,1.);}"}));ring.add(veil);

// ---- the report, a sheet that can fold itself into a plane
const PW=5,PH=7,pageT=paint(1000,1400,(g,W0,H0)=>{g.fillStyle="#eef4f7";g.fillRect(0,0,W0,H0);g.fillStyle="#0D1726";g.fillRect(0,0,W0,300);g.fillStyle="#4FD8FF";g.fillRect(0,300,W0,10);g.fillStyle="#fff";g.font="600 84px Unbounded";g.fillText("Weekly report",70,150);g.fillStyle="#9ad4ea";g.font="500 46px Vazirmatn";g.fillText("Monday, 8:00  ·  made by Alfred",72,232);
 [["1,284","orders"],["+12%","this week"],["98%","on time"]].forEach(([a,b],i)=>{const x=70+i*295;g.fillStyle="#dbe7ee";g.beginPath();g.roundRect(x,360,270,170,18);g.fill();g.fillStyle="#0e6d94";g.font="600 60px Unbounded";g.fillText(a,x+24,445);g.fillStyle="#4a6072";g.font="500 38px Vazirmatn";g.fillText(b,x+26,502)});
 g.fillStyle="#152636";g.font="700 46px Vazirmatn";g.fillText("Orders by day",70,610);g.strokeStyle="#c3d2dc";g.lineWidth=3;for(let y=0;y<4;y++){g.beginPath();g.moveTo(70,690+y*90);g.lineTo(930,690+y*90);g.stroke()}g.fillStyle="#4a6072";g.font="600 36px Vazirmatn";g.textAlign="center";["Mon","Tue","Wed","Thu","Fri","Sat","Sun"].forEach((d,i)=>g.fillText(d,132+i*123,1010));g.textAlign="left";
 g.fillStyle="#152636";g.font="700 46px Vazirmatn";g.fillText("What changed",70,1110);g.fillStyle="#3b5263";g.font="500 40px Vazirmatn";["Friday was the best day of the week.","Returns went down for the third week.","Two late deliveries, both explained."].forEach((l,i)=>{g.fillStyle="#1f9cc7";g.fillRect(72,1152+i*66,14,14);g.fillStyle="#3b5263";g.fillText(l,108,1170+i*66)})});
const gx=40,gy=56,pg=new THREE.PlaneGeometry(PW,PH,gx,gy),pb=(()=>{const id=[];for(let y=0;y<gy;y++)for(let x=0;x<gx;x++){const a=x+(gx+1)*y,b=x+(gx+1)*(y+1),c=b+1,d=a+1;x<gx/2?id.push(a,b,d,b,c,d):id.push(a,b,c,a,c,d)}pg.setIndex(id);return pg.attributes.position.array.slice()})(),page=new THREE.Mesh(pg,new THREE.MeshStandardMaterial({map:pageT,color:"#93a3ae",roughness:.6,side:2,envMapIntensity:.45,emissive:"#8fdcff",emissiveMap:pageT,emissiveIntensity:0}));const rep=new THREE.Group();rep.add(page);scene.add(rep);
page.material.onBeforeCompile=x=>{x.fragmentShader=x.fragmentShader.replace("#include <map_fragment>","#include <map_fragment>\nif(!gl_FrontFacing)diffuseColor.rgb=diffuse*vec3(.86,.93,.97);").replace("#include <emissivemap_fragment>","#include <emissivemap_fragment>\nif(!gl_FrontFacing)totalEmissiveRadiance=emissive*vec3(.72,.86,.95);")};
const foldTo=k=>{const p=pg.attributes.position,f1=io(k/.5)*Math.PI*.985,f2=io((k-.42)/.58)*1.38,HW=PW/2,TOP=PH/2,kx=.55,ax=V(1,-1,0).normalize(),v=V(0,0,0),o=V(0,TOP,0);
 for(let i=0;i<p.count;i++){let x=pb[i*3],y=pb[i*3+1];const s=x<0?-1:1;x=Math.abs(x);v.set(x,y,0);if(x+y>TOP&&f1>0){v.sub(o).applyAxisAngle(ax,-f1).add(o);v.z+=.015*Math.sin(f1/2)}
  let X=v.x,Z=v.z;if(f2>0){const c=Math.cos(f2),n=Math.sin(f2);if(X<kx){Z=Z-(kx-X)*n;X=X*c}else X=kx*c+(X-kx)}p.setXYZ(i,X*s,v.y,Z)}p.needsUpdate=true;pg.computeVertexNormals()};
const bars=[.52,.66,.6,.78,1,.7,.44].map((h,i)=>{const m=new THREE.Mesh(new RoundedBoxGeometry(.4,.4,1,3,.05),new THREE.MeshStandardMaterial({color:i==4?"#7FEBBE":"#4FD8FF",metalness:.25,roughness:.25,emissive:i==4?"#2f9c74":"#1787ad",emissiveIntensity:.55}));m.position.set((132+i*123)/1000*PW-PW/2,PH/2-(935)/1400*PH+.28,0);rep.add(m);return{m,h}});
const pill=(a,c)=>{const tx=paint(420,160,(g,W0,H0)=>{g.beginPath();g.moveTo(4,4);g.lineTo(W0-30,4);g.lineTo(W0-4,30);g.lineTo(W0-4,H0-4);g.lineTo(30,H0-4);g.lineTo(4,H0-30);g.closePath();g.fillStyle="rgba(8,24,40,.95)";g.fill();g.strokeStyle=c;g.lineWidth=6;g.stroke();g.fillStyle="#fff";g.font="600 64px Unbounded";g.textAlign="center";g.fillText(a,W0/2,104)}),m=new THREE.Mesh(new THREE.PlaneGeometry(1.36,.52),new THREE.MeshBasicMaterial({map:tx,transparent:true,depthTest:false,fog:false}));m.renderOrder=8;scene.add(m);return m};
const pills=[pill("PDF","#4FD8FF"),pill("Word","#4FD8FF"),pill("Excel","#4FD8FF")];
const beam=new THREE.Mesh(new THREE.CylinderGeometry(2.1,2.6,16,64,1,true),new THREE.ShaderMaterial({transparent:true,side:2,blending:ADD,depthWrite:false,uniforms:{o:{value:0}},vertexShader:"varying vec2 u;varying vec3 n,v;void main(){u=uv;vec4 m=modelViewMatrix*vec4(position,1.);n=normalize(normalMatrix*normal);v=normalize(-m.xyz);gl_Position=projectionMatrix*m;}",fragmentShader:"varying vec2 u;varying vec3 n,v;uniform float o;void main(){gl_FragColor=vec4(vec3(.31,.85,1.)*pow(1.-u.y,2.)*pow(abs(dot(n,v)),1.5)*o,1.);}"}));beam.position.set(0,8,8);scene.add(beam);

// ---- the phone, far away
const PH0=V(0,5.2,96),phone=new THREE.Group();phone.position.copy(PH0);phone.rotation.y=Math.PI;scene.add(phone);phone.add(new THREE.Mesh(new RoundedBoxGeometry(5.3,10.9,.5,8,.24),new THREE.MeshStandardMaterial({color:"#a9c2d1",metalness:1,roughness:.2})));
const scr=new THREE.Mesh(new THREE.PlaneGeometry(5,10.6),new THREE.MeshBasicMaterial({map:paint(750,1590,(g,W0,H0)=>{const k=g.createLinearGradient(0,0,0,H0);k.addColorStop(0,"#122a42");k.addColorStop(1,"#070f1c");g.fillStyle=k;g.fillRect(0,0,W0,H0);g.fillStyle="#E3F5FF";g.textAlign="center";g.font="600 150px Unbounded";g.fillText("8:00",W0/2,330);g.font="500 50px Vazirmatn";g.fillStyle="#8FCBE4";g.fillText("Monday",W0/2,410)})}));scr.position.z=.27;phone.add(scr);const pl=new THREE.PointLight("#8fe0ff",260,40,1.5);pl.position.set(5,10,86);scene.add(pl);
const note=d=>{const tx=paint(690,190,(g,W0,H0)=>{g.fillStyle="#1b3a55";g.beginPath();g.roundRect(0,0,W0,H0,34);g.fill();g.fillStyle="#eef4f7";g.beginPath();g.roundRect(34,36,86,118,10);g.fill();g.fillStyle="#1f9cc7";g.fillRect(34,60,86,14);for(let i=0;i<3;i++)g.fillRect(50+i*20,128-i*14,12,14+i*14);g.fillStyle="#fff";g.font="700 48px Vazirmatn";g.fillText("Weekly report.pdf",154,86);g.fillStyle="#9ad4ea";g.font="500 40px Vazirmatn";g.fillText(d,154,144)}),m=new THREE.Mesh(new THREE.PlaneGeometry(4.6,1.267),new THREE.MeshBasicMaterial({map:tx,transparent:true}));phone.add(m);return m};
const AT=[LAND,32.0,32.7,33.4],notes=["Mon 4 Jan, 8:00","Mon 11 Jan, 8:00","Mon 18 Jan, 8:00","Mon 25 Jan, 8:00"].map(note);
const more=[1,2,3].map(()=>{const m=new THREE.Mesh(pg,page.material);scene.add(m);return m});
const wash=new THREE.Mesh(new THREE.RingGeometry(.9,1,90),glow("#4FD8FF",1.4));wash.position.set(0,5.2,95.6);wash.rotation.y=Math.PI;scene.add(wash);

// ---- the flight
const flight=new THREE.CatmullRomCurve3([V(0,3.9,9),V(1.2,4.6,14),V(4.6,6,23),V(2.5,8.4,40),V(-3.2,7,62),V(-.6,5.6,82),V(0,5.2,95.4)]);
const gates=[.2,.31,.42,.53,.64,.75,.86].map((u,i)=>{const m=new THREE.Mesh(new THREE.TorusGeometry(4.6,.05,10,120),glow("#4FD8FF",1.2)),d=flight.getTangent(u);m.position.copy(flight.getPoint(u));m.lookAt(m.position.clone().add(d));scene.add(m);return{m,u}});
const fu=t=>{const u=cl((t-FLY)/(LAND-FLY));return u*u*(1.7-.7*u)};
const K=[[0,0,3,-5,0,6.6,-24],[3.6,2,2.6,-9.5,0,7,-24],[5.4,4,5,-19.5,-3,8,-28],[7.8,-3.4,8,-21,3,7,-30],[9.4,-.4,4.2,-9,0,5.4,-24],[11.0,1.2,4.4,11.5,0,4.2,-3],[14.6,7.2,6,16.5,0,3.6,1.5],[18.2,5,5,20,0,3,5.5],[20.2,.6,4.4,21,0,4,9],[23.4,-3,5.6,23.4,.25,3.7,9],[25.2,0,4.4,21.4,0,4.0,9],[26.7,0,4.3,22,0,4.1,9.4],[27.7,.4,4.8,24.5,3.6,6.6,31],[29.2,-.6,6.4,54,-1.4,6.2,72],[30.8,0,6.0,77.4,0,6.2,96],[36.4,1,6.0,78.6,0,6.2,96]];
const tan=(i,c)=>{if(i<1||i>=K.length-1)return 0;const a=(K[i][c]-K[i-1][c])/(K[i][0]-K[i-1][0]),b=(K[i+1][c]-K[i][c])/(K[i+1][0]-K[i][0]);return a*b<=0?0:2*a*b/(a+b)};
const at=(t,c)=>{let i=0;while(i<K.length-2&&t>=K[i+1][0])i++;const d=K[i+1][0]-K[i][0],u=cl((t-K[i][0])/d),a=K[i][c],b=K[i+1][c],u2=u*u,u3=u2*u;return a*(2*u3-3*u2+1)+b*(3*u2-2*u3)+d*(tan(i,c)*(u3-2*u2+u)+tan(i+1,c)*(u3-u2))};



const X0=V(0,0,0),P1=V(0,0,0),P2=V(0,0,0),Q0=new THREE.Quaternion(),Q1=new THREE.Quaternion(),QF=new THREE.Quaternion().setFromEuler(new THREE.Euler(-Math.PI/2,0,0)),QR=new THREE.Quaternion(),SC=V(1,1,1),MM=new THREE.Matrix4(),cc=new THREE.Color(),lookQ=new THREE.Matrix4();
const place=t=>{const v=[1,2,3,4,5,6].map(c=>at(t,c)),h=Math.exp(-Math.abs(t-LAND)*7)*.06+(t>PRESS+.25?.08*Math.exp(-(t-PRESS-.25)*6):0),g=.05*io((t-3)/2)*(1-io((t-9)/1.5));cam.position.set(v[0]+(h+g)*Math.sin(t*61)+g*2*Math.sin(t*2.3),v[1]+(h+g)*Math.sin(t*47),v[2]);cam.up.set(.16*Math.sin(t*1.1)*io((t-3)/2)*(1-io((t-8.6)/1.4)),1,0);
 P1.set(v[3],v[4],v[5]);const k=io((t-26.5)/.5)*(1-io((t-29)/1.1));if(k>0){flight.getPoint(Math.min(1,fu(t)+.01),P2);P1.lerp(P2,k*.8)}const k2=io((t-27.05)/.9)*(1-io((t-29.35)/1.1));if(k2>0){const u=fu(t),d=flight.getTangent(u);flight.getPoint(u,P2);cam.position.lerp(V(P2.x-d.x*8+.9,P2.y-d.y*8+2.4,P2.z-d.z*8),k2);P1.lerp(P2.addScaledVector(d,5),k2)}cam.lookAt(P1);cam.updateProjectionMatrix()};
let folded=-1;const DV=V(0,0,0),clear=(p,k=1)=>{DV.copy(p).sub(cam.position);const d=DV.length()||1;p.addScaledVector(DV,k*7.5*Math.exp(-d/5)/d);if(p.y<.2)p.y=.2};
function slow(t){scene.environmentIntensity=.8;const on=io((t-9.2)/1.2)*(1-io((t-26.5)/1.5));veil.material.uniforms.o.value=on*(1-io((t-18.6)/1));veil.material.uniforms.t.value=t;rl.intensity=46*on*(1-.7*io((t-18.8)/.8));rings[2].material.opacity=.12+.88*on;back.intensity=mix(420,160,io((t-10)/2));
 const u=floor.material.uniforms;if(t<10){u.f.value.set(0,0,-24);u.o.value=.5}else if(t<28){u.f.value.set(0,0,8);u.o.value=.6*io((t-11.5)/1.5);u.w.value=Math.max(0,t-PRESS-.25)*16;u.wo.value=t>PRESS+.25?Math.exp(-(t-PRESS-.25)*1.8):0}else{u.f.value.set(0,0,95);u.o.value=.6;u.w.value=Math.max(0,t-LAND)*14;u.wo.value=t>LAND?.7*Math.exp(-(t-LAND)*1.8):0}
 beam.material.uniforms.o.value=.55*io((t-PRESS)/.25)*(1-io((t-20.4)/.9));beam.visible=t>PRESS&&t<21.4;
 const f=cl((t-FOLD)/(FLY-FOLD-.1));page.material.emissiveIntensity=.34*io((f-.25)/.6);if(f!==folded){foldTo(f);folded=f}}
function fast(t){place(t);rings[1].rotation.z=t*.3;teeth.rotation.z=-t*(.15+.5*io((t-10)/1.5));
 const pr=io((t-PRESS)/.32);
 for(let i=0;i<NS;i++){const s=S[i],k=i%4,j=(i-k)/4,m=sh[k];let sc=1,b=0;const spin=t*s.sp*mix(.5,1.2,io((t-2)/3));
  if(t<s.go){storm(s,t,X0);clear(X0);Q0.setFromAxisAngle(s.ax,s.a+spin)}
  else{storm(s,s.go,P1);const a=cl((t-s.go)/1.25),e=(t-s.go-1.25)/.8;Q1.setFromAxisAngle(s.ax,s.a+s.go*s.sp*1.2);QR.setFromEuler(new THREE.Euler(.1,0,(rnd(i+7e3)-.5)*.5));
   if(e<=0){const u=a*a*(1.6-.6*a);const c=(1-u);P2.set(RC.x+(rnd(i+1e3)-.5)*3.6,RC.y+(rnd(i+3e3)-.5)*3.6,0);X0.copy(P1).multiplyScalar(c*c).addScaledVector(V(P2.x*1.5,P2.y+3,-13),2*c*u).addScaledVector(P2,u*u);clear(X0,1-u);Q0.copy(Q1).slerp(QR,io((a-.3)/.7))}
   else{const u=cl(e),c=1-u;P2.set(RC.x+(rnd(i+1e3)-.5)*3.6,RC.y+(rnd(i+3e3)-.5)*3.6,0);const y=STK.y+s.n*.0021;X0.copy(P2).multiplyScalar(c*c).addScaledVector(V(P2.x*.4,5.4,6.4),2*c*u).addScaledVector(V(STK.x,y,STK.z),u*u);Q0.copy(QR).slerp(QF,io(u));sc=mix(1,1.9,io(u));b=1;X0.y=mix(X0.y,STK.y,pr)}}
  if(t>PRESS+.3)sc=.0001;SC.set(sc,sc,sc*(b?mix(1,.12,cl((t-s.go-1.25)/.8)):1));MM.compose(X0,Q0,SC);m.setMatrixAt(j,MM);cc.setRGB(1+.05*b,1+.28*b,1+.38*b).multiplyScalar(b?mix(1.1,.72,cl((t-s.go-1.5)/1)):1);m.setColorAt(j,cc)}
 for(const m of sh){m.visible=t<PRESS+.4;m.instanceMatrix.needsUpdate=m.instanceColor.needsUpdate=true}
 // the report rises, shows itself, folds and leaves
 const r=out((t-RISE)/1.1);rep.visible=t>RISE&&t<LAND+.02;const tilt=io((t-21.1)/1)*(1-io((t-24.4)/.7));
 if(t<FLY){rep.position.set(0,mix(.4,4,r)+.08*Math.sin(t*1.5),9);rep.rotation.set(mix(-Math.PI/2,0,r)-.86*tilt,(1-r)*3.1+.22*Math.sin(t*.8)*(1-io((t-24.6)/.5)),.12*tilt);const p=io((t-FOLD)/1.5);rep.scale.setScalar(mix(.6,1,r)*mix(1,.62,p));if(p>0){Q0.setFromEuler(rep.rotation);Q1.setFromEuler(new THREE.Euler(Math.PI/2-.2,0,0));rep.quaternion.copy(Q0.slerp(Q1,io((t-25.7)/.85)))}}
 else{const u=fu(t);flight.getPoint(u,rep.position);const d=flight.getTangent(u),bank=-flight.getTangent(Math.min(1,u+.04)).x*1.6+d.x*1.2;aim(rep,d,bank+.12*Math.sin(t*5));rep.scale.setScalar(.62*mix(1,.35,io((u-.86)/.14)))}
 bars.forEach(({m,h},i)=>{const g=spring((t-BARS-i*.09)/.75)*(1-io((t-24.3-i*.03)/.4));m.visible=g>.01;m.scale.z=Math.max(.01,2.3*h*g);m.position.z=1.15*h*g});
 const rt=V(1,0,0).applyQuaternion(cam.quaternion),up=V(0,1,0).applyQuaternion(cam.quaternion);pills.forEach((m,i)=>{const k=out((t-22.3-i*.22)/.5)*(1-io((t-24.4-i*.06)/.3));m.visible=k>.01;m.material.opacity=k;m.position.set(0,4,11.8).addScaledVector(rt,(i-1)*1.5).addScaledVector(up,-2.75-(1-k)*.8);m.quaternion.copy(cam.quaternion)});
 {const u=fu(t),e=io((t-26.9)/.5)*(1-io((t-30)/.4));gates.forEach(({m,u:g})=>{m.visible=e>0;const p=u>g?Math.exp(-(u-g)*16):0;m.material.opacity=e*(.32+.68*p);m.scale.setScalar(1+.35*(1-p)*(u>g?1:0))})}
 more.forEach((m,i)=>{const a=AT[i+1],u=cl((t-a+1.05)/1.05);m.visible=t>a-1.05&&t<a;const sx=i%2?-1:1,c=1-u,e=u*u*(1.6-.6*u),q=1-e;P1.set(sx*7,9-i,78);P2.set(sx*4.5,8.5,90);m.position.set(0,0,0).addScaledVector(P1,q*q).addScaledVector(P2,2*q*e).addScaledVector(V(0,5.2,95.4),e*e);const d=V(0,0,0).addScaledVector(P2.clone().sub(P1),q).addScaledVector(V(0,5.2,95.4).sub(P2),e).normalize();aim(m,d,-sx*.6*c);m.scale.setScalar(.5*mix(1,.4,io((u-.7)/.3)))});
 notes.forEach((m,i)=>{const n=AT.filter(a=>t>a).length,g=out((t-AT[i])/.45);m.visible=t>AT[i];let y=1.15;for(let k=i+1;k<4;k++)y-=1.42*io((t-AT[k])/.35);m.position.set(0,y-.0,.3+.6*(1-g));m.scale.setScalar(mix(.4,1,g));m.material.opacity=g});
 const la=AT.filter(a=>t>a).pop();wash.visible=la!==undefined&&t<la+.7;if(wash.visible){const g=(t-la)/.7;wash.scale.setScalar(.5+6*out(g));wash.material.opacity=(1-g)*.8}}
function aim(o,d,roll){const y=d.clone().normalize(),x=V(0,1,0).cross(y).normalize(),z=x.clone().cross(y);lookQ.makeBasis(x,y,z);o.quaternion.setFromRotationMatrix(lookQ);o.rotateY(roll)}
const spring=x=>x<=0?0:1-Math.exp(-6*x)*Math.cos(9*x);
// ---- film: average several moments, then glow, vignette and a little grain
const one=new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType,samples:4}),acc=new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType,depthBuffer:false}),SUB=8;
const addQ=new FullScreenQuad(new THREE.ShaderMaterial({transparent:true,blending:THREE.CustomBlending,blendSrc:THREE.OneFactor,blendDst:THREE.OneFactor,depthTest:false,depthWrite:false,toneMapped:false,uniforms:{m:{value:one.texture},w:{value:1/SUB}},vertexShader:"varying vec2 u;void main(){u=uv;gl_Position=vec4(position.xy,0.,1.);}",fragmentShader:"varying vec2 u;uniform sampler2D m;uniform float w;void main(){gl_FragColor=vec4(min(texture2D(m,u).rgb,vec3(12.))*w,w);}"}));
const comp=new EffectComposer(R,new THREE.WebGLRenderTarget(W,H,{type:THREE.HalfFloatType}));comp.addPass(new TexturePass(acc.texture));comp.addPass(new UnrealBloomPass(new THREE.Vector2(W,H),.34,.6,1.0));
const grade=new ShaderPass({uniforms:{tDiffuse:{value:null},t:{value:0},k:{value:1}},vertexShader:"varying vec2 u;void main(){u=uv;gl_Position=vec4(position.xy,0.,1.);}",fragmentShader:"varying vec2 u;uniform sampler2D tDiffuse;uniform float t,k;void main(){vec2 d=u-.5;float r=dot(d,d);vec3 c=vec3(texture2D(tDiffuse,u+d*r*.012).r,texture2D(tDiffuse,u).g,texture2D(tDiffuse,u-d*r*.012).b);c*=1.-.85*r;float n=fract(sin(dot(u*vec2(1080.,1920.)+t*61.,vec2(12.9898,78.233)))*43758.5453)-.5;c+=n*.005;gl_FragColor=vec4(max(c,0.)*k,1.);}"});comp.addPass(grade);comp.addPass(new OutputPass());
return t=>{
 if(t>END+.6){R.setRenderTarget(null);R.setClearColor("#0D1726",1);R.clear();return}
 slow(t);R.setRenderTarget(acc);R.setClearColor(0,0);R.clear();const auto=R.autoClear;
 for(let i=0;i<SUB;i++){fast(Math.max(0,t+(i/SUB-.5)*.55/30));R.autoClear=true;R.setRenderTarget(one);R.render(scene,cam);R.autoClear=false;R.setRenderTarget(acc);addQ.render(R)}
 R.autoClear=auto;R.setRenderTarget(null);grade.uniforms.t.value=t%7;grade.uniforms.k.value=(1-io((t-END+.35)/.5));comp.render();
}}
