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
const scene=new THREE.Scene(),NIGHT=C("#050c18");scene.background=NIGHT;scene.fog=new THREE.FogExp2(NIGHT,.011);
const cam=new THREE.PerspectiveCamera(50,W/H,.1,400);cam.setViewOffset(W,H,0,-110,W,H);
// a small studio of soft lights, for reflections
{const s=new THREE.Scene();s.background=C("#040a14");const box=(c,i,x,y,z,a,b)=>{const m=new THREE.Mesh(new THREE.PlaneGeometry(a,b),new THREE.MeshBasicMaterial({color:C(c).multiplyScalar(i),side:2}));m.position.set(x,y,z);m.lookAt(0,0,0);s.add(m)};
 box("#bfefff",4.5,0,9,2,9,3);box("#4FD8FF",7,-9,1,3,2,11);box("#2a7fd0",5,9,-1,-2,3,10);box("#ffffff",6,4,5,8,2,2);box("#F4C430",3,5,-7,4,5,1);box("#123c63",1.2,0,-11,0,26,26);box("#1b4f78",.9,-6,3,-11,18,18);box("#17456b",.9,12,-3,3,14,16);box("#4FD8FF",3,0,-2,-9,14,1.2);
 const p=new THREE.PMREMGenerator(R);scene.environment=p.fromScene(s,.02).texture}
const amp=(t,k="all")=>{if(!env)return .35+.35*Math.abs(Math.sin(t*9)*Math.sin(t*3.7));const a=env[k],x=t*60,i=Math.floor(x);return i<0||i+1>=a.length?0:mix(a[i],a[i+1],x-i)};
const glow=(c,i=1,o=1)=>new THREE.MeshBasicMaterial({color:C(c).multiplyScalar(i),transparent:true,opacity:o,blending:ADD,depthWrite:false});
const dotTex=(()=>{const c=document.createElement("canvas");c.width=c.height=64;const g=c.getContext("2d"),r=g.createRadialGradient(32,32,0,32,32,32);r.addColorStop(0,"#fff");r.addColorStop(.25,"rgba(255,255,255,.55)");r.addColorStop(1,"rgba(255,255,255,0)");g.fillStyle=r;g.fillRect(0,0,64,64);return new THREE.CanvasTexture(c)})();
const paint=(w,h,f)=>{const c=document.createElement("canvas");c.width=w;c.height=h;f(c.getContext("2d"),w,h);const t=new THREE.CanvasTexture(c);t.colorSpace=THREE.SRGBColorSpace;t.anisotropy=8;return t};


// ---- time: the work stops when the first brain runs out, and picks up again later
const STOP=4.3, WAKE=8.4, TURN=20.3, LIVE=23.0, GO=27.9, BUILD=28.6;
const life0=t=>t<STOP?1:t<5.0?Math.max(0,(1-(t-STOP)/.7)*(Math.sin(t*61)*Math.sin(t*37)>-.2?1:.15)):0;
const wake=i=>t=>i==0?life0(t):.62*io((t-WAKE-i*.32)/.5)+(i==4?.6*io((t-LIVE)/.35):-.3*io((t-21)/1));
const light=t=>.10+.9*Math.max(life0(t),.62*io((t-WAKE)/2.4),io((t-LIVE)/.5));
// dust that hangs still while time is stopped
const clock=t=>t<STOP?t:t<GO?STOP+.5*(1-Math.exp(-(t-STOP)*2))+.012*(t-STOP):STOP+.5+.012*(GO-STOP)+(t-GO);
const dust=new THREE.Group();scene.add(dust);{const n=4200,p=new Float32Array(n*3),c=new Float32Array(n*3);for(let i=0;i<n;i++){const a=rnd(i)*6.283,r=5+40*Math.sqrt(rnd(i+9e3));p.set([Math.cos(a)*r,-7+24*rnd(i+4e3),Math.sin(a)*r],i*3);const k=.2+.9*rnd(i+3e4)**3;c.set([.45*k,.8*k,k],i*3)}
 const g=new THREE.BufferGeometry();g.setAttribute("position",new THREE.BufferAttribute(p,3));g.setAttribute("color",new THREE.BufferAttribute(c,3));dust.add(new THREE.Points(g,new THREE.PointsMaterial({size:.1,map:dotTex,vertexColors:true,transparent:true,blending:ADD,depthWrite:false})))}
