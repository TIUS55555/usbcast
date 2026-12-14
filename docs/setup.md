# Setup

This is how the project runs at home: a Samsung Galaxy J3 (2016) as the stick and a small Linux server. Other phones and servers should work with the same steps; the parts that depend on the phone are marked.

## What you need

**The phone**
- Rooted (developed with Magisk 25.2 on a Galaxy J3 2016, SM-J320FN, Android 5.1.1).
- A kernel with the USB mass storage gadget. The scripts use the older `android_usb` sysfs interface: check that `/sys/devices/virtual/android_usb/android0/f_mass_storage` exists. Phones with the newer ConfigFS gadget (`/config/usb_gadget`) need a different `stick-mode.sh`.
- FUSE (`/dev/fuse`), which Android has.
- High-speed USB 2.0 (the J3 delivers about 30 MB/s) and about 150 MB of free RAM.
- A static `busybox` copied to `/data/local/tmp/busybox` (for `nc`, `dd`, `awk`, `setsid`).

**The server**, on the same network as the phone
- Linux with `ffmpeg`, `adb`, Python 3 and `yt-dlp`. For YouTube, yt-dlp also needs a JavaScript runtime such as deno.
- Enough CPU to encode 720p H.264 in real time with the `veryfast` preset. The development server is an Intel i7-5500U laptop.

**To build**, on any Linux PC
- An ARM cross compiler (Debian/Ubuntu: `gcc-arm-linux-gnueabi`).
- `ntfs-3g` (for `mkntfs` and `ntfscp`) and `sfdisk`.

## 1. Build ringfs

```bash
arm-linux-gnueabi-gcc -O2 -marm -march=armv7-a -static -nostdlib -ffreestanding \
    -fno-stack-protector -fno-builtin -o ringfs phone/ringfs.c -lgcc
```

On ARM, `ringfs` makes system calls directly and needs no C library, so the same binary runs on any 32-bit ARM Android. On a PC the same source builds against the C library for testing.

## 2. Build the disk image

The image needs the fake ending, and the fake ending needs to know how long `live.ts` is. So the first run uses a provisional ending only to learn the length:

```bash
tools/make_ending.sh 1000000000 3500 provisional.ts
python3 tools/make_image.py stick.img 32 provisional.ts      # prints LIVE_OFFSET and LIVE_BYTES
tools/make_ending.sh <LIVE_BYTES> 3500 ending.ts
python3 tools/make_image.py stick.img 32 ending.ts           # same values again: keep them
```

`32` is the volume size in GB; `live.ts` takes the largest free extent (17 GB for 32 GB). `3500` is the stream mux rate in kbit/s and must match `MUX` in `server/tv`.

Copy it to the phone. Copying the image file itself would transfer 32 GB of zeros; `export_image.py` keeps only the pieces with data (about 40 MB) and a script that writes them back in place:

```bash
python3 tools/export_image.py stick.img pieces
adb push pieces /data/local/tmp/pieces
adb shell "su -c 'cd /data/local/tmp/pieces && sh install.sh /data/local/tmp/stick.img'"
```

## 3. Install on the phone

```bash
adb push ringfs phone/stickd.sh phone/stick-mode.sh phone/phone-mode.sh phone/restart-ringfs.sh /data/local/tmp/
cp phone/stickd.conf.example stickd.conf     # put LIVE_OFFSET and LIVE_BYTES from make_image.py in it
adb push stickd.conf /data/local/tmp/
adb shell "su -c 'chmod 755 /data/local/tmp/ringfs'"
```

The server talks to the phone over adb on Wi-Fi. Enable it once, with the cable:

```bash
adb shell su -c 'setprop persist.adb.tcp.port 5555'
adb tcpip 5555
adb connect <phone address>:5555
```

adb keeps working while the phone is a stick. Start the service:

```bash
adb shell "su -c 'sh /data/local/tmp/stickd.sh </dev/null >/dev/null 2>&1 &'"
```

`stickd.sh` mounts `ringfs`, shows the phone to the TV as a USB stick and listens on three ports:

