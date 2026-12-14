# fake_tv.py <mounted dir>: plays the TV for test_jump.sh. Reads live.ts at 3x real time for 20 s, pauses
# 12 s, resumes at 1x for 15 s, then prints the stream clock (PCR) where it reads: after a jump during
# the pause the clock must continue with no gaps.
import os, sys, time
BASE = 17247502336; f = os.open(sys.argv[1] + "/disk.img", os.O_RDONLY)
pos = 0
def read_for(sec, speed):
    global pos
    end = time.time() + sec
    while time.time() < end:
        os.pread(f, 65536, BASE + pos); pos += 65536; time.sleep(65536 / (speed * 1500000 / 8))
time.sleep(3); read_for(20, 3); print("paused at", pos, flush=True)
time.sleep(12); print("resumed", flush=True); read_for(15, 1)
# PCR around the point read
at = (pos - (1 << 20)) // 188 * 188
d = os.pread(f, 1 << 20, BASE + at)
pcr = []
for i in range(0, len(d) - 12, 188):
    b = d[i:i + 12]
    if b[0] == 0x47 and b[3] & 0x20 and b[4] >= 7 and b[5] & 0x10:
        pcr.append(((b[6] << 25) | (b[7] << 17) | (b[8] << 9) | (b[9] << 1) | (b[10] >> 7)) / 90000)
print("clock where it reads now: %.1f .. %.1f s" % (pcr[0], pcr[-1]), "position", pos, flush=True)