const key=new THREE.DirectionalLight("#d8f1ff",2.2);key.position.set(6,14,10);scene.add(key);const warm=new THREE.PointLight("#ffcf7a",260,70,1.6);warm.position.set(-14,9,-6);scene.add(warm);

// ---- the machine: a carousel that carries six brains
const mach=new THREE.Group();scene.add(mach);const steel=new THREE.MeshStandardMaterial({color:"#6d7f8e",metalness:1,roughness:.3}),dark=new THREE.MeshStandardMaterial({color:"#2a3640",metalness:1,roughness:.42}),brass=new THREE.MeshStandardMaterial({color:"#b08d4a",metalness:1,roughness:.27});
const add=(p,g,m,x=0,y=0,z=0)=>{const o=new THREE.Mesh(g,m);o.position.set(x,y,z);p.add(o);return o},flat=o=>{o.rotation.x=Math.PI/2;return o};
flat(add(mach,new THREE.TorusGeometry(9,.34,20,200),steel,0,-3.1));flat(add(mach,new THREE.TorusGeometry(6.4,.16,16,160),brass,0,-3.1));const trace=[flat(add(mach,new THREE.TorusGeometry(9,.045,8,200),glow("#4FD8FF",1.2),0,-2.74)),flat(add(mach,new THREE.TorusGeometry(10.9,.03,8,200),glow("#4FD8FF",.8),0,-3.3))];
{const n=96,g=new THREE.InstancedMesh(new THREE.BoxGeometry(.3,.5,.62),brass,n),m=new THREE.Matrix4(),q=new THREE.Quaternion();for(let i=0;i<n;i++){const a=i/n*6.283;q.setFromAxisAngle(V(0,1,0),a);m.compose(V(Math.sin(a)*9.6,-3.15,Math.cos(a)*9.6),q,V(1,1,1));g.setMatrixAt(i,m)}mach.add(g)}
for(let i=0;i<12;i++){const a=i/12*6.283,o=add(mach,new THREE.BoxGeometry(.26,.2,7.4),i%2?dark:steel,Math.sin(a)*5.4,-3.15,Math.cos(a)*5.4);o.rotation.y=a}
// the still middle: a column with counter-turning rings
const hub=new THREE.Group();scene.add(hub);add(hub,new THREE.CylinderGeometry(1.5,2.3,3.4,48),dark,0,-3.4);add(hub,new THREE.CylinderGeometry(.9,1.4,7,48),steel,0,.8);const spin=[0,1,2,3].map(i=>{const g=new THREE.Group();g.position.y=-1+i*1.55;flat(add(g,new THREE.TorusGeometry(1.75-i*.14,.13,14,90),i%2?brass:steel));for(let k=0;k<10;k++){const a=k/10*6.283;add(g,new THREE.BoxGeometry(.18,.3,.34),i%2?steel:brass,Math.sin(a)*(1.95-i*.14),0,Math.cos(a)*(1.95-i*.14)).rotation.y=a}hub.add(g);return g});
const lamp=new THREE.Sprite(new THREE.SpriteMaterial({map:dotTex,color:C("#4FD8FF"),blending:ADD,transparent:true,depthWrite:false}));lamp.position.y=5;lamp.scale.setScalar(7);hub.add(lamp);
const small=[[-13.6,-3.15,4.4,3.9,26],[13.9,-3.15,-3.6,4.1,28]].map(([x,y,z,r,n])=>{const g=new THREE.Group();g.position.set(x,y,z);flat(add(g,new THREE.TorusGeometry(r-.4,.22,14,100),steel));for(let k=0;k<n;k++){const a=k/n*6.283;add(g,new THREE.BoxGeometry(.34,.4,.6),steel,Math.sin(a)*r,0,Math.cos(a)*r).rotation.y=a}for(let k=0;k<6;k++){const a=k/6*6.283;add(g,new THREE.BoxGeometry(.2,.18,r-.5),dark,Math.sin(a)*r/2,0,Math.cos(a)*r/2).rotation.y=a}scene.add(g);return g});
const deck=new THREE.Mesh(new THREE.PlaneGeometry(160,160),new THREE.ShaderMaterial({transparent:true,depthWrite:false,uniforms:{t:{value:0},l:{value:1},k:{value:-1}},vertexShader:"varying vec3 w;void main(){vec4 q=modelMatrix*vec4(position,1.);w=q.xyz;gl_Position=projectionMatrix*viewMatrix*q;}",fragmentShader:"varying vec3 w;uniform float t,l,k;void main(){float r=length(w.xz);float a=atan(w.x,w.z);float c=smoothstep(.47,.5,abs(fract(r/2.2)-.5));float s=smoothstep(.49,.5,abs(fract(a*36./6.2832)-.5))*step(12.,r);float p=exp(-pow((r-k*34.)*.32,2.))*step(0.,k);float f=exp(-r*.045);gl_FragColor=vec4(vec3(.06,.5,.95)*((c*.16+s*.12)*l*f+p*(.35+c*1.4)*exp(-r*.03))+vec3(.003,.008,.016),.8);}"}));deck.rotation.x=-Math.PI/2;deck.position.y=-4.6;scene.add(deck);

