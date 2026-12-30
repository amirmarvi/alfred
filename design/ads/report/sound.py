"""Original score, effects and voices for the ninth ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=40; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(4141)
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
def rustle(at,g,p=0,d=.16):                                                                  # one sheet of paper
    n=int(d*SR); x=lp(rng.normal(size=n),[1800,9000],"band")*np.exp(-np.arange(n)/SR/(d*.3))*np.minimum(1,np.arange(n)/(.012*SR))*(1+.8*np.sin(np.arange(n)/SR*2*np.pi*rng.uniform(25,60))); put(fx,x,at,g,p)
def storm(a,b,f):                                                                             # wind full of paper
    r=(t>=a)&(t<b); u=t[r]; e=f((u-a)/(b-a)); fx[r]+=lp(rng.normal(size=(r.sum(),2)),[120,1100],"band")*(e*(1+.35*np.sin(2*np.pi*.7*u)))[:,None]
# Monday
pad([45,52,57,60],-1,4.0,.022); keys((69,72,71,64),.3,.8,.045)
for k in range(5): tick(.35+k*.7,1568,.03)
storm(0,11.2,lambda u:.03+.13*np.clip(u*3.2-.5,0,1)*np.clip((1-u)*3,0,1)); whoosh(2.8,2.0,150,900,.24,(-.7,.7)); whoosh(5.4,1.6,200,1200,.2,(.7,-.7)); whoosh(7.0,1.8,900,200,.2,(-.5,.5))
for k in range(130):
    at=.3+9.5*rng.random()**.8; rustle(at,.05+.05*(at>3),rng.uniform(-.8,.8),rng.uniform(.1,.28))
strings([45,52,57,60],3.6,8.2,.013,1.2,2200); strings([44,56,59,65],5.8,8.3,.014,1.4,2800); pulse(3.8,8.1,.131,(45,57,48,57,45,56,47,56),.05,.05)
for k in range(8): kick(3.9+k*.52,.28)
# one sentence, and it turns into a stream
hit(8.3,.5,41); sub(8.3,11.2,70,40,.14); pad([41,48,53,57,60],8.2,11.4,.03,.3); whoosh(9.4,1.9,1400,160,.2,(0,0)); hit(10.7,.45,45); cym(10.7,.07)
pad([48,55,60,64,67],11.2,15.3,.03,.4); pad([43,50,55,59,62],15.0,19.2,.032,.3); pulse(11.3,19.0,.131,(60,67,72,76,79,76,72,67),.045,.07); strings([55,60,64,67],12.4,15.2,.01,1,2600); strings([55,59,62,67,71],15.2,19.1,.014,1.2,3200)
for k in range(15): kick(11.4+k*.524,.32)
for k in range(110): rustle(12.3+6.5*k/110,.045,.7*np.sin(k*.6),.1); put(fx,tone((1046.5,1174.7,1318.5,1568,1760)[k*3%5],.2,.03,(1,.4)),12.35+6.5*k/110,.016,.6*np.sin(k*.6))
# pressed into one
rise(18.2,19.4,.16); hit(19.45,.8,36); cym(19.5,.13,.7); whoosh(19.5,1.1,200,2600,.18)
pad([41,53,57,60,64,69],19.4,22.6,.034,.08); strings([53,57,60,64,69,72],19.5,22.4,.02,.08,4400); pad([43,55,59,62,67,74],22.3,25.2,.034,.3); keys((72,76,79,84,79,76),20.0,.36,.05)
for k,f in enumerate((523.3,587.3,659.3,784,1046.5,880,784)): put(fx,tone(f,.9,.25),21.55+k*.09,.08,-.6+.2*k)
for k in range(3): tick(22.35+k*.22,1174.7,.08)
# folds itself, and flies
for k in range(4): rustle(25.05+k*.38,.24,(-.4,.4,-.2,.2)[k],.3); tick(25.3+k*.38,300,.05)
pad([45,52,57,60,64],25.0,26.8,.028,.2); rise(25.9,26.7,.1); whoosh(26.6,1.7,250,2200,.28,(-.6,.6)); whoosh(28.2,2.0,2000,300,.22,(.6,-.6))
pad([41,53,57,60,64,69],26.6,30.3,.036,.1); strings([57,60,64,69,72,76],26.7,30.2,.024,.3,4600); pulse(26.7,30.1,.125,(57,64,69,72,76,72,69,64),.05,.08); keys((76,81,84,88,84,81,79,76),26.8,.4,.055)
for a,b in((30.3,1),(32.0,.7),(32.7,.7),(33.4,.8)):
    hit(a,.5*b,43); put(fx,tone(1046.5,1.0,.3),a,.09*b); put(fx,tone(1568,1.0,.3),a+.09,.08*b)
    if a>31: whoosh(a-.8,.8,300,1800,.13,(-.5,.5) if a!=32.7 else (.5,-.5))
pad([48,55,60,64,67,72],30.2,33.4,.036,.1); strings([48,55,60,64,67,72],30.3,33.2,.018,.1,4000); pad([43,55,59,62,67,71],33.2,35.9,.036,.3); strings([55,59,62,67,71,74],33.2,35.8,.018,.4,3800)
hit(35.7,.35,41); pad([48,55,60,64,67,72,79],35.4,41,.038,.4); strings([48,55,60,64],35.7,39.4,.01,.5,1800); keys((72,76,79,84,0,88),35.8,.3,.07,1.1)
for k,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,2,.6),36.4+k*.07,.06,(-.4,0,.4)[k])
trk={}
for name,at,lv in(("k1",.5,.15),("k2",4.1,.15),("u1",8.4,.14),("k3",12.0,.15),("k4",15.6,.15),("k5",20.3,.15),("k6",25.3,.15),("k7",31.4,.15),("n6",37.0,.15)):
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
