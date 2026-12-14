#!/usr/bin/env python3
"""Build the sparse NTFS image for USBcast: a large volume holding one live.ts, contiguous and very
long, without writing its data (on the phone it takes only the space of the metadata).

    make_image.py <image.img> <volume GB> <ending.ts>

Steps: mkntfs on a sparse file, live.ts created by ntfscp with one cluster, then its data run rewritten
by hand (one extent as long as the largest free space), the clusters marked as used in $Bitmap, the
sizes updated (MFT record and directory index). The fake ending (make_ending.sh) goes at the end of
live.ts, 16 MB of null packets at its start. Needs mkntfs, ntfscp (ntfs-3g) and sfdisk.
Prints LIVE_OFFSET and LIVE_BYTES for stickd.conf (the partition starts at 1 MiB).
"""
import os, struct, subprocess, sys

img, gb, ending = sys.argv[1], int(sys.argv[2]), sys.argv[3]
P_OFF = 1024 * 1024
part = img + ".part"
for p in (img, part):
    if os.path.exists(p):
        os.remove(p)
with open(part, "wb") as f:
    f.truncate(gb * 1024**3 - P_OFF)
subprocess.run(["mkntfs", "-F", "-Q", "-p", "2048", "-L", "TVNTFS", part], check=True, capture_output=True)
with open(img + ".seed", "wb") as f:
    f.write(b"\0" * 4096)
subprocess.run(["ntfscp", part, img + ".seed", "live.ts"], check=True, capture_output=True)
os.remove(img + ".seed")

f = open(part, "r+b")
boot = f.read(512)
cl = struct.unpack_from("<H", boot, 11)[0] * boot[13]
tot_cl = struct.unpack_from("<Q", boot, 0x28)[0] // boot[13]
mft_lcn = struct.unpack_from("<Q", boot, 0x30)[0]
REC = 1024


def read_record(n):
    f.seek(mft_lcn * cl + n * REC)
    r = bytearray(f.read(REC))
    assert r[:4] == b"FILE"
    uo, un = struct.unpack_from("<HH", r, 4)
    for i in range(1, un):
        r[i * 512 - 2:i * 512] = r[uo + 2 * i:uo + 2 * i + 2]
    return r


def write_record(n, r):
    uo, un = struct.unpack_from("<HH", r, 4)
    usn = (struct.unpack_from("<H", r, uo)[0] + 1) & 0xFFFF or 1
    struct.pack_into("<H", r, uo, usn)
    for i in range(1, un):
        r[uo + 2 * i:uo + 2 * i + 2] = r[i * 512 - 2:i * 512]
        struct.pack_into("<H", r, i * 512 - 2, usn)
    f.seek(mft_lcn * cl + n * REC)
    f.write(r)


def attributes(r):
    o = struct.unpack_from("<H", r, 0x14)[0]
    while True:
        t, ln = struct.unpack_from("<II", r, o)
        if t == 0xFFFFFFFF:
            return
        yield o, t, ln
        o += ln


def runlist(r, o):
    mp = o + struct.unpack_from("<H", r, o + 0x20)[0]
    runs, lcn = [], 0
    while r[mp]:
        h = r[mp]; ls, os_ = h & 15, h >> 4
        ln = int.from_bytes(r[mp + 1:mp + 1 + ls], "little")
        lcn += int.from_bytes(r[mp + 1 + ls:mp + 1 + ls + os_], "little", signed=True)
        runs.append((lcn, ln)); mp += 1 + ls + os_
    return runs


