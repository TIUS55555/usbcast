/* ringfs <dir> <image> <base> <limit> <port> [wait ms]: the fake USB stick with the ring buffer.
 *
 * Mounts with FUSE (talking to /dev/fuse directly, no libfuse) a directory holding one file, disk.img,
 * as large as <image> (the sparse NTFS image made by tools/make_image.py). The kernel's USB mass
 * storage gadget serves that file to the TV, so every read the TV makes arrives here:
 *   - outside live.ts (MBR, NTFS metadata, fake ending): from <image>, where writes go too;
 *   - inside live.ts, i.e. [base, base + limit) in the image: from a 128 MB ring in RAM (~5 min at
 *     3.5 Mbit/s), filled by the video arriving on TCP <port>.
 *
 * Sessions. Each TCP connection is a new video. If the TV is not inside the video (its last read was
 * outside live.ts: folder browsing, or sector 0 after power on) the video starts at the beginning of
 * live.ts and the server gets "S 0". If the TV is inside the video (its last read was in live.ts, even
 * minutes ago: while paused the TV reads nothing) the new video continues right after the point the
 * TV is reading, so channels change and jumps happen without reopening the file; the server gets
 * "C <ms>", the stream clock (PCR) at that point, and continues its timestamps from there. If the TV
 * reopens live.ts from the start while the start no longer holds the current video (after a channel
 * change, or after more than one ring of data), the incoming video restarts at the start of the file.
 *
 * Pacing. The server sends faster than real time: at most AHEAD (96 MB) is accepted beyond the point
 * the TV reads, then TCP holds the server, and 32 MB already watched stay behind. Bytes are shown to
 * the TV at a constant RATE (the stream's mux rate) starting from HEADSTART, so the bursts of a live
 * source stay in the ring instead of draining it. A film arrives much faster than real time: when the
 * data is FILM (24 MB) beyond the constant rate, the TV may read up to RESERVE from the last byte, so
 * the remote's fast forward has the received minutes. A read for bytes not shown yet waits (the TV is
 * "made to wait") up to [wait ms] (2000), then gets null packets. Bytes that left the ring or never
 * arrived are null packets, never zeros. Writes inside live.ts are discarded.
 *
 * Log on standard error, one line per event: S (new session), C (channel change), A (reopening),
 * F (end of the incoming video), R/W (read/write: ms, position in the image, bytes, all hex except ms;
 * for reads inside live.ts "a" if the read waited, "n" if it got null packets).
 *
 * One process: poll on /dev/fuse, the listening socket and the connection. On ARM it makes direct
 * system calls (EABI) and needs no libc; elsewhere it goes through libc so it can be tested
 * (unshare -rm, see tools/test_ringfs.py). */

typedef unsigned char u8;
typedef unsigned short u16;
typedef unsigned int u32;
typedef int s32;
typedef unsigned long long u64;

