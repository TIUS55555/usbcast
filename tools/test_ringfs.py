# test_ringfs.py <mounted dir> <image> [real.ts]: automatic checks of ringfs, run with ringfs mounted on
# port 9010 under emulation (unshare -rm + qemu-arm), see the README. With a real MPEG-TS as third
# argument it also checks the two-reader case (reader + prefetcher) and the clock sent to the server.
import os, socket, sys, time, threading, random
mnt, img = sys.argv[1], sys.argv[2]
BASE, LIM, PORT = 17247502336, 17110847448, 9010
NUL = bytes([0x47,0x1F,0xFF,0x10]) + b"\xff"*184
def nulls(p, n): return bytes(NUL[(p+i) % 188] for i in range(n))
f = os.open(mnt + "/disk.img", os.O_RDWR)
ref = os.open(img, os.O_RDONLY)
results = []
def ok(c, m): results.append(c); print(("OK  " if c else "NO  ") + m)
def rd(pos, n):
    t = time.time(); d = os.pread(f, n, pos); return d, time.time() - t
# 1: outside live.ts = the image
for pos in (0, 1 << 20, BASE - 4096, BASE + LIM, os.lseek(ref, 0, 2) - 65536):
    ok(rd(pos, 4096)[0] == os.pread(ref, 4096, pos), f"image at {pos:#x}")
# 2: live.ts with no session = null packets
d, t = rd(BASE + 1000, 8192); ok(d == nulls(1000, 8192) and t < 0.5, f"null packets with no session ({t:.2f}s)")
# 3: a session, 20 MB at ~4 MB/s
random.seed(1); data = random.randbytes(20 << 20)
s = socket.create_connection(("127.0.0.1", PORT))
def send():
    for i in range(0, len(data), 256 << 10):
        s.sendall(data[i:i + (256 << 10)]); time.sleep(0.0625)