| Port | Effect |
|---|---|
| 9000 | video from the server, read by `ringfs` |
| 9001 | back to a normal phone (MTP and adb); the TV loses the stick |
| 9002 | a USB stick again |

To start it at boot with Magisk, copy `phone/magisk-service.sh` to `/data/adb/service.d/stickd.sh`. On the J3 this is unreliable, so `tv` also starts `stickd` through adb whenever it does not answer.

## 4. Install on the server

```bash
git clone https://github.com/TIUS55555/usbcast ~/usbcast
ln -s ~/usbcast/server/tv ~/bin/tv
echo 'export TV_PHONE=<phone address>' >> ~/.profile
mkdir -p ~/.config/systemd/user
cp ~/usbcast/server/usbcast-remote.service ~/.config/systemd/user/
systemctl --user enable --now usbcast-remote
```

The service runs the web remote on port 8771 with `TV_PHONE` unset, so for it set the address in the unit (`Environment=TV_PHONE=…`) or edit the default at the top of `server/tv`.

`remote.py` downloads the free IPTV lists of Free-TV and iptv-org for Italy once a day. For another country, change `LISTS` and `FEATURED` at its top. Set `TV_LANG=eng` (or another ISO 639-2 code) to prefer that audio track in files with several.

## 5. Use

1. Plug the phone into the TV's USB port.
2. Send something **before** opening the file on the TV, from the web remote at `http://<server>:8771` or with `tv <link, file or channel>`. A TV that opens the file while nothing is being sent sees only null packets and may decide the file is unplayable.
3. On the TV, open the USB drive `TVNTFS` and play `live.ts`.

From then on, everything you send arrives in the same file; you never need to touch the TV again except for pause and volume.

## Testing without a TV

`ringfs` runs on a Linux PC under `qemu-arm` in user mode, and FUSE can be mounted inside an unprivileged user namespace, so no root is needed. `qemu-arm` comes with the `qemu-user` package (or `apt-get download qemu-user` and `dpkg-deb -x` without installing).

```bash
truncate -s $((17247502336 + 17110847448 + 104857600)) big.img
mkdir mnt
unshare -rm sh -c 'qemu-arm ./ringfs mnt big.img 17247502336 17110847448 9010 2>ringfs.log & sleep 1;
                   python3 tools/test_ringfs.py mnt big.img real.ts; umount mnt'
```

`test_ringfs.py` runs 25 checks: pacing, waits, null packets, channel change, pause, leaving the video, writes, a TV that reads at two points, film reading, reopening. The optional third argument, any real MPEG-TS file (for example 40 seconds encoded with the settings of `tv`), enables the two-reader checks.

The whole chain, with the real `tv`, `ringfs` under emulation and a fake TV that reads, pauses and resumes:

```bash
tools/make_test_video.sh video.mp4 600
tools/test_jump.sh work ./ringfs "$(command -v qemu-arm)" video.mp4
```

It expects `C` from `ringfs`, the line "the TV was at …, restarting from …" from `tv`, a clock that continues without gaps, and no null reads. Run it from a script file or a plain shell.

A test on a PC is not a test on a TV: TVs read in their own ways. That is what calibration is for.

## When something goes wrong

- **adb shows the phone "offline"**: `echo | nc -w 2 <phone> 9001` (normal phone, adbd restarts), `adb connect <phone>:5555`, then right away `echo | nc -w 2 <phone> 9002` (stick again). The TV loses the stick meanwhile.
- **The TV says "format not supported" even with video arriving**: it remembers its verdict on the file. Re-expose the stick, as root on the phone: `sh /data/local/tmp/stick-mode.sh /data/local/tmp/mnt/disk.img`.
- **A new ringfs without rebooting**: push it as `/data/local/tmp/ringfs.new` and run `restart-ringfs.sh`. The log restarts with it: save `ringfs.log` first.
- **`tv stop` does not stop ffmpeg**: an ffmpeg held by TCP back-pressure ignores TERM; `tv` sends KILL after a second. If one survives, `pkill -9 -f "[f]fmpeg.*-muxrate"`.
