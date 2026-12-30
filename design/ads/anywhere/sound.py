"""Original score, effects and voices for the second ad."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; T=20; N=SR*T; t=np.arange(N)/SR; rng=np.random.default_rng(642)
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
# open sky, the empty room, the question, the team, the pause, the sunrise, home
pad([45,57,64,71,72],-1,2.9,.034); pad([41,53,60,64,69],2.4,5.4,.036); pad([48,55,64,67,74],4.9,8.8,.032)
pad([45,57,60,64,71],8.3,10.2,.034,.3); pad([41,53,60,65,69],9.9,11.8,.036,.3); pad([40,52,59],11.5,14.6,.034)
pad([41,53,60,65,69,72,76],14.0,17.2,.036,.9); pad([48,55,60,64,67,72,79],16.8,20.6,.036,.5)
def note(m): return 440*2**((m-69)/12)
for i,m in enumerate((76,79,83,88,83,79)): put(music,tone(note(m),1.6,.5,(1,.15)),.25+i*.38,.028,(-.5,.5)[i%2])      # stars
arp=[69,72,76,81,76,72]; arp2=[65,69,72,77,72,69]                                                                    # the team at work
for i in range(26): put(music,tone(note((arp if i<13 else arp2)[i%6]),.5,.1),8.5+i*.12,.055,(-.45,.45)[i%2])
for i in range(8):
    s=np.arange(int(.3*SR))/SR; put(music,np.sin(2*np.pi*(50*s+5*(1-np.exp(-s*30))))*np.exp(-s/.09),8.5+i*.385,.32)
for i,m in enumerate((72,76,79,84,88,84,79,76,84,91)): put(music,tone(note(m),1.8,.6,(1,.2)),15.05+i*.24,.036,(-.4,.4)[i%2]) # sunrise
def whoosh(at,d,a,b,g,pans):
    n=int(d*SR); x=np.zeros((n,2)); u=np.linspace(0,1,n); nz=rng.normal(size=n)
    ph=2*np.pi*np.cumsum(a*(b/a)**u)/SR; y=(np.sin(ph)*.5+.25*np.sin(2.01*ph))*.5+lp(nz,[500,5000],"band")*.8
    y*=np.sin(np.pi*u**1.5)**1.3; p=np.linspace(*pans,n); x[:,0]=y*(1-p)/2; x[:,1]=y*(1+p)/2; i=int(at*SR); x=x[:N-i]; fx[i:i+n]+=x*g
whoosh(1.55,1.1,380,1500,.17,(0,.7)); whoosh(2.55,.92,1700,240,.2,(.8,0)); whoosh(14.35,.72,1900,420,.2,(.8,0))
def hit(at,g,f=48):
    s=np.arange(int(1.5*SR))/SR; put(fx,np.sin(2*np.pi*(f*s+6*(1-np.exp(-s*22))))*np.exp(-s/.35),at,g)
hit(3.45,.5); hit(8.5,.34); hit(13.55,.38); hit(17.0,.3,41)
for f in(659.3,987.8,1318.5): put(fx,tone(f,1.6,.45),3.47,.06)
put(fx,tone(880,.5,.1),5.05,.1); put(fx,tone(1174.7,.6,.12),5.14,.1)                                               # listening
for at,f in((9.15,784),(9.95,880),(10.55,988),(11.1,1174.7)): put(fx,tone(f,.6,.12),at,.1)                         # each part done
put(fx,tone(659,.9,.2),11.72,.13); put(fx,tone(880,.9,.25),11.84,.13)                                              # the go-ahead
for f in(523.3,659.3,784): put(fx,tone(f,1.6,.45),13.55,.065)
for i,f in enumerate((784,1046.5,1568)): put(fx,tone(f,1.5,.4),15.05+i*.07,.085,(-.3,0,.3)[i])                     # delivered
put(fx,tone(1318.5,.7,.15),15.95,.07)
for i,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,2,.6),17.75+i*.07,.06,(-.4,0,.4)[i])                     # the knob
for name,at,lv in(("n1",3.6,.15),("u1",5.2,.14),("n2",7.65,.15),("n3",11.95,.15),("n4",15.2,.15),("n5",17.75,.15)):
    sr,v=wavfile.read(here/f"footage/{name}.wav"); v=v.astype(float)/32768; v=resample_poly(v,2,1)
    on=np.flatnonzero(abs(v)>.02); v=v[max(0,on[0]-600):on[-1]+3000]; v*=lv/np.sqrt(np.mean(v[abs(v)>.02]**2))
    i=int(at*SR); v=v[:N-i]; vox[i:i+len(v)]+=v; print(name,at,"to",round(at+len(v)/SR,2))
ir=rng.normal(size=(int(2.4*SR),2))*np.exp(-np.arange(int(2.4*SR))/SR/.55)[:,None]; ir=lp(ir,5000); ir/=np.sqrt((ir**2).sum(0))
bed=music*.9+fx; bed=bed+.45*np.stack([fftconvolve(bed[:,c],ir[:,c])[:N] for c in(0,1)],1)
duck=1-.5*np.clip(lp(abs(vox),4)*14,0,1)
mix=bed*duck[:,None]*.75+vox[:,None]*1.5+.1*np.stack([fftconvolve(vox,ir[:,c])[:N] for c in(0,1)],1)
mix*=np.clip((T-t)/.6,0,1)[:,None]; mix=np.tanh(mix*1.1); mix*=.89/abs(mix).max()
wavfile.write(here/"out/sound.wav",SR,(mix*32767).astype(np.int16))
