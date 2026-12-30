"""Original score, effects and voices for the fourth ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=22; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(4550)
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
# friday, the cluster, the logs, the reason, the decision, back up, the weekend
pad([45,52,57,60,64],-1,2.9,.034); pad([41,53,57,60,64],2.5,5.6,.03); pad([38,50,57,62,65],5.2,8.9,.034,.4)
pad([43,50,58,62,65],8.5,10.5,.036,.4); pad([45,52,57,64],10.3,13.1,.028,.1); pad([40,52,59,62,64],12.8,15.5,.028,.4)
pad([41,53,60,65,69,72],15.35,17.3,.04,.15); pad([43,55,62,67,71,74],17.0,19.6,.036,.4); pad([48,55,60,64,67,72,79],19.4,22.8,.038,.4)
def note(m): return 440*2**((m-69)/12)
def keys(ms,at,step,g,dec=.7):                                                             # a soft felt piano
    for i,m in enumerate(ms):
        if m: put(music,tone(note(m),2.4,dec,(1,.42,.16,.07)),at+i*step,g,(-.3,.3)[i%2])
keys((69,72,76,0,74,72,69),.1,.36,.06); keys((65,0,69,72,0,69),2.8,.4,.04)
def pulse(a,b,step,ms,g0,g1):                                                              # a low sequencer: work going on
    for i in range(int((b-a)/step+1e-6)):
        put(music,tone(note(ms[i%len(ms)]),.35,.08,(1,.5,.25)),a+i*step,g0+(g1-g0)*i*step/(b-a),(-.45,.45)[i%2])
pulse(5.45,8.7,.15,(50,57,62,65,62,57),.05,.075); pulse(8.7,10.3,.1,(55,62,67,70,74,70,67,62),.06,.12)
def kick(a,g=.34):
    s=np.arange(int(.3*SR))/SR; put(music,np.sin(2*np.pi*(50*s+5*(1-np.exp(-s*30))))*np.exp(-s/.09),a,g)
for i in range(6): kick(5.45+i*.6)
for i in range(5): kick(8.75+i*.3,.3+.03*i)
for i in range(6): kick(15.6+i*.3,.3)
keys((77,81,84,89,84,81),15.65,.15,.07); keys((79,83,86,0,83,79,86,91),17.15,.28,.075,.9); keys((72,76,79,84,0,88),19.6,.3,.07,1.1)
def whoosh(at,d,a,b,g,pans):
    n=int(d*SR); x=np.zeros((n,2)); u=np.linspace(0,1,n); nz=rng.normal(size=n)
    ph=2*np.pi*np.cumsum(a*(b/a)**u)/SR; y=(np.sin(ph)*.5+.25*np.sin(2.01*ph))*.5+lp(nz,[500,5000],"band")*.8
    y*=np.sin(np.pi*u**1.5)**1.3; p=np.linspace(*pans,n); x[:,0]=y*(1-p)/2; x[:,1]=y*(1+p)/2; i=int(at*SR); x=x[:N-i]; fx[i:i+n]+=x*g
whoosh(5.05,.7,250,1200,.15,(-.6,.6)); whoosh(8.3,1.0,200,2200,.17,(.5,-.5)); whoosh(9.6,.8,500,2600,.14,(-.6,0)); whoosh(16.75,.7,300,1000,.12,(0,0))
def hit(at,g,f=48):
    s=np.arange(int(1.5*SR))/SR; put(fx,np.sin(2*np.pi*(f*s+6*(1-np.exp(-s*22))))*np.exp(-s/.35),at,g)
hit(.55,.4,46); hit(10.35,.62,42); hit(15.6,.5); hit(19.5,.28,41)
for a in(.55,.8): put(fx,tone(311,.4,.12,(1,.5,.2)),a,.13)                                    # the bad news
for i in range(3): put(fx,tone(220,.5,.14,(1,.5,.3)),6.75+i*.45,.07)                       # three red pods
for i in range(18): put(fx,tone(1200+90*(i%7),.12,.02),5.7+i*.05,.022,(-.6,.6)[i%2])       # pods landing
for i in range(26):                                                                         # lines going by
    x=lp(rng.normal(size=int(.03*SR)),[2500,8000],"band")*np.exp(-np.arange(int(.03*SR))/SR/.005); put(fx,x,8.75+i*.06,.17,rng.uniform(-.7,.7))
put(fx,tone(880,.5,.1),2.75,.09); put(fx,tone(1174.7,.6,.12),2.84,.09)
for i,f in enumerate((659.3,784)): put(fx,tone(f,.7,.18),12.95+i*.12,.1)                    # your decision
r=(t>14.5)&(t<15.45); u=(t[r]-14.5)/.95; fx[r]+=(np.sin(2*np.pi*np.cumsum(180+420*u**1.6)/SR)*.07*u*np.clip((1-u)*30,0,1))[:,None]
for i,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,.9,.25),15.7+i*.14,.09,(-.5,0,.5)[i]); put(fx,tone(f,2,.6),20.25+i*.07,.06,(-.4,0,.4)[i])
for name,at,lv in(("u1",2.95,.13),("n1",4.4,.15),("n2q",10.4,.15),("n3",13.2,.15),("n4",15.75,.15),("n5",17.15,.15),("n6",19.75,.15)):
    sr,v=wavfile.read(here/f"footage/{name}.wav"); v=v.astype(float)/32768; v=resample_poly(v,2,1)
    on=np.flatnonzero(abs(v)>.02); v=v[max(0,on[0]-600):on[-1]+3000]; v*=lv/np.sqrt(np.mean(v[abs(v)>.02]**2))
    i=int(at*SR); v=v[:N-i]; vox[i:i+len(v)]+=v; print(name,at,"to",round(at+len(v)/SR,2))
ir=rng.normal(size=(int(2.4*SR),2))*np.exp(-np.arange(int(2.4*SR))/SR/.55)[:,None]; ir=lp(ir,5000); ir/=np.sqrt((ir**2).sum(0))
bed=music*.9+fx; bed=bed+.45*np.stack([fftconvolve(bed[:,c],ir[:,c])[:N] for c in(0,1)],1)
duck=1-.5*np.clip(lp(abs(vox),4)*14,0,1)
mix=bed*duck[:,None]*.75+vox[:,None]*1.5+.1*np.stack([fftconvolve(vox,ir[:,c])[:N] for c in(0,1)],1)
mix*=np.clip((T-t)/.6,0,1)[:,None]; mix=np.tanh(mix*1.1); mix*=.89/abs(mix).max()
wavfile.write(here/"out/sound.wav",SR,(mix*32767).astype(np.int16))
