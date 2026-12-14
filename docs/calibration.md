# Calibration

A USB stick that streams has to keep up with the way a TV reads, and TVs read very differently. Calibration measures one TV from a test viewing and says what a stick needs for it: how much memory, how much lead, how much USB bandwidth.

## Calibrating a TV

1. Make the test video: a test pattern with a seconds counter and a short beep every second, 15 minutes long.
   ```bash
   tools/make_test_video.sh calibration.mp4 900
   ```
2. Send it **before** the TV opens `live.ts`: `tv calibration.mp4`.
3. On the TV open `live.ts` and let it play for at least 10 minutes **without touching the remote**. Note whether the picture is smooth, whether the counter advances evenly and whether you hear the beep.
4. Save the log from the moment the TV opened the file. On the phone, the lines after time `T` (in ms, from the first `S` or `A` line of this viewing):
   ```bash
   adb shell "/data/local/tmp/busybox awk '\$2>T' /data/local/tmp/ringfs.log" > mytv.log
   ```
5. Run the calibration:
   ```bash
   server/calibrate.py mytv.log --base <LIVE_OFFSET> --usb 30000 --ring 128 --profile mytv.txt
   ```
   `--usb` and `--ring` describe the stick (here the Galaxy J3: about 30 MB/s and 128 MB) and only matter for the verdict.

## What it measures

The log is split into sessions (one per connection of the server, or a restart of `ringfs`), and each session into stretches:

1. Contiguous reads less than 100 ms apart are merged into blocks: what the TV asked for at once.
2. A block more than 64 MB (`--jump`) away from the furthest point already read starts a new stretch: that is a jump, not a re-read.
3. Stretches shorter than 60 seconds (`--min`) or reading less than 50 KB/s are not viewings and are dropped.
4. In each stretch, 10-second windows are left out when the reading front advances faster than 1.6 times real time (fast forward on the remote) or the TV got null packets (it was past the data).
5. The first 10 seconds are measured apart, as the **opening**: many TVs fill a large buffer when they open a file.

On what is left:

- **blocks**: median and largest size;
- **re-reads**: for every block that starts behind the furthest point already read, how far behind (median and percentiles);
- **amplification**: bytes read divided by bytes advanced, i.e. how many times each byte is read;
- **front**: how fast the furthest point advances compared with the stream rate (100% = real time);
- waits and null packets the stick gave.

Requirements take the worst stretch, not the average:

```
lead     = largest block + 3.5 s of stream
ring     = re-reads (99th percentile) + lead + 0.5 MB
USB      = amplification × stream rate
opening  = MB read in the first 10 seconds
```

A stick that cannot deliver the opening burst at once works only if the TV is willing to wait for it. How long each TV waits is not measured yet.

The profile is a list of `KEY=value` lines:

| Key | Meaning |
|---|---|
| `BLOCK_MB` | largest block the TV asks for |
| `REREAD_MB` | how far back the TV re-reads (99th percentile) |
| `AMPLIFICATION` | how many times each byte is read |
| `RING_MIN_MB` | ring memory the stick needs |
| `LEAD_MB` | data the stick must have ahead of the TV |
| `USB_MIN_KBS` | USB bandwidth the stick needs, KB/s |
| `OPENING_MB` | what the TV reads in its first 10 seconds |

## Results so far

At 3.5 Mbit/s, with the Galaxy J3 as the stick ([profiles](profiles)):

| TV | Viewing | Opening | Blocks | Re-reads | Each byte | Ring | USB |
|---|---|---|---|---|---|---|---|
| TV 1 | 2.8 h | 45 MB | 0.4 MB, up to 0.6 | almost every block, up to 12 MB back | 4.2× | 14 MB | 1.8 MB/s |
| Telefunken (older smart TV) | 10 min | 42 MB in one 35 MB block | 0.4 MB, up to 0.6 | one block in four, always ~29 MB back | 1.2× | 32 MB | 0.5 MB/s |
| Akai (Android TV) | 10 min | 1–4 MB | 0.25 MB, up to 1 | under 1 MB | 1.0× | 4 MB | 0.42 MB/s |

Three TVs, three behaviours. TV 1 re-reads constantly and needs bandwidth; the Telefunken re-reads from far back and needs memory; the Akai reads like a well-behaved file player and would run on a much smaller stick. Why the Telefunken always goes back the same 29 MB (about 70 seconds of video) is not known; one guess, not verified, is that it reads audio and video at two different points.

## Before calibration existed

A first version counted every backward move as a re-read. On a log with jumps and fast forward it asked for a 555 MB ring for a TV that plays fine on 128 MB. Separating jumps and fast runs from normal reading brought the same log down to 38 MB, and the 2.8-hour viewing of TV 1 to 14 MB, in line with what had been estimated by hand.
