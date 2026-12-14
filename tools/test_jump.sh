#!/bin/bash
# test_jump.sh <work dir> <ringfs ARM binary> <qemu-arm> <video>: the whole chain without a TV. ringfs under
# emulation (port 9010), the real server/tv with a temporary HOME (TV_PHONE=127.0.0.1, TV_ADB=0), and
# fake_tv.py, which reads and pauses; during the pause `tv ${JUMP:-+5}`. Expected: ringfs answers C, tv
# prints "the TV was at ..., restarting from ...", and the clock read afterwards continues with no gaps
# and no null reads. The video must be longer than the jump target (10 minutes is fine).
W=$1; RINGFS=$2; QEMU=$3; VIDEO=$4; Q=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$W/home" "$W/mnt"; rm -f "$W/home/.usbcast/state"
[ -f "$W/img" ] || truncate -s $((17247502336 + 17110847448 + 104857600)) "$W/img"
(timeout 90 unshare -rm sh -c "'$QEMU' '$RINGFS' '$W/mnt' '$W/img' 17247502336 17110847448 9010 2>'$W/ringfs.log' & sleep 1; python3 -I '$Q/fake_tv.py' '$W/mnt'; umount '$W/mnt'" > "$W/fake_tv.out" 2>&1 &)
TV="$Q/../server/tv"
sleep 1.5; (HOME=$W/home TV_PHONE=127.0.0.1 TV_ADB=0 TV_PORT=9010 timeout 80 "$TV" "$VIDEO" > "$W/tv1.out" 2>&1 &)
sleep 27; (HOME=$W/home TV_PHONE=127.0.0.1 TV_ADB=0 TV_PORT=9010 timeout 50 "$TV" ${JUMP:-+5} > "$W/tv2.out" 2>&1 &)
sleep 45
cat "$W/fake_tv.out"; grep -E '^[SCAF]' "$W/ringfs.log"; echo "reads with null packets: $(grep -c ' n$' "$W/ringfs.log")"
tr '\r' '\n' < "$W/tv2.out" | grep 'the TV was'
