"""Original score, effects and voices for the seventh ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=40; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(7272)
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
def whoosh(at,d,a,b,g,pans):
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
# busy and bright, then the power goes
pad([48,55,60,64,67,71],-1,4.3,.03); pulse(.1,4.2,.125,(60,67,72,76,79,76,72,67),.05,.07); keys((84,88,91,88,84,79),.3,.5,.05)
for i in range(7): kick(.3+i*.56,.3)
for i in range(9): tick(.4+i*.42,1174.7,.035)
rise(3.2,4.3,.09); hit(4.3,.75,34); sub(4.3,6.2,150,26,.3); whoosh(4.3,1.4,2400,90,.26,(.3,-.3))
for i in range(2): put(fx,tone((233.1,220)[i],.7,.22,(1,.6,.4)),4.62+i*.24,.12)
pad([33,45,51],4.9,8.6,.017,.5)
for i in range(3): put(fx,tone(1568,.5,.05),5.5+i,.022,(-.5,.5,0)[i])                     # a clock, waiting
# the others wake up, one after another
sub(8.2,10.4,38,60,.16); whoosh(8.4,1.8,120,700,.14,(-.4,.4)); pad([41,53,57,60,64,67],8.6,12.9,.032,.6)
for i in range(5): put(fx,tone((523.3,659.3,784,987.8,1174.7)[i],1.2,.4),8.72+i*.32,.085,(-.7,.7,-.4,.4,0)[i]); kick(8.72+i*.32,.26)
strings([53,60,64,69],9.6,12.8,.012,1.1,2400); rise(11.9,13.0,.09)
# round the machine: a whip, then a brain
TT=(13.3,14.35,15.4,16.7,18.1)
for i,x in enumerate(TT):
    whoosh(x-.62,.6,300,2600,.17,(-.6,.6)); hit(x-.2,.4,(41,45,43,48,50)[i]); put(fx,tone((523.3,587.3,659.3,784,1046.5)[i],1.1,.35),x-.18,.08)
    pad(([45,52,57,60,64],[43,50,55,59,62],[41,48,53,57,60],[48,55,60,64,67],[50,57,62,65,69])[i],x-.3,(TT+(19.5,))[i+1]-.2,.034,.12)
pulse(13.1,19.0,.131,(57,64,69,72,76,72,69,64),.04,.07)
pad([43,50,55,59,62],19.2,20.4,.026,.2); tick(20.0,880,.1)
# the machine turns, twice, and locks
for a in(20.3,21.4):
    whoosh(a,.95,110,520,.24,(-.5,.5)); sub(a,a+.95,40,62,.2)
    for k in range(11): tick(a+.07+k*.08,(310,350)[k%2],.05)
    hit(a+.95,.6,38); put(fx,tone(164.8,.5,.12,(1,.7,.5,.3)),a+.95,.13)
rise(22.3,23.0,.17); hit(23.0,.75,42); cym(23.0,.13,.7); whoosh(23.0,1.6,300,3200,.2,(.4,-.4))
strings([53,57,60,64,69,72],22.95,25.0,.024,.06,4600); pad([41,53,57,60,64,69],22.9,25.4,.034,.1)
pad([43,55,59,62,67,71],25.1,27.9,.032,.3); keys((72,76,79,84,79,76,74,79,83,86),23.6,.4,.05)
for i in range(3): whoosh(24.3+i*.45,.4,500,1800,.08,(-.6,0)); put(fx,tone((784,880,1046.5)[i],.8,.2),24.75+i*.45,.07)
rise(26.9,27.9,.12)
# time runs again, and the work builds itself
hit(27.9,.55,40); cym(27.9,.08); pulse(27.9,31.2,.125,(60,67,72,76,79,84,79,76),.055,.08); pad([48,55,60,64,67,71],27.8,29.7,.034,.15); pad([43,55,59,62,67,74],29.5,31.4,.036,.3); strings([55,59,62,67,71,74],28.6,31.3,.018,1.0,3800)
for i in range(6): kick(27.9+i*.5,.36)
for i in range(34): put(fx,tone((1046.5,1174.7,1318.5,1568,1760)[i%5],.25,.035,(1,.5,.3)),28.9+i*.058,.035,(-.6,.6,-.2,.2)[i%4])
whoosh(30.7,.6,500,2600,.12,(-.7,.7)); hit(31.35,.7,42); cym(31.35,.12,.8); put(fx,tone(1318.5,1.8,.6),31.36,.09)
strings([48,55,60,64,67,72,76],31.3,33.6,.024,.05,4600); pad([48,55,60,64,67,72],31.3,33.7,.036,.08); pad([41,53,57,60,64,69],33.4,35.8,.036,.4); strings([53,57,60,64,69,72],33.5,35.7,.018,.5,3600)
keys((84,83,79,76,81,79,76,72),31.9,.42,.06,.9)
hit(35.7,.35,41); pad([48,55,60,64,67,72,79],35.4,41,.038,.4); strings([48,55,60,64],35.7,39.4,.01,.5,1800); keys((72,76,79,84,0,88),35.8,.3,.07,1.1)
for i,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,2,.6),36.4+i*.07,.06,(-.4,0,.4)[i])
trk={}
for name,at,lv in(("k1",.35,.15),("k2",4.75,.15),("k3",9.1,.15),*((f"b{i+1}",x-.3,.15) for i,x in enumerate(TT)),("k5",19.45,.15),("k6",24.35,.15),("k7",28.05,.15),("k8",31.6,.15),("k9",33.3,.15),("n6",37.0,.15)):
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
