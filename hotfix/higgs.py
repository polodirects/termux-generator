"""Higgsfield, the optional upgrade: AI pictures (and later clips) made from inside the app.

Everything here is the buyer's own account: they sign in on Higgsfield's own page, the app never sees a password, and the
credits come from their own Higgsfield plan. Nothing runs until they tap Connect.

  status()                -> what the screen shows: {installed, signed_in, plan, credits, busy: {step, percent, text, url}}
  connect()               -> starts, in the background: install the helper (Node + the Higgsfield tool), then sign-in
  make(video, prompt, ...)-> starts, in the background: cost check, make the picture, save it in work/<video>/pics/
  cancel()                -> stops whatever is running
Progress lives in review/data/higgs.json, so the page only asks "status" every second or two. The tool is called with a
list of words, never through a shell, so nothing a person types can run as a command."""
import json
import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("PD_CHAT_DATA") or os.path.join(HERE, "review", "data")
STATE = os.path.join(DATA, "higgs.json")
MODEL = "nano_banana_2"                 # a picture model; cheap (2 credits when tested 2026-12-16)
LOCK = threading.Lock()
PROC = {"p": None, "stop": False}


def _bin():
    return shutil.which("higgsfield") or shutil.which("hf")


def _run(args, timeout=60):
    """(exit code, text) of one call of the Higgsfield tool."""
    exe = _bin()
    if not exe:
        return 127, ""
    try:
        r = subprocess.run([exe] + list(args), capture_output=True, text=True, timeout=timeout)
        return r.returncode, ((r.stdout or "") + (r.stderr or "")).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return 1, str(e)


def _read():
    try:
        with open(STATE, encoding="utf-8") as f:
            got = json.load(f)
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _put(**kw):
    """Update the progress file. step: idle | installing | signin | working | done | error."""
    with LOCK:
        cur = _read()
        cur.update(kw, at=time.time())
        try:
            os.makedirs(DATA, exist_ok=True)
            tmp = STATE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cur, f)
            os.replace(tmp, STATE)
        except OSError:
            pass


def _account():
    """(signed_in, plan, credits, workspace_ok) from the tool, quietly."""
    code, out = _run(["account", "status"], 30)
    m = re.search(r"(\w+) plan, (\d+) credits", out)
    if m:
        return True, m.group(1), int(m.group(2)), True
    if "No workspace selected" in out:
        return True, None, None, False
    return False, None, None, False


def status():
    cur = _read()
    busy = cur.get("step") in ("installing", "signin", "working")
    if busy and time.time() - cur.get("at", 0) > 1900:      # a stuck job from before a restart: not busy any more
        busy = False
        _put(step="idle", percent=0, text="")
        cur = _read()
    out = {"installed": bool(_bin()), "signed_in": False, "plan": None, "credits": None}
    if out["installed"]:
        ok, plan, credits, ws = _account()
        if ok and not ws:
            _pick_workspace()
            ok, plan, credits, ws = _account()
        out.update(signed_in=ok and ws, plan=plan, credits=credits)
    out["busy"] = {k: cur.get(k) for k in ("step", "percent", "text", "url", "file", "why", "cost")} if (busy or cur.get("step") in ("done", "error")) else {"step": "idle"}
    return out


def _pick_workspace():
    code, out = _run(["workspace", "list"], 30)
    for line in out.splitlines():
        m = re.match(r"([0-9a-f]{8}-[0-9a-f-]{27})\s", line.strip())
        if m:
            _run(["workspace", "set", m.group(1)], 30)
            return True
    return False


def _install():
    """Node and the Higgsfield tool, with a percentage. apt reports its own progress on a side channel."""
    if shutil.which("node") and shutil.which("npm"):
        _put(step="installing", percent=50, text="Getting the Higgsfield tool")
    else:
        _put(step="installing", percent=2, text="Getting the helper program")
        env = dict(os.environ, DEBIAN_FRONTEND="noninteractive")
        for cmd in (["apt-get", "update", "-qq"], ["apt-get", "install", "-y", "--no-install-recommends", "-o", "APT::Status-Fd=1", "nodejs", "npm"]):
            p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, env=env)
            PROC["p"] = p
            for line in p.stdout:
                m = re.match(r"(dlstatus|pmstatus):[^:]*:([0-9.]+):", line)
                if m:
                    v = float(m.group(2))
                    _put(percent=int(5 + v * 0.45) if m.group(1) == "dlstatus" else int(50 + v * 0.35))
            p.wait()
            if PROC["stop"]:
                return False
            if p.returncode != 0 and cmd[1] != "update":
                return False
    _put(percent=88, text="Getting the Higgsfield tool")
    r = subprocess.run(["npm", "i", "-g", "@higgsfield/cli"], capture_output=True, text=True, timeout=600)
    return r.returncode == 0 and bool(_bin())


