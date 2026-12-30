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
const scene=new THREE.Scene(),NIGHT=C("#050c18");scene.background=NIGHT;scene.fog=new THREE.FogExp2(NIGHT,.004);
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
const SAY=9.0, CATCH=10.9, ALL=13.0, DIAL=16.4, DAY0=20.0, DAY1=25.2, RING=25.4, DONE=30.2, GO=30.7;
const hour=t=>mix(23.667,42,io((t-DAY0)/(DAY1-DAY0)));
const CEN=V(0,15.5,-34),RAD=10.6;

// ---- the sky, from night through a day to evening
const pal=[[23.6,"#040a16","#0a1a30","#12304a"],[28.5,"#050d1c","#12294a","#28506e"],[30.3,"#0b2340","#40567c","#d79a86"],[32.5,"#0f3a60","#2f7099","#9cc6d6"],[37,"#103c62","#3a7ca3","#a8cdd9"],[40.5,"#0b2746","#4a5580","#d99a78"],[42,"#071428","#2a2f56","#a8646a"]].map(p=>[p[0],C(p[1]),C(p[2]),C(p[3])]);
const sky=h=>{let i=0;while(i<pal.length-2&&h>=pal[i+1][0])i++;const k=cl((h-pal[i][0])/(pal[i+1][0]-pal[i][0]));return[1,2,3].map(c=>pal[i][c].clone().lerp(pal[i+1][c],k))};
const noise="float hs(vec2 p){return fract(sin(dot(p,vec2(127.1,311.7)))*43758.5453);}float ns(vec2 p){vec2 i=floor(p),f=fract(p);f=f*f*(3.-2.*f);return mix(mix(hs(i),hs(i+vec2(1,0)),f.x),mix(hs(i+vec2(0,1)),hs(i+vec2(1,1)),f.x),f.y);}float fb(vec2 p){return .5*ns(p)+.25*ns(p*2.1)+.125*ns(p*4.3)+.06*ns(p*8.7);}";
const dome=new THREE.Mesh(new THREE.SphereGeometry(300,48,32),new THREE.ShaderMaterial({side:1,depthWrite:false,fog:false,uniforms:{a:{value:C("#000")},b:{value:C("#000")},c:{value:C("#000")},t:{value:0},st:{value:1}},vertexShader:"varying vec3 d;void main(){d=normalize(position);gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",fragmentShader:noise+"varying vec3 d;uniform vec3 a,b,c;uniform float t,st;void main(){float y=abs(d.y);vec3 k=mix(c,b,smoothstep(0.,.16,y));k=mix(k,a,smoothstep(.1,.55,y));float n=fb(vec2(atan(d.x,-d.z)*5.+t*.02,y*16.));k+=c*.22*smoothstep(.42,.75,n)*smoothstep(.45,.04,y);vec2 g=vec2(atan(d.x,-d.z)*70.,y*110.);float s=step(.985,hs(floor(g)))*smoothstep(.42,.05,length(fract(g)-.5));k+=vec3(.75,.9,1.)*s*st*(.45+.55*sin(t*2.+hs(floor(g))*40.))*smoothstep(.05,.3,y);gl_FragColor=vec4(k,1.);}"}));scene.add(dome);scene.background=null;
const ridges=[[-120,16,"#0a1a2b",3],[-92,10,"#071321",9]].map(([z,h,c,sd])=>{const sh=new THREE.Shape();sh.moveTo(-170,-1);for(let x=-170;x<=170;x+=3)sh.lineTo(x,h*(.25+.5*Math.abs(Math.sin(x*.031+sd))+.3*Math.abs(Math.sin(x*.083+sd*2))+.08*rnd(x+sd*99)));sh.lineTo(170,-1);const m=[1,-1].map(q=>{const o=new THREE.Mesh(new THREE.ShapeGeometry(sh),new THREE.MeshBasicMaterial({color:c,side:2,fog:false}));o.position.z=z;o.scale.y=q;o.renderOrder=1;scene.add(o);return o});return{m,c:C(c),k:z<-100?.42:.24}});
const water=new THREE.Mesh(new THREE.PlaneGeometry(600,600),new THREE.ShaderMaterial({transparent:true,depthWrite:false,uniforms:{t:{value:0},b:{value:C("#000")},c:{value:C("#000")},r:{value:[V(0,0,99),V(0,0,99),V(0,0,99)]}},vertexShader:"varying vec3 w;void main(){vec4 q=modelMatrix*vec4(position,1.);w=q.xyz;gl_Position=projectionMatrix*viewMatrix*q;}",fragmentShader:noise+"varying vec3 w;uniform float t;uniform vec3 b,c;uniform vec3 r[3];void main(){vec3 v=cameraPosition-w;float d=length(v);float f=pow(1.-clamp(v.y/d,0.,1.),3.);float n=fb(vec2(w.x*.35,w.z*1.1+t*.35))+.5*ns(vec2(w.x*1.4-t*.3,w.z*4.));float sp=smoothstep(.72,1.05,n)*exp(-d*.02);vec3 k=mix(b*.35,c*.42,f)*.55+c*sp*.22;float rg=0.;for(int i=0;i<3;i++){float q=length(w.xz-r[i].xy),a=r[i].z;if(a>0.&&a<3.){rg+=sin((q-a*3.2)*5.)*exp(-pow((q-a*3.2)*.9,2.))*(1.-a/3.);}}k+=vec3(.45,.85,1.)*max(rg,0.)*.7;gl_FragColor=vec4(k,mix(.62,.80,f)+.15*sp);}"}));water.rotation.x=-Math.PI/2;water.renderOrder=4;scene.add(water);

