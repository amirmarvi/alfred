"""Original score, effects and voices for the third ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=20; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(1800)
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
# morning, the talk, the rush, the ring, home
pad([48,55,64,67,71],-1,2.9,.032); pad([53,60,64,69,72],2.4,5.5,.032); pad([45,57,60,64,67],5.0,8.7,.032)
pad([50,57,62,65,69],8.3,10.0,.032,.3); pad([43,55,62,65,71],9.6,11.5,.036,.4); pad([45,52,60,64],11.2,14.6,.026)
pad([41,53,60,65,69,72,76],14.2,16.2,.038,.5); pad([43,55,62,67,71,74],15.7,17.5,.036,.6); pad([48,55,60,64,67,72,79],17.0,20.6,.038,.5)
def note(m): return 440*2**((m-69)/12)
def keys(ms,at,step,g,dec=.7):                                                             # a soft felt piano
    for i,m in enumerate(ms):
        if m: put(music,tone(note(m),2.4,dec,(1,.42,.16,.07)),at+i*step,g,(-.3,.3)[i%2])
keys((64,67,72,76,74,72,67),.1,.36,.075); keys((69,72,76,77,76,72,69,72),2.65,.32,.06); keys((64,69,72,0,71,69,0,64,67,0),5.2,.32,.05)
rush=[62,65,69,74,69,65]; rush2=[62,67,71,74,71,67]
for i in range(30): put(music,tone(note((rush if i<13 else rush2)[i%6]+12*(i>20)),.4,.09),8.4+i*.09,.035+.0012*i,(-.5,.5)[i%2])
for i in range(27):                                                                         # the day's clock, ticking faster
    at=8.4+2.7*(i/27)**.8; x=lp(rng.normal(size=int(.03*SR)),[2500,7000],"band")*np.exp(-np.arange(int(.03*SR))/SR/.006); put(fx,x,at,.22,(-.4,.4)[i%2])
for i in range(7):
    s=np.arange(int(.3*SR))/SR; put(music,np.sin(2*np.pi*(50*s+5*(1-np.exp(-s*30))))*np.exp(-s/.09),8.4+i*.386,.3)
keys((77,76,72,69,72,76,81,79,0,74,71,79),14.5,.225,.085,.9); keys((72,76,79,84,0,88),17.05,.3,.07,1.1)
def whoosh(at,d,a,b,g,pans):
    n=int(d*SR); x=np.zeros((n,2)); u=np.linspace(0,1,n); nz=rng.normal(size=n)
    ph=2*np.pi*np.cumsum(a*(b/a)**u)/SR; y=(np.sin(ph)*.5+.25*np.sin(2.01*ph))*.5+lp(nz,[500,5000],"band")*.8
    y*=np.sin(np.pi*u**1.5)**1.3; p=np.linspace(*pans,n); x[:,0]=y*(1-p)/2; x[:,1]=y*(1+p)/2; i=int(at*SR); x=x[:N-i]; fx[i:i+n]+=x*g
whoosh(8.1,.6,300,1300,.15,(-.6,.6)); whoosh(9.2,.5,350,1500,.13,(.6,-.6)); whoosh(10.25,.5,400,1700,.13,(-.6,.6)); whoosh(13.95,.8,300,900,.12,(0,0))
def hit(at,g,f=48):
    s=np.arange(int(1.5*SR))/SR; put(fx,np.sin(2*np.pi*(f*s+6*(1-np.exp(-s*22))))*np.exp(-s/.35),at,g)
hit(11.15,.5); hit(14.4,.3,44); hit(17.2,.28,41)
rain=lp(rng.normal(size=(N,2)),[900,7000],"band")*(np.clip((t-10.4)/.6,0,1)*np.clip((14.7-t)/.6,0,1))[:,None]; fx+=rain*.028
for i,(a,f) in enumerate(((3.0,784),(3.3,880),(3.6,988),(3.95,1174.7))): put(fx,tone(f,.6,.12),a,.085)
put(fx,tone(880,.5,.1),5.25,.1); put(fx,tone(1174.7,.6,.12),5.34,.1)
for f,a in((880,0),(1175,.18),(880,.36)): put(fx,tone(f,.5,.13,(1,.1)),11.5+a,.26)         # the app's own reminder chime
for i,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,2,.6),17.95+i*.07,.06,(-.4,0,.4)[i])
for name,at,lv in(("n1",2.5,.15),("n2",7.05,.15),("n3",12.15,.15),("n5",17.95,.15)):
    sr,v=wavfile.read(here/f"footage/{name}.wav"); v=v.astype(float)/32768; v=resample_poly(v,2,1)
    on=np.flatnonzero(abs(v)>.02); v=v[max(0,on[0]-600):on[-1]+3000]; v*=lv/np.sqrt(np.mean(v[abs(v)>.02]**2))
    i=int(at*SR); v=v[:N-i]; vox[i:i+len(v)]+=v; print(name,at,"to",round(at+len(v)/SR,2))
ir=rng.normal(size=(int(2.4*SR),2))*np.exp(-np.arange(int(2.4*SR))/SR/.55)[:,None]; ir=lp(ir,5000); ir/=np.sqrt((ir**2).sum(0))
bed=music*.9+fx; bed=bed+.45*np.stack([fftconvolve(bed[:,c],ir[:,c])[:N] for c in(0,1)],1)
duck=1-.5*np.clip(lp(abs(vox),4)*14,0,1)
mix=bed*duck[:,None]*.75+vox[:,None]*1.5+.1*np.stack([fftconvolve(vox,ir[:,c])[:N] for c in(0,1)],1)
mix*=np.clip((T-t)/.6,0,1)[:,None]; mix=np.tanh(mix*1.1); mix*=.89/abs(mix).max()
wavfile.write(here/"out/sound.wav",SR,(mix*32767).astype(np.int16))
