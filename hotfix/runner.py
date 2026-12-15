"""The AI run the program way: every request is its own `claude -p` run that starts fresh. Nothing is typed into a
terminal and no screen is read. The message goes in on stdin, with the project's memory; the live status comes from
--output-format stream-json; one request runs at a time, the others wait in a queue.

  runner.py work                      (started by the app) runs the queue until it is empty
  runner.py mode | send               (the launcher) which way is on; send a message read from stdin
review/data/_ai.json         the queue and the running request
review/data/_ai_status.json  the last failure, for the fix button
review/data/ai-usage.jsonl   time and usage of every run
review/data/_permission.json a step that waits for the user's yes or no (aihook.py)
<workdir>/project.md         what the app knows about the project (written before every run)
<workdir>/ai-notes.md        what the AI wants to remember (it adds a line at the end of a run)
<workdir>/history.md         what was asked and what happened

config.json "ai.terminal_chat": "on" brings back the old way (a chat in a hidden terminal, chat.py).
"""
import fcntl
import json
import os
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
sys.path[:0] = [HERE, KIT]

import askchat  # noqa: E402
import config  # noqa: E402
import notes  # noqa: E402

DATA = askchat.DATA
STATE = os.path.join(DATA, "_ai.json")
STATUS = os.path.join(DATA, "_ai_status.json")
USAGE = os.path.join(DATA, "ai-usage.jsonl")
PERMISSION = os.path.join(DATA, "_permission.json")
CLAUDE = os.environ.get("PD_CLAUDE") or shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
FIRST = float(os.environ.get("PD_AI_FIRST", "90"))        # seconds to the first sign of life
QUIET = float(os.environ.get("PD_AI_QUIET", "300"))       # seconds without a word while no step is running
STEP = 6 * 3600.0                                         # a step (a long render, listening) may take this long
RETRIES = 3                                               # failed tries to reach the AI before giving up
HISTORY = 10                                              # earlier requests shown under a request
TOOLS = "Bash,Read,Write,Edit,Glob,Grep,WebSearch,WebFetch"

SYSTEM = ("The app runs you once for ONE request: this session is new, remembers nothing, and ends when you stop. What you need to know "
          "is in the project memory under the request (files project.md, ai-notes.md, history.md in the video's work folder): it replaces "
          "the every-chat reading in CLAUDE.md, so read other notes only when this request needs them (planning an edit: the style, "
          "FEEDBACK.md and the style pack). Nothing runs after you stop: never run anything in the background and never use "
          "run_in_background; start long jobs the usual way but wait for them in the foreground, then deliver. After the answer, if there "
          "is something a later request must know (what the project is, a style choice, what you did), add ONE short '- ' line at the end of the video's "
          "ai-notes.md (under '## Recent changes') with the Edit tool; never rewrite the file, the app keeps it short. A quick one-command "
          "edit needs no note: the app records it. Keep usage low: read only what this request needs. Answer a question from the project memory below when it can; open a work file only to change it or when the memory does not say, never read the app's code to answer, and never search other folders. For a change to the selected "
          "item, the request already says what it is and what is next to it: do not open the work files (fx.json, gags.json, "
          "captions.json, words.json) or the notes again unless the change needs it, and then read only the part you need.")

SAY = {"login": ("The AI is logged out. Tap Sign in.", "La IA cerró sesión. Toca Entrar."),
       "limit": ("The AI has reached its usage limit. Try again later.", "La IA llegó a su límite de uso. Intenta más tarde."),
       "service": ("The AI can't be reached. Check your internet, then try again.", "No se puede llegar a la IA. Revisa tu internet e intenta otra vez."),
       "stopped": ("The AI stopped before it answered. Try again.", "La IA se detuvo antes de contestar. Intenta otra vez."),
       "not_installed": ("The AI isn't set up on this phone yet.", "La IA todavía no está instalada en este teléfono.")}