// ---- six brains, each its own thing
const shell=(c)=>new THREE.ShaderMaterial({transparent:true,blending:ADD,depthWrite:false,uniforms:{c:{value:C(c)},o:{value:1},t:{value:0}},vertexShader:"varying vec3 n;varying vec3 v;varying vec3 p;void main(){p=position;vec4 m=modelViewMatrix*vec4(position,1.);n=normalize(normalMatrix*normal);v=normalize(-m.xyz);gl_Position=projectionMatrix*m;}",fragmentShader:"varying vec3 n;varying vec3 v;varying vec3 p;uniform vec3 c;uniform float o,t;void main(){float f=pow(1.-abs(dot(n,v)),2.6);float w=.5+.5*sin(p.y*7.-t*3.+sin(p.x*4.+t));gl_FragColor=vec4(c*(f*.8+.018*w)*(.12+o),1.);}"});
const metal=(c,r=.18)=>new THREE.MeshStandardMaterial({color:c,metalness:1,roughness:r,flatShading:false,emissive:C("#4FD8FF"),emissiveIntensity:0});
const brains=[0,1,2,3,4,5].map(i=>{const g=new THREE.Group(),a=i*Math.PI/3;g.position.set(Math.sin(a)*9,0,Math.cos(a)*9);g.rotation.y=a;mach.add(g);
 add(g,new THREE.CylinderGeometry(1.05,1.35,.55,48),dark,0,-2.55);flat(add(g,new THREE.TorusGeometry(1.12,.09,12,80),brass,0,-2.26));for(let k=0;k<3;k++){const p=new THREE.Group();p.rotation.y=k*2.094+.52;const c=new THREE.CatmullRomCurve3([V(0,-2.3,1),V(0,-1.75,1.75),V(0,-.7,2.02),V(0,.25,1.86)]);p.add(new THREE.Mesh(new THREE.TubeGeometry(c,30,.075,10),steel));const e=add(p,new THREE.SphereGeometry(.13,16,12),brass,0,.27,1.86);g.add(p)}
 const heart=new THREE.Group();g.add(heart);const m=metal(["#9fc6da","#b9ccd8","#7fa9c4","#a8c4d6","#c8d8e2","#8fd6f2"][i],[.12,.2,.25,.16,.14,.05][i]),parts=[];
 if(i==0){parts.push(add(heart,new THREE.IcosahedronGeometry(.95,1),m));m.flatShading=true;for(let k=0;k<2;k++)parts.push(add(heart,new THREE.TorusGeometry(1.28,.035,8,90),brass))}
 if(i==1){for(let k=0;k<26;k++){const y=1-2*(k+.5)/26,r=Math.sqrt(1-y*y),f=k*2.39996,o=add(heart,new THREE.CapsuleGeometry(.085,.42,4,10),m,Math.cos(f)*r*.82,y*.82,Math.sin(f)*r*.82);o.quaternion.setFromUnitVectors(V(0,1,0),V(Math.cos(f)*r,y,Math.sin(f)*r))}}
 if(i==2)for(let x=-1;x<2;x++)for(let y=-1;y<2;y++)for(let z=-1;z<2;z++)parts.push(Object.assign(add(heart,new RoundedBoxGeometry(.42,.42,.42,3,.06),m),{home:V(x*.5,y*.5,z*.5)}));
 if(i==3)parts.push(add(heart,new THREE.TorusKnotGeometry(.72,.17,220,20,3,5),m));
 if(i==4){for(let k=0;k<3;k++)parts.push(add(heart,new THREE.TorusGeometry(.62+k*.27,.07,14,100),k==1?brass:m));add(heart,new THREE.OctahedronGeometry(.42),m)}
 if(i==5)parts.push(add(heart,new THREE.SphereGeometry(1,90,70),m));
 const sh=add(g,new THREE.SphereGeometry(1.62,64,48),shell("#4FD8FF"));const gl=new THREE.Sprite(new THREE.SpriteMaterial({map:dotTex,color:C("#4FD8FF"),blending:ADD,transparent:true,depthWrite:false}));gl.scale.setScalar(4.6);g.add(gl);const pt=new THREE.PointLight("#6fdcff",0,12,1.6);g.add(pt);
 return{g,heart,parts,m,sh,gl,pt,life:wake(i)}});
