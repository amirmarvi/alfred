"""Original score, effects and voices for the sixth ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=45; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(9090)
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
# silence and a voice, then one long breath of music
pad([45,52,57,60],-1,3.6,.018); rise(2.4,3.6,.12); hit(3.6,.6,42); cym(3.6,.07)
pad([45,52,57,60,64,71],3.4,9.0,.03,.3); pulse(3.6,8.8,.125,(57,64,69,71,72,76,72,71),.045,.07)
for i in range(8): kick(3.6+i*.625,.3)
sub(3.6,6.6,70,44,.16); rise(7.6,8.9,.1); hit(8.9,.55,40)
pad([41,53,57,60,64,67],8.7,11.8,.032,.2); pad([43,55,59,62,67,71],11.4,14.5,.032,.5); keys((76,72,69,72,79,76,72,76),9.1,.33,.055); keys((79,74,71,74,83,79,74,79),11.8,.31,.055)
for i in range(3): put(fx,tone((1046.5,1174.7,1318.5)[i],.8,.2),10.0+i*.55,.07,(-.4,.4,0)[i])
rise(13.4,14.8,.1); hit(14.8,.6,44); cym(14.8,.09); sub(14.2,16.6,42,64,.13)
pad([38,50,57,62,65,69],14.6,17.2,.034,.15); strings([50,57,62,65,69],14.8,17.2,.012,.5,2600); pad([46,53,58,62,65,70],17.0,19.0,.034,.3); strings([46,58,62,65,70,74],17.0,18.95,.015,.3,3000)
pulse(14.8,18.8,.1,(62,69,74,77,81,77,74,69),.045,.08)
for i in range(8): kick(14.8+i*.5,.38)
for i in range(24): put(fx,tone(1174.7*2**((i%6)*2/12),.4,.07),15.35+i*.145,.04,(-.6,.6)[i%2])  # a server answers
for i in range(4): put(fx,tone(207.7,.5,.16,(1,.6,.4)),18.8+i*.75,.13-.015*i); put(fx,tone(220,.5,.16,(1,.6,.4)),18.8+i*.75,.09-.01*i)
hit(18.8,.55,37); pad([44,50,53,59],18.7,22.6,.024,.1); strings([44,56,59],19.2,22.4,.008,.8,1500)
rise(21.8,23.3,.1); hit(23.4,.75,34); hit(23.55,.4,52)                                       # the gate
pad([45,52,57],23.2,27.1,.02,.3); strings([57,64],24.4,27.0,.009,1.4,1800)
for i in range(4): put(fx,tone(55,.5,.16,(1,.5)),24.0+i*.8,.2); put(fx,tone(55,.4,.12,(1,.5)),24.18+i*.8,.13)
for i,f in enumerate((659.3,784)): put(fx,tone(f,.7,.18),24.5+i*.12,.09)
tick(26.95,880,.1); whoosh(27.05,1.0,120,900,.3,(-.5,.5)); rise(27.1,28.4,.16); hit(28.4,.7,42); cym(28.4,.13,.7); sub(28.2,30.0,90,40,.16)
strings([41,53,57,60,64,69,72,76],28.3,30.4,.027,.06,5000); pad([41,53,57,60,64,69],28.2,30.6,.03,.1)
pad([48,55,60,64,67,71],30.2,33.0,.032,.4); pad([43,55,59,62,67,74],32.7,36.0,.032,.4); keys((72,76,79,84,83,79,76,79,74,79,83,86,83,79,74,71),30.4,.33,.05); pulse(30.4,35.4,.125,(60,67,72,76,79,76,72,67),.03,.045)
r=(t>31)&(t<33.2); fx[r]+=(lp(rng.normal(size=r.sum()),[3000,9000],"band")*.03*np.sin(np.pi*(t[r]-31)/2.2)*(1+.6*np.sin(2*np.pi*23*t[r])))[:,None]; tick(33.2,1046.5,.07)
whoosh(35.7,1.6,900,160,.16,(.4,-.4)); hit(36.0,.45,40); cym(36.0,.07)
pad([41,53,57,60,64,69],35.7,38.4,.036,.3); strings([53,57,60,64,69,72],35.9,38.3,.018,.4,3600); pad([43,55,59,62,67,71],38.0,40.9,.036,.4); strings([55,59,62,67,71,74],38.1,40.8,.019,.4,3800)
keys((72,76,81,84,88,84,81,76,74,79,83,86,91,86),36.3,.31,.065,.9); tick(37.4,1174.7,.08)
hit(40.8,.35,41); pad([48,55,60,64,67,72,79],40.5,46,.038,.4); strings([48,55,60,64],40.8,44.5,.01,.5,1800); keys((72,76,79,84,0,88),40.9,.3,.07,1.1)
for i,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,2,.6),41.5+i*.07,.06,(-.4,0,.4)[i])
trk={}
for name,at,lv in(("u1",.25,.14),("k1",3.75,.15),("k2",5.55,.15),("k3",9.4,.15),("k4",14.9,.15),("k5",19.7,.15),("k6",23.7,.15),("k7",27.4,.15),("k8",30.3,.15),("k9",37.5,.15),("n6",41.7,.15)):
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
(here/"env.json").write_text(json.dumps({"u1":follow(trk["u1"]),"all":follow(vox)}))