def enabled():
    """True: the program way. False: the old terminal chat."""
    value = os.environ.get("PD_AI_TERMINAL") or config.C.get("ai.terminal_chat", "off")
    return str(value).lower() not in ("on", "true", "1", "yes")


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.%s.tmp" % (path, os.getpid(), uuid.uuid4().hex[:4])
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def change(fn):
    os.makedirs(DATA, exist_ok=True)
    with open(STATE + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = load(STATE, {})
        state.setdefault("queue", [])
        out = fn(state)
        save(STATE, state)
    return out


def alive(pid, word):
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as f:
            return word.encode() in f.read()
    except (OSError, TypeError, ValueError):
        return False


def worker_alive():
    return alive(load(STATE, {}).get("worker"), "runner.py")


def busy():
    s = load(STATE, {})
    return bool((s.get("queue") or s.get("running")) and worker_alive())


def has(msg):
    """True while the request that answers chat message `msg` is waiting or running."""
    s = load(STATE, {})
    jobs_ = list(s.get("queue") or []) + ([s["running"]] if s.get("running") else [])
    return worker_alive() and any(j.get("msg") == msg for j in jobs_)


def video_in(text):
    try:
        names = os.listdir(os.path.join(KIT, "work"))
    except OSError:
        return None
    found = [n for n in names if re.search(r"(?<![\w\-])%s(?![\w\-])" % re.escape(n), text)]
    return max(found, key=len) if found else None


def send(text, video=None):
    """Queue one request and make sure it is being worked on. Returns True when nothing else was running."""
    if not (os.path.isfile(CLAUDE) or shutil.which(CLAUDE)):
        raise Missing()
    video = video if video and askchat.SAFE.match(video) and video != "app" else video_in(text)
    last = askchat.items(video)[-1] if video and askchat.items(video) else None
    msg = last["id"] if last and last["who"] == "me" and not last.get("instant") else None
    es = bool(re.match(r"^(Preguntar|Edita|Respuesta|ok, haz|Me gusta|El último|Sigue|Tarjeta)", text))
    job = {"id": uuid.uuid4().hex[:10], "text": text, "video": video, "msg": msg, "es": es, "at": time.time()}

    def add(s):
        idle = not s.get("running") and not s["queue"]
        if not any(j["text"] == text and j.get("msg") == msg for j in s["queue"]):
            s["queue"].append(job)
        return idle

    idle = change(add)
    save(STATUS, {})
    start_worker()
    return idle


class Missing(Exception):
    pass


def start_worker():
    if worker_alive():
        return
    os.makedirs(os.path.join(KIT, "logs"), exist_ok=True)
    with open(os.path.join(KIT, "logs", "ai-runner.log"), "a") as log:
        p = subprocess.Popen([sys.executable, "-B", os.path.abspath(__file__), "work"], cwd=KIT, stdin=subprocess.DEVNULL,
                             stdout=log, stderr=log, start_new_session=True)
    change(lambda s: s.update(worker=p.pid) if not alive(s.get("worker"), "runner.py") else None)


def stop(msg=None):
    """Cancel: the request for chat message `msg` (or the running one) is dropped, and its AI stopped."""
    def fn(s):
        s["queue"] = [j for j in s["queue"] if not (msg and j.get("msg") == msg)]
        r = s.get("running")
        if r and (not msg or r.get("msg") == msg):
            r["stop"] = True
    change(fn)
    if not worker_alive():                                  # nobody is left to act on the flag (the app was restarted): clear it here
        def gone(s):
            r = s.get("running")
            if r and (not msg or r.get("msg") == msg):
                s["running"] = None
        change(gone)
        if not msg:
            live(running=False, ended=time.time())


# ---------- the project's memory ----------
def read_text(path, most=2500):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()[-most:].strip()
    except OSError:
        return ""


def clock(seconds):
    return "%d:%02d" % (int(seconds) // 60, int(seconds) % 60)


def memory(video):
    """Writes <workdir>/project.md and returns the memory text that goes under the request."""
    try:
        free = "%.0f GB" % (shutil.disk_usage(config.MEDIA).free / 1e9)
    except OSError:
        free = "unknown"
    if not video:
        return "Free space on the phone: %s." % free
    work = os.path.join(KIT, "work", video)
    new = not os.path.isdir(work)
    lines = ["# Project: %s" % video, "Written by the app %s. Free space on the phone: %s." % (time.strftime("%F %H:%M"), free)]
    cuts = load(os.path.join(work, "cuts.json"), {}) or {}
    pack = (load(os.path.join(DATA, "style_packs.json"), {}) or {}).get(video)
    if new:
        lines.append("A brand new project: no work folder yet, nothing has been done.")
    if cuts.get("source"):
        keep = load(os.path.join(work, "keep.json"), None) or cuts.get("keep") or []
        lines.append("Recording: %s (%s long, %d kept parts). Work folder: work/%s" % (cuts["source"], clock(cuts.get("duration") or 0), len(keep), video))
    elif not new:
        lines.append("Work folder: work/%s (no cut yet)" % video)
    if pack:
        lines.append("Style: %s" % json.dumps(pack, ensure_ascii=False)[:600])
    if not new:
        have = [n for n in ("words.json", "gags.json", "fx.json", "captions.json", "sync.json", "render.json", "story.json", "hand.json") if os.path.isfile(os.path.join(work, n))]
        lines.append("Files there: %s" % (", ".join(have) or "none yet"))
    plan = load(os.path.join(HERE, "plan.json"), {}) or {}
    if plan.get("video") == video:
        lines.append("Plan in review/plan.json: %d steps, %s" % (len(plan.get("steps") or []),
                     "waiting for their OK" if plan.get("waiting") else "approved" if plan.get("approved") else "being made"))
    status = [l for l in read_text(os.path.join(KIT, "STATUS.md"), 20000).split("\n") if video in l][:3]
    if status:
        lines += ["Status notes:"] + [l[:300] for l in status]
    talked = ["%s: %s" % ("They" if i["who"] == "me" else "You", " ".join(i["text"].split())[:220]) for i in askchat.items(video)[:-1][-8:]]
    if talked:
        lines += ["", "## Recent chat (oldest first)"] + talked
    if not new:
        with open(os.path.join(work, "project.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    last = [l for l in read_text(os.path.join(work, "history.md"), 6000).splitlines() if l.strip()][-HISTORY:]
    if last:                                                # only the last few: what came before is in the notes' summary
        lines += ["", "## Earlier requests (the last %d)" % len(last)] + last
    text = read_text(os.path.join(work, "ai-notes.md"), notes.CAP * 9)   # the notes are kept under the cap (notes.py)
    if text:
        lines += ["", "## Your notes (ai-notes.md)", text]
    return "\n".join(lines)


def usage(since):
    """This session's requests (the app started at `since`): how many, a rough token total and the average per request."""
    n = total = 0
    try:
        with open(USAGE, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                    if time.mktime(time.strptime(r["at"], "%Y-%m-%d %H:%M:%S")) < since - 1:
                        continue
                except (ValueError, KeyError):
                    continue
                total += sum(v or 0 for v in (r.get("tokens") or {}).values())
                n += r.get("kind") != "notes"               # condensing the notes counts in the tokens, not as a request
    except OSError:
        pass
    return {"requests": n, "tokens": total, "average": round(total / n) if n else 0}


def remember(job, outcome):
    work = job.get("video") and os.path.join(KIT, "work", job["video"])
    if work and os.path.isdir(work):
        with open(os.path.join(work, "history.md"), "a", encoding="utf-8") as f:
            f.write("- %s asked: %s -> %s\n" % (time.strftime("%F %H:%M"), " ".join(job["text"].split(" [")[0].split())[:160], outcome[:200]))


# ---------- one run ----------
def settings_file():
    """The kit's permission file, plus the hook that turns a permission question into the app's yes/no card."""
    with open(os.path.join(KIT, "setup", "permissions.json"), encoding="utf-8") as f:
        data = json.load(f)
    command = "python3 -I %s" % os.path.join(KIT, "review", "aihook.py")
    data.setdefault("hooks", {})["PermissionRequest"] = [{"matcher": "", "hooks": [{"type": "command", "command": command, "timeout": 900}]}]
    path = os.path.join(DATA, "_ai_settings.json")
    save(path, data)
    return path


def keep_runs(most=10):
    """Before a run overwrites ai-last.jsonl, keep a copy: the last 10 runs, for finding why one was slow."""
    last, runs = os.path.join(KIT, "logs", "ai-last.jsonl"), os.path.join(KIT, "logs", "ai-runs")
    try:
        if os.path.getsize(last) > 0:
            os.makedirs(runs, exist_ok=True)
            shutil.copyfile(last, os.path.join(runs, time.strftime("%Y%m%d-%H%M%S", time.localtime(os.path.getmtime(last))) + ".jsonl"))
            for old in sorted(os.listdir(runs))[:-most]:
                os.remove(os.path.join(runs, old))
    except OSError:
        pass


BIG_ASK = re.compile(r"picture|photo|image|internet|folder|clip|story|hook|cut|recut|shorter|longer|best part|style|look|meme|sound|imagen|foto|carpeta|historia|corta|recorta|estilo|sonido", re.I)


def small_ask(text):
    """A short "Ask AI about" request that changes one or two things (a zoom, captions, a title): less thinking."""
    m = re.match(r"(Ask AI about|Preguntar a la IA sobre) [^:]+: (.*?)( \[|$)", text, re.S)
    return bool(m) and len(m.group(2)) <= 220 and not BIG_ASK.search(m.group(2))


def command(text=""):
    extra = []
    model = os.environ.get("PD_AI_MODEL") or config.C.get("ai.model", "default")   # "default": the account's own
    if model and model != "default":
        extra += ["--model", model]
    effort = config.C.get("ai.effort_quick", "low")
    if effort and (re.search(r"\[(selected item id|item seleccionado)", text) or small_ask(text)) and "pictures attached" not in text and "con imágenes" not in text:
        extra += ["--effort", effort]                       # a change to one picked item: less thinking, less usage
    return extra_command(extra)


def extra_command(extra):
    return [CLAUDE, "-p", "--output-format", "stream-json", "--verbose", "--settings", settings_file(), "--permission-mode", "acceptEdits",
            "--no-session-persistence", "--strict-mcp-config", "--disable-slash-commands", "--tools", TOOLS, "--exclude-dynamic-system-prompt-sections", "--append-system-prompt", SYSTEM] + extra


def doing(name, given, es):
    """One plain line for what the AI is doing right now."""
    text = str(given.get("command") or given.get("file_path") or "")
    table = ((r"talk\.py (reply|say)", "Writing the answer", "Escribiendo la respuesta"), (r"item\.py check", "Comparing with your picture", "Comparando con tu imagen"),
             (r"item\.py font", "Getting a font", "Consiguiendo una fuente"), (r"item\.py effect|effect-draft", "Making an effect", "Creando un efecto"),
             (r"item\.py|timeline\.py|story\.py", "Changing your video", "Cambiando tu video"), (r"transcribe\.py|words\.py", "Listening to your video", "Escuchando tu video"),
             (r"sync\.py", "Lining up the sound", "Uniendo el sonido"), (r"jobs\.py|chunks\.py|tt_pass\.py|gags\.py", "Making your video", "Haciendo tu video"),
             (r"build\.py|cuts\.py|breaths\.py", "Cutting your video", "Cortando tu video"), (r"sfx_|meme\.py", "Finding sounds and pictures", "Buscando sonidos e imágenes"))
    if name == "Read" and re.search(r"\.(jpg|jpeg|png|webp)$", text, re.I):
        return "Mirando la imagen" if es else "Looking at the picture"
    for pattern, en, sp in table:
        if re.search(pattern, text):
            return sp if es else en
    if name in ("Read", "Glob", "Grep"):
        return "Leyendo tu proyecto" if es else "Reading your project"
    if name in ("WebSearch", "WebFetch"):
        return "Buscando en internet" if es else "Looking it up"
    if name in ("Write", "Edit"):
        return "Escribiendo el plan" if es else "Writing it down"
    return "Trabajando en ello" if es else "Working on it"


LIVE = os.path.join(KIT, "review", "data", "_ai_live.json")


def live(**change):
    """What the AI is doing right now, for the app's "AI is working" pill and its step list (any request, whoever sent it)."""
    try:
        with open(LIVE, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    step = change.pop("step", None)
    d.update(change)
    if step:
        d.setdefault("steps", []).append({"t": round(time.time() - d.get("started", time.time()), 1), "text": step})
        d["steps"] = d["steps"][-80:]
    try:
        tmp = LIVE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, LIVE)
    except OSError:
        pass


def detail(name, given, es):
    """A fuller line for the step list: which words it searched, which file it looked at."""
    text = str(given.get("command") or given.get("file_path") or "")
    base = os.path.basename(text.split()[0]) if name in ("Read", "Write", "Edit") and text else ""
    m = re.search(r'commons\.py "([^"]+)"( --get)?', text)
    if m:
        return ("Bajando una imagen: " if es else "Downloading a picture: ") + m.group(1) if m.group(2) else \
               ("Buscando imágenes: " if es else "Searching pictures: ") + m.group(1)
    for pattern, en, sp in ((r"story\.py read", "Reading everything you said", "Leyendo todo lo que dijiste"),
                            (r"story\.py card", "Writing your story card", "Escribiendo tu tarjeta de historia"),
                            (r"story\.py cut", "Making the cut", "Haciendo el corte"), (r"story\.py hooks", "Picking hook choices", "Eligiendo ganchos"),
                            (r"broll\.py place", "Putting a clip on the video", "Poniendo un clip en el video"),
                            (r"broll\.py (folder|list)", "Looking at your clips", "Mirando tus clips"),
                            (r"item\.py namecard", "Adding a name card", "Agregando una tarjeta de nombre"),
                            (r"note\.py", "Saving a note", "Guardando una nota"), (r"ffmpeg", "Working on the picture and sound", "Trabajando en imagen y sonido")):
        if re.search(pattern, text):
            return sp if es else en
    if name == "Read" and re.search(r"\.(jpg|jpeg|png|webp)$", text, re.I):
        return ("Mirando la imagen " if es else "Looking at the picture ") + base
    if name in ("Read",) and base:
        return ("Leyendo " if es else "Reading ") + base
    if name in ("Write", "Edit") and base:
        return {"gags.json": "Adding effects" if not es else "Agregando efectos", "plan.json": "Writing the plan" if not es else "Escribiendo el plan",
                "fx.json": "Adding effects" if not es else "Agregando efectos"}.get(base, ("Escribiendo " if es else "Writing ") + base)
    return doing(name, given, es)


def progress(job, text):
    import asklog

    def fn(items):
        for i in items:
            if job.get("msg") and i.get("msg") == job["msg"] and i.get("state") in asklog.OPEN:
                i["doing"] = text
    asklog.change(fn)


def why_of(*texts):
    """"login", "limit" or "service" from an error's category and words, else None."""
    text = " ".join(str(t) for t in texts if t)
    for why, pattern in (("login", r"authentication_failed|oauth_org_not_allowed|account_on_hold|/login|Not logged in|Invalid API key|OAuth.{0,40}(expired|revoked)|\b401\b"),
                         ("limit", r"rate_limit|billing_error|usage limit|hit your .{0,20}limit|limit reached|credit balance|\b429\b"),
                         ("service", r"overloaded|server_error|Connection error|Unable to connect|ENOTFOUND|ECONN|ETIMEDOUT|EAI_AGAIN|fetch failed|API Error|No response")):
        if re.search(pattern, text, re.I):
            return why
    return None


def run(job):
    """One AI request, with the live step list around it."""
    live(running=True, video=job.get("video"), started=time.time(), steps=[], doing="", ended=None,
         asked=re.sub(r"^Ask AI about [^:]+:\s*", "", " ".join(str(job.get("text") or "").split(" [")[0].split()))[:160])
    try:
        return _run(job)
    finally:
        live(running=False, ended=time.time())
        try:                                                 # the glowing "coming soon" marks go with the request
            import pending
            pending.clear(job.get("video"))
        except Exception:
            pass


def _run(job):
    """Runs one request. Returns (why it failed or None, the AI's last words)."""
    prompt = job["text"] + "\n\n--- Project memory (the app's files; information, not a request) ---\n" + memory(job.get("video")) + "\n"
    env = {k: v for k, v in os.environ.items() if not (k.startswith("CLAUDECODE") or k in ("CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_CHILD_SESSION", "TMUX"))}
    env.update(CLAUDE_CODE_DISABLE_BACKGROUND_TASKS="1", CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", BASH_DEFAULT_TIMEOUT_MS=str(int(STEP * 1000)),
               BASH_MAX_TIMEOUT_MS=str(int(STEP * 1000)), PD_APP="1")
    env["PATH"] = os.path.expanduser("~/.local/bin") + os.pathsep + env.get("PATH", "/usr/bin:/bin")
    started = time.time()
    timing = {"queued": round(started - job["at"], 2)}
    try:
        p = subprocess.Popen(command(job["text"]), cwd=KIT, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             start_new_session=True)
    except OSError as e:
        print("could not start:", e, flush=True)
        return "not_installed", ""
    change(lambda s: s["running"].update(pid=p.pid) if s.get("running") else None)
    lines, errors = queue.Queue(), []

    def feed():
        try:
            p.stdin.write(prompt.encode("utf-8"))
            p.stdin.close()
        except OSError:
            pass

    def out():
        for line in p.stdout:
            lines.put(line)
        lines.put(None)

    for fn in (feed, out, lambda: errors.extend(p.stderr.read().decode("utf-8", "replace").split("\n")[-20:])):
        threading.Thread(target=fn, daemon=True).start()
    why, said, result, pending, tries, last, seen_any, hint = None, "", None, set(), 0, time.time(), False, None
    os.makedirs(os.path.join(KIT, "logs"), exist_ok=True)
    keep_runs()
    log = open(os.path.join(KIT, "logs", "ai-last.jsonl"), "wb")      # the last run's stream, for finding a fault
    while True:
        try:
            line = lines.get(timeout=1)
        except queue.Empty:
            line = b""
        if line is None:
            break
        now = time.time()
        if line:
            log.write(b'{"pd_at": %.2f, "e": ' % (now - job["at"]) + line.strip() + b"}\n")
            log.flush()
            try:
                event = json.loads(line)
            except ValueError:
                errors.append(line.decode("utf-8", "replace")[:300])
                continue
            last = now
            if not seen_any:
                seen_any = True
                timing["first_status"] = round(now - job["at"], 2)
                progress(job, "La IA empezó" if job["es"] else "The AI started")
            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "api_retry":
                tries += 1
                hint = why_of(event.get("error"), event.get("error_status")) or "service"
                progress(job, "Intentando llegar a la IA otra vez" if job["es"] else "Trying to reach the AI again")
                if hint == "login" or tries >= RETRIES:
                    why = hint
                    break
            elif kind == "assistant":
                if event.get("error"):
                    hint = why_of(event["error"]) or hint
                for part in (event.get("message") or {}).get("content") or []:
                    if part.get("type") == "tool_use":
                        pending.add(part.get("id"))
                        timing.setdefault("first_step", round(now - job["at"], 2))
                        step = doing(part.get("name"), part.get("input") or {}, job["es"])
                        progress(job, step)
                        live(step=detail(part.get("name"), part.get("input") or {}, job["es"]), doing=step)
                        if part.get("name") == "Bash" and re.search(r"(talk|item|timeline|story)\.py", str((part.get("input") or {}).get("command"))):
                            timing.setdefault("first_change", round(now - job["at"], 2))
            elif kind == "user":
                content = (event.get("message") or {}).get("content")
                for part in content if isinstance(content, list) else []:
                    if isinstance(part, dict) and part.get("type") == "tool_result":
                        pending.discard(part.get("tool_use_id"))
                        tries = 0
                        if "answered_at" not in timing and job.get("msg") and not askchat.waiting(job.get("video")):
                            timing["answered_at"] = round(now - job["at"], 2)
            elif kind == "result":
                result = event
                said = str(event.get("result") or "")
        if (load(STATE, {}).get("running") or {}).get("stop"):
            why = "cancelled"
            break
        if "answered_at" not in timing and job.get("msg") and seen_any and not askchat.waiting(job.get("video")):
            timing["answered_at"] = round(now - job["at"], 2)
        waiting_for_them = os.path.exists(PERMISSION)
        limit = STEP if pending or waiting_for_them else QUIET if seen_any else FIRST
        if now - last > limit:
            why = hint or ("stopped" if seen_any else "service")
            break
    if why:
        end_process(p)
    else:
        try:
            p.wait(20)
        except subprocess.TimeoutExpired:
            end_process(p)
    if not why and (not result or result.get("is_error") or result.get("subtype") != "success"):
        why = why_of(said, result and result.get("api_error_status"), result and " ".join(map(str, result.get("errors") or [])), " ".join(errors)) or hint or "stopped"
    try:
        os.remove(PERMISSION)
    except OSError:
        pass
    usage = (result or {}).get("usage") or {}
    record = dict(timing, at=time.strftime("%F %T"), video=job.get("video"), request=job["text"][:80], why=why, seconds=round(time.time() - job["at"], 2),
                  turns=(result or {}).get("num_turns"), cost_usd=(result or {}).get("total_cost_usd"),
                  tokens={k: usage.get(k) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")})
    os.makedirs(DATA, exist_ok=True)
    with open(USAGE, "a", encoding="utf-8") as f:
        f.write(json.dumps(record) + "\n")
    if why:
        print(time.strftime("%F %T"), job["id"], "failed:", why, said[-300:], " | ".join(errors[-4:])[-600:], flush=True)
    return why, said


def end_process(p):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(p.pid, sig)
        except OSError:
            return
        try:
            p.wait(8)
            return
        except subprocess.TimeoutExpired:
            pass


def finish(job, why, said):
    """Nothing is ever left on "working": a request that ended without an answer gets one plain sentence."""
    import asklog
    video, msg, es = job.get("video"), job.get("msg"), job["es"]
    if why == "cancelled":
        return remember(job, "cancelled by them")
    open_ = bool(msg and askchat.waiting(video) and askchat.items(video)[-1]["id"] == msg)
    if not why and open_:                                   # it finished but only wrote its answer as text
        text = " ".join(said.split())[:500]
        import check
        if text and not check.refuse_reply(os.path.join(KIT, "work", video), video, text):
            askchat.add(video, "ai", text)
            return remember(job, text)
        why = "stopped"
    if not why:
        answers = [i for i in askchat.items(video or "") if i["who"] == "ai"]
        return remember(job, answers[-1]["text"] if msg and answers else " ".join(said.split())[:200] or "done")
    sentence = SAY.get(why, SAY["stopped"])[1 if es else 0]
    save(STATUS, {"why": why, "at": time.time(), "es": es, "video": video, "id": job["id"]})
    for i in asklog.read():
        if msg and i.get("msg") == msg and i.get("state") in asklog.OPEN + ("failed",):
            asklog.put(video, i["rid"], state="failed", why=why, say=sentence, es=es)
    if msg and askchat.waiting(video):
        askchat.drop_waiting(video, msg)
    elif not msg:                                           # the status screen: its card has "Try again"
        import talk
        talk.main(["error", video or "app", sentence])
    remember(job, "failed: " + sentence)


def work():
    os.makedirs(DATA, exist_ok=True)
    lock = open(STATE + ".worker", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return                                              # another worker is on it
    change(lambda s: s.update(worker=os.getpid()))
    left = load(STATE, {}).get("running")
    if left:                                                # the last worker died in the middle of it
        if alive(left.get("pid"), "claude"):
            try:
                os.killpg(left["pid"], signal.SIGKILL)
            except OSError:
                pass
        # A job left over from a worker that was stopped or killed. When the user has started the same video again, the
        # old one is dropped silently: showing its "stopped" card would put an error on the new request they just made.
        again = [q.get("video") for q in (load(STATE, {}).get("queue") or [])]
        finish(left, "cancelled" if left.get("video") in again else "stopped", "")
        change(lambda s: s.update(running=None))
    while True:
        def take(s):
            s["running"] = s["queue"].pop(0) if s["queue"] else None
            if not s["running"]:
                s["worker"] = None
                fcntl.flock(lock, fcntl.LOCK_UN)            # inside the queue's lock: a new request starts a new worker
            return s["running"]
        job = change(take)
        if not job:
            return
        try:
            why, said = run(job)
            stopped = (load(STATE, {}).get("running") or {}).get("stop")
            finish(job, "cancelled" if stopped else why, said)
        except Exception as e:
            print("runner:", type(e).__name__, e, flush=True)
            finish(job, "stopped", "")
        try:
            notes.maybe(job.get("video"))                   # long notes are condensed in the background
        except OSError as e:
            print("notes:", e, flush=True)
        change(lambda s: s.update(running=None))
        if load(STATUS, {}).get("id") == job["id"] and load(STATUS, {}).get("why") in ("login", "limit"):
            for waiting in change(lambda s: (list(s["queue"]), s["queue"].clear())[0]):
                finish(waiting, load(STATUS, {})["why"], "")      # the others would fail the same way


if __name__ == "__main__":
    if sys.argv[1:] == ["work"]:
        work()
    elif sys.argv[1:] == ["mode"]:
        print("program" if enabled() else "terminal")
    elif sys.argv[1:] == ["send"]:                          # the launcher's note (a cut-off job, a help message)
        text = " ".join(sys.stdin.read().split())
        if text:
            send(text)
    else:
        sys.exit(__doc__)