// ---- lanterns, each one a thought
const shape=[];for(let y=-1.1;y<=1.02;y+=.125)for(let x=-1.02;x<=1.02;x+=.125){const q=Math.hypot(x,y);if((y>.06&&q<1.02&&q>.52)||(y<-.12&&Math.abs(x)<1.02&&Math.abs(x)>.52))shape.push([x*8.4,y*8.4])}
const HERO=[["Call Mum",18,"tomorrow, 18:00"],["Passport",9],["Rent",8],["Dentist",11],["Birthday gift",16],["Water plants",7]],N=Math.max(260,shape.length),NH=HERO.length;
const lat=new THREE.LatheGeometry([[0,-.62],[.36,-.6],[.4,-.5],[.52,-.15],[.55,.15],[.46,.5],[.36,.62],[0,.64]].map(p=>new THREE.Vector2(...p)),20);const aC=new THREE.InstancedBufferAttribute(new Float32Array(N*3),3);lat.setAttribute("aC",aC);
const lm=m=>new THREE.ShaderMaterial({transparent:false,uniforms:{t:{value:0}},vertexShader:"attribute vec3 aC;varying vec3 k,n,v,o;varying float y,id;uniform float t;void main(){k=aC;o=position;y=position.y;id=instanceMatrix[3][0];vec4 w=instanceMatrix*vec4(position,1.);"+(m?"w.x+=.10*sin(w.y*5.+t*2.2+w.z)*min(1.,w.y*.3);w.y=-w.y;":"")+"vec4 q=viewMatrix*w;n=normalize(mat3(viewMatrix)*mat3(instanceMatrix)*normal);v=normalize(-q.xyz);gl_Position=projectionMatrix*q;}",fragmentShader:"varying vec3 k,n,v,o;varying float y,id;uniform float t;void main(){float g=smoothstep(.75,-.6,y);float e=pow(abs(dot(n,v)),1.3);float rib=.72+.28*smoothstep(.0,.16,abs(fract(y*5.)-.5));float an=atan(o.x,o.z);rib*=.93+.07*sin(an*13.+sin(y*9.+an*3.)*1.3);float rim=smoothstep(.61,.57,abs(y))*.75+.25;float fl=.93+.07*sin(t*7.+id*9.);float hot=exp(-pow((y+.24)*2.7,2.))*pow(max(dot(n,v),0.),5.)*(.9+.2*sin(t*11.+id*5.));gl_FragColor=vec4((k*(.13+.85*g*(.3+.7*e))*rib+mix(k,vec3(dot(k,vec3(.4))),.35)*hot*1.15)*rim*fl"+(m?"*.62":"")+"+vec3(.006,.012,.02),1.);}"});
const LB=[0,1].map(m=>{const o=new THREE.InstancedMesh(lat,lm(m),N);o.frustumCulled=false;o.renderOrder=m?2:5;scene.add(o);return o});LB[1].instanceMatrix=LB[0].instanceMatrix;LB[1].material.side=2;
const halo=[0,1].map(m=>{const g=new THREE.BufferGeometry();g.setAttribute("position",new THREE.BufferAttribute(new Float32Array(N*3),3));g.setAttribute("color",new THREE.BufferAttribute(new Float32Array(N*3),3));const o=new THREE.Points(g,new THREE.PointsMaterial({size:5.2,map:dotTex,vertexColors:true,transparent:true,blending:ADD,depthWrite:false,fog:false}));o.frustumCulled=false;o.renderOrder=m?3:6;if(m)o.scale.y=-1;scene.add(o);return o});
const tagT=(a,b)=>paint(620,b?230:170,(g,W0,H0)=>{g.beginPath();g.roundRect(6,6,W0-12,H0-12,26);g.fillStyle="rgba(8,22,38,.9)";g.fill();g.strokeStyle="rgba(190,230,250,.7)";g.lineWidth=5;g.stroke();g.textAlign="center";g.fillStyle="#fff";let z=80;g.font=`700 ${z}px Vazirmatn`;while(g.measureText(a).width>W0-70)g.font=`700 ${z-=3}px Vazirmatn`;g.fillText(a,W0/2,b?100:H0/2+z*.33);if(b){g.font="500 52px Vazirmatn";g.fillStyle="#9ad4ea";g.fillText(b,W0/2,175)}});
const tags=HERO.map(h=>{const m=new THREE.Mesh(new THREE.PlaneGeometry(1.9,.521),new THREE.MeshBasicMaterial({map:tagT(h[0]),transparent:true,fog:false,toneMapped:false}));m.renderOrder=8;scene.add(m);return m});
const L=Array.from({length:N},(_,i)=>{const h=i<NH,d=h?[[0,2.9,0],[-3.6,4.4,-5],[3.7,3.6,-4.5],[-2.6,7.6,-12],[3.8,8.6,-11],[.4,5.4,-9]][i]:[(rnd(i)-.5)*58,1.5+19*rnd(i+500)**1.2,-7-62*rnd(i+900)];const hr=h?HERO[i][1]:24*rnd(i+1300);return{d,h,hr,abs:hr<18.01?hr+24:hr<23.7?hr+24:hr+24,s:h?1.12:.85+.35*rnd(i+1700),fall:h?[6.6,5.2,5.9,6.4,7.0,5.6][i]:rnd(i+2100)<.55?4.6+4*rnd(i+2500):99,get:i==0?CATCH:h?ALL+.15+i*.22:ALL+.3+2.0*rnd(i+2900),r:h?RAD:RAD+[-1.5,0,1.5][i%3]+.3*(rnd(i+3300)-.5),up:rnd(i+3700)}});
// threads of light from Alfred's star
const star=new THREE.Sprite(new THREE.SpriteMaterial({map:dotTex,color:C("#4FD8FF"),blending:ADD,transparent:true,depthWrite:false,fog:false}));star.renderOrder=9;scene.add(star);const NB=90,thr=new THREE.InstancedMesh(new THREE.CylinderGeometry(1,1,1,6,1,true).translate(0,.5,0),glow("#4FD8FF",.9),NB);thr.frustumCulled=false;thr.renderOrder=7;for(let i=0;i<NB;i++)thr.setColorAt(i,C("#fff"));scene.add(thr);
// the clock
const dial=new THREE.Group();dial.position.copy(CEN);scene.add(dial);const dm=glow("#8fe4ff",1.0),tk=[];for(let k=0;k<60;k++){const a=k/60*6.283,o=new THREE.Mesh(new THREE.BoxGeometry(k%5?.05:.12,k%5?.45:1.1,.05),dm);o.position.set(Math.sin(a)*(RAD+3),Math.cos(a)*(RAD+3),0);o.rotation.z=-a;dial.add(o);tk.push(o)}
const hand=(l,w0)=>{const g=new THREE.Group(),o=new THREE.Mesh(new THREE.BoxGeometry(w0,l,.05),glow("#d6f4ff",1.1));o.position.y=l/2-.6;g.add(o);dial.add(g);o.renderOrder=7;return g};const hh=hand(6.6,.26),mh=hand(9.2,.11);dial.traverse(o=>o.renderOrder=7);
const bar=new THREE.Mesh(new THREE.BoxGeometry(1,.16,.1),glow("#7fe4ff",1.5));bar.position.set(0,CEN.y-.3,-33.6);bar.renderOrder=9;scene.add(bar);const knob=new THREE.Mesh(new THREE.SphereGeometry(1.15,40,30),new THREE.MeshBasicMaterial({color:C("#F4C430").multiplyScalar(1.05),fog:false}));knob.renderOrder=9;scene.add(knob);
const K=[[0,.9,2.4,8.6,.1,2.5,0],[3.6,1.5,2.7,9.4,0,2.9,-1],[6.2,.2,6.2,14.5,0,6.0,-14],[8.4,-.8,5.2,13.5,0,4.6,-10],[10.2,1.3,2.0,7.8,0,.35,0],[12.6,1.0,2.2,8.2,0,.8,0],[15.2,0,7,17,0,10.5,-30],[17.4,0,6.6,23,0,13,-34],[24.4,.6,6.2,21.5,0,13,-34],[26.4,0,4.2,17.4,0,4.0,8],[30.3,.3,4.2,16.8,0,4.0,8],[32.6,0,7.5,24,0,13.2,-34],[36.4,0,7.2,22,0,13.2,-34]];
const tan=(i,c)=>{if(i<1||i>=K.length-1)return 0;const a=(K[i][c]-K[i-1][c])/(K[i][0]-K[i-1][0]),b=(K[i+1][c]-K[i][c])/(K[i+1][0]-K[i][0]);return a*b<=0?0:2*a*b/(a+b)};
const at=(t,c)=>{let i=0;while(i<K.length-2&&t>=K[i+1][0])i++;const d=K[i+1][0]-K[i][0],u=cl((t-K[i][0])/d),a=K[i][c],b=K[i+1][c],u2=u*u,u3=u2*u;return a*(2*u3-3*u2+1)+b*(3*u2-2*u3)+d*(tan(i,c)*(u3-2*u2+u)+tan(i+1,c)*(u3-u2))};



