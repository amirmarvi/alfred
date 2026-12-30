#!/bin/bash
# frames + sound -> a reel the apps accept as is
cd "$(dirname "$0")"; FF=$(../307am/out/venv/bin/python -c 'import imageio_ffmpeg as f;print(f.get_ffmpeg_exe())'); O=${1:-out/alfred-reel-5-conductor-long.mp4}
"$FF" -y -v error -framerate 30 -i out/frames/%04d.jpg -i out/sound.wav -vf "scale=in_range=pc:out_range=tv:out_color_matrix=bt709,format=yuv420p" -t 40 -c:v libx264 -preset slow -profile:v high -crf 18 -color_range tv -colorspace bt709 -color_primaries bt709 -color_trc bt709 -af loudnorm=I=-15:TP=-1.5:LRA=9 -ar 48000 -c:a aac -b:a 192k -movflags +faststart "$O"
"$FF" -hide_banner -i "$O" -af volumedetect -f null - 2>&1 | grep -E 'Duration|Stream #0.*(Video: h264|Audio: aac)|max_vol|frame='
"$FF" -hide_banner -i "$O" -vf freezedetect=n=0.0002:d=0.15 -an -f null - 2>&1 | grep -E 'freeze_(start|duration)'
"$FF" -y -v error -i "$O" -vf "fps=2,scale=196:-1,tile=16x5" -frames:v 1 out/all.png
