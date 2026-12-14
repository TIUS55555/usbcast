#!/bin/bash
# make_ending.sh <LIVE_BYTES> [kbit/s] [output]: the "fake ending" at the end of live.ts. Many TVs read the
# end of a file to learn its duration: here they find 3 s of video whose clock (PCR) equals the real
# duration of the file at the stream mux rate, so they compute duration and positions right. LIVE_BYTES is
# the value printed by make_image.py; the mux rate (3500 kbit/s) must be the one of server/tv. Same PIDs
# as the stream. First time: make_image.py with any ending to read LIVE_BYTES, then make_ending.sh, then
# make_image.py again with this ending (same volume size: LIVE_BYTES stays the same).
LIVE_BYTES=${1:?LIVE_BYTES printed by make_image.py}; KB=${2:-3500}; OUT=${3:-ending.ts}
OFF=$(awk -v l="$LIVE_BYTES" -v k="$KB" 'BEGIN{printf "%d", l * 8 / (k * 1000)}')
VB=$((KB * 80 / 100))
ffmpeg -hide_banner -loglevel error -y \
  -f lavfi -i testsrc2=size=1280x720:rate=30 -f lavfi -i sine=frequency=440:sample_rate=48000 -t 3 \
  -map 0:v -map 1:a -c:v libx264 -preset veryfast -profile:v main -pix_fmt yuv420p \
  -b:v ${VB}k -maxrate ${VB}k -bufsize ${VB}k -g 60 -c:a aac -b:a 160k -ac 2 -ar 48000 \
  -output_ts_offset $OFF -mpegts_service_id 1 -mpegts_pmt_start_pid 0x1000 -mpegts_start_pid 0x100 \
  -muxrate ${KB}k -f mpegts "$OUT"
echo "$OUT: clock at $OFF s ($(stat -c %s "$OUT") bytes)"
