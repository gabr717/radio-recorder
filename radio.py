#!/usr/bin/env python3
"""radio-recorder: record an internet radio stream (or HLS) at original quality.

Subcommands
  stations              list the built-in station ids
  record                record N minutes of a station/url to a file (no re-encoding)
  concat                join several recorded parts with -c copy (no re-encoding)
  upload                upload a file to gofile and print the download link
  notify                send a Telegram message (and the file when it is small enough)

Everything is done with stream copy: the audio bytes are never re-encoded.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
STATIONS_FILE = os.path.join(HERE, "stations.json")

# ffmpeg output format for a stream codec
CODEC_FORMATS = {
    "mp3": ("mp3", ".mp3"),
    "mp2": ("mp2", ".mp2"),
    "aac": ("adts", ".aac"),
}


def load_stations():
    with open(STATIONS_FILE, encoding="utf-8") as fh:
        return json.load(fh)


def find_station(key):
    key = (key or "").strip()
    if not key:
        return None
    stations = load_stations()
    for s in stations:
        if s["id"] == key:
            return s
    low = key.lower()
    for s in stations:
        if low in s["id"].lower() or low == s["name"].lower() or low in s["name"].lower():
            return s
    return None


def discover_urls(station):
    """Follow a station's own page to its current stream url, so a changed link keeps working."""
    import re as _re
    conf = station.get("discover") or {}
    page = conf.get("page")
    pattern = conf.get("pattern")
    if not page or not pattern:
        return []
    found = []

    def _fetch(url):
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=25) as r:
            return r.read().decode("utf-8", "ignore")

    try:
        html = _fetch(page)
    except Exception as exc:  # noqa: BLE001
        print("discover: page failed:", exc)
        return []
    rx = _re.compile(pattern)
    for hit in rx.findall(html):
        if hit not in found:
            found.append(hit)
    if not found:
        for src in _re.findall(r'(?:src|href)="([^"]+\.js[^"]*)"', html)[:4]:
            url = src if src.startswith("http") else urllib.parse.urljoin(page, src)
            try:
                js = _fetch(url)
            except Exception:
                continue
            for hit in rx.findall(js):
                if hit not in found:
                    found.append(hit)
            if found:
                break
    if found:
        print("discover: found", found[0])
    else:
        print("discover: nothing found, using saved urls")
    return found


def urls_for(args):
    """Return (label, [urls]) for the requested station or url."""
    if args.url:
        return args.url, [args.url]
    st = find_station(args.station)
    if not st:
        raise SystemExit("unknown station: %r (run: radio.py stations)" % args.station)
    discovered = discover_urls(st)
    urls = discovered + [u for u in st["urls"] if u not in discovered]
    return st["name"], urls


def probe_codec(url, timeout=25):
    cmd = ["ffprobe", "-v", "error", "-rw_timeout", "15000000", "-select_streams", "a:0",
           "-show_entries", "stream=codec_name", "-of", "default=nw=1:nk=1", url]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return ""
    out = (p.stdout or "").strip().splitlines()
    return out[0].strip() if out else ""


def pick_format(url):
    codec = probe_codec(url)
    if codec in CODEC_FORMATS:
        return CODEC_FORMATS[codec]
    return "matroska", ".mka"


def file_duration(path):
    cmd = ["ffprobe", "-v", "error", "-show_entries", "format=duration",
           "-of", "default=nw=1:nk=1", path]
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        return float((p.stdout or "0").strip() or 0)
    except Exception:
        return 0.0


def record_one(url, seconds, out_path, fmt):
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-stats", "-stats_period", "60", "-nostdin", "-y",
           "-rw_timeout", "30000000", "-reconnect", "1", "-reconnect_streamed", "1",
           "-reconnect_at_eof", "1", "-reconnect_delay_max", "10",
           "-i", url, "-t", str(seconds), "-map", "0:a:0", "-vn",
           "-c", "copy", "-f", fmt, out_path]
    print("REC start:", url, "->", out_path, "(%d s, fmt=%s)" % (seconds, fmt), flush=True)
    started = time.time()
    hard_limit = seconds + 150      # never hang the job
    stall_limit = 45                # no bytes at all: give up on this url fast
    proc = subprocess.Popen(cmd)
    killed = ""
    while proc.poll() is None:
        time.sleep(3)
        size = os.path.getsize(out_path) if os.path.exists(out_path) else 0
        elapsed = time.time() - started
        if size == 0 and elapsed > stall_limit:
            killed = "stall"
        elif elapsed > hard_limit:
            killed = "watchdog"
        if killed:
            print("REC %s: killing ffmpeg after %.0f s (size=%d)" % (killed, elapsed, size), flush=True)
            proc.kill()
            try:
                proc.wait(timeout=15)
            except Exception:
                pass
            break
    size = os.path.getsize(out_path) if os.path.exists(out_path) else 0
    dur = file_duration(out_path) if size else 0
    print("REC end: exit=%s size=%.1f MB duration=%.0f s" % (proc.returncode, size / 1e6, dur), flush=True)
    if size < 50000:
        return False, dur
    return True, dur


def cmd_record(args):
    label, urls = urls_for(args)
    seconds = int(args.minutes * 60)
    os.makedirs(args.outdir, exist_ok=True)
    errors = []
    for url in urls:
        fmt, ext = pick_format(url)
        out_path = os.path.join(args.outdir, args.name + ext)
        ok, dur = record_one(url, seconds, out_path, fmt)
        if ok and dur >= max(12, seconds * 0.8):
            print("OK %s | %s | %.1f MB | %.0f s" % (label, url, os.path.getsize(out_path) / 1e6, dur))
            print("OUTPUT_PATH=%s" % out_path)
            print("STATION=%s" % label)
            return 0
        errors.append("%s -> failed or short (duration %.0f s)" % (url, dur))
        if os.path.exists(out_path):
            os.remove(out_path)
    print("FAILED: every url failed:\n  " + "\n  ".join(errors), file=sys.stderr)
    return 1