th = threading.Thread(target=send); th.start()
time.sleep(1)
d, t = rd(BASE, 65536); ok(d == data[:65536], f"start of live.ts ({t:.2f}s)")
d, t = rd(BASE + (3 << 20), 65536); ok(d == data[3 << 20:(3 << 20) + 65536] and 0.4 < t < 1.9, f"constant rate: 3 MB visible after ~2.3 s ({t:.2f}s)")
d, t = rd(BASE + (500 << 20), 4096); ok(d == nulls(500 << 20, 4096) and t < 0.5, f"far probe: null packets at once ({t:.2f}s)")
th.join(); time.sleep(0.3)
d, t = rd(BASE + (20 << 20) - 100, 4096); ok(d[:100] == data[-100:] and t > 1.5, f"past the end while connected: full wait ({t:.2f}s)")
s.close(); time.sleep(0.3)
d, t = rd(BASE, 20 << 20); ok(d == data, f"connection closed: all 20 MB right and at once ({t:.2f}s)")
d, t = rd(BASE + (20 << 20), 4096); ok(d == nulls(20 << 20, 4096) and 1.5 < t < 2.5, f"just ended: waits for more, then null packets ({t:.2f}s)")
# 4: channel change while the TV reads: the new video continues from the furthest point read
front = ((20 << 20) + 4096 + (512 << 10) + 187) // 188 * 188   # half a MB ahead of the reader
s = socket.create_connection(("127.0.0.1", PORT)); new = random.randbytes(1 << 20); s.sendall(new); time.sleep(0.5)
ok(s.recv(64).startswith(b"C "), "channel change: ringfs answers C <clock>")
d, t = rd(BASE + front, 65536); ok(d == new[:65536], f"channel change: the new video half a MB ahead of the reader ({t:.2f}s)")
d, _ = rd(BASE + (20 << 20) - 4096, 4096); ok(d == data[-4096:], "channel change: the old video before it stays")
s.close()
# 5: TV paused (no reads for 10 s, the last one in live.ts): still a channel change;
# TV left the video (it read the folder): a new session from the start
time.sleep(10.5)
s = socket.create_connection(("127.0.0.1", PORT)); ok(s.recv(64).startswith(b"C "), "TV paused for 10 s: channel change")
s.close(); time.sleep(0.3)
rd(0x105000, 4096)
s = socket.create_connection(("127.0.0.1", PORT)); ok(s.recv(64).startswith(b"S "), "TV in the folder: new session")
s.sendall(b"\x47" * 188 * 10); time.sleep(0.3)
d, _ = rd(BASE, 1880); ok(d == b"\x47" * 1880, "TV left the video: new session from the start")
s.close()
# 6: writes outside live.ts reach the image, inside they are discarded
old = os.pread(ref, 512, 4096)
os.pwrite(f, b"\xAB" * 512, 4096); ok(os.pread(ref, 512, 4096) == b"\xAB" * 512, "write to the metadata")
os.pwrite(f, old, 4096)
os.pwrite(f, b"\xCD" * 512, BASE + 4096); ok(os.pread(ref, 512, BASE + 4096) != b"\xCD" * 512, "write into live.ts discarded")
# 7: like some TVs, a reader and a prefetcher alternating on a real MPEG-TS; on a change the new video
# starts half a MB ahead of the reader and ringfs sends the clock (PCR) where the reader is
if len(sys.argv) > 3:
    ts = open(sys.argv[3], "rb").read()[:12 << 20]
    def pcr_before(pos):
        p = pos // 188 * 188
        while p >= 188:
            p -= 188; b = ts[p:p + 12]
            if b[0] == 0x47 and b[3] & 0x20 and b[4] >= 7 and b[5] & 0x10:
                return ((b[6] << 25) | (b[7] << 17) | (b[8] << 9) | (b[9] << 1) | (b[10] >> 7)) // 90
    time.sleep(10.5); rd(0x105000, 4096)
    s = socket.create_connection(("127.0.0.1", PORT)); s.recv(16); s.sendall(ts); time.sleep(1)
    reader, prefetch = 256 << 10, (256 << 10) + (3 << 20)
    for _ in range(12):
        rd(BASE + reader, 65536); reader += 65536
        rd(BASE + prefetch, 65536); prefetch += 65536
        time.sleep(0.1)
    s2 = socket.create_connection(("127.0.0.1", PORT)); answer = s2.recv(32).decode().split()
    new = random.randbytes(1 << 20); s2.sendall(new); time.sleep(0.5)
    expected = (reader + (512 << 10) + 187) // 188 * 188
    d, t = rd(BASE + expected, 65536); ok(d == new[:65536], f"two readers: the new video half a MB ahead of the reader ({t:.2f}s)")
    ok(answer[0] == "C" and abs(int(answer[1]) - pcr_before(reader)) < 50, f"two readers: clock where the reader is ({answer} vs {pcr_before(reader)})")
    s.close(); s2.close()
# 8: a film arrives much faster than real time: the TV may read up to 1.5 MB from the last byte
# (the remote's fast forward has the received minutes), not only at the constant rate
time.sleep(10.5); rd(0x105000, 4096)
packets = lambda seed, n: b"".join(bytes([0x47]) + random.Random(seed + i).randbytes(187) for i in range(n))
film = packets(10, (40 << 20) // 188)
s = socket.create_connection(("127.0.0.1", PORT)); s.recv(16); s.sendall(film); time.sleep(1)
d, t = rd(BASE + (30 << 20), 65536); ok(d == film[30 << 20:(30 << 20) + 65536] and t < 0.5, f"film: 30 MB ahead readable at once ({t:.2f}s)")
# 9: after a channel change the TV reopens live.ts from the start: the incoming video restarts there, aligned
s2 = socket.create_connection(("127.0.0.1", PORT)); ok(s2.recv(64).startswith(b"C "), "film: a jump is a channel change")
s.close(); s2.sendall(packets(20, 20000)); time.sleep(2.5)
new = packets(30, (3 << 20) // 188)
threading.Timer(0.3, lambda: s2.sendall(b"\x12" * 100 + new)).start()
d, t = rd(BASE + 188 * 10, 4096); ok(d == new[1880:1880 + 4096], f"reopening: the incoming video from the start of the file, aligned ({t:.2f}s)")
s2.close()
print(f"{sum(results)}/{len(results)} checks passed")
sys.exit(0 if all(results) else 1)
