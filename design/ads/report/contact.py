import sys,glob
from PIL import Image
f=sorted(glob.glob("out/stills/*.png")); r=(len(f)+4)//5; s=Image.new("RGB",(2000,r*711))
for i,p in enumerate(f): s.paste(Image.open(p).convert("RGB").resize((396,704)),((i%5)*400,(i//5)*711))
s.save("out/sheet.png")
