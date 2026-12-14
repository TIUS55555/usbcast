# USBcast

**A fake USB stick that streams video to any TV over Wi-Fi.**

Plug the stick into the TV's USB port, open the one video file it shows, and from then on you choose what plays from a web page on your own phone: YouTube, films from your server, live TV channels. The TV needs no HDMI dongle, no app, no account and no internet connection. If it can play a video file from a USB drive, it works.

The stick can be an old rooted Android phone, which is what this repository runs on, or a small board such as an ESP32 microcontroller: see [What the stick can be](#what-the-stick-can-be).

```mermaid
flowchart LR
    src["YouTube · files · IPTV"] --> ff["<b>tv</b> (server)<br/>ffmpeg → MPEG-TS<br/>3.5 Mbit/s"]
    ff -- "TCP over Wi-Fi" --> ring["<b>ringfs</b> (the stick)<br/>128 MB ring buffer<br/>in RAM"]
    ring --> usb["USB mass storage<br/>fake NTFS stick"]
    usb -- USB cable --> tvset["TV media player<br/>plays live.ts"]
    remote["web remote<br/>on your phone"] -. "channel, jump, stop" .-> ff
```

The trick: the TV believes it is playing one very long video file, `live.ts`. In reality the bytes of that file arrive over Wi-Fi seconds before the TV reads them, and live in a ring buffer in the stick's RAM. The filesystem never changes; only the bytes inside the file do.

## What it can do

- **Play** YouTube and anything yt-dlp supports, local files, direct links, and free IPTV channels.
- **Change channel** without touching the TV: the new video continues inside the same file, with continuous timestamps, so the TV never notices.
- **Pause** with the TV remote, for minutes. The stick and the server simply wait.
- **Jump** forward and back (−5, −1, +1, +5, +15 minutes, or "go to 47:40") from the web remote.
- **Calibrate** to each TV. Every TV reads a USB stick its own way: a 10-minute test viewing turns into a profile of what the stick must provide for that TV.

## Status

A working prototype, used at home since November 2026. Tried and measured on three TVs; the hardware is a Samsung Galaxy J3 (2016) and a small Linux server.

| Works on real TVs | Verified only in emulation | Not done |
|---|---|---|
| playing, channel change, pause of several minutes, reopening the file, calibration | jumps from the web remote | automatic use of the calibration profile, a dedicated stick |

Read [Limits](#limits) before trying it.

## Why a USB stick

Almost every TV of the last fifteen years, smart or not, has a USB port and a media player that plays MPEG-TS files from it. That player already has the decoder, the remote control and the on-screen controls. A fake stick uses all of it and asks nothing of the TV, where Miracast, Chromecast or a Fire Stick need a compatible TV, an HDMI port, an app or an account.

What it cannot do: content protected by DRM, and screens without a media player. Computer monitors only display a video signal; they cannot open files.

## What the stick can be

The stick has three jobs: show the TV a USB drive, receive the video over Wi-Fi, and keep the last few minutes in memory. Anything that can act as a USB device and has a network connection can do them.

| Stick | Status |
|---|---|
| **Rooted Android phone** (Samsung Galaxy J3, 2016) | What this repository runs on. Android already has the USB gadget driver and FUSE, so the stick is one small program, `ringfs`, on a phone that would otherwise sit in a drawer. About 30 MB/s over USB and a 128 MB ring: enough for every TV measured. |
| **ESP32-S3 microcontroller** | A prototype firmware with the same sessions and ring buffer works as a Wi-Fi stick, and the TV opens and plays its video. On TV 1, which re-reads a lot, its full-speed USB (about 0.9 MB/s) and 7 MB of memory were too little: blocky picture and skipping audio. By the calibration numbers it is enough for the Akai; not tried. The firmware is not in this repository yet. |
| **Raspberry Pi Zero 2 W, ESP32-P4** | High-speed USB and much more memory: a dedicated stick for any TV. Not tried. |

Calibration tells which of these a given TV needs.

## How it works

**A fake stick.** The phone shows the TV a 32 GB NTFS volume named `TVNTFS` holding a single file, `live.ts`, 17 GB long: about 11 hours at 3.5 Mbit/s. The image behind it is sparse and takes about 40 MB on the phone. MPEG-TS is used because it has no index and tolerates gaps: anything not yet received is filled with MPEG-TS null packets. At the very end of the file sits a **fake ending**, three seconds of video whose clock says "this file lasts 11 hours", because many TVs read the end of a file to learn its duration and to map positions to time.

**A ring buffer.** `ringfs` is a small static program on the phone. It serves the disk image to the USB gadget through FUSE, so every read of the TV reaches it. Reads of the filesystem metadata come from the image file; reads of `live.ts` come from a 128 MB ring buffer in RAM, filled by the video arriving over TCP. The server sends faster than real time; `ringfs` accepts at most 96 MB ahead of the TV and keeps 32 MB already watched behind it, then stops reading and TCP holds the server back. That same back-pressure is what makes **pause** work.

**Sessions.** When the server connects, `ringfs` answers with one line:

- `S 0`, a **new session**: the TV is not inside the video (it is browsing folders, or was just switched on). The video starts at the beginning of `live.ts`.
- `C <ms>`, a **channel change**: the TV is inside the video, even if paused for minutes. The new video goes half a megabyte ahead of where the TV is reading, and `<ms>` is the stream clock at that point, so the server starts the new video's timestamps right there.

```mermaid
sequenceDiagram
    participant TV
    participant R as ringfs (phone)
    participant S as tv (server)
    TV->>R: reads live.ts at 312 MB (clock 721 s)
    S->>R: connect (new channel)
    R-->>S: C 721000
    S->>R: new stream, timestamps from 721 s
    Note over R: placed 0.5 MB ahead of the TV
    TV->>R: keeps reading: new picture, same clock
```

**Jumps** are channel changes to the same film. The server remembers where the film started and with which clock, so from the `C` answer it knows where the TV is, and restarts ffmpeg five minutes later or earlier. The TV remote's own fast forward and rewind still work, but only within the ring: about a minute back, and forward as far as the film has already arrived.

The details, with every constant and the log format, are in [docs/how-it-works.md](docs/how-it-works.md).

## Calibration

No two TVs read a USB stick alike. Some read one block at a time at playback speed; others gulp 40 MB when they open a file, or keep re-reading the last 30 seconds. A stick with too little memory or too slow a USB link makes these TVs stall, while it would be fine on others.

`ringfs` logs every read. `calibrate.py` separates the TV's normal reading from jumps and fast forward, measures the opening burst, block sizes, re-reads and how often each byte is read, and works out what the stick needs. Measured at 3.5 Mbit/s:

| TV | Viewing measured | Reads at opening | Goes back up to | Reads each byte | Ring needed | USB needed |
|---|---|---|---|---|---|---|
| TV 1 (brand not recorded) | 2.8 h | 45 MB | 12 MB | 4.2× | 14 MB | 1.8 MB/s |
| Telefunken smart TV, older model | 10 min | 42 MB | 29 MB | 1.2× | 32 MB | 0.5 MB/s |
| Akai TV with built-in Android | 10 min | 1–4 MB | 0.75 MB | 1.0× | 4 MB | 0.42 MB/s |

The Galaxy J3 (128 MB ring, about 30 MB/s over USB) is enough for all of them; by these numbers the ESP32-S3 prototype (7 MB, about 0.9 MB/s) would be enough only for the Akai. Measuring first tells which stick a TV needs.

How to calibrate a TV: [docs/calibration.md](docs/calibration.md). Profiles: [docs/profiles](docs/profiles).

## Getting started

You need a rooted Android phone whose kernel offers the USB mass storage gadget, a Linux machine on the same network with `ffmpeg`, `adb`, Python 3 and `yt-dlp`, and a few build tools. In short:

1. Build `ringfs` with an ARM cross compiler.
2. Build the disk image with `tools/make_image.py` and copy it to the phone with `tools/export_image.py`.
3. Copy `phone/` to the phone and start `stickd.sh`.
4. Put `server/` on the Linux machine and start the web remote.
5. Plug the phone into the TV, send something, then open `TVNTFS` → `live.ts` on the TV.

Step by step, with the commands: [docs/setup.md](docs/setup.md).

Day-to-day use is the web remote at `http://<server>:8771`, or the command line:

<img src="docs/remote.jpg" alt="The web remote on a phone: Stop, jump buttons, go to, a link field, channel search and channel buttons" width="300">


```
tv https://www.youtube.com/watch?v=…   anything yt-dlp supports
tv ~/videos/film.mkv                   a file or a direct link
tv "rai 1"                             a channel from the lists (tv channels lists them)
tv +5     tv -1     tv goto 1:02:03    jump in the film on air
tv stop
```

Everything can be tested without a TV or a phone: `ringfs` runs under `qemu-arm` on a Linux PC, and two test scripts check it (25 checks) and the whole chain with a simulated TV that pauses. See [docs/setup.md](docs/setup.md#testing-without-a-tv).

## Limits

- **Send first, then open.** A Telefunken TV that opened `live.ts` before any video was sent saw only null packets, said "video format not supported", and kept saying so without reading the file again. Re-exposing the stick (a virtual unplug and replug) fixed it. A week earlier the same TV had shown a black screen while reading the video at the right rate; cause not found.
- **Phones.** The scripts use the older `android_usb` gadget interface (Android 5 era). Phones with the newer ConfigFS gadget need a different `stick-mode.sh`.
- Occasional audio skips; finding a working IPTV link can take several seconds.

## Roadmap

- A short "please wait" video instead of null packets when the TV opens the file with nothing being sent, and a wait instead of null packets when a video ends.
- Apply the calibration profile automatically: stream rate and resolution in `tv`, ring and lead in `ringfs`.
- Start every new video on a keyframe; per-TV encoding options for picky players.
- Measure how long each TV tolerates waiting for data.
- The ESP32-S3 firmware in this repository, and a dedicated stick with high-speed USB and enough RAM, such as a Raspberry Pi Zero 2 W or an ESP32-P4.

## Repository

```
phone/    ringfs.c            the fake stick: FUSE server with the ring buffer
          stickd.sh           service: keeps ringfs running, exposes the stick, listens for commands
          stick-mode.sh       show the phone to the TV as a USB stick
          phone-mode.sh       back to a normal phone (MTP and adb)
          restart-ringfs.sh   swap in a new ringfs without rebooting
          magisk-service.sh   start stickd at boot with Magisk
          stickd.conf.example
server/   tv                  send, change channel, jump, stop
          remote.py           web remote for your phone (port 8771)
          calibrate.py        TV profile from a read log
          usbcast-remote.service
tools/    make_image.py       build the sparse NTFS image
          make_ending.sh      build the fake ending
          export_image.py     copy the sparse image to the phone without the empty gigabytes
          make_test_video.sh  test video for calibration
          test_ringfs.py      25 checks of ringfs under emulation
          test_jump.sh        the whole chain with a simulated TV
          fake_tv.py
docs/     setup.md, how-it-works.md, calibration.md, profiles/
```

## License

MIT, see [LICENSE](LICENSE).
