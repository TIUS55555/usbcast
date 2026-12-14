#!/usr/bin/env python3
"""export_image.py <image> <dir>: prepare the sparse image for the phone without copying the empty
gigabytes. The directory gets only the pieces holding data (SEEK_DATA/SEEK_HOLE) and install.sh, which on
the phone writes them back in place with dd and sets the size: the file stays sparse.

    export_image.py stick.img pieces
    adb push pieces /data/local/tmp/pieces
    adb shell "su -c 'cd /data/local/tmp/pieces && sh install.sh /data/local/tmp/stick.img'"
"""
import os, sys

img, out_dir = sys.argv[1], sys.argv[2]
B = 4096
os.makedirs(out_dir, exist_ok=True)
fd = os.open(img, os.O_RDONLY)
size = os.fstat(fd).st_size
assert size % B == 0, "the image size must be a multiple of 4096"
lines, pos, total = [], 0, 0
while pos < size:
    try:
        a = os.lseek(fd, pos, os.SEEK_DATA)
    except OSError:
        break
    z = os.lseek(fd, a, os.SEEK_HOLE)
    a, z = a // B * B, min(size, (z + B - 1) // B * B)
    name = f"p{a:012x}.bin"
    with open(os.path.join(out_dir, name), "wb") as o:
        o.write(os.pread(fd, z - a, a))
    lines.append(f"$DD if={name} of=\"$IMG\" bs={B} seek={a // B} conv=notrunc 2>/dev/null || exit 1")
    total += z - a
    pos = z
with open(os.path.join(out_dir, "install.sh"), "w", newline="\n") as o:
    o.write("#!/system/bin/sh\n# install.sh <image>: writes the pieces of the sparse image back in place (export_image.py)\n")
    o.write('IMG=${1:?path of the image file}\nDD="${DD:-/data/local/tmp/busybox dd}"\n')
    o.write('rm -f "$IMG"\n')
    o.write("\n".join(lines) + "\n")
    o.write(f"$DD if=/dev/zero of=\"$IMG\" bs={B} seek={size // B} count=0 2>/dev/null || exit 1\n")
    o.write(f'echo "image ready: {size} bytes, {len(lines)} pieces with data"\n')
print(f"{len(lines)} pieces, {total / 2**20:.1f} MB of data in {size / 2**30:.1f} GB")
