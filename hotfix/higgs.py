"""Higgsfield, the optional upgrade: AI pictures (and later clips) made from inside the app.

Everything here is the buyer's own account: they sign in on Higgsfield's own page, the app never sees a password, and the
credits come from their own Higgsfield plan. Nothing runs until they tap Connect.

  status()                -> what the screen shows: {installed, signed_in, plan, credits, busy: {step, percent, text, url}}
  connect()               -> starts, in the background: install the helper (Node + the Higgsfield tool), then sign-in
  make(video, prompt, ...)-> starts, in the background: cost check, make a picture or a short clip, save it in work/<video>/pics/
  models(kind) / info(model) / cost(model, ...) -> what the screen offers: the models, what each accepts, what it would cost
  cancel()                -> stops whatever is running
Progress lives in review/data/higgs.json, so the page only asks "status" every second or two. The tool is called with a
list of words, never through a shell, so nothing a person types can run as a command."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("PD_CHAT_DATA") or os.path.join(HERE, "review", "data")
STATE = os.path.join(DATA, "higgs.json")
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
    out["busy"] = {k: cur.get(k) for k in ("step", "percent", "text", "url", "file", "why", "cost", "clip", "kind")} if (busy or cur.get("step") in ("done", "error")) else {"step": "idle"}
    return out


FEATURED = {
    "image": ["nano_banana_2", "flux_3_1_image", "gpt_image_2_6", "flux_3_image", "grok_image"],
    "video": ["seedance_2_0_mini", "kling_4_0_flash", "veo3_1_lite", "seedance_2_5", "kling4_0", "wan3_0"],
}
SKIP = re.compile(r"upscal|remov|deflicker|fps|edit|genjutsu|topaz|depth|property studio|ad multiplier|decompos|outpaint|sprite|angles|motion control|replace|swap|lipsync|dub|3d|background|soul cast|soul location|studio", re.I)
CACHE = {"models": None, "at": 0, "info": {}}


def models(kind):
    """[{id, name, top}] of the models that make something from words alone, the best-known first."""
    if not CACHE["models"] or time.time() - CACHE["at"] > 3600:
        code, out = _run(["model", "list"], 60)
        found = []
        for line in out.splitlines():
            m = re.match(r"^(\S+)\s{2,}(.+?)\s{2,}(image|video)\s*$", line.strip())
            if m:
                found.append({"id": m.group(1), "name": m.group(2).strip(), "kind": m.group(3)})
        if found:
            CACHE["models"], CACHE["at"] = found, time.time()
    allm = [m for m in (CACHE["models"] or []) if m["kind"] == kind]
    top = [m for i in FEATURED.get(kind, []) for m in allm if m["id"] == i]
    rest = sorted((m for m in allm if m not in top and not SKIP.search(m["name"] + " " + m["id"])), key=lambda m: m["name"].lower())
    if not top and not rest:      # the list could not be read: the one model that is known to work
        top = [{"id": FEATURED[kind][0], "name": FEATURED[kind][0].replace("_", " ").title(), "kind": kind}]
    return [dict(m, top=True) for m in top] + [dict(m, top=False) for m in rest]


def info(model):
    """What this model accepts: the shapes of picture and the lengths of clip, from the tool itself."""
    if model in CACHE["info"]:
        return CACHE["info"][model]
    if not re.match(r"^[a-z0-9_]+$", model or ""):
        return {"aspects": ["9:16"], "durations": None, "duration": None}
    code, out = _run(["model", "get", model], 30)
    ok = {"9:16", "1:1", "16:9"}
    asp, dur, dd = ["9:16", "1:1", "16:9"], None, None
    for line in out.splitlines():
        m = re.match(r"^aspect_ratio\s+(\S+)\s+(\S+)", line)
        if m:
            got = [a for a in m.group(1).split(",") if a in ok]
            asp = got or asp
        m = re.match(r"^duration\s+(\S+)\s+(\S+)", line)
        if m:
            try:
                dd = int(m.group(2))
                dur = sorted({int(x) for x in m.group(1).split(",")}) if "," in m.group(1) else sorted({dd, 5, 8})
            except ValueError:
                dur = None
    got = {"aspects": asp, "durations": dur, "duration": dd}
    if out:
        CACHE["info"][model] = got
    return got


def cost(model, prompt, aspect="9:16", duration=None):
    """Credits this would use, or None when the tool will not say."""
    if not re.match(r"^[a-z0-9_]+$", model or ""):
        return None
    args = ["generate", "cost", model, "--prompt", " ".join(str(prompt or "a picture").split())[:600] or "a picture"]
    if aspect in info(model)["aspects"]:
        args += ["--aspect-ratio", aspect]
    if duration:
        args += ["--duration", str(int(duration))]
    code, out = _run(args, 60)
    m = re.search(r"(\d+)\s*credit", out)
    return int(m.group(1)) if m else None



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


def make(video, prompt, folder, aspect="9:16", kind="image", model=None, duration=None):
    """A picture or a short clip from the words, saved in <folder> (the video's pics folder). Returns at once; status() shows the rest."""
    prompt = " ".join(str(prompt or "").split())[:600]
    if not prompt:
        return {"ok": False, "why": "no words"}
    kind = "video" if kind == "video" else "image"
    model = model if re.match(r"^[a-z0-9_]+$", str(model or "")) else FEATURED[kind][0]
    if aspect not in info(model)["aspects"]:
        aspect = info(model)["aspects"][0]
    try:
        duration = int(duration) if duration and kind == "video" else None
    except (TypeError, ValueError):
        duration = None
    if duration and info(model)["durations"] and duration not in info(model)["durations"]:
        duration = info(model)["duration"]
    cur = _read()
    if cur.get("step") in ("installing", "signin", "working") and time.time() - cur.get("at", 0) < 1900:
        return {"ok": False, "why": "busy"}
    ok, plan, credits, ws = _account()
    if not (ok and ws):
        return {"ok": False, "why": "not connected"}
    PROC["stop"] = False
    _put(step="working", percent=3, text="Checking the price", url=None, why=None, file=None, cost=None, clip=None, kind=kind)
    limit = 900 if kind == "video" else 300
    speed = 0.25 if kind == "video" else 1.2

    def work():
        try:
            price = cost(model, prompt, aspect, duration)
            if price is not None and credits is not None and price > credits:
                return _put(step="error", why="credits", cost=price, text="Not enough Higgsfield credits (%d needed, %d left)." % (price, credits))
            _put(percent=8, text="Making your clip. This takes a few minutes." if kind == "video" else "Making your picture", cost=price)
            args = ["generate", "create", model, "--prompt", prompt, "--aspect-ratio", aspect]
            if duration:
                args += ["--duration", str(duration)]
            code, out = _run(args, 120)
            job = (re.findall(r"[0-9a-f]{8}-[0-9a-f-]{27}", out) or [None])[-1]
            if code != 0 or not job:
                return _put(step="error", why="create", text="Higgsfield would not start it. Try again in a minute.")
            began = time.time()
            link = None
            while time.time() - began < limit and not PROC["stop"]:
                _put(percent=min(88, 8 + int((time.time() - began) * speed)))
                code, out = _run(["generate", "wait", job], 40)
                m = re.search(r"https://\S+\.(?:png|jpg|jpeg|webp|mp4|mov|webm)", out)
                if m:
                    link = m.group(0)
                    break
                if re.search(r"fail|error|nsfw|reject", out, re.I) and code != 0:
                    return _put(step="error", why="refused", text="Higgsfield did not make it. Try other words.")
            if not link:
                return _put(step="error", why="slow", text="It took too long. You are not charged for one that did not finish.")
            _put(percent=93, text="Saving it")
            os.makedirs(folder, exist_ok=True)
            ext = os.path.splitext(link.split("?")[0])[1] or (".mp4" if kind == "video" else ".png")
            dest = os.path.join(folder, "higgs-%d%s" % (int(time.time()), ext))
            urllib.request.urlretrieve(link, dest)
            clip = None
            try:                                   # it joins this video's clip list, so the timeline and the editor AI can use it
                import broll
                work = os.path.dirname(folder)
                broll.add(work, [dest])
                real = os.path.realpath(dest)
                clip = next((f["id"] for f in broll.read(work)["files"] if f["path"] == real), None)
            except Exception as e:
                print("higgs add:", type(e).__name__, e)
            _put(step="done", percent=100, text="Your clip is ready" if kind == "video" else "Your picture is ready", file=dest, clip=clip, kind=kind)
        except Exception as e:
            _put(step="error", why="crash", text="Something went wrong. Try again.")
            print("higgs make:", type(e).__name__, e)
    threading.Thread(target=work, daemon=True).start()
    return {"ok": True}


def cancel():
    PROC["stop"] = True
    pid = _read().get("pid")
    if pid and pid != os.getpid():                 # a make that the editor AI started runs in its own process
        try:
            os.kill(int(pid), 15)
        except (OSError, ValueError):
            pass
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
        _put(step="idle", percent=0, text="", url=None, file=None, why=None, clip=None, pid=None)
    return {"ok": True}


def main(argv):
    """For the editor AI. start "<video>" "<words>" [--kind video|image] [--model m] [--seconds n] [--aspect 9:16] | status"""
    if argv[:1] == ["status"]:
        st = status()
        b = st["busy"]
        if not (st["installed"] and st["signed_in"]):
            print("NOT CONNECTED: tell them to open More, then AI pictures, and tap Connect Higgsfield.")
        else:
            print("READY, %s credits left. Now: %s %s" % (st["credits"], b.get("step"), ("clip " + str(b.get("clip"))) if b.get("clip") else ""))
        return 0
    if argv[:1] == ["start"] and len(argv) >= 3:
        for k in ("--kind", "--model", "--seconds", "--aspect"):
            if k in argv[3:] and argv.index(k) + 1 >= len(argv):
                print("NOT DONE: %s needs a value" % k)
                return 1
        if not re.match(r"^[A-Za-z0-9 _.-]+$", argv[1]) or not argv[2].strip():
            print("NOT DONE: the video name or the words are not right")
            return 1
        if _read().get("step") in ("installing", "signin", "working") and time.time() - _read().get("at", 0) < 1900:
            print("NOT DONE: one is being made right now. Tell them to wait for it.")
            return 1
        st = status()
        if not (st["installed"] and st["signed_in"]):
            print("NOT DONE: Higgsfield is not connected. Tell them to open More, then AI pictures, and tap Connect Higgsfield.")
            return 1
        subprocess.Popen([sys.executable, "-I", os.path.abspath(__file__), "run"] + argv[1:], cwd=HERE, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print("STARTED. It shows in More, then AI pictures, and joins the video's clips by itself when done. Tell them that in one sentence and end your turn.")
        return 0
    if argv[:1] == ["run"] and len(argv) >= 3:
        sys.path[:0] = [HERE, os.path.dirname(HERE)]
        import editor
        video, words, rest = argv[1], argv[2], argv[3:]

        def opt(k, d=None):
            return rest[rest.index(k) + 1] if k in rest and rest.index(k) + 1 < len(rest) else d
        work = editor.workdir(video)
        if not re.match(r"^[A-Za-z0-9 _.-]+$", video) or not os.path.isdir(work):
            return 1
        r = make(video, words, os.path.join(work, "broll"), opt("--aspect", "9:16"), opt("--kind", "image"), opt("--model"), opt("--seconds"))
        if r.get("ok"):
            _put(pid=os.getpid())
            while _read().get("step") == "working":
                time.sleep(2)
        return 0
    print(main.__doc__)
    return 2


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv[1:]))
