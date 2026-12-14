#!/bin/bash
# make_test_video.sh [output] [seconds]: the calibration test video. A test pattern with a seconds
# counter (testsrc) and a short 1 kHz beep every second: smoothness and audio can be judged at a glance.
OUT=${1:-calibration.mp4}; SEC=${2:-900}
ffmpeg -hide_banner -loglevel error -y -f lavfi -i testsrc=size=1280x720:rate=25 \
  -f lavfi -i "aevalsrc=0.25*sin(2*PI*1000*t)*lt(mod(t\,1)\,0.08):s=48000:c=stereo" \
  -t "$SEC" -c:v libx264 -preset ultrafast -crf 28 -g 50 -c:a aac -b:a 96k "$OUT" && echo "$OUT: $SEC s"
