#!/usr/bin/env python3
"""Calibration: from the read log of ringfs (lines "R <ms> <hex position> <hex bytes> [a|n]") work out
how a TV reads a USB stick, and what a stick needs so that the video never stalls on that TV.

    calibrate.py <log> [--base 0x404000000] [--rate 3500000] [--usb KB/s] [--ring MB] [--profile out.txt]

--base     offset of live.ts in the image (LIVE_OFFSET printed by make_image.py)
--rate     bit/s of the stream during the recording (the mux rate of tv)
--usb      KB/s the stick can deliver, --ring MB of ring it has (the Galaxy J3: ~30000 and 128):
           only for the final verdict
--profile  write the TV profile here (KEY=value lines)

The log is split into sessions (one per server connection, or a restart of ringfs), and each session
into stretches: a move of more than --jump MB is a jump, not a re-read. In each stretch, 10-second
windows where the reading front runs faster than 1.6x real time (fast forward on the remote) or the
TV got null packets are left out, and the first 10 s (the opening, where many TVs fill a buffer) are
measured apart. On the rest it measures:
  - blocks: how much the TV asks for at a time (contiguous reads merged);
  - re-reads: how far back the TV starts reading from the furthest point already read;
  - front: how fast the furthest point advances, against the stream rate (real time);
  - amplification: how many times each byte is read;
  - waits (a) and null packets (n) the stick gave.
From these: ring memory, lead ahead of the TV and USB bandwidth the stick needs, and the highest
stream rate a given stick can sustain with that TV."""
import argparse, statistics

ap = argparse.ArgumentParser()
ap.add_argument("log")
ap.add_argument("--rate", type=float, default=3500000, help="bit/s of the stream")
ap.add_argument("--base", type=lambda s: int(s, 0), default=0x404000000, help="offset of live.ts in the image")
ap.add_argument("--usb", type=float, default=0, help="KB/s the stick can deliver")
ap.add_argument("--ring", type=float, default=0, help="MB of ring the stick has")
ap.add_argument("--min", type=int, default=60, help="minimum seconds of reading for a stretch to count")
ap.add_argument("--jump", type=float, default=64, help="MB beyond which a move is a jump, not a re-read")
ap.add_argument("--profile", help="write the TV profile here")
a = ap.parse_args()
MB = 2 ** 20
LIVE = 1 << 33                       # beyond 8 GB into live.ts: fake ending and far probes, not the video


def quantile(v, q):
    v = sorted(v)
    return v[min(len(v) - 1, int(q * len(v)))] if v else 0


# sessions: split at every S/C/A/F line and when the clock restarts (ringfs restarted)
sessions, cur, last = [], [], -1
for line in open(a.log, errors="ignore"):
    r = line.split()
    if len(r) < 2 or not r[1].isdigit():
        continue
    t = int(r[1])
    if r[0] in ("S", "C", "A", "F") or t < last - 10000:
        if cur:
            sessions.append(cur)
        cur = []
    last = t
    if r[0] == "R" and len(r) >= 4:
        pos, n = int(r[2], 16), int(r[3], 16)
        if a.base <= pos < a.base + LIVE:
            cur.append((t, pos - a.base, n, r[4] if len(r) > 4 else ""))
if cur:
    sessions.append(cur)