const tag=(a,b)=>{const tx=paint(1024,300,(g,w,h)=>{g.textAlign="center";g.fillStyle="#fff";let z=104;g.font=`600 ${z}px Unbounded`;while(g.measureText(a).width>960)g.font=`600 ${z-=4}px Unbounded`;g.fillText(a,w/2,130);g.fillStyle="#8FCBE4";g.font="500 62px Vazirmatn";g.fillText(b,w/2,225)}),m=new THREE.Mesh(new THREE.PlaneGeometry(3.5,1.026),new THREE.MeshBasicMaterial({map:tx,transparent:true,depthTest:false,depthWrite:false,fog:false}));m.renderOrder=6;return m};
const tags=[null,["Claude","Your account"],["Codex","Your account"],["Gemini","Your account"],["Your own key","Any model you like"],["Alfred's own","Free"]].map((x,i)=>{if(!x)return null;const m=tag(...x);m.position.set(0,-2.1,2.5);brains[i].g.add(m);return m});
// how much is left, drawn round the first one
const gauge=new THREE.Mesh(new THREE.RingGeometry(2.16,2.27,160),new THREE.ShaderMaterial({transparent:true,depthWrite:false,side:2,uniforms:{v:{value:.9},c:{value:C("#4FD8FF")},o:{value:1}},vertexShader:"varying vec2 p;void main(){p=position.xy;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}",fragmentShader:"varying vec2 p;uniform float v,o;uniform vec3 c;void main(){float a=fract(atan(p.x,p.y)/6.28318+1.);gl_FragColor=vec4(mix(vec3(.05,.1,.15),c*1.5,step(a,v))*o,o);}"}));gauge.position.set(0,0,9);scene.add(gauge);

