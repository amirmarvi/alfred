"""Original score, effects and voices for the long fifth ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=40; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(7100)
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
# empty hall, goal, plan, changes, tuning note
pad([45,52,57,60,64],-1,3.2,.03); pad([41,53,57,60,65],2.7,6.7,.03); pad([50,57,62,65,69],6.2,8.8,.03,.4); pad([46,53,58,62,65],8.4,11.0,.03,.5)
pad([43,55,58,62,67],10.6,13.0,.028,.4); pad([45,52,57,61,64],12.6,15.4,.028,.4); strings([57,69],14.9,17.05,.02,1.7,2200)
# the downbeat, everyone, one player alone, the question
strings([38,50,57,62,66,69,74,78],17.0,18.8,.03,.05,5200); strings([43,55,62,67,71,74,79],18.7,20.0,.02,.1); strings([45,57,61,64,69,73,76],19.9,21.3,.02,.12); strings([47,59,62,66,71,74],21.2,22.6,.021,.12)
strings([43,55,62,67],22.4,24.4,.012,.3,2000); pad([43,55,62,66,71],22.4,24.4,.02,.3); strings([57,64],24.2,26.1,.011,.2,1600)
strings([43,55,59,62,67,71],26.0,27.3,.018,.15); strings([45,57,61,64,69],27.2,28.3,.02,.1)
# the stumble, then again, louder
pad([44,50,53,59],28.2,30.6,.026,.05); strings([44,50,53],28.2,30.5,.009,.1,1300); strings([45,57,61,64,67,69,73],30.5,31.5,.024,.7,4500)
strings([38,50,57,62,66,69,74,78,81],31.4,32.9,.031,.04,5600); strings([43,55,59,62,67,71,74],32.7,34.6,.017,.2,3000); strings([45,57,61,64,69,73],34.4,35.6,.017,.2,3000); strings([38,50,57,62,66,69,74],35.4,37.0,.02,.2,3600)
pad([50,57,62,66,69,74,81],36.2,41,.036,.4); strings([50,57,62,66],36.3,39.8,.011,.4,1800)
def note(m): return 440*2**((m-69)/12)
def keys(ms,at,step,g,dec=.7):                                                             # a soft felt piano
    for i,m in enumerate(ms):
        if m: put(music,tone(note(m),2.4,dec,(1,.42,.16,.07)),at+i*step,g,(-.3,.3)[i%2])
keys((69,72,76,0,74,72,69),.1,.38,.06); keys((65,0,69,72,0,69,65,0),3.1,.42,.04)
keys((62,65,69,74,77,74,69,65,62,65,69,74,77,81),6.65,.29,.05); keys((67,70,74,0,70,67,0,69,73,76,0,73),10.95,.33,.045)
def pulse(a,b,step,ms,g0,g1):                                                              # a low sequencer: work going on
    for i in range(int((b-a)/step+1e-6)):
        put(music,tone(note(ms[i%len(ms)]),.35,.08,(1,.5,.25)),a+i*step,g0+(g1-g0)*i*step/(b-a),(-.45,.45)[i%2])
pulse(18.65,22.4,.1125,(74,78,81,86,81,78,74,69),.035,.06); pulse(22.4,24.2,.15,(62,67,71,74),.04,.04); pulse(26.1,28.2,.1125,(74,79,83,86,83,79,74,71),.035,.055); pulse(30.6,31.4,.1,(69,73,76,81),.04,.08)
def kick(a,g=.34):
    s=np.arange(int(.3*SR))/SR; put(music,np.sin(2*np.pi*(50*s+5*(1-np.exp(-s*30))))*np.exp(-s/.09),a,g)
for i in range(8): kick(18.6+i*.45,.36)
for i in range(5): kick(26.1+i*.45,.34)
for a in (30.6,30.8,31.0,31.1,31.2,31.3): kick(a,.3)
def tune(at,ns,g=.02):
    for m_,d in ns: strings([m_,m_+12],at,at+d+.2,g,.06,4500); at+=d
tune(18.65,((74,.45),(78,.45),(81,.7),(79,.2),(78,.45),(76,.45),(83,.7)))
tune(22.6,((79,.5),(78,.3),(76,.3),(74,.6)),.013); tune(26.1,((83,.45),(81,.45),(79,.45),(81,.6)),.017); tune(31.4,((86,.6),(85,.2),(86,.5)),.022); tune(32.8,((83,.6),(81,.6),(79,.6),(81,.9),(78,.8)),.012)
keys((74,78,81,86,0,81,86,90),36.5,.3,.07,1.1)
def whoosh(at,d,a,b,g,pans):
    n=int(d*SR); x=np.zeros((n,2)); u=np.linspace(0,1,n); nz=rng.normal(size=n)
    ph=2*np.pi*np.cumsum(a*(b/a)**u)/SR; y=(np.sin(ph)*.5+.25*np.sin(2.01*ph))*.5+lp(nz,[500,5000],"band")*.8
    y*=np.sin(np.pi*u**1.5)**1.3; p=np.linspace(*pans,n); x[:,0]=y*(1-p)/2; x[:,1]=y*(1+p)/2; i=int(at*SR); x=x[:N-i]; fx[i:i+n]+=x*g
whoosh(6.05,.7,250,1200,.13,(-.6,.6)); whoosh(10.5,.6,300,1300,.1,(.5,-.5)); whoosh(14.65,.6,300,1300,.1,(-.5,.5)); whoosh(16.25,.8,200,2400,.17,(-.5,.5)); whoosh(18.25,.5,500,2000,.1,(.5,-.5)); whoosh(22.1,.6,300,1400,.1,(.5,-.5)); whoosh(26.3,.6,300,1400,.1,(-.5,.5)); whoosh(30.7,.8,250,2400,.16,(-.4,.4)); whoosh(36.0,.7,300,1000,.1,(0,0))
def hit(at,g,f=48):
    s=np.arange(int(1.5*SR))/SR; put(fx,np.sin(2*np.pi*(f*s+6*(1-np.exp(-s*22))))*np.exp(-s/.35),at,g)
hit(.1,.35,40); hit(17.0,.62,42); hit(18.6,.4); hit(28.2,.5,38); hit(31.4,.62,42); hit(36.4,.3,41)
def cym(a,g,d=.5): x=lp(rng.normal(size=(int(2.2*SR),2)),[4000,14000],"band")*np.exp(-np.arange(int(2.2*SR))/SR/d)[:,None]; i=int(a*SR); x=x[:N-i]; fx[i:i+len(x)]+=x*g
cym(17.0,.11); cym(31.4,.12,.7)
def tick(a,f=880,g=.08): put(fx,tone(f,.5,.1),a,g); put(fx,tone(f*1.335,.6,.12),a+.09,g)
for i in range(24):                                                                         # typing the goal
    x=lp(rng.normal(size=int(.03*SR)),[1800,6000],"band")*np.exp(-np.arange(int(.03*SR))/SR/.006); put(fx,x,3.27+i*.055,.16,rng.uniform(-.3,.3))
tick(5.9); tick(12.35,784); tick(13.4,880); tick(16.65,880,.06); tick(25.85,988); tick(30.5,784)
for i,f in enumerate((587.3,698.5,880,1046.5,1174.7)): put(fx,tone(f,.6,.14),6.75+i*.45,.07,(-.4,.4)[i%2])   # five steps land
for i,f in enumerate((659.3,784)): put(fx,tone(f,.7,.18),15.1+i*.12,.09); put(fx,tone(f,.7,.18),24.2+i*.12,.1)  # your decision
for i in range(3): put(fx,tone(1318.5,.3,.05),22.85+i*.38,.05)
for i,(a,f) in enumerate(((19.9,1174.7),(21.8,1318.5),(26.3,1480),(27.0,1760),(31.2,2349))): put(fx,tone(f,.7,.16),a,.07,(-.4,.4)[i%2])
for a,f in((28.2,233),(28.42,196)): put(fx,tone(f,.5,.16,(1,.5,.3)),a,.13)                   # it failed
for i in range(4): put(fx,tone((1174.7,1318.5,1480,1760)[i],.6,.14),33.25+i*.35,.05)
for i,f in enumerate((1174.7,1480,1760)): put(fx,tone(f,2,.6),37.15+i*.07,.06,(-.4,0,.4)[i])
for name,at,lv in(("u1",3.2,.13),("n1",4.75,.15),("n2",7.2,.15),("m1",11.2,.15),("n3",15.2,.15),("n4",20.3,.16),("m2",22.6,.15),("m3",24.4,.15),("m4",28.25,.15),("m5",31.7,.16),("m6",33.0,.15),("n6",37.3,.15)):
    sr,v=wavfile.read(here/f"footage/{name}.wav"); v=v.astype(float)/32768; v=resample_poly(v,2,1)
    on=np.flatnonzero(abs(v)>.02); v=v[max(0,on[0]-600):on[-1]+3000]; v*=lv/np.sqrt(np.mean(v[abs(v)>.02]**2))
    i=int(at*SR); v=v[:N-i]; vox[i:i+len(v)]+=v; print(name,at,"to",round(at+len(v)/SR,2))
ir=rng.normal(size=(int(2.4*SR),2))*np.exp(-np.arange(int(2.4*SR))/SR/.55)[:,None]; ir=lp(ir,5000); ir/=np.sqrt((ir**2).sum(0))
bed=music*.9+fx; bed=bed+.45*np.stack([fftconvolve(bed[:,c],ir[:,c])[:N] for c in(0,1)],1)
duck=1-.5*np.clip(lp(abs(vox),4)*14,0,1)
mix=bed*duck[:,None]*.75+vox[:,None]*1.5+.1*np.stack([fftconvolve(vox,ir[:,c])[:N] for c in(0,1)],1)
mix*=np.clip((T-t)/.6,0,1)[:,None]; mix=np.tanh(mix*1.1); mix*=.89/abs(mix).max()
wavfile.write(here/"out/sound.wav",SR,(mix*32767).astype(np.int16))