def cmd_concat(args):
    parts = sorted(args.parts)
    if len(parts) == 1:
        shutil.copyfile(parts[0], args.out)
        print("OUTPUT_PATH=%s" % args.out)
        return 0
    ext = os.path.splitext(parts[0])[1]
    fmt = {".mp3": "mp3", ".aac": "adts", ".mka": "matroska", ".mp2": "mp2"}.get(ext, "matroska")
    listfile = os.path.join(os.path.dirname(parts[0]) or ".", "concat-list.txt")
    with open(listfile, "w", encoding="utf-8") as fh:
        for p in parts:
            fh.write("file '%s'\n" % os.path.abspath(p))
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "warning", "-nostdin", "-y",
           "-f", "concat", "-safe", "0", "-i", listfile, "-c", "copy", "-f", fmt, args.out]
    p = subprocess.run(cmd)
    if p.returncode != 0 or not os.path.exists(args.out):
        print("concat failed", file=sys.stderr)
        return 1
    print("joined %d parts -> %s (%.1f MB, %.0f s)" % (
        len(parts), args.out, os.path.getsize(args.out) / 1e6, file_duration(args.out)))
    print("OUTPUT_PATH=%s" % args.out)
    return 0


def gofile_server():
    req = urllib.request.Request("https://api.gofile.io/servers",
                                 headers={"User-Agent": "radio-recorder/1.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        data = json.load(r)
    servers = data.get("data", {}).get("servers") or []
    if not servers:
        raise SystemExit("gofile: no server returned: %s" % data)
    names = [s["name"] if isinstance(s, dict) else str(s) for s in servers]
    # prefer an EU store, then anything
    for n in names:
        if "-eu-" in n:
            return n
    return names[0]


def cmd_upload(args):
    server = gofile_server()
    boundary = "----radio%d" % int(time.time())
    path = args.path
    fname = os.path.basename(path)
    with open(path, "rb") as fh:
        payload = fh.read()
    head = (
        "--%s\r\nContent-Disposition: form-data; name=\"file\"; filename=\"%s\"\r\n"
        "Content-Type: application/octet-stream\r\n\r\n" % (boundary, fname)
    ).encode()
    tail = ("\r\n--%s--\r\n" % boundary).encode()
    body = head + payload + tail
    req = urllib.request.Request(
        "https://%s.gofile.io/contents/uploadfile" % server,
        data=body,
        headers={"Content-Type": "multipart/form-data; boundary=%s" % boundary,
                 "User-Agent": "radio-recorder/1.0"},
        method="POST")
    with urllib.request.urlopen(req, timeout=1800) as r:
        data = json.load(r)
    if data.get("status") != "ok":
        raise SystemExit("gofile upload failed: %s" % json.dumps(data)[:500])
    d = data["data"]
    link = d.get("downloadPage") or d.get("downloadPage".lower())
    print("GOFILE_LINK=%s" % link)
    print("GOFILE_ID=%s" % d.get("id"))
    return 0


def tg_api(token, method, fields=None, files=None):
    import requests  # noqa: F401  (only needed for notify)
    url = "https://api.telegram.org/bot%s/%s" % (token, method)
    if files:
        r = requests.post(url, data=fields or {}, files=files, timeout=1800)
    else:
        r = requests.post(url, data=fields or {}, timeout=120)
    return r.json()


def cmd_notify(args):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        print("notify skipped: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID not set")
        return 0
    text = args.text
    if args.path and os.path.exists(args.path) and os.path.getsize(args.path) <= 45 * 1024 * 1024:
        import requests
        with open(args.path, "rb") as fh:
            r = requests.post(
                "https://api.telegram.org/bot%s/sendAudio" % token,
                data={"chat_id": chat, "caption": text[:1000], "title": args.title or os.path.basename(args.path)},
                files={"audio": (os.path.basename(args.path), fh, "audio/mpeg")},
                timeout=1800)
        print("telegram sendAudio:", r.status_code, r.text[:200])
        if r.status_code == 200:
            return 0
    res = tg_api(token, "sendMessage", {"chat_id": chat, "text": text[:4000],
                                        "disable_web_page_preview": "false"})
    print("telegram sendMessage:", json.dumps(res)[:300])
    return 0 if res.get("ok") else 1


def cmd_stations(args):
    for s in load_stations():
        print("%-16s %-28s %d urls" % (s["id"], s["name"], len(s["urls"])))
    return 0


def main():
    ap = argparse.ArgumentParser(description="record internet radio at original quality")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("stations")
    p.set_defaults(func=cmd_stations)

    p = sub.add_parser("record")
    p.add_argument("--station", default="")
    p.add_argument("--url", default="")
    p.add_argument("--minutes", type=float, required=True)
    p.add_argument("--outdir", default="out")
    p.add_argument("--name", default="recording")
    p.set_defaults(func=cmd_record)

    p = sub.add_parser("concat")
    p.add_argument("--out", required=True)
    p.add_argument("parts", nargs="+")
    p.set_defaults(func=cmd_concat)

    p = sub.add_parser("upload")
    p.add_argument("--path", required=True)
    p.set_defaults(func=cmd_upload)

    p = sub.add_parser("notify")
    p.add_argument("--text", required=True)
    p.add_argument("--path", default="")
    p.add_argument("--title", default="")
    p.set_defaults(func=cmd_notify)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
