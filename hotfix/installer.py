#!/usr/bin/env python3
"""The install screen. Runs in plain Termux (before Ubuntu exists), standard library only. It shows how far the install
(bootstrap.sh --background) has got. When everything is installed the real panel takes this port over.

  installer.py <app folder> <port>
"""
import glob
import json
import os
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
APP, PORT = sys.argv[1], int(sys.argv[2])
# Seconds per step on a phone. Keys are the step functions of bootstrap.sh (step_*) and setup.sh (s_*).
# Measured 2026-11-28 (about 1 MB/s): step_claude 275, s_pip 300 (first-video packages), s_whisper 125 ("base"), s_verify 21.
# The rest: first-install log of 2026-11-26; Termux steps on a brand new Termux are the older, longer figures.
EST = {"step_storage": 5, "step_update": 10, "step_proot": 60, "step_python": 40, "step_engine": 5, "step_ubuntu": 40,
       "step_tools": 180, "step_claude": 275, "step_kit": 5, "step_command": 2, "s_check": 2, "s_kit": 15, "s_media": 2,
       "s_apt": 345, "s_venv": 10, "s_pip": 300, "s_whisper": 125, "s_face": 2, "s_font": 2, "s_verify": 25, "step_firstrun": 3}
# Rough download size per step in MB. Only Claude Code's is sourced (about 224 MB on Linux, Anthropic engineer, 2026); the rest are
# GUESSES to be replaced by the real totals the first fresh installs write to download-total.log.
EST_MB = {"step_update": 20, "step_proot": 30, "step_python": 30, "step_ubuntu": 40, "step_tools": 60, "step_claude": 224,
          "s_apt": 250, "s_pip": 300, "s_whisper": 150}
TOTAL_MB = 1024                  # whole setup download in MB (one measured install: 1024 MB)
BEFORE = ["step_storage", "step_update", "step_proot", "step_python", "step_engine", "step_ubuntu", "step_tools"]
KIT_STEPS = ["step_kit", "step_command", "s_check", "s_kit", "s_media"]
PYTHON_LANE = ["s_venv", "s_pip", "s_whisper", "s_face", "s_font"]      # runs beside s_apt; Claude runs beside it all
DOWNLOADS = ["step_tools", "step_claude", "s_apt", "s_pip", "s_whisper"]              # their speed tells how fast the rest will be
ROWS = [("files", ["step_storage"]), ("termux", ["step_update", "step_proot", "step_python", "step_engine"]),
        ("ubuntu", ["step_ubuntu"]), ("tools", ["step_tools"]), ("claude", ["step_claude"]), ("editor", KIT_STEPS),
        ("ffmpeg", ["s_apt"]), ("python", ["s_venv", "s_pip"]), ("speech", ["s_whisper", "s_face", "s_font"]),
        ("test", ["s_verify"]), ("last", ["step_firstrun"])]
best = [0]                       # the percent never goes backwards
net = {"total": 0, "speed": 0.0, "ok": False}   # real bytes received over the network while installing


def rx_bytes():
    """Bytes received by every network interface except loopback, or None when Android does not let us read it."""
    try:
        with open("/proc/net/dev") as f:
            lines = f.read().splitlines()[2:]
        return sum(int(l.split(":", 1)[1].split()[0]) for l in lines if ":" in l and l.split(":", 1)[0].strip() != "lo")
    except (OSError, ValueError, IndexError):
        return None


def uid_bytes():
    """Bytes this app has received since the phone started. The app writes it to rx-uid every 2 s (Android lets an app read its
    own traffic; this page cannot). It counts the downloads of every tool the setup runs, because they all run as this app."""
    try:
        return int(read(os.path.join(APP, "rx-uid")).strip())
    except (ValueError, OSError):
        return None


def counter():
    """Where the byte counter comes from: the app's own number when it is there, else the network card (None when neither works)."""
    return uid_bytes() if uid_bytes() is not None else rx_bytes()


def watch_network():
    """Adds up real downloaded bytes every 2 s (kept in rx-total so a restart of this page does not lose them)."""
    path = os.path.join(APP, "rx-total")
    try:
        net["total"] = int(read(path).strip() or 0)
    except ValueError:
        pass
    last, recent = counter(), []
    while True:
        time.sleep(2)
        now = counter()
        if now is None or last is None:
            last = now
            continue
        net["ok"] = True
        got = now - last if now >= last else 0          # a counter that restarted counts as nothing
        last = now
        net["total"] += got
        recent = (recent + [got])[-10:]
        net["speed"] = sum(recent) / (2.0 * len(recent))
        try:
            with open(path, "w") as f:
                f.write(str(net["total"]))
        except OSError:
            pass


def read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def marks(text):
    """{step: [started at, finished at or None]} from "@start step time" / "@done step time" lines."""
    out = {}
    for what, step, at in re.findall(r"(?m)^@(start|done) (\w+) (\d+)$", text):
        if step in out and out[step][1]:
            continue                      # finished once: a quick re-run after an interruption does not change it
        if what == "start":
            out[step] = [int(at), None]
        else:
            out[step] = [out.get(step, [int(at)])[0], int(at)]
    return out


