#!/usr/bin/env python3
"""Web remote for USBcast: a page for your phone with the live channels of free IPTV lists (with
search), a field for a link (YouTube, a file, any direct link), a Stop button, and jumps in the film
being played (-5, -1, +1, +5, +15 minutes, go to a time). Every command runs the `tv` script next to
this file. Standard library only.

    remote.py                 serve the page on port 8771
    remote.py url "<name>"    print the stream links of a channel (used by tv)
    remote.py list            print all channel names

The channel lists are downloaded at start and then once a day into ~/.usbcast/iptv. They are the
Italian ones: for another country change LISTS and FEATURED below."""
import html, json, os, re, subprocess, sys, threading, time, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = int(os.environ.get("REMOTE_PORT", 8771))
TV = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tv")
TV_LOG = "/tmp/tv_remote.log"
LIST_DIR = os.path.expanduser("~/.usbcast/iptv")
LISTS = [("freetv.m3u8", "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlists/playlist_italy.m3u8"),
         ("iptv-org.m3u", "https://iptv-org.github.io/iptv/countries/it.m3u")]
FEATURED = ["Rai 1", "Rai 2", "Rai 3", "Rete 4", "Canale 5", "Italia 1", "La7", "TV8", "Nove",
            "20 Mediaset", "Iris", "Rai 4", "Rai Movie", "Cielo", "Real Time", "Rai News 24",
            "Rai 5", "Rai Storia", "Rai Premium", "La5", "Focus", "Giallo", "Top Crime", "Cine34",
            "27 Twentyseven", "DMAX", "Rai Gulp", "Rai YoYo", "BOING", "Cartoonito", "Super!", "Rai Sport"]
state = {"playing": None}


def clean(name):
    name = re.sub(r"\(.*?\)|\[.*?\]|[ⒼⓉⓎⓈ]", "", name).strip()
    return re.sub(r"\s+(HD|FHD|SD|4K)$", "", name, flags=re.I).strip()


def key(name):
    return re.sub(r"[^a-z0-9]", "", clean(name).lower())


def channels():
    """{key: (display name, [links...])}, links from the first list before those of the second"""
    out = {}
    for f, _ in LISTS:
        try:
            lines = open(os.path.join(LIST_DIR, f), errors="ignore").read().splitlines()
        except OSError:
            continue
        for i, line in enumerate(lines):
            if not line.startswith("#EXTINF"):
                continue
            j = i + 1
            while j < len(lines) and lines[j].startswith("#"):
                j += 1
            if j < len(lines) and lines[j].strip():
                name = line.rsplit(",", 1)[-1].strip()
                k = key(name)
                if k:
                    out.setdefault(k, (clean(name), []))[1].append(lines[j].strip())
    return out


def refresh_lists():
    """download the lists at start and then once a day"""
    while True:
        os.makedirs(LIST_DIR, exist_ok=True)
        for f, url in LISTS:
            try:
                data = urllib.request.urlopen(url, timeout=30).read()
                if b"#EXTINF" in data:
                    open(os.path.join(LIST_DIR, f), "wb").write(data)
            except Exception:
                pass
        time.sleep(86400)


def run_tv(*args):
    with open(TV_LOG, "w") as log:
        subprocess.Popen([TV, *args], stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                         start_new_session=True)


def progress():
    """last useful line of tv's output: channel found, error, or encoding progress"""
    try:
        text = open(TV_LOG, errors="ignore").read().replace("\r", "\n")
    except OSError:
        return ""
    lines = [line.strip() for line in text.split("\n") if line.strip()]
    if not lines:
        return "starting…"
    m = re.search(r"time=(\S+).*speed=\s*(\S+)", lines[-1])
    if m:
        return f"on air for {m.group(1)[:8]}, encoding at {m.group(2)}"
    return lines[-1][:120]


PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>USBcast</title>
<style>
body{font-family:system-ui,sans-serif;margin:0;padding:16px;background:#111;color:#eee}
h1{font-size:20px;margin:0 0 12px} h2{font-size:15px;color:#9aa;margin:18px 0 8px}
.g{display:grid;grid-template-columns:repeat(2,1fr);gap:8px}
.jumps{display:grid;grid-template-columns:repeat(5,1fr);gap:6px;margin-top:10px}
.jumps button{padding:14px 0}
button{font-size:16px;padding:14px 6px;border:0;border-radius:10px;background:#2a2f3a;color:#fff}
button.on{background:#2e7d32}
.stop{background:#8e2424;width:100%;margin-top:10px}
form{display:flex;gap:8px;margin-top:10px}
input{flex:1;font-size:16px;padding:12px;border-radius:10px;border:0;box-sizing:border-box}
#search{width:100%;margin-top:10px}
#s{margin:0 0 4px;padding:10px;border-radius:10px;background:#1c2028;font-size:15px;min-height:20px}
small{color:#9aa}
</style></head><body>
<h1>USBcast</h1>
<div id="s">…</div>
<button class="stop" onclick="send('stop')">Stop</button>
<div class="jumps"><button onclick="send('-5')">−5′</button><button onclick="send('-1')">−1′</button>
<button onclick="send('+1')">+1′</button><button onclick="send('+5')">+5′</button><button onclick="send('+15')">+15′</button></div>
<form onsubmit="goto(document.getElementById('p').value);return false">
<input id="p" placeholder="go to (e.g. 47:40)" inputmode="numeric"><button>Go</button></form>
<form onsubmit="link(document.getElementById('l').value);return false">
<input id="l" placeholder="YouTube or other link"><button>Send</button></form>
<input id="search" placeholder="search a channel (__N__)" oninput="filter_(this.value)">
<h2>Featured</h2><div class="g">__FEATURED__</div>
<h2>All channels</h2><div class="g">__ALL__</div>
<p><small>The first time, open TVNTFS → live.ts on the TV; after that, channels change by themselves
without reopening it. Jumps work in films and direct links, also while the TV is paused. The TV remote's
fast forward only reaches as far as the video has already arrived (a few minutes). Some channels in the
lists do not work: the error appears at the top.</small></p>
<script>
async function send(c){await fetch('/send',{method:'POST',body:new URLSearchParams({c})});update()}
function link(l){if(l.trim())send(l.trim())}
function goto(p){p=p.trim().replace(/[.,]/g,':');if(p)send('goto '+p)}
function norm(t){return t.toLowerCase().replace(/[^a-z0-9]/g,'')}
function filter_(t){let q=norm(t);document.querySelectorAll('.g button').forEach(b=>
 b.style.display=!q||norm(b.dataset.c).includes(q)?'':'none')}
async function update(){let r=await (await fetch('/state')).json();
 document.getElementById('s').textContent=r.playing?(r.playing+' — '+r.progress):'nothing on air';
 document.querySelectorAll('.g button').forEach(b=>b.classList.toggle('on',b.dataset.c==r.playing))}
update();setInterval(update,3000);
</script></body></html>"""


def buttons(names):
    return "".join(f'<button data-c="{html.escape(n)}" onclick="send(this.dataset.c)">{html.escape(n)}</button>'
                   for n in names)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def answer(self, code, body, ctype):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        p = urlparse(self.path).path
        if p == "/":
            c = channels()
            featured = [c[key(n)][0] for n in FEATURED if key(n) in c]
            everything = sorted((v[0] for v in c.values()), key=str.lower)
            page = (PAGE.replace("__FEATURED__", buttons(featured)).replace("__ALL__", buttons(everything))
                    .replace("__N__", str(len(everything))))
            self.answer(200, page, "text/html; charset=utf-8")
        elif p == "/state":
            self.answer(200, json.dumps({"playing": state["playing"], "progress": progress()}), "application/json")
        else:
            self.answer(404, "no", "text/plain")

    def do_POST(self):
        if urlparse(self.path).path != "/send":
            return self.answer(404, "no", "text/plain")
        n = int(self.headers.get("Content-Length", 0))
        c = parse_qs(self.rfile.read(n).decode()).get("c", [""])[0].strip()
        # only channels from the lists, stop, jumps or http(s) links reach tv
        if c == "stop":
            run_tv("stop")
            state.update(playing=None)
        elif re.match(r"^[+-]\d{1,3}$", c) or re.match(r"^goto \d{1,3}(:\d{1,2}){0,2}$", c):
            run_tv(*c.split())                       # a jump in the film on air: it stays the same
        elif key(c) in channels() or re.match(r"^https?://\S+$", c):
            run_tv(c)
            state.update(playing=c)
        else:
            return self.answer(400, "invalid command", "text/plain")
        self.answer(200, "ok", "text/plain")


if __name__ == "__main__":
    if len(sys.argv) > 2 and sys.argv[1] == "url":
        print("\n".join(channels().get(key(sys.argv[2]), ("", []))[1]))
    elif len(sys.argv) > 1 and sys.argv[1] == "list":
        print("\n".join(sorted((v[0] for v in channels().values()), key=str.lower)))
    else:
        threading.Thread(target=refresh_lists, daemon=True).start()
        ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
