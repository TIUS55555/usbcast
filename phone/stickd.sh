#!/system/bin/sh
# stickd.sh: the stick service on the phone (run as root, by hand or at boot with magisk-service.sh).
# - ringfs mounts disk.img over the sparse image of stickd.conf and serves live.ts from a ring in RAM;
#   the phone shows disk.img to the TV as a USB stick;
# - port 9000: ringfs receives the video (MPEG-TS) from the server;
# - port 9001: back to a normal phone (MTP + adb); port 9002: a stick again.
T=/data/local/tmp
BB=$T/busybox
# configuration: IMG (sparse image), LIVE_OFFSET (where live.ts starts in it), LIVE_BYTES (bytes of video)
. $T/stickd.conf
until [ "$(getprop sys.boot_completed)" = 1 ]; do sleep 2; done
sleep 5
echo stickd > /sys/power/wake_lock          # keep the CPU awake with the screen off
settings put global wifi_sleep_policy 2     # and the Wi-Fi on
LUN=$T/mnt/disk.img
mkdir -p $T/mnt
# if ringfs stops, the directory is unmounted and ringfs restarted (the TV sees the stick vanish)
( while true; do
    umount $T/mnt 2>/dev/null
    echo "$(date) ringfs started" >> $T/stickd.log
    $T/ringfs $T/mnt $IMG $LIVE_OFFSET $LIVE_BYTES 9000 2>$T/ringfs.log
    sleep 2
  done ) &
until grep -q " $T/mnt " /proc/mounts; do sleep 1; done
sh $T/stick-mode.sh $LUN
( while true; do $BB nc -l -p 9001 < /dev/null > /dev/null; sh $T/phone-mode.sh; done ) &
( while true; do $BB nc -l -p 9002 < /dev/null > /dev/null; sh $T/stick-mode.sh $LUN; done ) &
wait