#ifdef __arm__
static long sc(long n, long a, long b, long c, long d, long e, long f)
{
    register long r0 __asm__("r0") = a, r1 __asm__("r1") = b, r2 __asm__("r2") = c;
    register long r3 __asm__("r3") = d, r4 __asm__("r4") = e, r5 __asm__("r5") = f;
    register long r7 __asm__("r7") = n;
    __asm__ volatile("svc 0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r3), "r"(r4), "r"(r5), "r"(r7) : "memory");
    return r0;
}
enum { SYS_READ = 3, SYS_WRITE = 4, SYS_OPEN = 5, SYS_CLOSE = 6, SYS_MOUNT = 21, SYS_LLSEEK = 140,
       SYS_POLL = 168, SYS_PREAD = 180, SYS_PWRITE = 181, SYS_EXIT = 248, SYS_CLOCK = 263,
       SYS_SOCKET = 281, SYS_BIND = 282, SYS_LISTEN = 284, SYS_ACCEPT = 285, SYS_SETSOCKOPT = 294 };
enum { O_LARGEFILE = 0400000 };
/* 64-bit offsets go in an even register pair: fd, buf, n, (unused), low, high */
static long pread(long fd, void *b, u32 n, u64 off) { return sc(SYS_PREAD, fd, (long)b, n, 0, (long)(u32)off, (long)(off >> 32)); }
static long pwrite(long fd, const void *b, u32 n, u64 off) { return sc(SYS_PWRITE, fd, (long)b, n, 0, (long)(u32)off, (long)(off >> 32)); }
static u64 file_size(long fd) { u64 r = 0; sc(SYS_LLSEEK, fd, 0, 0, (long)&r, 2 /* SEEK_END */, 0); return r; }
#else
#include <errno.h>
#include <sys/syscall.h>
#include <unistd.h>
static long sc(long n, long a, long b, long c, long d, long e, long f)
{
    long r = syscall(n, a, b, c, d, e, f);
    return r < 0 ? -errno : r;
}
enum { SYS_READ = SYS_read, SYS_WRITE = SYS_write, SYS_OPEN = SYS_open, SYS_CLOSE = SYS_close,
       SYS_MOUNT = SYS_mount, SYS_POLL = SYS_poll, SYS_EXIT = SYS_exit_group, SYS_CLOCK = SYS_clock_gettime,
       SYS_SOCKET = SYS_socket, SYS_BIND = SYS_bind, SYS_LISTEN = SYS_listen, SYS_ACCEPT = SYS_accept,
       SYS_SETSOCKOPT = SYS_setsockopt };
enum { O_LARGEFILE = 0 };
static long pread(long fd, void *b, u32 n, u64 off) { return sc(SYS_pread64, fd, (long)b, n, (long)off, 0, 0); }
static long pwrite(long fd, const void *b, u32 n, u64 off) { return sc(SYS_pwrite64, fd, (long)b, n, (long)off, 0, 0); }
static u64 file_size(long fd) { return (u64)sc(SYS_lseek, fd, 0, 2, 0, 0, 0); }
#endif

void *memset(void *d, int c, unsigned long n) { u8 *p = d; while (n--) *p++ = (u8)c; return d; }
void *memcpy(void *d, const void *s, unsigned long n) { u8 *p = d; const u8 *q = s; while (n--) *p++ = *q++; return d; }

static void quit(int c) { sc(SYS_EXIT, c, 0, 0, 0, 0, 0); for (;;) ; }
static unsigned long slen(const char *s) { unsigned long n = 0; while (s[n]) n++; return n; }
static void put(int fd, const char *s) { sc(SYS_WRITE, fd, (long)s, (long)slen(s), 0, 0, 0); }

static u64 parse_u64(const char *s)
{
    u64 v = 0;
    while (*s >= '0' && *s <= '9') v = v * 10 + (unsigned)(*s++ - '0');
    return v;
}

static char *put_hex(char *p, u64 v)
{
    int i, started = 0;
    for (i = 60; i >= 0; i -= 4) {
        int c = (int)((v >> i) & 15);
        if (c || started || i == 0) { *p++ = "0123456789abcdef"[c]; started = 1; }
    }
    return p;
}

static char *put_dec(char *p, u32 v)
{
    char t[12];
    int n = 0;
    do { t[n++] = (char)('0' + v % 10); v /= 10; } while (v);
    while (n) *p++ = t[--n];
    return p;
}

static u32 ms(void)
{
    long t[2];
    sc(SYS_CLOCK, 1 /* CLOCK_MONOTONIC */, (long)t, 0, 0, 0, 0);
    return (u32)((u64)t[0] * 1000 + (u64)t[1] / 1000000);
}

/* --- FUSE protocol 7.22 (the J3 runs kernel 3.10) --- */

struct in_hdr { u32 len, opcode; u64 unique, nodeid; u32 uid, gid, pid, padding; };
struct out_hdr { u32 len; s32 error; u64 unique; };
struct attr {
    u64 ino, size, blocks, atime, mtime, ctime;
    u32 atimensec, mtimensec, ctimensec, mode, nlink, uid, gid, rdev, blksize, padding;
};
struct entry_out { u64 nodeid, generation, entry_valid, attr_valid; u32 entry_valid_nsec, attr_valid_nsec; struct attr attr; };
struct attr_out { u64 attr_valid; u32 attr_valid_nsec, dummy; struct attr attr; };
struct init_in { u32 major, minor, max_readahead, flags; };
struct init_out { u32 major, minor, max_readahead, flags; u16 max_background, congestion_threshold; u32 max_write; };
struct open_out { u64 fh; u32 open_flags, padding; };
struct rw_in { u64 fh, offset; u32 size, flags; };
struct write_out { u32 size, padding; };
struct statfs_out { u64 blocks, bfree, bavail, files, ffree; u32 bsize, namelen, frsize, padding, spare[6]; };
struct pollfd { s32 fd; short events, revents; };

enum { LOOKUP = 1, FORGET = 2, GETATTR = 3, SETATTR = 4, OPEN = 14, READ = 15, WRITE = 16,
       STATFS = 17, RELEASE = 18, FSYNC = 20, FLUSH = 25, INIT = 26, OPENDIR = 27, READDIR = 28,
       RELEASEDIR = 29, ACCESS = 34, INTERRUPT = 36, DESTROY = 38, BATCH_FORGET = 42 };
enum { ROOT = 1, DISK = 2, MAX_WRITE = 128 * 1024, FOPEN_DIRECT_IO = 1 };
enum { RING = 128 << 20, AHEAD = 96 << 20, MAX_PENDING = 16, NEAR = 32 << 20,
       RATE = 3500000 / 8, HEADSTART = 2 << 20, RESERVE = 3 << 19, FILM = 24 << 20 };

static const char NAME[] = "disk.img";
static u64 img_size, base, limit;
static long img_fd;
static int fuse_fd, log_fd = 2;
static u32 t_start, max_wait = 2000;

static u8 req_buf[MAX_WRITE + 4096];
static u8 resp_buf[MAX_WRITE + 4096];
static u8 ring[RING];
static u64 head;                   /* bytes of live.ts received in this session */
static u64 watched;                /* how far the TV has read real video in this session */
static int receiving;              /* connection open: video is arriving */
static int inside;                 /* the TV's last read was in live.ts: it is in the video */
static int realign;                /* after a reopening: drop bytes up to the first packet */
static int changed;                /* there was a channel change in this session */
static u32 session_start, last_read, session_end;
static u64 front;                  /* end of the TV's furthest read (including nearby null reads) */
static u64 origin;                 /* position in live.ts where the constant rate starts */
static u64 old_end;                /* after a channel change: how far the ring still holds the old channel */
static u64 zone_end;               /* after a channel change: how far the reader waits for the new channel */
/* Some TVs read at two points: the real reader and, ~20 s ahead, a prefetcher that reads on its own.
   The recent reads tell them apart. */
struct recent_read { u64 end; u32 t; };
static struct recent_read recent[64];
static u32 n_recent;
static const u8 NULL_PKT[4] = { 0x47, 0x1F, 0xFF, 0x10 };   /* null packet: PID 0x1FFF, then 0xFF */

struct pending { u64 unique, pos; u32 n, since, max; int used; };
static struct pending pending_reads[MAX_PENDING];

static void reply(u64 unique, s32 err, const void *data_end, u32 n)
{
    struct out_hdr *h = (struct out_hdr *)resp_buf;
    h->len = (u32)sizeof *h + n;
    h->error = err;
    h->unique = unique;
    if (n && data_end != resp_buf + sizeof *h) memcpy(resp_buf + sizeof *h, data_end, n);
    sc(SYS_WRITE, fuse_fd, (long)resp_buf, (long)h->len, 0, 0, 0);
}

static void fill_attr(u64 node, struct attr *a)
{
    memset(a, 0, sizeof *a);
    a->ino = node;
    a->nlink = 1;
    a->blksize = 4096;
    if (node == ROOT) {
        a->mode = 0040755;
        a->nlink = 2;
    } else {
        a->mode = 0100666;
        a->size = img_size;
        a->blocks = img_size / 512;
    }
}

static void log_event(char kind, u64 pos, u32 n, char note)
{
    char line[64], *p = line;
    *p++ = kind; *p++ = ' ';
    p = put_dec(p, ms() - t_start); *p++ = ' ';
    p = put_hex(p, pos); *p++ = ' ';
    p = put_hex(p, n);
    if (note) { *p++ = ' '; *p++ = note; }
    *p++ = '\n';
    sc(SYS_WRITE, log_fd, (long)line, (long)(p - line), 0, 0, 0);
}

/* video is arriving, or has just ended: for 10 s more is expected (a channel change) */
static int active(void) { return receiving || ms() - session_end < 10000; }

/* how far the ring has data: the video received or, after a channel change, the old one not yet covered */
static u64 data_end(void) { return head > old_end ? head : old_end; }

/* how far the TV may read: the data, but during a session not beyond the constant rate */
static u64 visible_end(void)
{
    u64 v, d;
    if (!receiving) return head;
    v = origin + (u64)(ms() - session_start) * RATE / 1000 + HEADSTART;
    /* a live source arrives in bursts: the TV stays 1.5 MB (~3 s) behind the last byte received */
    d = data_end() > RESERVE ? data_end() - RESERVE : 0;
    if (d > v + FILM) return d;                          /* a film, faster than real time */
    return v < d ? v : d;
}

/* does the read [pos, pos+n) touch live.ts beyond the visible part, or (after a channel change) the
   zone ahead of the reader where the new channel must arrive? */
static int missing(u64 pos, u32 n)
{
    u64 a = pos > base ? pos : base, b = pos + n < base + limit ? pos + n : base + limit;
    if (a >= b) return 0;
    a -= base; b -= base;
    return b > visible_end() || (b > head && a < zone_end);
}

/* position of the real reader when the TV reads at two points: the furthest of the reads of the last
   5 s that are well behind the front (the prefetcher reads at the front) and interleaved in time with
   reads near the front; 0 if the TV reads at one point only (even a long sequential read) */
static u64 second_reader(void)
{
    u64 g = 0;
    u32 i, now = ms(), m = n_recent < 64 ? n_recent : 64, near_age = 0;
    int have_near = 0;
    /* age of the oldest read near the front (last 5 s) */
    for (i = 0; i < m; i++) {
        u32 age = now - recent[i].t;
        if (age < 5000 && recent[i].end + (2 << 20) >= front && (!have_near || age > near_age)) {
            near_age = age;
            have_near = 1;
        }
    }
    /* reads well behind the front, not older than that one: a second reader */
    for (i = 0; have_near && i < m; i++) {
        u32 age = now - recent[i].t;
        if (age < 5000 && age <= near_age && recent[i].end + (2 << 20) < front && recent[i].end > g)
            g = recent[i].end;
    }
    return g;
}

static u64 reader_pos(void) { u64 g = second_reader(); return g ? g : front; }

/* stream clock (PCR, in ms) in the last packet carrying one before pos: the server uses it to continue
   the new channel's timestamps from where the TV is; 0 if there is none in the 2 MB before */
static u64 pcr_before(u64 pos)
{
    u64 p = pos / 188 * 188;
    u32 k;
    if (p > data_end()) p = data_end() / 188 * 188;
    for (k = 0; k < (2 << 20) / 188 && p >= 188 && data_end() - (p - 188) <= RING; k++) {
        u8 b[12];
        u32 j;
        p -= 188;
        for (j = 0; j < 12; j++) b[j] = ring[(u32)((p + j) & (RING - 1))];
        if (b[0] == 0x47 && (b[3] & 0x20) && b[4] >= 7 && (b[5] & 0x10)) {
            u64 pcr = (u64)b[6] << 25 | (u64)b[7] << 17 | (u64)b[8] << 9 | (u64)b[9] << 1 | (u64)(b[10] >> 7);
            return pcr / 90;
        }
    }
    return 0;
}

/* fills d with the image bytes as the TV sees them; tells whether it used null packets */
static int compose(u8 *d, u64 pos, u32 n)
{
    int nulls = 0;
    while (n) {
        u32 k;
        if (pos < base || pos >= base + limit) {                /* outside live.ts: from the file */
            u64 end = pos < base ? base : img_size;
            long r;
            k = end - pos < n ? (u32)(end - pos) : n;
            r = pread(img_fd, d, k, pos);
            if (r < (long)k) memset(d + (r > 0 ? r : 0), 0, k - (u32)(r > 0 ? r : 0));
        } else {
            u64 p = pos - base, end = limit;
            if (p < data_end() && data_end() - p <= RING) {     /* in the ring */
                u32 i = (u32)(p & (RING - 1));
                end = data_end();
                k = end - p < n ? (u32)(end - p) : n;
                if (k > RING - i) k = RING - i;
                memcpy(d, ring + i, k);
            } else {                                            /* never arrived or already gone */
                u32 j, m = (u32)(p % 188);
                if (p < data_end()) end = data_end() - RING;    /* further on: back in the ring */
                k = end - p < n ? (u32)(end - p) : n;
                for (j = 0; j < k; j++, m = m == 187 ? 0 : m + 1) d[j] = m < 4 ? NULL_PKT[m] : 0xFF;
                nulls = 1;
            }
        }
        d += k; pos += k; n -= k;
    }
    return nulls;
}

static void read_and_reply(u64 unique, u64 pos, u32 n, char note)
{
    u8 *d = resp_buf + sizeof(struct out_hdr);
    if (pos >= img_size) n = 0;
    else if (img_size - pos < n) n = (u32)(img_size - pos);
    if (compose(d, pos, n) && !note) note = 'n';
    inside = pos + n > base && pos < base + limit;
    if (inside) {
        u64 e = (pos + n < base + limit ? pos + n : base + limit) - base;
        if (e > watched && e <= head) watched = e;
        if (e > front && e <= head + NEAR) front = e;
        last_read = ms();
        recent[n_recent % 64].end = e;
        recent[n_recent % 64].t = last_read;
        n_recent++;
    }
    if (pos + n > base && pos < base + limit) log_event('R', pos, n, note);
    else log_event('R', pos, n, 0);
    reply(unique, 0, d, n);
}

/* answers the pending reads that can now be served, or that waited too long */
static void wake(int all)
{
    int i;
    u32 now = ms();
    for (i = 0; i < MAX_PENDING; i++) {
        struct pending *s = &pending_reads[i];
        if (!s->used) continue;
        if (all || !active() || !missing(s->pos, s->n) || now - s->since >= s->max) {
            read_and_reply(s->unique, s->pos, s->n, 'a');
            s->used = 0;
        }
    }
}

static void serve(struct in_hdr *h)
{
    u8 *body = (u8 *)(h + 1);
    switch (h->opcode) {
    case INIT: {
        struct init_in *in = (struct init_in *)body;
        struct init_out o;
        memset(&o, 0, sizeof o);
        o.major = 7;
        o.minor = in->minor < 22 ? in->minor : 22;
        o.max_readahead = in->max_readahead;
        o.max_background = 16;
        o.congestion_threshold = 12;
        o.max_write = MAX_WRITE;
        reply(h->unique, 0, &o, 24);
        break;
    }
    case LOOKUP: {
        struct entry_out o;
        unsigned long i;
        for (i = 0; i < sizeof NAME && body[i] == (u8)NAME[i]; i++) ;
        if (h->nodeid != ROOT || i != sizeof NAME) { reply(h->unique, -2 /* ENOENT */, 0, 0); break; }
        memset(&o, 0, sizeof o);
        o.nodeid = DISK;
        o.entry_valid = o.attr_valid = 3600;
        fill_attr(DISK, &o.attr);
        reply(h->unique, 0, &o, sizeof o);
        break;
    }
    case GETATTR:
    case SETATTR: {
        struct attr_out o;
        memset(&o, 0, sizeof o);
        o.attr_valid = 3600;
        fill_attr(h->nodeid, &o.attr);
        reply(h->unique, 0, &o, sizeof o);
        break;
    }
    case OPEN:
    case OPENDIR: {
        struct open_out o;
        memset(&o, 0, sizeof o);
        o.fh = h->nodeid;
        if (h->opcode == OPEN) o.open_flags = FOPEN_DIRECT_IO;   /* every read comes here, no page cache */
        reply(h->unique, 0, &o, sizeof o);
        break;
    }
    case READ: {
        struct rw_in *in = (struct rw_in *)body;
        u32 n = in->size > MAX_WRITE ? MAX_WRITE : in->size;
        int i;
        /* the TV reopens live.ts from the start, which is no longer in the ring: the incoming video restarts there */
        if (receiving && in->offset >= base && in->offset - base < (2 << 20) && (data_end() > RING || changed)
            && ms() - last_read > 2000) {
            head = watched = front = origin = old_end = zone_end = 0;
            n_recent = 0;
            session_start = ms();
            realign = 1;
            changed = 0;
            log_event('A', 0, 0, 0);
        }
        /* the bytes are about to arrive (near the head): the TV waits; a far probe does not */
        if (active() && missing(in->offset, n) && in->offset + n <= base + visible_end() + NEAR) {
            for (i = 0; i < MAX_PENDING && pending_reads[i].used; i++) ;
            if (i < MAX_PENDING) {
                struct pending *s = &pending_reads[i];
                s->unique = h->unique; s->pos = in->offset; s->n = n; s->since = ms(); s->used = 1;
                /* the prefetcher waits little: while it waits, the stick does not serve the reader */
                s->max = second_reader() && in->offset - base > second_reader() + (4 << 20) ? 300 : max_wait;
                break;
            }
        }
        read_and_reply(h->unique, in->offset, n, 0);
        break;
    }
    case WRITE: {
        struct rw_in *in = (struct rw_in *)body;
        struct write_out o = { in->size, 0 };
        const u8 *data_end = body + 40;                       /* after fuse_write_in */
        u64 pos = in->offset;
        u32 n = in->size;
        log_event('W', pos, n, 0);
        /* only the part outside live.ts goes to the image */
        if (pos < base) pwrite(img_fd, data_end, pos + n <= base ? n : (u32)(base - pos), pos);
        if (pos + n > base + limit) {
            u64 since = pos > base + limit ? pos : base + limit;
            pwrite(img_fd, data_end + (since - pos), (u32)(pos + n - since), since);
        }
        reply(h->unique, 0, &o, sizeof o);
        break;
    }
    case READDIR: {
        struct rw_in *in = (struct rw_in *)body;
        u8 *d = resp_buf + sizeof(struct out_hdr), *p = d;
        static const char *names[] = { ".", "..", NAME };
        u64 i;
        for (i = in->offset; i < 3; i++) {
            u32 nl = (u32)slen(names[i]), tot = (24 + nl + 7) & ~7u;
            if ((u32)(p - d) + tot > in->size) break;
            memset(p, 0, tot);
            *(u64 *)p = i == 2 ? DISK : ROOT;
            *(u64 *)(p + 8) = i + 1;
            *(u32 *)(p + 16) = nl;
            *(u32 *)(p + 20) = i == 2 ? 8 : 4;
            memcpy(p + 24, names[i], nl);
            p += tot;
        }
        reply(h->unique, 0, d, (u32)(p - d));
        break;
    }
    case STATFS: {
        struct statfs_out o;
        memset(&o, 0, sizeof o);
        o.blocks = img_size / 4096;
        o.bsize = o.frsize = 4096;
        o.namelen = 255;
        o.files = 1;
        reply(h->unique, 0, &o, sizeof o);
        break;
    }
    case RELEASE: case RELEASEDIR: case FLUSH: case FSYNC: case ACCESS:
        reply(h->unique, 0, 0, 0);
        break;
    case FORGET: case BATCH_FORGET: case INTERRUPT:
        break;
    case DESTROY:
        reply(h->unique, 0, 0, 0);
        quit(0);
        break;
    default:
        reply(h->unique, -38 /* ENOSYS */, 0, 0);
    }
}

static int listen_on(u32 port)
{
    struct { u16 family, port; u32 addr; u8 zero[8]; } a;
    int one = 1;
    long s = sc(SYS_SOCKET, 2 /* AF_INET */, 1 /* SOCK_STREAM */, 0, 0, 0, 0);
    if (s < 0) return -1;
    sc(SYS_SETSOCKOPT, s, 1 /* SOL_SOCKET */, 2 /* SO_REUSEADDR */, (long)&one, sizeof one, 0);
    memset(&a, 0, sizeof a);
    a.family = 2;
    a.port = (u16)((port >> 8) | ((port & 255) << 8));
    if (sc(SYS_BIND, s, (long)&a, sizeof a, 0, 0, 0) < 0 || sc(SYS_LISTEN, s, 1, 0, 0, 0, 0) < 0) return -1;
    return (int)s;
}

static int run(int argc, char **argv)
{
    char opts[128], *p = opts;
    long r;
    int lsn, conn = -1;
    if (argc < 6) { put(2, "usage: ringfs <dir> <image> <base> <limit> <port> [wait ms]\n"); return 2; }
    base = parse_u64(argv[3]);
    limit = parse_u64(argv[4]);
    if (argc > 6) max_wait = (u32)parse_u64(argv[6]);
    t_start = ms();
    img_fd = sc(SYS_OPEN, (long)argv[2], 2 /* O_RDWR */ | O_LARGEFILE, 0, 0, 0, 0);
    if (img_fd < 0) { put(2, "ringfs: cannot open the image\n"); return 3; }
    img_size = file_size(img_fd);
    if (base + limit > img_size) { put(2, "ringfs: live.ts goes past the end of the image\n"); return 3; }
    lsn = listen_on((u32)parse_u64(argv[5]));
    if (lsn < 0) { put(2, "ringfs: cannot listen on the port\n"); return 3; }
    fuse_fd = (int)sc(SYS_OPEN, (long)"/dev/fuse", 2, 0, 0, 0, 0);
    if (fuse_fd < 0) { put(2, "ringfs: cannot open /dev/fuse\n"); return 3; }
    memcpy(p, "fd=", 3); p = put_dec(p + 3, (u32)fuse_fd);
    memcpy(p, ",rootmode=40000,user_id=0,group_id=0,allow_other", 49); p += 49;
    r = sc(SYS_MOUNT, (long)"ringfs", (long)argv[1], (long)"fuse", 6 /* MS_NOSUID|MS_NODEV */, (long)opts, 0);
    if (r < 0) {
        char e[48], *q = e;
        memcpy(q, "ringfs: mount failed, error ", 28); q = put_dec(q + 28, (u32)-r); *q++ = '\n'; *q = 0;
        put(2, e);
        return 4;
    }
    put(2, "ringfs: mounted\n");
    for (;;) {
        struct pollfd f[3] = { { fuse_fd, 1, 0 }, { lsn, 1, 0 }, { conn, 1, 0 } };
        int waiting = 0, i;
        for (i = 0; i < MAX_PENDING; i++) waiting |= pending_reads[i].used;
        /* the server sends faster than real time: read from the network only while the video is at
           most AHEAD beyond the TV, then TCP slows it down by itself; 32 MB stay behind */
        r = sc(SYS_POLL, (long)f, conn >= 0 && head < watched + AHEAD ? 3 : 2, waiting ? 20 : 1000, 0, 0, 0);
        if (r < 0 && r != -4) { put(2, "ringfs: poll failed\n"); return 5; }
        if (f[1].revents & 1) {                                  /* new connection */
            long c = sc(SYS_ACCEPT, lsn, 0, 0, 0, 0, 0);
            if (c >= 0) {
                if (conn >= 0) sc(SYS_CLOSE, conn, 0, 0, 0, 0, 0);
                conn = (int)c;
                if (watched && inside) {                          /* the TV is in the video, even paused */
                    /* channel change: the new video starts half a MB ahead of the reader (188-byte packets);
                       beyond that, until the new one covers it, the prefetcher still finds the old one */
                    char r[24], *q = r;
                    u64 o = pcr_before(reader_pos());
                    if (head > old_end) old_end = head;
                    head = (reader_pos() + (512 << 10) + 187) / 188 * 188;
                    zone_end = head + (4 << 20);
                    watched = front = origin = head;
                    session_start = ms();           /* the constant rate restarts with the new channel */
                    changed = 1;
                    realign = 0;
                    log_event('C', head, (u32)o, 0);
                    /* to the server: "C <ms of the clock where the TV is>" */
                    *q++ = 'C'; *q++ = ' '; q = put_dec(q, (u32)o); *q++ = '\n';
                    sc(SYS_WRITE, c, (long)r, q - r, 0, 0, 0);
                } else {
                    head = watched = front = origin = old_end = zone_end = 0;
                    session_start = ms();
                    changed = realign = 0;
                    log_event('S', 0, 0, 0);
                    sc(SYS_WRITE, c, (long)"S 0\n", 4, 0, 0, 0);
                }
                receiving = 1;
            }
        }
        if (conn >= 0 && (f[2].revents & (1 | 8 | 16))) {        /* POLLIN, POLLERR, POLLHUP */
            u32 i0 = (u32)(head & (RING - 1)), k = RING - i0;
            if (k > 256 * 1024) k = 256 * 1024;
            r = sc(SYS_READ, conn, (long)(ring + i0), k, 0, 0, 0);
            if (r > 0 && realign) {                              /* after A: start on a packet boundary */
                long j = 0;
                while (j + 188 < r && !(ring[i0 + j] == 0x47 && ring[i0 + j + 188] == 0x47)) j++;
                if (j + 188 < r) { long q; for (q = j; q < r; q++) ring[i0 + q - j] = ring[i0 + q]; r -= j; realign = 0; }
                else r = 0;
                if (!r) r = -11;                                   /* nothing to keep: like EAGAIN */
            }
            if (r > 0) head += (u64)r;
            else if (r != -4 && r != -11) {
                sc(SYS_CLOSE, conn, 0, 0, 0, 0, 0);
                conn = -1;
                receiving = 0;
                session_end = ms();
                log_event('F', head, 0, 0);
            }
        }
        if (f[0].revents & (1 | 8 | 16)) {                    /* error too: unmounted */
            r = sc(SYS_READ, fuse_fd, (long)req_buf, sizeof req_buf, 0, 0, 0);
            if (r == -19 /* ENODEV: unmounted */) return 0;
            if (r >= (long)sizeof(struct in_hdr)) serve((struct in_hdr *)req_buf);
            else if (r != -4 && r != -2) { put(2, "ringfs: read from /dev/fuse failed\n"); return 5; }
        }
        wake(0);
    }
}

#ifdef __arm__
int raise(int s) { (void)s; quit(1); return 0; }
void start_c(long *sp) { quit(run((int)sp[0], (char **)(sp + 1))); }
__asm__(".global _start\n_start:\n mov r0, sp\n bl start_c\n");
#else
int main(int argc, char **argv) { return run(argc, argv); }
#endif
