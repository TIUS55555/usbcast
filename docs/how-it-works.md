# How it works

## The disk image

`tools/make_image.py <image> <GB> <ending.ts>` builds the volume the TV sees:

1. `mkntfs` on a sparse file, label `TVNTFS`; `ntfscp` creates `live.ts` with a single cluster.
2. The data run of `live.ts` is rewritten by hand: one extent as long as the largest free space. Its clusters are marked as used in `$Bitmap`, and the size is updated in the MFT record and in the root directory index.
3. The first 16 MB of `live.ts` are filled with MPEG-TS null packets; the fake ending is written at its end.
4. An MBR with one partition at 1 MiB goes in front. The file stays sparse.

It prints `LIVE_OFFSET` (where `live.ts` starts in the image) and `LIVE_BYTES` (bytes of video before the fake ending). For 32 GB, `live.ts` is 17 GB: about 11 hours at 3.5 Mbit/s.

**The fake ending** (`tools/make_ending.sh`) is three seconds of test pattern encoded with the same PIDs as the stream (PMT 0x1000, video 0x100), whose timestamps start at the real duration of the file at the stream's mux rate (`-output_ts_offset`). TVs that read the end of a file to learn its duration then get it right, and with it the mapping between positions and time. An early version used 7200 s on a 17 GB file, and the TV placed positions badly.

## ringfs

```
ringfs <dir> <image> <live offset> <live bytes> <port> [wait ms]
```

`ringfs` mounts `<dir>` through FUSE with one file, `disk.img`, as large as `<image>`; the USB gadget's LUN points to it. It talks to `/dev/fuse` directly (FUSE protocol 7.22, the J3 runs kernel 3.10) and on ARM it makes system calls directly, so it needs neither libfuse nor a C library. One process does everything with `poll` on `/dev/fuse`, the listening socket and the connection. The file is opened with direct I/O, so every read of the TV reaches it.

Constants, at the top of `ringfs.c`:

| Name | Value | Meaning |
|---|---|---|
| `RING` | 128 MB | ring buffer size: about 5 minutes at 3.5 Mbit/s |
| `AHEAD` | 96 MB | most data accepted ahead of the TV; beyond it, TCP holds the server back |
| `RATE` | 3.5 Mbit/s | constant rate at which bytes are made visible to the TV (the ffmpeg `-muxrate`) |
| `HEADSTART` | 2 MB | visible at once when a session starts |
| `RESERVE` | 1.5 MB | for a live source, the TV stays this far behind the last byte received |
| `FILM` | 24 MB | when data runs this far ahead of the constant rate, it is a film: the TV may read up to `RESERVE` from the last byte |
| `NEAR` | 32 MB | a read within this distance of the visible end waits for the data; further away it is a probe and gets null packets at once |
| wait | 2000 ms | how long a read for missing bytes waits before getting null packets |

**Where reads go.** Outside `live.ts` (partition table, NTFS metadata, fake ending): the image file, where writes also go, because some TVs write to the volume. Inside `live.ts`: the ring if the bytes are there, null packets otherwise, never zeros. Writes inside `live.ts` are discarded.

**Pacing.** A live source arrives in bursts; if the TV could read everything at once it would drain the ring and then starve. So bytes become visible at the constant rate, starting from `HEADSTART`. A film arrives three or four times faster than real time, and holding it back would only make the remote's fast forward useless; once the data is `FILM` ahead of the constant rate, the TV may read almost up to the last byte.

**Two readers.** Some TVs read at two points: the player, and a prefetcher about 20 seconds ahead. `ringfs` keeps the last 64 reads and recognises this pattern: on a channel change the new video is placed after the player, not after the prefetcher, and the prefetcher's reads wait at most 300 ms so they do not delay the player.

## Sessions

On every TCP connection on `<port>`, `ringfs` first writes one line to the server, then reads the video until the server closes the connection.

| Line | When | Where the new video goes |
|---|---|---|
| `S 0` | the TV's last read was outside `live.ts`: folder browsing, or sector 0 after power on | the start of `live.ts` |
| `C <ms>` | the TV's last read was inside `live.ts`, however long ago | 512 KB ahead of the TV's reading point; `<ms>` is the stream clock (PCR) there |

For `C`, `server/tv` passes `<ms>/1000` to ffmpeg's `-output_ts_offset` and sets `-mpegts_flags +initial_discontinuity`, so the TV sees one continuous stream with a discontinuity flag where the content changes.

The rule "last read inside `live.ts`" matters because while paused a TV reads nothing at all. An earlier rule, "a read in the last 5 seconds", treated a paused TV as gone, and a jump started the video from the beginning of the file.

**Reopening.** If the TV reads the start of `live.ts` again after more than 2 seconds of silence while the start no longer holds the current video (after a channel change, or after more than one ring of data), the incoming video restarts at the start of the file, aligned to the first packet boundary. The log shows `A`.

## What TVs do

From the logs of the TVs measured so far:

- While paused they read nothing; pauses of 45, 161 and 177 seconds were followed by reading from the same point.
- Leaving the video, they read the folder, outside `live.ts`. Switched on, they read sector 0.
- Opening the file, they read the start of `live.ts`, then the fake ending, then the start again. Some read 30–45 MB in the first seconds.
- The remote's fast forward reads ahead quickly. Past the data received, the TV gets null packets and keeps running.
- One TV re-read up to 12 MB behind its reading point, reading every byte four times on average; another re-read one block in four from 29 MB back; another read every byte once.

## The server side

`server/tv` converts any source to one format: H.264 Main, 720p, 30 fps, 2.8 Mbit/s video; AAC stereo 160 kbit/s; MPEG-TS with a constant mux rate of 3.5 Mbit/s and fixed PIDs. Audio is loudness-normalised, and 5.1 is downmixed to stereo with the centre channel (dialogue) louder. YouTube and similar sites go through yt-dlp into two pipes, since YouTube refuses ffmpeg directly; files and direct links go straight to ffmpeg, which also makes jumps possible with `-ss`. Live channels come from the lists of `remote.py`: `tv` tries each link with that name until one answers.

For jumps it keeps the state of the current send in `~/.usbcast/state`: source, start position, clock at start, start time and kind (film, live, youtube). With the `C` answer of a new connection:

```
position now = start position + (TV clock − clock at start)
```

If `ringfs` answers `S` instead, the position is estimated from the time elapsed since the send began.

## The log

`ringfs` writes one line per event on standard error (`stickd.sh` sends it to `/data/local/tmp/ringfs.log`). Positions and sizes are hexadecimal; times are milliseconds since `ringfs` started.

```
S <ms> 0 0                 new session
C <ms> <pos> <pcr ms>      channel change: where the new video starts, and the clock sent to the server
A <ms> 0 0                 reopening: the incoming video restarts at the start of the file
F <ms> <pos> 0             end of the incoming video (connection closed)
R <ms> <pos> <bytes> [a|n] read; inside live.ts, a = it waited for data, n = it got null packets
W <ms> <pos> <bytes>       write
```

The log restarts with `ringfs`: save it before restarting. `server/calibrate.py` reads this format.