// ---- the work: blocks in the air, that end up as something
const shape=[];{const d=.29;for(let y=-1.12;y<=1.02;y+=.0905)for(let x=-1.02;x<=1.02;x+=.0905){const r=Math.hypot(x,y),arch=y>.06&&r<1.01&&r>.5,leg=y<-.1&&Math.abs(x)<1.01&&Math.abs(x)>.52;if(arch||leg)for(let z=0;z<2;z++)shape.push([x*3.2,y*3.2+.5,17.6+z*d])}}
const NB=shape.length,blk=new THREE.InstancedMesh(new RoundedBoxGeometry(.262,.262,.262,2,.03),new THREE.MeshStandardMaterial({color:"#8fb0c2",metalness:.9,roughness:.27}),NB);blk.frustumCulled=false;scene.add(blk);
const seam=new THREE.Mesh(new THREE.CapsuleGeometry(.05,7.6,6,12),glow("#4FD8FF",1.3));seam.rotation.z=Math.PI/2;seam.position.set(0,.43,17.9);scene.add(seam);const knob=new THREE.Mesh(new THREE.SphereGeometry(.42,40,30),new THREE.MeshStandardMaterial({color:"#F4C430",metalness:.3,roughness:.25,emissive:"#F4C430",emissiveIntensity:.35}));scene.add(knob);
for(let i=0;i<NB;i++)blk.setColorAt(i,new THREE.Color(1,1,1));const Ccol=new THREE.Color(),blkL=new THREE.PointLight('#dff5ff',0,60,1.5);blkL.position.set(-5,6,29);scene.add(blkL);
const cardT=(a,b)=>{const tx=paint(960,250,(g,w,h)=>{g.beginPath();g.moveTo(4,4);g.lineTo(w-34,4);g.lineTo(w-4,34);g.lineTo(w-4,h-4);g.lineTo(34,h-4);g.lineTo(4,h-34);g.closePath();g.fillStyle="rgba(8,24,40,.95)";g.fill();g.strokeStyle="rgba(110,220,255,.85)";g.lineWidth=5;g.stroke();g.fillStyle="#8CC6DE";g.font="500 50px Vazirmatn";g.fillText(a,50,92);g.fillStyle="#fff";g.font="700 64px Vazirmatn";g.fillText(b,50,182)}),m=new THREE.Mesh(new THREE.PlaneGeometry(3.95,1.03),new THREE.MeshBasicMaterial({map:tx,transparent:true,depthTest:false,fog:false,toneMapped:false}));m.renderOrder=7;scene.add(m);return m};
const cards=[cardT("You said","Fix the checkout bug"),cardT("Alfred found","It's in the tax step"),cardT("You said","Keep the old prices")];
const strandMat=[];function strands(curve,n,rad,a,b,col="#4FD8FF",tw=5){for(let i=0;i<n;i++){const pts=[];for(let k=0;k<=150;k++){const u=k/150,p=curve.getPoint(u),q=i/n*6.283+u*tw,r=rad*Math.sin(Math.PI*Math.min(1,u*1.02))**.6;pts.push(V(p.x+Math.cos(q)*r,p.y+Math.sin(q)*r,p.z))}
 const m=new THREE.ShaderMaterial({transparent:true,blending:ADD,depthWrite:false,uniforms:{h:{value:0},t:{value:0},c:{value:C(col)},o:{value:1},s:{value:i*.37}},vertexShader:"varying float u;varying float d;void main(){u=uv.x;vec4 p=modelViewMatrix*vec4(position,1.);d=-p.z;gl_Position=projectionMatrix*p;}",
 fragmentShader:"varying float u;varying float d;uniform float h,t,o,s;uniform vec3 c;void main(){float on=smoothstep(h,h-.02,u);float head=exp(-pow((u-h)*26.,2.));float run=pow(.5+.5*sin(u*70.-t*11.+s*9.),10.);float f=exp(-d*.012);f*=smoothstep(.8,12.,d);gl_FragColor=vec4(c*(on*(.26+1.1*run)+head*3.)*f*o,1.);}"});
 const mesh=new THREE.Mesh(new THREE.TubeGeometry(new THREE.CatmullRomCurve3(pts),260,.028,6),m);mesh.frustumCulled=false;scene.add(mesh);strandMat.push({m,a,b})}}

