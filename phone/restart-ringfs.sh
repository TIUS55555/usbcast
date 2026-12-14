#!/system/bin/sh
# restart-ringfs.sh: put a new ringfs (pushed as ringfs.new) to work without rebooting the phone.
# stickd restarts ringfs when it stops; then the stick is exposed again (the TV must reopen live.ts).
T=/data/local/tmp
[ -f $T/ringfs.new ] && mv $T/ringfs.new $T/ringfs && chmod 755 $T/ringfs
P=$(ps | $T/busybox awk '$NF=="/data/local/tmp/ringfs"{print $2}')
[ -n "$P" ] && kill $P
sleep 3
until grep -q " $T/mnt " /proc/mounts; do sleep 1; done
sh $T/stick-mode.sh $T/mnt/disk.img
echo "ringfs restarted: $(ps | $T/busybox awk '$NF=="/data/local/tmp/ringfs"{print $2}')"
