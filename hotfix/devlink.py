"""Developer link (beta only). REMOVE FROM THE SOLD KIT.

Off unless HOME/devlink.json exists: {"repo": "owner/name", "token": "..."}.
Deleting that file turns it off within one cycle.
Every ~20 s: uploads status/status.json to the private repo.
Commands: the repo folder cmds/ holds <id>.json = {"sh": "shell command"}.
Each one runs once; the result goes to out/<id>.json. Everything is logged.
"""
import base64
import json
import os
import subprocess
import threading
import time
import urllib.error
import urllib.request

import config

API = os.environ.get("DEVLINK_API", "https://api.github.com")
CFG = os.path.join(config.HOME, "devlink.json")
DONE = os.path.join(config.HOME, "devlink_done.txt")
LOG = os.path.join(config.HOME, "devlink.log")
EVERY = int(os.environ.get("DEVLINK_EVERY", "20"))
TIMEOUT = 120


def _log(*a):
    try:
        with open(LOG, "a") as f:
            f.write(time.strftime("%F %T ") + " ".join(str(x) for x in a) + "\n")
        if os.path.getsize(LOG) > 400000:
            keep = open(LOG).read()[-200000:]
            open(LOG, "w").write(keep)
    except Exception:
        pass


def _cfg():
    try:
        c = json.load(open(CFG))
        if c.get("repo") and c.get("token"):
            return c
    except Exception:
        pass
    return None


def _call(c, method, path, body=None):
    req = urllib.request.Request(API + "/repos/" + c["repo"] + "/" + path, method=method,
                                 data=json.dumps(body).encode() if body is not None else None)
    req.add_header("Authorization", "Bearer " + c["token"])
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("User-Agent", "pocket-editor-devlink")
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return None
        raise


def _put(c, path, text, msg):
    cur = _call(c, "GET", "contents/" + path)
    raw = text if isinstance(text, bytes) else text.encode()
    body = {"message": msg, "content": base64.b64encode(raw).decode()}
    if isinstance(cur, dict) and cur.get("sha"):
        body["sha"] = cur["sha"]
    _call(c, "PUT", "contents/" + path, body)


def _tail(path, n=6000):
    try:
        return open(path, errors="replace").read()[-n:]
    except Exception:
        return ""


def snapshot():
    d = {"time": time.strftime("%F %T"), "version": config.VERSION}
    try:
        data = os.path.join(config.HOME, "data")
        d["files"] = sorted(os.listdir(data))[:60] if os.path.isdir(data) else []
        ai = os.path.join(data, "_ai.json")
        if os.path.exists(ai):
            d["ai_state"] = json.load(open(ai))
    except Exception as e:
        d["files_error"] = repr(e)
    try:
        st = os.statvfs(config.HOME)
        d["free_gb"] = round(st.f_bavail * st.f_frsize / 1e9, 2)
    except Exception:
        pass
    try:
        d["processes"] = subprocess.run(["ps", "-eo", "pid,etime,pcpu,pmem,args"], capture_output=True,
                                        text=True, timeout=10).stdout[-3000:]
    except Exception:
        pass
    d["devlink_log"] = _tail(LOG, 3000)
    for name in ("server.log", "panel.log", "review.log"):
        p = os.path.join(config.HOME, name)
        if os.path.exists(p):
            d["log_" + name] = _tail(p)
    return d


def _done():
    try:
        return set(open(DONE).read().split())
    except Exception:
        return set()


def run_commands(c):
    items = _call(c, "GET", "contents/cmds")
    if not isinstance(items, list):
        return
    done = _done()
    for it in sorted(items, key=lambda x: x["name"]):
        name = it["name"]
        if not name.endswith(".json") or name in done:
            continue
        cid = name[:-5]
        try:
            raw = _call(c, "GET", "contents/cmds/" + name)
            cmd = json.loads(base64.b64decode(raw["content"]).decode())
            sh = cmd["sh"]
        except Exception as e:
            sh, res = None, {"error": "bad command file: " + repr(e)}
        if sh is not None:
            _log("RUN", cid, sh)
            try:
                p = subprocess.run(["bash", "-lc", sh], capture_output=True, text=True, timeout=TIMEOUT)
                res = {"code": p.returncode, "out": p.stdout[-20000:], "err": p.stderr[-8000:]}
            except subprocess.TimeoutExpired:
                res = {"error": "timeout after %ds" % TIMEOUT}
            except Exception as e:
                res = {"error": repr(e)}
            _log("DONE", cid, json.dumps(res)[:500])
            res["uploaded"] = send_files(c, cid, cmd.get("upload"))
        res.update({"id": cid, "sh": sh, "time": time.strftime("%F %T")})
        with open(DONE, "a") as f:
            f.write(name + "\n")
        _put(c, "out/" + cid + ".json", json.dumps(res, indent=1), "result " + cid)


def send_files(c, cid, paths):
    """Copy small files (pictures, notes) from the phone into the repo, files/<id>/<name>. Only inside the app's folder."""
    sent = []
    root = os.path.realpath(config.HOME)
    for p in (paths or [])[:40]:
        real = os.path.realpath(str(p))
        if not real.startswith(root + os.sep) or not os.path.isfile(real) or os.path.getsize(real) > 3000000:
            sent.append({"file": str(p), "ok": False})
            continue
        try:
            _put(c, "files/%s/%s" % (cid, os.path.basename(real)), open(real, "rb").read(), "file " + cid)
            sent.append({"file": os.path.basename(real), "ok": True})
        except Exception as e:
            sent.append({"file": os.path.basename(real), "ok": False, "why": repr(e)[:80]})
    return sent


def cycle():
    c = _cfg()
    if not c:
        return False
    _put(c, "status/status.json", json.dumps(snapshot(), indent=1), "status")
    run_commands(c)
    return True


def loop():
    _log("started")
    while True:
        try:
            if not cycle():
                _log("token file gone; stopped")
                return
        except Exception as e:
            _log("error", repr(e))
        time.sleep(EVERY)


_running = []


def start():
    if _cfg() is None or _running:
        return False
    _running.append(1)
    threading.Thread(target=loop, daemon=True).start()
    return True


def info():
    c = _cfg()
    return {"on": bool(c), "repo": c["repo"] if c else "", "log": _tail(LOG, 800)}


def save(repo, token):
    """Check the repo and token really work, then keep them and start."""
    repo, token = str(repo).strip(), str(token).strip()
    if not repo or "/" not in repo or not token or any(ch.isspace() for ch in repo + token):
        return {"ok": False, "message": "Repo name or token looks wrong."}
    c = {"repo": repo, "token": token}
    try:
        _put(c, "status/hello.json", json.dumps({"time": time.strftime("%F %T"), "version": config.VERSION}), "hello")
    except urllib.error.HTTPError as e:
        return {"ok": False, "message": "GitHub said no (%s). Check the token has Contents: Read and write for this repo." % e.code}
    except Exception as e:
        return {"ok": False, "message": "Could not reach GitHub: %s" % type(e).__name__}
    os.makedirs(os.path.dirname(CFG), exist_ok=True)
    with open(CFG, "w") as f:
        json.dump(c, f)
    try:
        os.chmod(CFG, 0o600)
    except OSError:
        pass
    _log("saved from the app")
    start()
    return dict(info(), ok=True)


def remove():
    try:
        os.remove(CFG)
    except OSError:
        pass
    _log("removed from the app")
    return dict(info(), ok=True)