for(let i=0;i<6;i++){const a=i*Math.PI/3;strands(new THREE.CatmullRomCurve3([V(0,4.6,0),V(Math.sin(a)*3,4.4,Math.cos(a)*3),V(Math.sin(a)*7,2.6,Math.cos(a)*7),V(Math.sin(a)*8.8,.9,Math.cos(a)*8.8)]),i?2:4,.22,i?WAKE+i*.32-.5:LIVE-.5,i?WAKE+i*.32:LIVE+.1,"#4FD8FF",3)}
const lines=strandMat.map((s,k)=>({...s,i:k<4?0:1+Math.floor((k-4)/2)}));

// ---- camera, in circles round the machine: time, angle, radius, height, look radius, look height
const TT=[13.3,14.35,15.4,16.7,18.1];
const K=[[0,-7,18.2,.6,9,0,0],[3.4,8,18.9,.5,9,-.1,0],[5.2,7,19.2,.1,9,-.2,0],[7.6,0,20.5,.6,8,-.2,0],[10.6,-14,35,15,0,-1.2],[12.2,30,22,3.4,8,-.6],...TT.flatMap((x,i)=>[[x-.26,(i+1)*60-3,19,.6,9,-.6],[x+.26,(i+1)*60+3,19,.6,9,-.6]]),[TT[4]+1.7,360,27,6.4,3,-1.3],[22.6,362,25.5,5.4,4,-1.1,360],[24.2,358,19,1,9,-.9,360],[27.5,367,18.8,.8,9,-.9,360],[29.2,364,34,3,14,-.2,360],[31.6,350,40,2.2,17,-.6,360],[35.8,365,38,1.4,17.5,-.6,360],[40,365,38,1.4,17.5,-.6,360]];
K.forEach(k=>{if(k[6]===undefined)k[6]=k[1]});
const tan=(i,c)=>{if(i<1||i>=K.length-1)return 0;const a=(K[i][c]-K[i-1][c])/(K[i][0]-K[i-1][0]),b=(K[i+1][c]-K[i][c])/(K[i+1][0]-K[i][0]);return a*b<=0?0:2*a*b/(a+b)};
const at=(t,c)=>{let i=0;while(i<K.length-2&&t>=K[i+1][0])i++;const d=K[i+1][0]-K[i][0],u=cl((t-K[i][0])/d),a=K[i][c],b=K[i+1][c],u2=u*u,u3=u2*u;return a*(2*u3-3*u2+1)+b*(3*u2-2*u3)+d*(tan(i,c)*(u3-2*u2+u)+tan(i+1,c)*(u3-u2))};

const place=t=>{const u=t>12.9&&t<18.4?0:0,a=at(t,1)*Math.PI/180,r=at(t,2),l=at(t,4),b=at(t,6)*Math.PI/180,shake=.05*Math.exp(-Math.abs(t-STOP-.1)*5)+.09*[TURN+.95,TURN+2.05,LIVE].reduce((s,x)=>s+(t>x?Math.exp(-(t-x)*7):0),0);
 cam.position.set(Math.sin(a)*r+shake*Math.sin(t*91),at(t,3)+shake*Math.sin(t*77),Math.cos(a)*r);cam.up.set(.05*Math.sin(t*.5),1,0);cam.lookAt(Math.sin(b)*l,at(t,5),Math.cos(b)*l);cam.fov=50;cam.updateProjectionMatrix()};
