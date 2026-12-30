"""Original score, effects and voices for the eighth ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=40; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(5858)
music=np.zeros((N,2)); fx=np.zeros((N,2)); vox=np.zeros(N)
def lp(x,f,b="low"): return sosfilt(butter(2,f,b,fs=SR,output="sos"),x,axis=0)
def put(bus,x,at,g=1,pan=0):
    i=int(at*SR); x=x[:max(0,N-i)]*g; bus[i:i+len(x),0]+=x*(1-max(pan,0)); bus[i:i+len(x),1]+=x*(1+min(pan,0))
def tone(f,d,dec,h=(1,.3,.12)):
    s=np.arange(int(d*SR))/SR; return sum(a*np.sin(2*np.pi*f*(k+1)*s) for k,a in enumerate(h))*np.exp(-s/dec)*np.minimum(1,s/.004)
def pad(ms,a,b,g,rise=.7):
    env=np.clip((t-a)/rise,0,1)*np.clip((b-t)/.7,0,1)
    for m in ms:
        f=440*2**((m-69)/12)
        for ch,d in((0,.9975),(1,1.0025)): music[:,ch]+=g*env*(np.sin(2*np.pi*f*d*t)+.4*np.sin(4*np.pi*f*d*t+.5*np.sin(.7*t))+.12*np.sin(6*np.pi*f*t))
def strings(ms,a,b,g,rise=.25,cut=3200):                                                   # bowed section: detuned saws with vibrato
    env=np.clip((t-a)/rise,0,1)*np.clip((b-t)/.45,0,1); r=np.flatnonzero(env); r=slice(r[0],r[-1]+1); s=t[r]; x=np.zeros((len(s),2))
    for m in ms:
        f=440*2**((m-69)/12)
        for d in(-.0035,-.001,.0012,.0038):
            ph=f*(1+d)*s+f*.0035/(2*np.pi*5.4)*np.sin(2*np.pi*5.4*s+m+d*900); y=2*(ph%1)-1; w=.5+.5*np.sign(d)*.6; x[:,0]+=y*(1-w); x[:,1]+=y*w
    music[r]+=lp(lp(x,cut),110,"high")*g*env[r][:,None]
def note(m): return 440*2**((m-69)/12)
def keys(ms,at,step,g,dec=.7):                                                             # a soft felt piano
    for i,m in enumerate(ms):
        if m: put(music,tone(note(m),2.4,dec,(1,.42,.16,.07)),at+i*step,g,(-.3,.3)[i%2])
def pulse(a,b,step,ms,g0,g1):                                                              # a low sequencer: work going on
    for i in range(int((b-a)/step+1e-6)):
        put(music,tone(note(ms[i%len(ms)]),.35,.08,(1,.5,.25)),a+i*step,g0+(g1-g0)*i*step/(b-a),(-.45,.45)[i%2])
def kick(a,g=.34):
    s=np.arange(int(.3*SR))/SR; put(music,np.sin(2*np.pi*(50*s+5*(1-np.exp(-s*30))))*np.exp(-s/.09),a,g)
def whoosh(at,d,a,b,g,pans=(0,0)):
    n=int(d*SR); x=np.zeros((n,2)); u=np.linspace(0,1,n); nz=rng.normal(size=n)
    ph=2*np.pi*np.cumsum(a*(b/a)**u)/SR; y=(np.sin(ph)*.5+.25*np.sin(2.01*ph))*.5+lp(nz,[500,5000],"band")*.8
    y*=np.sin(np.pi*u**1.5)**1.3; p=np.linspace(*pans,n); x[:,0]=y*(1-p)/2; x[:,1]=y*(1+p)/2; i=int(at*SR); x=x[:N-i]; fx[i:i+n]+=x*g
def hit(at,g,f=48):
    s=np.arange(int(1.5*SR))/SR; put(fx,np.sin(2*np.pi*(f*s+6*(1-np.exp(-s*22))))*np.exp(-s/.35),at,g)
def cym(a,g,d=.5): x=lp(rng.normal(size=(int(2.2*SR),2)),[4000,14000],"band")*np.exp(-np.arange(int(2.2*SR))/SR/d)[:,None]; i=int(a*SR); x=x[:N-i]; fx[i:i+len(x)]+=x*g
def tick(a,f=880,g=.08): put(fx,tone(f,.5,.1),a,g); put(fx,tone(f*1.335,.6,.12),a+.09,g)

def sub(a,b,f0,f1,g):                                                                        # a deep glide under the camera
    r=(t>=a)&(t<b); u=(t[r]-a)/(b-a); fx[r]+=(np.sin(2*np.pi*np.cumsum(f0*(f1/f0)**u)/SR)*np.sin(np.pi*u)**.7*g)[:,None]
def rise(a,b,g):                                                                             # air building up
    r=(t>=a)&(t<b); u=(t[r]-a)/(b-a); n=lp(rng.normal(size=(r.sum(),2)),[900,9000],"band"); fx[r]+=n*(u**3*g)[:,None]
# the same line of dominoes as in world.js
ARC=np.pi*15; LEN=52+ARC; D=[]; s=0; i=0
while s<LEN-3.4:
    big=i in(0,20,38,55)
    if big and i: s+=1.0
    D.append((3.55 if i==0 else 3.95+6.9*(s/LEN)**.8,big)); s+=2.3 if i==0 else 2.1 if big else 1.27; i+=1
# a quiet room, one request
pad([45,52,57,60],-1,3.7,.022); pad([41,48,53,57],2.6,4.2,.016,.4); keys((69,72,76,72),.3,.8,.045); tick(.45,1174.7,.05)
for k in range(4): put(fx,tone(55,.5,.16,(1,.5)),.3+k*.85,.13)
# then it goes
whoosh(3.5,.6,200,700,.12); hit(4.05,.5,45)
for k,(at,big) in enumerate(D[1:]):
    if at>=11: break
    p=.7*np.sin(k*.25); g=.05+.05*k/len(D); put(fx,tone((880,932,830,988)[k%4]*(1-.25*k/len(D)),.12,.018,(1,.8,.6,.5)),at,g,p); put(fx,tone(150-.6*k,.16,.035,(1,.5)),at,g*1.5,p)
    if big: hit(at+.5,.62,38); cym(at+.5,.05); whoosh(at,.6,700,120,.2,(p,-p))
pulse(4.0,10.8,.131,(45,45,57,45,48,45,56,45),.07,.05); strings([45,52,57,60],4.0,7.6,.012,1.2,2200); strings([44,53,56,59,65],7.4,11.0,.02,1.6,3400); pad([33,45,51],5,11.6,.03,1.5)
sub(4.0,10.8,34,80,.13); rise(9.2,11.7,.2); whoosh(10.8,1.0,900,70,.3); hit(11.75,.9,28); hit(11.78,.6,40); cym(11.75,.1)
# the whole crash again, backwards
a,b=int(3.4*SR),int(11.95*SR); n=int(3.35*SR); src=fx[a:b][::-1]; idx=np.linspace(0,len(src)-1,n); rev=np.stack([np.interp(idx,np.arange(len(src)),src[:,c]) for c in(0,1)],1); e=np.minimum(1,np.arange(n)/(.3*SR)); at=int(12.45*SR); fx[at:at+n]+=rev*e[:,None]*.6; rise(13.6,15.8,.14)
# a hand of light in the gap
hit(16.35,.7,43); put(fx,tone(1318.5,2.2,.8),16.35,.1); put(fx,tone(1975.5,2,.6),16.37,.05); cym(16.35,.08)
pad([41,48,53,57,60],16.3,19.6,.03,.1); strings([53,60,65,69],16.4,19.6,.012,1.0,2600)
pad([45,52,57],19.4,25.0,.022,.4); strings([57,64],20.4,24.9,.008,1.4,1800)
for k in range(6): put(fx,tone(55,.5,.16,(1,.5)),20.0+k*.8,.18); put(fx,tone(55,.4,.12,(1,.5)),20.18+k*.8,.11)
for k,f in enumerate((659.3,784)): put(fx,tone(f,.7,.18),19.75+k*.12,.09)
tick(24.75,880,.1); whoosh(25.0,.8,900,200,.12); hit(25.7,.35,45)
pad([41,53,57,60,64],25.1,27.6,.032,.2); whoosh(26.0,1.6,150,900,.16,(-.5,.5)); keys((72,76,79,84),25.5,.34,.05)
pad([48,55,60,64,67],27.4,30.8,.032,.3); keys((76,79,84,79,83,79,76,79),27.7,.36,.045); whoosh(29.0,.75,300,900,.09); hit(29.75,.5,41)
for k,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,1.2,.35),29.85+k*.08,.07,(-.3,0,.3)[k])
# up, and everything still stands
whoosh(30.5,2.1,120,1400,.24,(-.4,.4)); rise(31.2,32.5,.12); hit(32.6,.65,42); cym(32.6,.12,.8); put(fx,tone(1318.5,1.8,.6),33.0,.08)
strings([41,53,57,60,64,69,72],32.5,34.3,.024,.06,4600); pad([41,53,57,60,64,69],32.4,34.3,.036,.1); pad([43,55,59,62,67,71],34.1,35.9,.036,.3); strings([55,59,62,67,71,74],34.1,35.8,.018,.4,3800)
for k in range(28): put(fx,tone((1046.5,1174.7,1318.5,1568,1760)[k%5],.3,.05,(1,.4)),32.9+k*.05,.028,-.8+1.6*k/27)
hit(35.7,.35,41); pad([48,55,60,64,67,72,79],35.4,41,.038,.4); strings([48,55,60,64],35.7,39.4,.01,.5,1800); keys((72,76,79,84,0,88),35.8,.3,.07,1.1)
for k,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,2,.6),36.4+k*.07,.06,(-.4,0,.4)[k])
trk={}
for name,at,lv in(("u1",.5,.14),("k1",4.0,.15),("k2",7.6,.15),("k3",13.0,.15),("k4",16.7,.15),("k5",20.1,.15),("k6",25.25,.15),("k7",29.6,.15),("k8",32.3,.15),("n6",37.0,.15)):
    sr,v=wavfile.read(here/f"footage/{name}.wav"); v=v.astype(float)/32768; v=resample_poly(v,2,1)
    on=np.flatnonzero(abs(v)>.02); v=v[max(0,on[0]-600):on[-1]+3000]; v*=lv/np.sqrt(np.mean(v[abs(v)>.02]**2))
    i=int(at*SR); v=v[:N-i]; vox[i:i+len(v)]+=v; print(name,at,"to",round(at+len(v)/SR,2)); q=np.zeros(N); q[i:i+len(v)]=v; trk[name]=q
ir=rng.normal(size=(int(2.4*SR),2))*np.exp(-np.arange(int(2.4*SR))/SR/.55)[:,None]; ir=lp(ir,5000); ir/=np.sqrt((ir**2).sum(0))
bed=music*.9+fx; bed=bed+.45*np.stack([fftconvolve(bed[:,c],ir[:,c])[:N] for c in(0,1)],1)
duck=1-.5*np.clip(lp(abs(vox),4)*14,0,1)
mix=bed*duck[:,None]*.75+vox[:,None]*1.5+.1*np.stack([fftconvolve(vox,ir[:,c])[:N] for c in(0,1)],1)
mix*=np.clip((T-t)/.6,0,1)[:,None]; mix=np.tanh(mix*1.1); mix*=.89/abs(mix).max()
wavfile.write(here/"out/sound.wav",SR,(mix*32767).astype(np.int16))

import json
def follow(x): e=np.sqrt(np.maximum(lp(x**2,14),0))[::SR//60]; return [round(float(k),3) for k in np.clip(e/.24,0,1)]
(here/"env.json").write_text(json.dumps({"u1":follow(trk["k1"]),"all":follow(vox)}))