def estimate(seen, now):
    """(seconds left, slow?, speed factor) following what runs at the same time."""
    took = [(seen[s][1] - seen[s][0], EST[s]) for s in DOWNLOADS if s in seen and seen[s][1]]
    took = [(a, e) for a, e in took if a >= e * 0.2]                  # a step that was already done says nothing
    speed = min(3.0, max(0.5, sum(a for a, _ in took) / sum(e for _, e in took))) if took else 1.0
    slow = []

    def left(step):
        start, end = seen.get(step, [None, None])
        if end:
            return 0
        want = EST[step] * speed
        if start is None:
            return want
        if now - start > want * 1.25 + 30:
            slow.append(step)
        return max(want - (now - start), want * 0.15, 5)

    def total(steps):
        return sum(left(s) for s in steps)

    editor = total(KIT_STEPS) + max(left("s_apt"), total(PYTHON_LANE)) + left("s_verify")
    return total(BEFORE) + max(left("step_claude"), editor) + left("step_firstrun"), bool(slow), speed


def row_percent(steps, seen, now, speed):
    """How far one row is, in percent. The phone only counts all downloaded bytes together (steps run side by side), so this is an
    ESTIMATE from time against the usual time of the row's steps. It slows down near the end and never shows 100 before the step ends."""
    want = sum(EST[s] for s in steps) * speed or 1
    spent = sum((EST[s] * speed if s in seen and seen[s][1] else max(0, now - seen[s][0]) if s in seen else 0) for s in steps)
    x = spent / want
    return int(x * 90) if x <= 1 else min(99, int(90 + 9 * (1 - 0.5 ** (x - 1))))


def progress():
    state = {}
    try:
        state = json.loads(read(os.path.join(APP, "install.json")) or "{}")
    except ValueError:
        pass
    text = read(os.path.join(APP, "steps.log"))
    if state.get("phase") != "base":     # before the editor's setup runs again, its log still shows the interrupted run
        text += "\n" + read(os.path.join(state.get("rootfs", "/nonexistent") + config.HOME, "logs", "setup-progress.log"))
    seen, now = marks(text), time.time()
    seconds, slow, speed = estimate(seen, now)
    whole = estimate({}, now)[0] * speed
    done = state.get("phase") == "done"
    if done and net["ok"] and not os.path.exists(os.path.join(APP, "download-total.log")):
        try:
            with open(os.path.join(APP, "download-total.log"), "w") as f:
                f.write("%d MB downloaded during this install (this app, all tools it ran)\n" % round(net["total"] / 1048576))
        except OSError:
            pass
    best[0] = 100 if done else max(best[0], min(99, int(100 * (1 - seconds / max(whole, 1)))))
    rows = []
    for name, steps in ROWS:
        ran = [seen[s] for s in steps if s in seen]
        if done or all(s in seen and seen[s][1] for s in steps):
            rows.append({"id": name, "state": "done"})
        elif any(end is None for _, end in ran):
            rows.append({"id": name, "state": "on", "pct": row_percent(steps, seen, now, speed)})
        else:
            rows.append({"id": name, "state": "wait", "secs": int(sum(EST[s] for s in steps if not (s in seen and seen[s][1])) * speed)})
    return {"installing": not done, "percent": best[0], "seconds_left": 0 if done else int(seconds), "slow": slow, "rows": rows,
            "mb": round(net["total"] / 1048576) if net["ok"] else None, "mb_total": measured_total(),
            "mbps": round(net["speed"] / 1048576, 1) if net["ok"] else None,
            "error": state.get("error"), "lang": state.get("lang", "en"), "version": config.VERSION}


def measured_total():
    """The size of a whole setup in MB: the config value download.total_mb when set, else TOTAL_MB (measured 2026-12-01 on one fresh
    install with a retry in the middle, so it may be a little high). Shown to the user as "about 1 GB"."""
    try:
        return int(config.get("download.total_mb"))
    except (KeyError, ValueError, TypeError):
        return TOTAL_MB


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, body, kind, code=200):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/api/install":
            return self.send(json.dumps(progress()).encode(), "application/json")
        files = {"/manifest.webmanifest": "application/manifest+json", "/sw.js": "text/javascript", "/icon-192.png": "image/png",
                 "/icon-512.png": "image/png"}
        if path in files:
            try:
                with open(os.path.join(HERE, "..", "review", path[1:]), "rb") as f:
                    body = f.read()
                if not path.endswith(".png"):
                    body = config.fill(body.decode("utf-8")).encode("utf-8")
                return self.send(body, files[path])
            except OSError:
                return self.send(b"", "text/plain", 404)
        with open(os.path.join(HERE, "install.html"), encoding="utf-8") as f:
            return self.send(config.fill(f.read()).encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if self.path == "/api/install/retry" and host in ("localhost", "127.0.0.1") and (self.headers.get("Content-Type") or "").startswith("application/json"):
            open(os.path.join(APP, "install-retry"), "w").close()
            return self.send(b'{"ok": true}', "application/json")
        self.send(b"{}", "application/json", 404)


if __name__ == "__main__":
    import threading
    threading.Thread(target=watch_network, daemon=True).start()
    ThreadingHTTPServer.allow_reuse_address = True
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