def _login():
    """Starts the sign-in and waits for the person to approve it on Higgsfield's own page. Gives the page's address."""
    before = set(_glob_auth())
    p = subprocess.Popen([_bin(), "auth", "login"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    PROC["p"] = p
    url = None
    for _ in range(60):
        time.sleep(0.5)
        new = [f for f in _glob_auth() if f not in before] or _glob_auth()[-1:]
        if new:
            try:
                html = open(new[-1], encoding="utf-8").read()
                m = re.search(r'href="([^"]+)"', html)
                if m:
                    url = m.group(1).replace("&amp;", "&")
                    break
            except OSError:
                pass
    if not url:
        p.kill()
        return False
    _put(step="signin", percent=92, text="Waiting for you to approve it on Higgsfield", url=url)
    began = time.time()
    while p.poll() is None and time.time() - began < 1500 and not PROC["stop"]:
        time.sleep(1)
    if p.poll() is None:
        p.kill()
    return _account()[0]


def _glob_auth():
    import glob
    return sorted(glob.glob(os.path.expanduser("~/higgsfield-auth-*/sign-in.html")), key=os.path.getmtime)


def connect():
    cur = _read()
    if cur.get("step") in ("installing", "signin", "working") and time.time() - cur.get("at", 0) < 1900:
        return {"ok": True, "already": True}
    PROC["stop"] = False
    _put(step="installing", percent=1, text="Starting", url=None, why=None, file=None)

    def work():
        try:
            if not _bin() and not _install():
                return _put(step="error", why="install", text="I couldn't get the Higgsfield tool. Check the internet and try again.")
            if not _account()[0] and not _login():
                return _put(step="error", why="signin", text="The sign-in did not finish. Tap Connect to try again.", url=None)
            _pick_workspace()
            _put(step="done", percent=100, text="Connected", url=None)
        except Exception as e:      # never leave the screen spinning
            _put(step="error", why="crash", text="Something went wrong while connecting. Tap Connect to try again.", url=None)
            print("higgs connect:", type(e).__name__, e)
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


def make(video, prompt, folder, aspect="9:16"):
    """A picture from the words, saved in <folder> (the video's pics folder). Returns at once; status() shows the rest."""
    prompt = " ".join(str(prompt or "").split())[:600]
    if not prompt:
        return {"ok": False, "why": "no words"}
    if aspect not in ("9:16", "16:9", "1:1", "4:5"):
        aspect = "9:16"
    cur = _read()
    if cur.get("step") in ("installing", "signin", "working") and time.time() - cur.get("at", 0) < 1900:
        return {"ok": False, "why": "busy"}
    ok, plan, credits, ws = _account()
    if not (ok and ws):
        return {"ok": False, "why": "not connected"}
    PROC["stop"] = False
    _put(step="working", percent=5, text="Checking the price", url=None, why=None, file=None, cost=None)

    def work():
        try:
            code, out = _run(["generate", "cost", MODEL, "--prompt", prompt, "--aspect-ratio", aspect], 60)
            m = re.search(r"(\d+)\s*credit", out)
            cost = int(m.group(1)) if m else None
            if cost is not None and credits is not None and cost > credits:
                return _put(step="error", why="credits", cost=cost, text="Not enough Higgsfield credits (%d needed, %d left)." % (cost, credits))
            _put(percent=15, text="Making your picture", cost=cost)
            code, out = _run(["generate", "create", MODEL, "--prompt", prompt, "--aspect-ratio", aspect], 120)
            job = (re.findall(r"[0-9a-f]{8}-[0-9a-f-]{27}", out) or [None])[-1]
            if code != 0 or not job:
                return _put(step="error", why="create", text="Higgsfield would not start it. Try again in a minute.")
            began = time.time()
            link = None
            while time.time() - began < 300 and not PROC["stop"]:
                _put(percent=min(85, 15 + int((time.time() - began) * 1.2)))
                code, out = _run(["generate", "wait", job], 40)
                m = re.search(r"https://\S+\.(?:png|jpg|jpeg|webp)", out)
                if m:
                    link = m.group(0)
                    break
                if re.search(r"fail|error|nsfw|reject", out, re.I) and code != 0:
                    return _put(step="error", why="refused", text="Higgsfield did not make it. Try other words.")
            if not link:
                return _put(step="error", why="slow", text="It took too long. Your credits were not used if it did not finish.")
            _put(percent=92, text="Saving it")
            os.makedirs(folder, exist_ok=True)
            ext = os.path.splitext(link.split("?")[0])[1] or ".png"
            dest = os.path.join(folder, "higgs-%d%s" % (int(time.time()), ext))
            urllib.request.urlretrieve(link, dest)
            _put(step="done", percent=100, text="Your picture is ready", file=dest)
        except Exception as e:
            _put(step="error", why="crash", text="Something went wrong. Try again.")
            print("higgs make:", type(e).__name__, e)
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


def cancel():
    PROC["stop"] = True
    p = PROC.get("p")
    if p and p.poll() is None:
        try:
            p.kill()
        except OSError:
            pass
    _put(step="idle", percent=0, text="", url=None)
    return {"ok": True}


def reset():
    """Clears a finished or failed message once the screen has shown it."""
    if _read().get("step") in ("done", "error"):
        _put(step="idle", percent=0, text="", url=None, file=None, why=None)
    return {"ok": True}
