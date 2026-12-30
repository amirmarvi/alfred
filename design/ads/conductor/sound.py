"""Original score, effects and voices for the fifth ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=22; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(7100)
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
# an empty hall, the plan, the tuning note, the downbeat, everyone, the last chord
def strings(ms,a,b,g,rise=.25,cut=3200):                                                   # bowed section: detuned saws with vibrato
    env=np.clip((t-a)/rise,0,1)*np.clip((b-t)/.45,0,1); r=np.flatnonzero(env); r=slice(r[0],r[-1]+1); s=t[r]; x=np.zeros((len(s),2))
    for m in ms:
        f=440*2**((m-69)/12)
        for d in(-.0035,-.001,.0012,.0038):
            ph=f*(1+d)*s+f*.0035/(2*np.pi*5.4)*np.sin(2*np.pi*5.4*s+m+d*900); y=2*(ph%1)-1; w=.5+.5*np.sign(d)*.6; x[:,0]+=y*(1-w); x[:,1]+=y*w
    music[r]+=lp(lp(x,cut),110,"high")*g*env[r][:,None]
pad([45,52,57,60,64],-1,2.9,.03); pad([41,53,57,60,65],2.5,5.8,.03); pad([50,57,62,65,69],5.4,9.3,.03,.4)
strings([57,69],9.0,10.95,.02,1.5,2200)                                                    # the orchestra tunes to an A
strings([38,50,57,62,66,69,74,78],10.9,12.5,.03,.05,5200); strings([43,55,62,67,71,74,79],12.4,13.35,.02,.1)
strings([45,57,61,64,69,73,76],13.2,14.6,.02,.12); strings([47,59,62,66,71,74],14.5,15.35,.021,.12); strings([43,55,59,62,67,71,79],15.25,16.35,.024,.12,4200)
strings([38,50,57,62,66,69,74,78,81],16.3,19.3,.027,.06,5000); pad([50,57,62,66,69,74,81],19.0,22.8,.036,.4); strings([50,57,62,66],19.1,21.9,.011,.4,1800)
def note(m): return 440*2**((m-69)/12)
def keys(ms,at,step,g,dec=.7):                                                             # a soft felt piano
    for i,m in enumerate(ms):
        if m: put(music,tone(note(m),2.4,dec,(1,.42,.16,.07)),at+i*step,g,(-.3,.3)[i%2])
keys((69,72,76,0,74,72,69),.1,.36,.06); keys((65,0,69,72,0,69),2.9,.42,.04); keys((62,65,69,74,77,74,69,65,62,65,69,74),5.65,.29,.05)
def pulse(a,b,step,ms,g0,g1):                                                              # a low sequencer: work going on
    for i in range(int((b-a)/step+1e-6)):
        put(music,tone(note(ms[i%len(ms)]),.35,.08,(1,.5,.25)),a+i*step,g0+(g1-g0)*i*step/(b-a),(-.45,.45)[i%2])
pulse(12.45,16.3,.1125,(74,78,81,86,81,78,74,69),.035,.065)
def kick(a,g=.34):
    s=np.arange(int(.3*SR))/SR; put(music,np.sin(2*np.pi*(50*s+5*(1-np.exp(-s*30))))*np.exp(-s/.09),a,g)
for i in range(9): kick(12.4+i*.45,.36)
for i,(m_,d) in enumerate(((74,.45),(78,.45),(81,.7),(79,.2),(78,.45),(76,.45),(83,.9),(81,.5))):    # the tune, on top
    at=12.45+sum(x[1] for x in((74,.45),(78,.45),(81,.7),(79,.2),(78,.45),(76,.45),(83,.9),(81,.5))[:i]); strings([m_,m_+12],at,at+d+.2,.02,.06,4500)
keys((74,78,81,86,0,81,86,90),16.4,.3,.07,1.0); keys((74,78,81,86,0,90),19.3,.3,.07,1.1)
def whoosh(at,d,a,b,g,pans):
    n=int(d*SR); x=np.zeros((n,2)); u=np.linspace(0,1,n); nz=rng.normal(size=n)
    ph=2*np.pi*np.cumsum(a*(b/a)**u)/SR; y=(np.sin(ph)*.5+.25*np.sin(2.01*ph))*.5+lp(nz,[500,5000],"band")*.8
    y*=np.sin(np.pi*u**1.5)**1.3; p=np.linspace(*pans,n); x[:,0]=y*(1-p)/2; x[:,1]=y*(1+p)/2; i=int(at*SR); x=x[:N-i]; fx[i:i+n]+=x*g
whoosh(5.25,.7,250,1200,.13,(-.6,.6)); whoosh(10.2,.8,200,2400,.17,(-.5,.5)); whoosh(12.05,.5,500,2000,.1,(.5,-.5)); whoosh(15.8,.7,300,1600,.12,(-.4,.4))
def hit(at,g,f=48):
    s=np.arange(int(1.5*SR))/SR; put(fx,np.sin(2*np.pi*(f*s+6*(1-np.exp(-s*22))))*np.exp(-s/.35),at,g)
hit(.1,.35,40); hit(10.9,.62,42); hit(12.4,.45); hit(16.3,.5,44); hit(19.2,.3,41)
def cym(a,g,d=.5): x=lp(rng.normal(size=(int(2.2*SR),2)),[4000,14000],"band")*np.exp(-np.arange(int(2.2*SR))/SR/d)[:,None]; i=int(a*SR); x=x[:N-i]; fx[i:i+len(x)]+=x*g
cym(10.9,.11); cym(16.3,.09)
for i in range(24):                                                                         # typing the goal
    x=lp(rng.normal(size=int(.03*SR)),[1800,6000],"band")*np.exp(-np.arange(int(.03*SR))/SR/.006); put(fx,x,3.02+i*.055,.16,rng.uniform(-.3,.3))
put(fx,tone(880,.5,.1),5.1,.09); put(fx,tone(1174.7,.6,.12),5.19,.09)
for i,f in enumerate((587.3,698.5,880,1046.5,1174.7)): put(fx,tone(f,.6,.14),5.95+i*.3,.07,(-.4,.4)[i%2])     # five steps land
for i,f in enumerate((659.3,784)): put(fx,tone(f,.7,.18),9.15+i*.12,.09)                    # your decision
for i,a in enumerate((13.15,14.5,15.0,15.2,16.05)): put(fx,tone((1174.7,1318.5,1480,1760,2349)[i],.7,.16),a,.07,(-.4,.4)[i%2])
for i,f in enumerate((1174.7,1480,1760)): put(fx,tone(f,2,.6),19.95+i*.07,.06,(-.4,0,.4)[i])
for name,at,lv in(("u1",3.0,.13),("n1",4.5,.15),("n2",6.3,.15),("n3",9.3,.15),("n4",13.4,.16),("n5",16.7,.16),("n6",19.75,.15)):
    sr,v=wavfile.read(here/f"footage/{name}.wav"); v=v.astype(float)/32768; v=resample_poly(v,2,1)
    on=np.flatnonzero(abs(v)>.02); v=v[max(0,on[0]-600):on[-1]+3000]; v*=lv/np.sqrt(np.mean(v[abs(v)>.02]**2))
    i=int(at*SR); v=v[:N-i]; vox[i:i+len(v)]+=v; print(name,at,"to",round(at+len(v)/SR,2))
ir=rng.normal(size=(int(2.4*SR),2))*np.exp(-np.arange(int(2.4*SR))/SR/.55)[:,None]; ir=lp(ir,5000); ir/=np.sqrt((ir**2).sum(0))
bed=music*.9+fx; bed=bed+.45*np.stack([fftconvolve(bed[:,c],ir[:,c])[:N] for c in(0,1)],1)
duck=1-.5*np.clip(lp(abs(vox),4)*14,0,1)
mix=bed*duck[:,None]*.75+vox[:,None]*1.5+.1*np.stack([fftconvolve(vox,ir[:,c])[:N] for c in(0,1)],1)
mix*=np.clip((T-t)/.6,0,1)[:,None]; mix=np.tanh(mix*1.1); mix*=.89/abs(mix).max()
wavfile.write(here/"out/sound.wav",SR,(mix*32767).astype(np.int16))