def encode_runs(runs):
    out, prev = bytearray(), 0
    for lcn, ln in runs:
        d = lcn - prev
        lb = ln.to_bytes((ln.bit_length() + 8) // 8, "little")
        ob = d.to_bytes(max(1, (d.bit_length() + 8) // 8), "little", signed=True)
        out += bytes([(len(ob) << 4) | len(lb)]) + lb + ob
        prev = lcn
    return out + b"\x00"


def read_data(runs, n_byte):
    out = bytearray()
    for lcn, ln in runs:
        f.seek(lcn * cl); out += f.read(ln * cl)
    return out[:n_byte]


def write_data(runs, data):
    pos = 0
    for lcn, ln in runs:
        k = min(len(data) - pos, ln * cl)
        if k <= 0:
            break
        f.seek(lcn * cl); f.write(data[pos:pos + k]); pos += k


# $Bitmap (record 6): largest free space
r6 = read_record(6)
at6 = [o for o, t, _ in attributes(r6) if t == 0x80][0]
bm_runs = runlist(r6, at6)
bm = read_data(bm_runs, (tot_cl + 7) // 8)
best, start, i = (0, 0), None, 0
while i < tot_cl:
    free = not (bm[i >> 3] >> (i & 7)) & 1
    if free and start is None:
        start = i
    if (not free or i == tot_cl - 1) and start is not None:
        end = i if not free else i + 1
        if end - start > best[1]:
            best = (start, end - start)
        start = None
    i += 1
lcn0, n_cl = best[0], best[1] - 16          # a small margin
for c in range(lcn0, lcn0 + n_cl):
    bm[c >> 3] |= 1 << (c & 7)
write_data(bm_runs, bytes(bm))

# find live.ts
n_live = None
for n in range(16, 256):
    try:
        r = read_record(n)
    except AssertionError:
        continue
    if "live.ts".encode("utf-16-le") in r:
        n_live = n
        break
r = read_record(n_live)
ending_bytes = open(ending, "rb").read()
size = n_cl * cl // 188 * 188                         # a multiple of 188 that fits the clusters
at = [o for o, t, _ in attributes(r) if t == 0x80][0]
nonres = r[at + 8]
assert nonres, "live.ts is still resident"
old_runs = runlist(r, at)
mp_off = struct.unpack_from("<H", r, at + 0x20)[0]
mp = encode_runs([(lcn0, n_cl)])
new_len = (mp_off + len(mp) + 7) // 8 * 8
old_len = struct.unpack_from("<I", r, at + 4)[0]
used = struct.unpack_from("<I", r, 0x18)[0]
after = bytes(r[at + old_len:used])
attr = bytearray(r[at:at + mp_off]) + mp
attr += b"\x00" * (new_len - len(attr))
struct.pack_into("<I", attr, 4, new_len)
struct.pack_into("<Q", attr, 0x18, n_cl - 1)
struct.pack_into("<QQQ", attr, 0x28, n_cl * cl, size, size)
r[at:at + new_len + len(after)] = attr + after
struct.pack_into("<I", r, 0x18, at + new_len + len(after))
for o, t, _ in attributes(r):
    if t == 0x30:
        v = o + struct.unpack_from("<H", r, o + 0x14)[0]
        struct.pack_into("<QQ", r, v + 0x28, n_cl * cl, size)
write_record(n_live, r)
# free in $Bitmap the cluster ntfscp had used
bm = bytearray(read_data(bm_runs, (tot_cl + 7) // 8))
for lcn, ln in old_runs:
    for c in range(lcn, lcn + ln):
        bm[c >> 3] &= ~(1 << (c & 7)) & 0xFF
write_data(bm_runs, bytes(bm))

# sizes in the root directory index (INDX)
pat = "live.ts".encode("utf-16-le")
r5 = read_record(5)
if pat in r5:
    v = r5.find(pat) - 0x42
    struct.pack_into("<QQ", r5, v + 0x28, n_cl * cl, size)
    write_record(5, r5)
else:
    at5 = [o for o, t, _ in attributes(r5) if t == 0xA0][0]
    for lcn, ln in runlist(r5, at5):
        for b in range(ln * cl // 4096):
            f.seek(lcn * cl + b * 4096); blk = bytearray(f.read(4096))
            if blk[:4] != b"INDX":
                continue
            uo, un = struct.unpack_from("<HH", blk, 4); usn = blk[uo:uo + 2]
            for i in range(1, un):
                blk[i * 512 - 2:i * 512] = blk[uo + 2 * i:uo + 2 * i + 2]
            j = blk.find(pat)
            if j > 0:
                struct.pack_into("<QQ", blk, j - 0x42 + 0x28, n_cl * cl, size)
                for i in range(1, un):
                    blk[uo + 2 * i:uo + 2 * i + 2] = blk[i * 512 - 2:i * 512]
                    blk[i * 512 - 2:i * 512] = usn
                f.seek(lcn * cl + b * 4096); f.write(blk)

# fake ending at the end, null packets at the start
base = lcn0 * cl
f.seek(base + size - len(ending_bytes)); f.write(ending_bytes)
null_pkt = bytes([0x47, 0x1F, 0xFF, 0x10]) + b"\xff" * 184
f.seek(base); f.write(null_pkt * (16 * 1024 * 1024 // 188))
f.close()

# complete image: MBR + partition at 1 MiB, still sparse
with open(img, "wb") as o:
    o.truncate(gb * 1024**3)
subprocess.run(["bash", "-c", f"echo 'start=2048, type=7' | sfdisk -q {img}"], check=True)
subprocess.run(["dd", f"if={part}", f"of={img}", "bs=1M", "seek=1", "conv=notrunc,sparse", "status=none"], check=True)
os.remove(part)
limit = (size - len(ending_bytes)) // 188 * 188
print(f"live.ts {size} bytes ({size * 8 / 3.5e6 / 3600:.1f} h at 3.5 Mbit/s), from LCN {lcn0}")
print(f"LIVE_OFFSET={base + P_OFF}")
print(f"LIVE_BYTES={limit}")