const place=t=>{const v=[1,2,3,4,5,6].map(c=>at(t,c));cam.position.set(v[0]+.1*Math.sin(t*.7),v[1]+.07*Math.sin(t*.9+1),v[2]);cam.lookAt(v[3],v[4],v[5]);cam.updateProjectionMatrix()};
const CREAM=C("#ffd2a0"),CYN=C("#7fdcff"),AMB=C("#F4C430"),col=new THREE.Color(),PP=Array.from({length:N},()=>V(0,0,0)),LT=new Float32Array(N),SS=new Float32Array(N),MM=new THREE.Matrix4(),Q=new THREE.Quaternion(),EU=new THREE.Euler(),S1=V(1,1,1),A=V(0,0,0),B=V(0,0,0),UPV=V(0,1,0);
const spot=(o,p)=>{const a=(o.hr%12)/12*6.283;return p.set(CEN.x+Math.sin(a)*o.r,CEN.y+Math.cos(a)*o.r,CEN.z)};
const starAt=(t,p)=>{const k=io((t-ALL+.4)/2.2);return p.set(mix(.9,CEN.x,k),mix(5.6,CEN.y,k)+.1*Math.sin(t*2),mix(-1.2,CEN.z+.2,k))};
const HOME=V(0,5.1,8);
function calc(t){const H=hour(t);for(let i=0;i<N;i++){const o=L[i],p=PP[i];let l=1,s=o.s,cy=0,am=0;
  if(t<GO){const f=cl((t-o.fall)/2.6),tt=Math.min(t,o.get);p.set(o.d[0]+.35*Math.sin(tt*.5+i)+.02*tt*(rnd(i+4000)-.5),o.d[1]+.22*Math.sin(tt*.8+i*2)+(i?tt*.07:0),o.d[2]-(i?tt*.16:0));
   if(o.fall<90){const g=f*f*(3-2*f),low=.95+(i?.4*rnd(i+4100):0);p.y=mix(p.y,low,g);l=1-.86*g*(1+.0*i)}
   const c=(t-o.get)/.35;if(c>0){cy=cl(c);l=mix(l,1.05,cy)+.8*Math.exp(-(t-o.get)*4);const hold=i==0?1.9:.25,m=io((t-o.get-hold)/(2.0+.6*o.up));if(i==0&&m<=0)p.y+=.5*out((t-o.get)/1.2);if(m>0){const y0=p.y;spot(o,A);p.y=mix(y0+(i==0?.5*out(1):0),A.y,m);p.x=mix(p.x,A.x,m)+Math.sin(m*3.14)*3*(rnd(i+4200)-.5);p.z=mix(p.z,A.z,m);s=mix(s,o.h?1.5:.72,m)}}
   if(t>DAY0&&i){const u=(H-o.abs)/.55;if(u>-.4){am=io((u+.4)/.5);l=1.05+.5*Math.exp(-Math.abs(u)*2);const q=cl((u-1.1)/2.2);p.y+=q*q*7;p.z+=q*3;s*=1-io(q)}}
   if(i==0&&t>RING-.3){am=io((t-RING+.3)/.3);l=1.05+.25*Math.abs(Math.sin((t-RING)*3.2))*(t<DONE?1:0);const m=io((t-RING)/1.35);A.copy(p);p.lerpVectors(A,HOME,m);p.y+=Math.sin(m*3.14)*1.2;p.x+=.06*Math.sin((t-RING)*26)*Math.exp(-((t-RING)%1.6)*3)*m;s=mix(s,1.55,m);if(t>DONE){const e=cl((t-DONE)/(GO-DONE));s*=1+.15*Math.sin(e*3.14)}}
   if(i&&t>29.6)s*=1-io((t-29.6)/.8)}
  else{const m=shape[i%shape.length],d=.5*rnd(i+4400),u=out((t-GO-d*.7)/2.0);A.set(m[0],CEN.y+m[1]-.2,CEN.z);p.lerpVectors(HOME,A,u);const w=Math.sin(Math.min(1,u)*3.14);p.x+=w*9*(rnd(i+4500)-.5);p.y+=w*5*(rnd(i+4600)-.2);p.y+=.05*Math.sin(t*1.5+i);cy=1;am=1-io((t-GO-.2)/.9);l=.95+1.2*Math.exp(-(t-GO)*2)+.5*Math.exp(-Math.pow((t-33.2)*9-(m[1]+9),2)*.12);s=i<shape.length?mix(.25,.74,u):0}
  LT[i]=l;SS[i]=s;col.copy(CREAM).lerp(CYN,cy).lerp(AMB,am).multiplyScalar(l*1.0);aC.setXYZ(i,col.r,col.g,col.b);
  for(const h of halo){h.geometry.attributes.position.setXYZ(i,p.x,p.y,p.z);const k=.26*(h==halo[1]?.6:1)*Math.min(1.3,s);h.geometry.attributes.color.setXYZ(i,col.r*k,col.g*k,col.b*k)}
  EU.set(.09*Math.sin(t*.9+i),i,.09*Math.cos(t*.8+i*2));Q.setFromEuler(EU);S1.setScalar(Math.max(.0001,s));MM.compose(p,Q,S1);LB[0].setMatrixAt(i,MM)}
 LB[0].instanceMatrix.needsUpdate=aC.needsUpdate=true;for(const h of halo)h.geometry.attributes.position.needsUpdate=h.geometry.attributes.color.needsUpdate=true}
