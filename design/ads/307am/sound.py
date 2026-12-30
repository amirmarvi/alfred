"""Original score and effects for the ad, made from scratch, plus the butler's voice."""
import numpy as np, pathlib
from scipy.io import wavfile
from scipy.signal import butter, sosfilt, resample_poly, fftconvolve
here=pathlib.Path(__file__).parent; SR=48000; N=SR*10; t=np.arange(N)/SR; rng=np.random.default_rng(307)
music=np.zeros((N,2)); fx=np.zeros((N,2)); vox=np.zeros(N)
def lp(x,f,b="low"): return sosfilt(butter(2,f,b,fs=SR,output="sos"),x,axis=0)
def put(bus,x,at,g=1,pan=0):
    i=int(at*SR); x=x[:N-i]*g; bus[i:i+len(x),0]+=x*(1-max(pan,0)); bus[i:i+len(x),1]+=x*(1+min(pan,0))
def tone(f,d,dec,h=(1,.3,.12)):
    s=np.arange(int(d*SR))/SR; return sum(a*np.sin(2*np.pi*f*(k+1)*s) for k,a in enumerate(h))*np.exp(-s/dec)*np.minimum(1,s/.004)
def pad(fs,a,b,g):
    env=np.clip((t-a)/.5,0,1)*np.clip((b-t)/.5,0,1)
    for f in fs:
        for ch,det in((0,.998),(1,1.002)):
            music[:,ch]+=g*env*(np.sin(2*np.pi*f*det*t)+.35*np.sin(4*np.pi*f*det*t+.4*np.sin(t)))
pad([55,110,164.8],-1,6.7,.07); pad([130.8],1.8,6.7,.035)          # A minor, uneasy
pad([87.3,174.6,220,261.6],6.2,8.2,.05); pad([65.4,130.8,196,261.6,329.6],7.6,10.6,.05)  # F, then home to C
for k in range(12):                                                   # heartbeat pulse
    s=np.arange(int(.3*SR))/SR; put(music,np.sin(2*np.pi*(48*s+6*(1-np.exp(-s*30))))*np.exp(-s/.08),2+k*.375,.34)
for k in range(2): put(fx,tone(1318.5,.7,.13),.12+k*.16,.16); put(fx,tone(1760,.7,.16),.2+k*.16,.1)  # phone
for k in range(3): put(fx,tone(988*(1+.125*k),.4,.06),2.36+k*.34,.09,(-.3,0,.3)[k])                  # steps
put(fx,tone(659,.9,.2),3.92,.14); put(fx,tone(880,.9,.25),4.04,.14)                                  # go-ahead
s=np.arange(int(1.2*SR))/SR; put(fx,np.sin(2*np.pi*(180*s+130*s*s))*(s/1.2)**1.4,5,.13)              # the hold
hit=np.arange(int(1.4*SR))/SR; put(fx,np.sin(2*np.pi*(50*hit+5*(1-np.exp(-hit*25))))*np.exp(-hit/.3),6.2,.5)
for f in(523.3,659.3,784): put(fx,tone(f,1.8,.5),6.2,.07)
for at in(2,3.8,6.6,7.75):                                            # air at each cut
    n=int(.5*SR); w=lp(rng.normal(size=n),[500,3500],"band")*np.hanning(n); put(fx,w,at-.27,.16)
for i,f in enumerate((1046.5,1318.5,1568)): put(fx,tone(f,2,.6),8.5+i*.07,.065,(-.4,0,.4)[i])       # the knob
ends=[]
for name,at in(("v1",.55),("v2",3.95),("v3",6.5)):
    sr,v=wavfile.read(here/f"footage/{name}.wav"); v=v.astype(float)/(32768 if v.dtype==np.int16 else 1); v=resample_poly(v,SR//1000,sr//1000)
    on=np.flatnonzero(abs(v)>.02); v=v[max(0,on[0]-600):on[-1]+3000]; v/=np.sqrt(np.mean(v[abs(v)>.02]**2)); v*=.15
    i=int(at*SR); v=v[:N-i]; vox[i:i+len(v)]+=v; print(name,"from",at,"to",round(at+len(v)/SR,2))
ir=rng.normal(size=(int(1.6*SR),2))*np.exp(-np.arange(int(1.6*SR))/SR/.35)[:,None]; ir=lp(ir,4500)/np.sqrt((ir**2).sum(0))
bed=music*.8+fx; bed=bed+.35*np.stack([fftconvolve(bed[:,c],ir[:,c])[:N] for c in(0,1)],1)
duck=1-.5*np.clip(lp(abs(vox),4)*14,0,1); vv=vox+.0
wet=np.stack([fftconvolve(vox,ir[:,c])[:N] for c in(0,1)],1)
mix=bed*duck[:,None]*.75+vv[:,None]*1.5+wet*.12
mix*=np.clip((10-t)/.35,0,1)[:,None]; mix=np.tanh(mix*1.1); mix*=.89/abs(mix).max()
wavfile.write(here/"out/sound.wav",SR,(mix*32767).astype(np.int16))