RATE = a.rate / 8
profiles, n_jumps, n_runs = [], 0, 0
for s in sessions:
    # contiguous reads less than 100 ms apart = one block asked by the TV
    blocks = []
    for t, p, n, note in s:
        b = blocks[-1] if blocks else None
        if b and b[1] + b[2] == p and t - b[4] < 100:
            b[2] += n; b[4] = t; b[3] += note
        else:
            blocks.append([t, p, n, note, t])
    stretches, front = [], 0
    for b in blocks:
        if not stretches or abs(b[1] - front) > a.jump * MB:
            if stretches:
                n_jumps += 1
            stretches.append([]); front = b[1]
        stretches[-1].append(b)
        front = max(front, b[1] + b[2])
    for st in stretches:
        duration = (st[-1][4] - st[0][0]) / 1000
        if len(st) < 20 or duration < a.min:
            continue
        if sum(b[2] for b in st) / duration < 50 * 1024:
            continue                                         # under 50 KB/s: not a viewing
        t0 = st[0][0]
        opening = [b for b in st if b[0] - t0 < 10000]
        # front per 10 s window: fast-forward runs are left out
        windows, front = {}, 0
        for b in st:
            w = windows.setdefault((b[0] - t0) // 10000, [front, front, ""])
            front = max(front, b[1] + b[2]); w[1] = front; w[2] += b[3]
        runs = {k for k, (f0, f1, note) in windows.items()
                if k > 0 and (f1 - f0 > 1.6 * RATE * 10 or "n" in note)}
        n_runs += len(runs)
        normal = [b for b in st if b[0] - t0 >= 10000 and (b[0] - t0) // 10000 not in runs]
        if len(normal) < 20:
            continue
        front, back, chosen = st[0][1], [], {id(b) for b in normal}
        for b in st:
            if id(b) in chosen and b[1] < front:
                back.append((front - b[1]) / MB)
            front = max(front, b[1] + b[2])
        seconds = (len(windows) - 1 - len(runs)) * 10 or 10
        read = sum(b[2] for b in normal) / MB
        advanced = sum(f1 - f0 for k, (f0, f1, _) in windows.items() if k > 0 and k not in runs) / MB
        per_window = {}
        for b in normal:
            per_window[(b[0] - t0) // 10000] = per_window.get((b[0] - t0) // 10000, 0) + b[2]
        speed = [v / 10 / 1024 for v in per_window.values()] or [0]
        pr = dict(
            start=t0 / 1000, duration=duration, blocks=len(normal), runs=len(runs),
            opening_mb=sum(b[2] for b in opening) / MB, opening_max=max(b[2] for b in opening) / MB,
            block50=quantile([b[2] for b in normal], .5) / MB, block_max=max(b[2] for b in normal) / MB,
            back50=quantile(back, .5), back90=quantile(back, .9), back99=quantile(back, .99),
            back_max=max(back or [0]), rereads=len(back) / len(normal),
            front_kbs=advanced * 1024 / seconds, read_kbs=read * 1024 / seconds,
            amplification=read / advanced if advanced else float("inf"),
            speed90=quantile(speed, .9), waits=sum("a" in b[3] for b in normal), nulls=sum("n" in b[3] for b in st))
        profiles.append(pr)
        print(f"stretch at {pr['start']:.0f} s, {duration:.0f} s ({len(runs) * 10} s of fast runs left out), "
              f"{len(normal)} blocks, stream at {a.rate / 1e6:.1f} Mbit/s")
        print(f"  opening: {pr['opening_mb']:.1f} MB in the first 10 s, largest block {pr['opening_max']:.2f} MB")
        print(f"  blocks: median {pr['block50']:.2f} MB, largest {pr['block_max']:.2f} MB")
        print(f"  re-reads: {pr['rereads']:.0%} of blocks; back median {pr['back50']:.2f} MB, "
              f"90% {pr['back90']:.2f}, 99% {pr['back99']:.2f}, max {pr['back_max']:.2f} MB "
              f"(99% = {pr['back99'] * MB / RATE:.0f} s of video)")
        print(f"  front {pr['front_kbs']:.0f} KB/s of {RATE / 1024:.0f} needed ({pr['front_kbs'] * 1024 / RATE:.0%} of real time); "
              f"reading {pr['read_kbs']:.0f} KB/s, 90% of windows up to {pr['speed90']:.0f} KB/s; "
              f"each byte read {pr['amplification']:.1f} times")
        print(f"  waits {pr['waits']}, null reads {pr['nulls']} (including fast runs)")

print(f"\njumps left out {n_jumps}, fast-run windows left out {n_runs}")
if not profiles:
    raise SystemExit("no stretch long enough in the log")

# verdict: requirements take the worst stretch, not the average. Re-reads are kept in MB (on the TVs
# measured they do not shrink at a lower rate)
back = max(p["back99"] for p in profiles)
block = max(p["block_max"] for p in profiles)
ampl = statistics.median(p["amplification"] for p in profiles)
opening = max(p["opening_mb"] for p in profiles)
lead = block + 3.5 * RATE / MB                               # a whole block beyond a 3.5 s reserve
ring = back + lead + 0.5
usb = ampl * RATE / 1024
print("\nThis TV needs, at %.1f Mbit/s:" % (a.rate / 1e6))
print(f"  ring memory >= {ring:.1f} MB (re-reads up to {back:.1f} MB + lead {lead:.1f} MB + margin)")
print(f"  lead ahead of the TV >= {lead:.1f} MB (blocks up to {block:.1f} MB)")
print(f"  USB bandwidth >= {usb:.0f} KB/s (each byte read {ampl:.1f} times)")
print(f"  at opening it reads up to {opening:.1f} MB in 10 s: a stick that cannot give that at once works "
      "only if the TV is willing to wait (not measured yet)")
saturated = [p for p in profiles if a.usb and p["speed90"] > 0.85 * a.usb]
if saturated:
    print(f"  warning: in {len(saturated)} stretches reading sits at the USB ceiling ({a.usb:.0f} KB/s): "
          "the measured amplification is inflated by the re-reads of a TV left without data")
if a.usb and a.ring:
    ok_usb, ok_ring = usb <= 0.8 * a.usb, ring <= a.ring
    print(f"Stick with {a.usb:.0f} KB/s and {a.ring:.0f} MB: bandwidth {'yes' if ok_usb else 'NO'}, memory {'yes' if ok_ring else 'NO'}")
    # highest rate: bandwidth and memory scale with the rate only in part (re-reads in MB), cautious estimate
    r_usb = 0.8 * a.usb * 1024 / ampl * 8
    r_ring = (a.ring - back - block - 0.5) * MB / 3.5 * 8 if a.ring > back + block + 0.5 else 0
    top = min(r_usb, r_ring)
    print(f"  highest rate estimated: {'over 20' if top > 20e6 else '%.1f' % (top / 1e6)} Mbit/s "
          f"(bandwidth limit {min(r_usb, 99e6) / 1e6:.1f}, memory limit {min(r_ring, 99e6) / 1e6:.1f})")
if a.profile:
    with open(a.profile, "w") as f:
        f.write(f"# TV profile from {a.log}, {len(profiles)} stretches, stream at {a.rate / 1e6:.1f} Mbit/s\n")
        f.write(f"BLOCK_MB={block:.2f}\nREREAD_MB={back:.2f}\nAMPLIFICATION={ampl:.2f}\n")
        f.write(f"RING_MIN_MB={ring:.1f}\nLEAD_MB={lead:.1f}\nUSB_MIN_KBS={usb:.0f}\nOPENING_MB={opening:.1f}\n")