function slow(t){const H=t>GO?mix(42,47.7,io((t-GO)/1.6)):hour(t),night=H>42?[[pal[6],pal[0]]].map(([a,b])=>[1,2,3].map(c=>a[c].clone().lerp(b[c],cl((H-42)/5))))[0]:sky(H),u=dome.material.uniforms;u.a.value.copy(night[0]);u.b.value.copy(night[1]);u.c.value.copy(night[2]);u.t.value=t;u.st.value=cl(1-(H-28.3)/1.8)+(H>42?cl((H-43)/3):0);
 water.material.uniforms.t.value=t;water.material.uniforms.b.value.copy(night[1]);water.material.uniforms.c.value.copy(night[2]);const r=water.material.uniforms.r.value;r[0].set(0,0,t-CATCH);r[1].set(-3.4,-6.5,t-7.8);r[2].set(3.9,-6,t-8.4);ridges.forEach(({m,c,k})=>m.forEach((o,q)=>o.material.color.copy(c).lerp(night[2],k*.7).multiplyScalar(q?.7:1)));
 scene.fog.color.copy(night[2]).multiplyScalar(.6);LB.forEach(o=>o.material.uniforms.t.value=t);
 const on=io((t-DIAL)/1)*(1-io((t-29.4)/.8));dial.visible=on>.01;dm.opacity=on*.8;[hh,mh].forEach(g=>g.children[0].material.opacity=on);tk.forEach((o,k)=>o.scale.setScalar(io((t-DIAL-k*.012)/.4)));const a=H/12*6.283;hh.rotation.z=-a;mh.rotation.z=-a*12;
 const b=out((t-33.0)/.7);bar.visible=t>33;bar.scale.x=Math.max(.01,21.5*b);knob.visible=t>32.6;const kb=cl((t-32.6)/.6);knob.position.set(0,CEN.y+10.1+7*(1-kb)**2,CEN.z)}
