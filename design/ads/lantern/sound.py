"""Original score, effects and voices for the tenth ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=40; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(2323)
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
def bell(at,m,g,p=0,d=2.4): put(fx,tone(440*2**((m-69)/12),d,d*.3,(1,.35,.18,.08)),at,g,p)                 # soft glass bell
def lap(a,b,g):                                                                              # water against a shore
    r=(t>=a)&(t<b); u=t[r]; e=np.minimum(1,np.minimum(u-a+1,(b-u)/1.5)).clip(0,1); fx[r]+=lp(rng.normal(size=(r.sum(),2)),[180,1500],"band")*(e*g*(.45+.55*np.sin(2*np.pi*u/3.7)**2))[:,None]
# a lake at night
lap(0,35.8,.034)
for k in range(46): put(fx,tone(4200+60*(k%3),.05,.015),.4+k*.33+(k%2)*.08,.006,-.7+.3*(k%5))
pad([45,52,57,60,64],-1,4.4,.03); pad([41,48,53,57,60],4.0,9.2,.03,.5); keys((76,72,69,72,76,79,76,72),.4,.52,.055,1.2); keys((72,69,65,69,72,69,64,60),4.6,.5,.05,1.2)
strings([57,60,64],1.2,4.4,.008,1.4,2000); strings([53,56,60,65],5.0,9.0,.011,1.6,2200)
for a,p in((7.8,-.6),(8.4,.6),(8.7,-.2),(9.1,.1)): sub(a,a+.7,120,55,.1); put(fx,tone(311,.8,.2),a,.045,p)      # one by one they go out
# one sentence
pad([45,52,57,60],9.0,11.0,.018,.6); bell(9.6,88,.03)
bell(10.9,81,.12); bell(10.93,88,.07,.3); hit(10.9,.4,43); cym(10.9,.05); sub(10.9,12.4,55,82,.1); pad([41,48,53,57,60,64],10.8,13.2,.034,.15); strings([53,57,60,64],11.0,13.1,.012,.6,2800)
# and all the others
for k in range(44): bell(13.0+2.3*k/44,(69,72,76,79,81,84,88)[(k*5)%7],.03,.8*np.sin(k*1.7),1.2)
hit(13.0,.45,45); whoosh(13.0,2.6,200,1500,.13,(-.5,.5)); strings([48,55,60,64,67,72],13.0,16.4,.022,1.0,4000); pad([48,55,60,64,67,71],12.9,16.5,.036,.3); keys((72,76,79,84,88,84,79,76),13.2,.4,.05)
pad([43,50,55,59,62,67],16.3,20.2,.034,.4); hit(16.5,.45,43); strings([55,59,62,67],16.6,20.0,.013,.8,3000); keys((79,83,86,91,86,83,79,74),16.9,.4,.045)
for k in range(12): tick(16.45+k*.06,1760,.022)
for k in range(8): tick(16.5+k*.5,(1175,880)[k%2],.05)
# a whole day in five seconds
for k in range(44):
    u=k/44; tick(20.0+5.1*(u+.0),(1175,880)[k%2],.05*(1-.3*u))
pulse(20.0,25.1,.125,(57,64,69,72,76,72,69,64),.045,.07); pad([41,53,57,60,64],20.0,22.7,.034,.4); pad([43,55,59,62,67],22.4,25.4,.034,.4); strings([57,60,64,69,72],20.4,22.6,.015,1.0,3400); strings([59,62,67,71,74],22.6,25.3,.019,1.0,4000); rise(23.8,25.4,.09)
for k,h in enumerate((29,31,32,33,35,40)): bell(20+5.2*(.14+.72*(h-23.7)/18.3),(76,79,81,84,86,88)[k],.07,(-.5,.5)[k%2],1.4)
# six o'clock
for k in range(3):
    for m,d in((81,0),(85,.16),(88,.32)): bell(25.45+k*1.6+d,m,.10-.025*k,.1,1.8)
pad([45,52,57,61,64,69],25.3,30.4,.032,.2); strings([57,61,64,69],25.6,30.2,.012,1.0,2800)
tick(30.2,880,.1); hit(30.7,.6,41); cym(30.7,.11,.8); whoosh(30.7,1.9,300,2600,.17,(-.4,.4))
for k in range(34): bell(30.75+1.7*k/34,(72,76,79,84,88,91)[(k*5)%6],.028,.8*np.sin(k*2.1),1.0)
strings([48,55,60,64,67,72,76],30.7,33.4,.024,.1,4600); pad([48,55,60,64,67,72],30.6,33.5,.038,.1); pad([41,53,57,60,64,69],33.2,35.9,.036,.4); strings([53,57,60,64,69,72],33.3,35.8,.018,.5,3600); hit(33.2,.4,45); bell(33.2,96,.05)
hit(35.7,.35,41); pad([48,55,60,64,67,72,79],35.4,41,.038,.4); strings([48,55,60,64],35.7,39.4,.01,.5,1800); keys((72,76,79,84,0,88),35.8,.3,.07,1.1)
for k,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,2,.6),36.4+k*.07,.06,(-.4,0,.4)[k])
trk={}
for name,at,lv in(("k1",.7,.15),("k2",4.5,.15),("u1",9.0,.14),("k3",13.4,.15),("k4",17.0,.15),("k5",20.6,.15),("k6",26.6,.15),("k7",31.9,.15),("n6",37.0,.15)):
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