const theta=t=>{const s=(a)=>{const u=cl((t-a)/.95);return u<1?u*u*(3-2*u)*1.02:1+.02*Math.exp(-(t-a-.95)*9)*Math.cos((t-a-.95)*40)};return Math.PI/3*(s(TURN)+s(TURN+1.1))};
const M=new THREE.Matrix4(),Q=new THREE.Quaternion(),E=new THREE.Euler(),P=V(0,0,0),S=V(1,1,1),ballBase=brains[5].parts[0].geometry.attributes.position.array.slice();
const fly=(i,c)=>{const a=rnd(i)*6.283+c*(.35+.3*rnd(i+70)),r=3.1+3.6*rnd(i+140);return[Math.cos(a)*r,(rnd(i+210)-.5)*6.4+.5*Math.sin(c*.8+i),9+Math.sin(a)*r*(Math.sin(a)>0?.32:.62)-.4]};
function slow(t){const l=light(t);scene.environmentIntensity=.12+.8*l;key.intensity=2.2*l*l;warm.intensity=260*l;deck.material.uniforms.l.value=.25+l;deck.material.uniforms.t.value=t;deck.material.uniforms.k.value=t>LIVE&&t<LIVE+3?(t-LIVE)/1.3:-1;
 brains.forEach((b,i)=>{const k=b.life(t),v=k*(1+.18*amp(t)+.06*Math.sin(t*3+i));b.m.emissiveIntensity=.1*v;b.sh.material.uniforms.o.value=v;b.sh.material.uniforms.t.value=t;b.gl.material.color.set("#4FD8FF").multiplyScalar(.13*v);b.pt.intensity=9*v});
 if(t>14){const p=brains[5].parts[0].geometry.attributes.position,q=p.array;for(let i=0;i<q.length;i+=3){const x=ballBase[i],y=ballBase[i+1],z=ballBase[i+2],n=1+.09*Math.sin(x*3+t*2.2)*Math.cos(y*3.4-t*1.7)+.05*Math.sin(z*6+t*3.1);q[i]=x*n;q[i+1]=y*n;q[i+2]=z*n}p.needsUpdate=true;brains[5].parts[0].geometry.computeVertexNormals()}
 gauge.visible=t<9;const g=cl(t/3.9);gauge.material.uniforms.v.value=mix(.86,1,g);gauge.material.uniforms.c.value.set(t>3.9?"#FF5C4E":"#4FD8FF");gauge.material.uniforms.o.value=(1-io((t-7.6)/.8))*(t>3.9?.55+.45*Math.cos((t-3.9)*9)*Math.exp(-(t-3.9)*.8):1)}