function fast(t){place(t);calc(t);starAt(t,B);const on=io((t-SAY-.6)/.7)*(1-io((t-24.8)/.8));star.visible=on>.01;star.position.copy(B);star.scale.setScalar((.7+.5*amp(t)+3.1*io((t-13.4)/2.4))*on);star.material.color.copy(CYN).multiplyScalar(2.2);
 for(let i=0;i<NB;i++){const o=L[i],p=PP[i],g=o.get-.45,k=io((t-g)/.45)*(1-io((t-DIAL-1.2)/1.2));if(k<=.001||t>DAY0){MM.makeScale(.0001,.0001,.0001);thr.setMatrixAt(i,MM);continue}A.copy(p).sub(B);A.y+=.6*SS[i];const len=A.length();Q.setFromUnitVectors(UPV,A.normalize());const w=(i<NH?.022:.018)*(1+len*.012);S1.set(w,len*io((t-g)/.45),w);MM.compose(B,Q,S1);thr.setMatrixAt(i,MM);thr.setColorAt(i,col.setScalar(k*(i==0?1:.55)*(.8+.2*Math.sin(t*9+i))))}thr.instanceMatrix.needsUpdate=thr.instanceColor.needsUpdate=true;
 tags.forEach((m,i)=>{const s=SS[i],o=L[i];m.position.copy(PP[i]).addScaledVector(UPV,-1.02*s);m.quaternion.copy(cam.quaternion);m.position.addScaledVector(A.set(0,0,1).applyQuaternion(cam.quaternion),.6*s);m.scale.setScalar(Math.max(.001,s*(i==0?1:1.15)));const v=t<GO?mix(.28,1,cl(LT[i])):0;m.visible=v>0&&s>.05;m.material.opacity=v*(i==0&&t>26.2?1-io((t-26.2)/.4):1)})}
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
