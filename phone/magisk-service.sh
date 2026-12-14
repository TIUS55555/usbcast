#!/system/bin/sh
# Copy to /data/adb/service.d/stickd.sh: Magisk runs it at boot. stickd.sh starts detached (setsid),
# with a trace in stickd.boot to see where it stops.
/data/local/tmp/busybox setsid /system/bin/sh -x /data/local/tmp/stickd.sh </dev/null >/data/local/tmp/stickd.boot 2>&1 &