function fast(t){place(t);const c=clock(t),th=theta(t);mach.rotation.y=th;dust.rotation.y=c*.03;dust.position.y=.15*Math.sin(c*.5);small[0].rotation.y=-th*9.6/3.9+.05*c;small[1].rotation.y=-th*9.6/4.1-.05*c;spin.forEach((s,i)=>s.rotation.y=(i%2?-1:1)*(c*.5+th*2.4+.2*t*light(t)));lamp.material.color.set("#4FD8FF").multiplyScalar(.45*Math.max(life0(t),.6*io((t-WAKE)/1),io((t-LIVE)/.3)));trace.forEach(m=>m.material.opacity=.08+.8*Math.max(life0(t),.55*io((t-WAKE)/1.6),io((t-LIVE)/.4)));
 brains.forEach((b,i)=>{const s=i==0?c:t*(.35+.65*b.life(t));b.heart.rotation.set(.25*Math.sin(s*.7+i),s*.7,.15*Math.cos(s*.6));b.heart.position.y=i==0?-.22*io((t-STOP)/.8):.1*Math.sin(t*1.3+i);
  if(i==0){b.parts[1].rotation.set(s*1.1,s*.4,0);b.parts[2].rotation.set(.8,s*-.9,s*.5)}if(i==2){const o=1.02+.2*(.5+.5*Math.sin(s*1.6));b.parts.forEach(p=>p.position.copy(p.home).multiplyScalar(o))}if(i==4)b.parts.forEach((p,k)=>p.rotation.set(s*(1.2-k*.3)+k,s*(.5+k*.35),0))});
 tags.forEach((m,i)=>{if(!m)return;const T0=[0,...TT][i],on=io((t-T0+.42)/.25)*(1-io((t-T0-.42)/.25));m.material.opacity=Math.max(on,i==4?io((t-22.7)/.4)*(1-io((t-24.4)/.3)):0);m.visible=m.material.opacity>.01;m.position.y=-2.1-(1-on)*.3*(i!=4||t<20)});
 for(const s of lines){const h=(t-s.a)/(s.b-s.a);s.m.uniforms.h.value=Math.min(1.1,h<0?-.2:h);s.m.uniforms.t.value=t;const mine=s.i==0;s.m.uniforms.o.value=mine?1:.55*(1-io((t-20)/.3))}
 // the work: flying, stopped in the air, then built
 for(let i=0;i<NB;i++){const f=fly(i,c),sag=t>STOP&&t<GO?-.5*rnd(i+300)*(1-Math.exp(-(t-STOP)*1.5)):-.5*rnd(i+300)*(1-io((t-GO)/.4))*(t>=GO),T0=BUILD+.9*(shape[i][1]+3.1)/6.6+.35*rnd(i+500),k=io((t-T0)/.85),lift=Math.sin(Math.PI*k)*(1.6+1.6*rnd(i+410));P.set(mix(f[0],shape[i][0],k)+lift*(rnd(i+420)-.5)*2,mix(f[1]+sag,shape[i][1],k)+lift*.6,mix(f[2],shape[i][2],k));E.set((c*.9+i)*(1-k),(c*.7+i*2)*(1-k),0);Q.setFromEuler(E);const z=t>=9.6&&t<27?mix(1,.75,1):1;S.setScalar(z*mix(.62+.5*rnd(i+600),1,k)*io((t+.5)/.3));M.compose(P,Q,S);blk.setMatrixAt(i,M)}blk.instanceMatrix.needsUpdate=true;
 const lit=io((t-31.3)/.35);if(blk.instanceColor||lit>0){for(let i=0;i<NB;i++){const w=cl((t-31.35)*11-(shape[i][1]+3.1)),g=out(w)*(1+1.3*Math.exp(-Math.max(0,(t-31.35)*11-(shape[i][1]+3.1))*.35));blk.setColorAt(i,Ccol.setRGB(1+.35*g,1+.6*g,1+.75*g))}blk.instanceColor.needsUpdate=true}blkL.intensity=170*lit;knob.material.emissiveIntensity=.35+.55*lit;
 const d=out((t-30.7)/.6);seam.visible=t>30.6;seam.scale.set(1,Math.max(.001,d),1);knob.visible=t>30.8;const kb=cl((t-30.8)/.55);knob.position.set(0,4.15+3.5*(1-out(kb))+.25*Math.exp(-Math.max(0,t-31.35)*6)*Math.abs(Math.sin((t-31.35)*11))*(t>31.35),17.75);knob.scale.setScalar(.2+.8*kb);
 const rt=V(1,0,0).applyQuaternion(cam.quaternion),up=V(0,1,0).applyQuaternion(cam.quaternion),fw=V(0,0,1).applyQuaternion(cam.quaternion),core=V(0,0,9);
 cards.forEach((m,i)=>{const k=out((t-24.3-i*.45)/.7),z=io((t-26.9-i*.12)/.55);m.visible=k>0&&z<1;m.material.opacity=k*(1-z*z);m.position.copy(core).addScaledVector(rt,mix([-.25,.25,-.15][i]-(1-k)*7,0,z)).addScaledVector(up,mix(-.9-i*.86+.05*Math.sin(t*1.6+i*2),0,z)).addScaledVector(fw,mix(2.1,.6,z));m.scale.setScalar(.74*(1-.85*z));m.quaternion.copy(cam.quaternion);m.rotateY((i%2?-1:1)*(.12+(1-k)))});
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
