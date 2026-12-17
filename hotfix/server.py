#!/usr/bin/env python3
"""The review panel server. Standard library only.

Start:  bash <editor folder>/review/start_panel.sh
Open:   http://localhost:8080 in the phone's browser (another port: set PORT)

Binds to 127.0.0.1 only, so nothing outside the phone can reach it.
Folders: PD_MOVIES and PD_FINALS (defaults: config.json).
"""
import base64
import hmac
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import time
import uuid
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import appedit  # noqa: E402
import partrender  # noqa: E402
import manual  # noqa: E402
import quick  # noqa: E402
import reqlog  # noqa: E402
import refs  # noqa: E402
import asklog
import clipjob  # noqa: E402
import clipcaps  # noqa: E402
import customfx  # noqa: E402
import features  # noqa: E402
import higgs  # noqa: E402
import cuefix  # noqa: E402
import backup  # noqa: E402
import effects  # noqa: E402
import askchat  # noqa: E402
import check  # noqa: E402
import userfonts  # noqa: E402
import box  # noqa: E402
import micmatch  # noqa: E402
import timeline  # noqa: E402
import voiceover  # noqa: E402

import chat  # noqa: E402
import runner  # noqa: E402
STARTED = time.time()                                   # this session: since the app started
import editor  # noqa: E402
import firsttime  # noqa: E402
import redo_words  # noqa: E402
import memguard  # noqa: E402
import update  # noqa: E402
import item  # noqa: E402
import frame  # noqa: E402
import livejob  # noqa: E402
import live  # noqa: E402
import watch  # noqa: E402
import onboard  # noqa: E402
import pick  # noqa: E402
import projects  # noqa: E402
import proxy  # noqa: E402
import talk  # noqa: E402
import packs  # noqa: E402
import task  # noqa: E402
import settings  # noqa: E402
import learn  # noqa: E402
import story  # noqa: E402
MEDIA = config.MEDIA
MOVIES = config.MOVIES
FINALS = os.environ.get("PD_FINALS", os.path.join(MEDIA, "finals"))        # finished videos the user moved here (shown with a star)
CLEANUP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cleanup_request.json")
SAFE_NAME = re.compile(r"^[\w\-. ]{1,80}$")
PORT = int(os.environ.get("PORT") or config.PORT)
DATA = os.path.join(HERE, "data")
NOTES = os.path.join(HERE, "notes.json")
STATUS = os.path.join(HERE, "status.json")
PLAN = os.path.join(HERE, "plan.json")
VIDEO_RE = re.compile(r"^(.*?)(?:_v(\d+))?\.(mp4|mov|m4v)$", re.I)
LOCK = threading.Lock()
mimetypes.add_type("application/manifest+json", ".webmanifest")
LENGTHS = {}                    # (path, size, mtime) -> seconds, so each video is measured once


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def safe_join(base, rel):
    base_real = os.path.realpath(base)
    p = os.path.realpath(os.path.join(base, rel))
    if p == base_real or p.startswith(base_real + os.sep):
        return p
    return None


def list_videos():
    out = []
    for folder, base, url in (("movies", MOVIES, "/video/"), ("final", FINALS, "/final/")):
        try:
            names = []
            for dp, dn, fn in os.walk(base):
                if "credits" in dp.split(os.sep): continue
                names += [os.path.relpath(os.path.join(dp, f), base) for f in fn]
        except OSError:
            continue
        for name in names:
            m = VIDEO_RE.match(os.path.basename(name))
            if not m:
                continue
            full = os.path.join(base, name)
            try:
                st = os.stat(full)
            except OSError:
                continue
            if not os.path.isfile(full):
                continue
            out.append({
                "file": name,
                "key": m.group(1),
                "version": "v" + (m.group(2) or "1"),
                "size": st.st_size,
                "mtime": st.st_mtime,
                "folder": folder,                       # "final" = it sits in the finals folder (star in the panel)
                "url": url + urllib.parse.quote(name),
            })
    out.sort(key=lambda v: v["mtime"], reverse=True)
    return out


def save_thumb(key, ver, nid, data_url):
    """note thumbnail captured by the page (jpeg data URL, max ~400 KB) -> data/<key>/<ver>/notes/<id>.jpg"""
    import base64
    if not data_url or not data_url.startswith("data:image/jpeg;base64,"):
        return None
    if not SAFE_NAME.match(key) or not re.match(r"^v\d+$", ver):
        return None
    raw = base64.b64decode(data_url.split(",", 1)[1])
    if len(raw) > 400000:
        return None
    d = os.path.join(DATA, key, ver, "notes")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, nid + ".jpg"), "wb") as f:
        f.write(raw)
    return "notes/" + nid + ".jpg"


def cleanup_candidates():
    """files in Movies whose video already has a final in the finals folder: the usual 'extra copies' list (never deleted by the panel)."""
    vids = list_videos()
    finals = {}
    for v in vids:
        if v["folder"] == "final":
            finals.setdefault(v["key"], []).append(v)
    items = []
    for v in vids:
        if v["folder"] == "movies" and v["key"] in finals:
            items.append({"file": v["file"], "key": v["key"], "version": v["version"], "size": v["size"],
                          "final": finals[v["key"]][0]["file"]})
    items.sort(key=lambda x: (x["key"], x["version"]))
    return {"items": items, "total": sum(i["size"] for i in items)}


def video_length(path, size, mtime):
    key = (path, size, mtime)
    if key not in LENGTHS:
        try:
            r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                               capture_output=True, text=True, timeout=10)
            LENGTHS[key] = float(r.stdout.strip())
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None                     # unknown (still being copied?): try again next time
    return LENGTHS[key]


def videos_with_paths():
    out = list_videos()
    for v in out:
        v["path"] = os.path.join(FINALS if v["folder"] == "final" else MOVIES, v["file"])
    return out


VOMIX = {}                      # video key -> how the voice-over mix is going


def vo_base(key):
    """The newest finished video of this name that is not itself a voice-over mix."""
    for v in videos_with_paths():
        if v["key"] == key and os.path.isfile(v["path"]):
            return {"file": v["file"], "path": v["path"], "url": v["url"]}
    return None


def vo_preview(key, start=True):
    """A project that is not exported yet: a plain cut of it (no effects) to record the voice-over over. Returns
    (base, preparing): base when the cut is ready and newer than the project's cuts, else it is being made."""
    work = editor.workdir(key) if SAFE_NAME.match(key) else None
    keep = os.path.join(work, "keep.json") if work else ""
    if not work or not os.path.isfile(keep):
        return None, False
    out = os.path.join(work, "vo_base.mp4")
    if os.path.isfile(out) and os.path.getmtime(out) >= os.path.getmtime(keep):
        return {"file": "vo_base.mp4", "path": out, "url": "/vopreview/" + urllib.parse.quote(key)}, False
    if not start:
        return None, False
    if livejob.live_job():
        return None, True
    now = time.time()
    if now - VOPREP.get(key, 0) < 20:                       # just started: the screen asks again every few seconds
        return None, True
    VOPREP[key] = now
    try:
        mine = manual.read(work) or {}
        source = mine.get("source") or editor.source_of(key)
        part = os.path.join(work, "vo_base.part.mp4")
        build = ["build.py", work, source, part, "--keep", keep] + (["--size", "landscape"] if mine.get("landscape") else [])
        steps = [build, ["ffmpeg", "-v", "error", "-y", "-i", part, "-c", "copy", "-movflags", "+faststart", out]]
        if not source or not start_direct(work, key, steps, out, "vo_render.json"):
            return None, False
    except Exception as e:
        print("voice-over preview:", type(e).__name__, e)
        return None, False
    return None, True


def vo_find(key):
    return vo_base(key) or vo_preview(key, False)[0]


VOPREP = {}


def vo_mix(key):
    try:
        base = vo_find(key)
        name = os.path.splitext(os.path.basename(base["path"]))[0]
        if base["file"] == "vo_base.mp4":                    # the project's own cut: the result is named after the project
            name, n = key, 1
            while os.path.exists(os.path.join(config.MOVIES, name + " voice-over.mp4")):
                n += 1
                name = "%s_v%d" % (key, n)
            st = voiceover.load(key)                          # the cut may have changed since the recording: its length now
            st["video"], st["vdur"] = base["path"], voiceover.probe(base["path"])[0]
            voiceover.save(key, st)
        out = os.path.join(config.MOVIES, name + " voice-over.mp4")
        out = voiceover.cmd_mix(key, out)
        VOMIX[key] = {"running": False, "file": os.path.basename(out), "url": "/video/" + urllib.parse.quote(os.path.basename(out)),
                      "key": os.path.splitext(os.path.basename(out))[0]}
    except voiceover.Fail as e:
        VOMIX[key] = {"running": False, "error": str(e).split("\n")[0]}
    except Exception:
        VOMIX[key] = {"running": False, "error": "I couldn't put the voice-over on the video."}


def inbox_files():
    base = os.path.join(MEDIA, "inbox")
    found = []
    for dp, dn, fn in os.walk(base):
        dn[:] = [d for d in dn if not d.startswith(".")]            # hidden files (.nomedia, trash) are not videos to edit
        found += [os.path.relpath(os.path.join(dp, f), base) for f in fn
                  if not f.startswith(".") and os.path.isfile(os.path.join(dp, f))]
    return sorted(found)


def home_info():
    recent = [{"name": v["key"], "date": v["mtime"], "url": v["url"],
               "length": video_length(v["path"], v["size"], v["mtime"])}
              for v in [v for v in videos_with_paths() if v["folder"] == "final"][:12]]
    inbox = inbox_files()
    return {"lang": livejob.jobs.language(), "inbox_count": len(inbox), "inbox_files": inbox[:30], "recent": recent}


def saved_video(video, since, wrote, by_name):
    """watch.saved_video: a video without a readable length is not finished, so it does not count."""
    wanted = {os.path.realpath(os.path.join(livejob.KIT, o)) for o in wrote}
    return any(v["mtime"] >= since and (os.path.realpath(v["path"]) in wanted or (by_name and v["key"] == video))
               and video_length(v["path"], v["size"], v["mtime"]) for v in videos_with_paths())


watch.saved_video = saved_video


def job_info():
    info = livejob.current(videos_with_paths())
    if info.get("state") == "rendering":
        info["frame"] = frame.first(livejob.frame_sources())
    if info.get("state") == "done":
        path = info.pop("path")
        info["frame"] = frame.url(path)
        st = os.stat(path)
        info["length"] = video_length(path, st.st_size, st.st_mtime)
    return info


# Which Claude model and effort the chat starts with. "" = Claude Code's own default (what the kit did before).
MODELS = ("", "claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "opusplan")
EFFORTS = ("", "low", "medium", "high", "xhigh", "max")
MODEL_FILE = os.path.join(config.HOME, ".claude-model")
EFFORT_FILE = os.path.join(config.HOME, ".claude-effort")


def pick_get(path, allowed):
    try:
        with open(path, encoding="utf-8") as f:
            v = f.read().strip()
    except OSError:
        return ""
    return v if v in allowed else ""


def pick_set(path, allowed, v):
    if v not in allowed:
        raise ValueError("bad choice")
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(v)
    os.replace(tmp, path)


def model_get():
    return pick_get(MODEL_FILE, MODELS)


def effort_get():
    return pick_get(EFFORT_FILE, EFFORTS)


def settings_info():
    info = firsttime.info()
    info.update(settings.overview(videos_with_paths()))
    info["model"] = model_get()
    info["effort"] = effort_get()
    try:
        info["packs"] = packs.listing()
    except OSError:
        info["packs"] = None
    info["movies_folder"], info["finals_folder"] = settings.plain_path(MOVIES), settings.plain_path(FINALS)
    return info


ASK_MOST = 2000                                           # "Tell the AI what you want"


def start_edit(body):
    """Tell the chat which files to edit. Nothing is moved or copied."""
    video, mic = body.get("video"), body.get("mic")
    if not pick.allowed(video, "video") or (mic and not pick.allowed(mic, "mic")):
        return {"ok": False, "why": "missing", "message": ""}
    name = base = pick.video_name(video)
    n = 1
    while manual.read(editor.workdir(name)):                 # a project they edit themselves is never written into
        n += 1
        name = "%s-ai%s" % (base, "" if n == 2 else n - 1)
    stem, n = name, 1
    while n < 100 and editor.workdir(name) and any(os.path.exists(os.path.join(editor.workdir(name), f))
                                                  for f in ("words.json", "cuts.json", "keep.json")):
        n += 1                                               # the same clip again = a fresh project: an old one is never
        name = "%s-%d" % (stem, n)                           # reused (its old plan made the AI answer "already done" and loop)
    try:
        proxy.request(video)             # the browser's copy starts now, while the AI plans: the Editor then plays at once
    except OSError:
        pass
    asked = " ".join("".join(c if c.isprintable() else " " for c in str(body.get("ask") or "")).split())[:ASK_MOST]
    files = []
    if body.get("files"):                                    # the paperclip: a plan, a script, a PDF... read before anything
        import attach
        try:
            os.makedirs(editor.workdir(name), exist_ok=True)
            files = attach.move(body.get("files"), editor.workdir(name))
        except OSError:
            files = []
    if files:
        asked = (asked + " [They attached these files: READ THEM FIRST, they say what the video is about and what they "
                 "want to say, and follow them for the story card: %s]" % ", ".join(files)).strip()
    try:                                                     # the project always knows its recording (Stop clears task.json,
        J = livejob.jobs
        known = J.read(os.path.join(J.DIR, "sources.json"), {}) or {}                 # and the AI's cuts.json has no "source")
        known[name] = sorted(set(known.get(name, [])) | {video})
        J.write(os.path.join(J.DIR, "sources.json"), known)
    except (OSError, ValueError, AttributeError):
        pass
    try:
        pack, shape = packs.choose(body.get("pack"), body.get("format"))
        packs.remember(name, pack, shape, asked)             # before the message: the tools look it up by video
    except packs.Problem:
        return {"ok": False, "why": "pack", "message": ""}
    except OSError:
        return {"ok": False, "why": "not_sent", "message": ""}
    text = pick.message(video, mic, body.get("lang"), name, packs.path_of(pack), shape, asked)
    done = say(text, name)
    if not done["ok"]:
        return done
    sent = time.time()
    try:
        length = pick.look(video, "video").get("length")
        task.start(name, video, mic, length, body.get("lang"))
        task.jobs.write(task.FILE, dict(task.current() or {}, text=text))       # to start it again if it stops
        write_json(editor.PICKED, {"video": video, "at": sent})
    except OSError:
        pass
    seen = livejob.current(videos_with_paths())          # an older "ready" must not answer for this video
    return dict(done, video=name, old_job=seen.get("id"), sent=sent)


HOLD = float(os.environ.get("PD_SEND_HOLD", "17"))      # one request never waits longer (the page gives up at 20 s)
LIMIT = float(os.environ.get("PD_SEND_LIMIT", "90"))     # after this nothing more is typed for a request
_sends, _sends_lock = {}, threading.Lock()


def bounded(fn, body):
    """Run a send behind the request. The page's retry carries the same "rid": it joins the send that is still going, or
    gets its success again, so one tap never types a message twice."""
    rid = str(body.get("rid") or uuid.uuid4().hex)[:60]
    with _sends_lock:
        for old in [k for k, v in _sends.items() if time.time() - v["at"] > 600]:
            del _sends[old]
        job = _sends.get((fn.__name__, rid))
        if not job or (job["done"].is_set() and not job["result"].get("ok")):
            job = _sends[(fn.__name__, rid)] = {"done": threading.Event(), "result": None, "at": time.time()}

            def work(job=job):
                try:
                    job["result"] = fn(body)
                except Exception:
                    job["result"] = {"ok": False, "why": "not_sent"}
                    raise
                finally:
                    job["done"].set()
            threading.Thread(target=work, daemon=True).start()
    return job["result"] if job["done"].wait(HOLD) else {"ok": False, "why": "starting"}


def say(text, video=None):
    """Hand one message to the AI. The program way: its own fresh run, queued (runner.py). The old way (config.json
    "ai.terminal_chat": "on"): typed into the chat; a chat that is not alive is started first, a hiccup retried once."""
    if runner.enabled():
        try:
            started = runner.send(text, video)
        except runner.Missing:
            return {"ok": False, "why": "not_installed", "message": text}
        except OSError as e:
            print("runner:", e)
            return {"ok": False, "why": "not_sent", "message": text}
        return {"ok": True, "started": started, "message": text, "sent": time.time()}
    until = time.time() + LIMIT
    for attempt in (1, 2):
        try:
            started = chat.send(text, until)
        except chat.Problem as e:
            if attempt == 1 and time.time() + 6 < until and e.why in ("waiting", "start_failed", "not_sent") and not (e.why == "not_sent" and chat_box()):
                time.sleep(2)
                continue
            return {"ok": False, "why": e.why, "message": text}
        return {"ok": True, "started": started, "message": text, "sent": time.time()}


def chat_box():
    """True when text is left in the chat's input box (a second paste would double it)."""
    try:
        return bool(chat.input_box(chat.screen()))
    except chat.Problem:
        return False


def choices_file(video, plan):
    """The pause choices, where build.py applies them."""
    work = editor.workdir(video)
    if not work or not os.path.isdir(work):
        return
    gaps = plan.get("gaps") or []
    data = {k: [[g["start"], g["end"]] for g in gaps if g.get("choice") == k] for k in ("keep", "cut")}
    write_json(os.path.join(work, "choices.json"), data)


def plan_hand_cuts(video, work):
    """The user's cuts go into the plan like any other edit: Export then sends them and the editor keeps them."""
    manual.remember(work)
    if manual.read(work) and not editor.plan_for(video):     # their own project has no plan to keep up to date
        return
    plan = read_json(PLAN, {})
    if plan.get("video") != video:
        if plan.get("waiting"):                              # another video's plan waits: leave it alone
            return
        plan = {"video": video, "steps": [], "summary": "Cuts changed in the app."}
    plan.update(app_edits=[n["text"] for n in appedit.active(work)], hand_cuts=editor.edit.HAND.hand(work)["cuts"], hand_order=editor.edit.HAND.hand(work)["order"], waiting=True, app_cuts=True,
                user_edits=time.strftime("%Y-%m-%dT%H:%M:%S"))
    pick = read_json(os.path.join(work, "choices.json"), {})     # export() rewrites that file from the plan's pauses
    plan["gaps"] = [{"start": a, "end": b, "choice": k} for k in ("keep", "cut") for a, b in pick.get(k, [])]
    write_json(PLAN, plan)


def answers_text(plan):
    out = []
    for s in plan.get("steps") or []:
        if s.get("answer"):
            out.append("%s: %s" % (s.get("text"), s["answer"]))
        elif s.get("dropped"):
            out.append("%s: leave this out" % s.get("text"))
    out += ["%s: %s" % (q.get("q"), q["answer"]) for q in plan.get("questions") or [] if q.get("answer")]
    out += ["%s: %s" % (r.get("text"), r["answer"]) for r in plan.get("this_video") or [] if r.get("answer")]
    out += ["pause at %.1f-%.1f s: %s it" % (g["start"], g["end"], g["choice"]) for g in plan.get("gaps") or []]
    return "; ".join(" ".join(x.split()) for x in out)


def nearby(view, it, most=4):
    """The items around the picked one, so the AI does not have to read the work files to know them."""
    rows = []
    for b in view.get("blocks") or []:
        rows.append((b["start"], b["end"], "Sound" if b["layer"] == "sound" else "Text" if b["layer"] == "text" else b["label"], b["label"], b.get("ref")))
    for c in view.get("captions") or []:
        rows.append((c["start"], c["end"], "Caption", " ".join(c["lines"]), c.get("ref")))
    for i, p in enumerate(view.get("pieces") or []):
        rows.append((p["start"], p["end"], "Clip", "Part %d" % (i + 1), p.get("ref")))
    mid = (it["start"] + it["end"]) / 2
    rows = sorted((r for r in rows if r[4] != it["ref"] and r[1] > it["start"] - 3 and r[0] < it["end"] + 3), key=lambda r: abs((r[0] + r[1]) / 2 - mid))[:most]
    if not rows:
        return ""
    return " Nearby: " + "; ".join('%s "%s" %.2f-%.2f s' % (k, " ".join(str(n).replace('"', "'").split())[:30], a, b) for a, b, k, n, _ in sorted(rows)) + "."


def about_item(video, ref):
    """The picked item in the editor's words, read from the work files (never from what the page says about it)."""
    plan = read_json(PLAN, {})
    plan = plan if plan.get("video") == video else {}
    m = re.match(r"^step:(\d{1,3})$", ref)
    if m:
        steps = plan.get("steps") or []
        if int(m.group(1)) >= len(steps):
            return None
        s = steps[int(m.group(1))]
        clean = " ".join(str(s.get("text", "")).replace('"', "'").split())[:120]
        return {"ref": ref, "note": ' [about plan step %d only: "%s" at %s. Change nothing else]' % (int(m.group(1)) + 1, clean, s.get("time"))}
    work = editor.workdir(video)
    try:
        view = item.look(work, plan) if work else None
        it = item.find(view, ref) if view else None
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError):
        it = None
    if not it:
        return None
    name = " ".join(it["name"].replace('"', "'").split())[:60]
    near = nearby(view, it)
    return {"ref": ref, "note": ' [selected item id %s = %s "%s", %.2f-%.2f s as shown, %.2f s long.%s "it"/"this" mean this item; change ONLY it. '
            'For a change one of these makes, run exactly ONE command and end your turn: python3 review/item.py set "%s" "%s" strength|size <times> '
            '(or words "..", color "#RRGGBB", volume <dB>, speed <times>) --reply "<short answer>"; or item.py length .. <seconds>, remove, '
            'move .. earlier|later, with the same --reply%s]' % (ref, it["type"], name, it["start"], it["end"], it["end"] - it["start"], near, video, ref,
            '; captions on only this part: python3 review/item.py caption "%s" "%s" on|off --reply "<short answer>"' % (video, ref) if ref.startswith("clip:") else "")}


_warmed = [0.0]


def keep_warm():
    """While the editor screen is open the hidden chat is kept running, so a message never waits for it to start."""
    if onboard.APP and time.time() - _warmed[0] > 20:
        _warmed[0] = time.time()
        threading.Thread(target=chat.warm, daemon=True).start()


def learned(fn, *a, **k):
    """A note for their style pack; the edit itself never fails because of it."""
    try:
        fn(*a, **k)
    except Exception as e:
        print("note not saved:", type(e).__name__, e)


def has_effects(work):
    """True when this video already has a cut with effects on it."""
    try:
        duration = read_json(os.path.join(work, "cuts.json"), {}).get("duration")
        return bool(duration and editor.edit.kept(work, duration)
                    and (editor.edit.view(work, float(duration), None, False) or {}).get("blocks"))
    except (ValueError, TypeError, KeyError, OSError):
        return False


def tell(video, message):
    """say(), with what the user did in the app since the editor's last turn."""
    work = editor.workdir(video)
    words, heard = appedit.news(work) if work and os.path.isdir(work) else ("", None)
    done = say(message + words, video)
    if done["ok"] and words:
        heard()
    return done


def item_edit(body):
    """An instant edit on the picked item: no AI."""
    video, ref, do = str(body.get("video") or ""), str(body.get("ref") or ""), str(body.get("do") or "")
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    if not work or not os.path.isdir(work):
        return {"ok": False, "why": "missing"}
    if livejob.live_job():
        return {"ok": False, "why": "rendering"}
    words = read_json(os.path.join(work, "words.json"), [])
    length = read_json(os.path.join(work, "cuts.json"), {}).get("duration")
    with LOCK:
        try:
            before = editor.edit.kept(work, length) if length else []
            mark = appedit.run(work, ref, do, str(body.get("text") or "")[:200])
        except (item.No, ValueError, TypeError, KeyError, IndexError, OSError) as e:
            return {"ok": False, "why": str(e)}
        plan_hand_cuts(video, work)
        if ref.startswith("clip:"):
            learned(lambda: learn.cuts_changed(video, words, before, editor.edit.kept(work, length), editor.edit.HAND.minus))
    return {"ok": True, "mark": mark}


def namecard_add(body):
    """A new name card at one time of the timeline: no AI, with Undo."""
    video, text = str(body.get("video") or ""), str(body.get("text") or "")[:80]
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    if not work or not os.path.isdir(work):
        return {"ok": False, "why": "missing"}
    if livejob.live_job():
        return {"ok": False, "why": "rendering"}
    try:
        at = float(body.get("at"))
    except (TypeError, ValueError):
        return {"ok": False, "why": "no time"}
    with LOCK:
        try:
            mark = item.add_namecard(work, text, at)
            item.HAND.tag(work, 'added the name card "%s" at %d:%02d' % (" ".join(text.split())[:30], mark["start"] // 60, mark["start"] % 60))
        except (item.No, ValueError, TypeError, KeyError, IndexError, OSError) as e:
            return {"ok": False, "why": str(e)}
        plan_hand_cuts(video, work)
    return {"ok": True, "mark": mark}


def text_add(body):
    """A new text from the Add button: no AI, with Undo."""
    video, text = str(body.get("video") or ""), str(body.get("text") or "")[:120]
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    if not work or not os.path.isdir(work):
        return {"ok": False, "why": "missing"}
    if livejob.live_job():
        return {"ok": False, "why": "rendering"}
    try:
        at = float(body.get("at"))
    except (TypeError, ValueError):
        return {"ok": False, "why": "no time"}
    with LOCK:
        try:
            mark = item.add_text(work, text, at)
            item.HAND.tag(work, 'added the text "%s" at %d:%02d' % (" ".join(text.split())[:30], mark["start"] // 60, mark["start"] % 60))
        except (item.No, ValueError, TypeError, KeyError, IndexError, OSError) as e:
            return {"ok": False, "why": str(e)}
        plan_hand_cuts(video, work)
    return {"ok": True, "mark": mark}


def zoom_add(body):
    """A new zoom from the toolbar's Zoom panel: no AI, with Undo."""
    video = str(body.get("video") or "")
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    if not work or not os.path.isdir(work):
        return {"ok": False, "why": "missing"}
    if livejob.live_job():
        return {"ok": False, "why": "rendering"}
    try:
        at, amount, dur = float(body.get("at")), float(body.get("amount", 0.2)), float(body.get("dur", 2))
    except (TypeError, ValueError):
        return {"ok": False, "why": "no time"}
    with LOCK:
        try:
            mark = item.add_zoom(work, at, str(body.get("shape") or "inout"), amount, dur)
            item.HAND.tag(work, "added a zoom at %d:%02d" % (mark["start"] // 60, mark["start"] % 60))
        except (item.No, ValueError, TypeError, KeyError, IndexError, OSError) as e:
            return {"ok": False, "why": str(e)}
        plan_hand_cuts(video, work)
    return {"ok": True, "mark": mark}


def story_note(video, text):
    """For a request for a new cut: the transcript is put in a file ahead, so the editor needs one command, not two."""
    if not re.search(r"best (parts|moments|bits)|highlights|\brecut|shorten|\bmax\w* \d+|\d+ ?(s|sec|seconds|segundos)\b.*max|mejores (partes|momentos)|recorta", text, re.I):
        return ""
    work = editor.workdir(video)
    if not work or not os.path.isfile(os.path.join(work, "words.json")):
        return ""
    try:
        r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "story.py"), "read", video], capture_output=True, text=True, timeout=30)
        if r.returncode:
            return ""
        path = os.path.join(work, "story_read.txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(r.stdout)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return (" [If this asks for a new or shorter cut: story.py read is already done, in %s. Read that file, then run ONE command, "
            "python3 review/story.py card ... (hook + point + ending must fit any limit). It answers them itself: end your turn.]" % path)


def story_answer(body):
    """"Yes, that's it" or "Fix it" on the story card."""
    video, answer = str(body.get("video") or ""), body.get("answer")
    text = " ".join(str(body.get("text") or "").split())[:300]
    fail = {"ok": False, "why": "missing", "message": ""}
    if SAFE_NAME.match(video) and answer == "hooks":         # the editor's Hooks sheet: what is on the card
        try:
            got = story.hooks_of(video)
        except (story.No, OSError, KeyError, IndexError, TypeError, ValueError):
            got = None
        return {"ok": bool(got), "hooks": got}
    if SAFE_NAME.match(video) and re.match(r"^rehook[0-9]$", str(answer or "")):     # A/B test: open on another hook, no AI
        if livejob.live_job():
            return {"ok": False, "why": "rendering"}
        try:
            with LOCK:
                new = story.rehook(video, int(answer[6:]))
                plan_hand_cuts(video, editor.workdir(video))
        except (story.No, ValueError, OSError, KeyError, IndexError, TypeError) as e:
            return {"ok": False, "why": str(e)}
        learned(learn.note, video, 'tried another hook (A/B test): "%s"' % new[:120], "story")
        return {"ok": True, "hook": new}
    if SAFE_NAME.match(video) and re.match(r"^hook[01]$", str(answer or "")):     # another hook: the app swaps it, no AI
        try:
            old, new = story.swap_hook(video, int(answer[4:]))
        except (story.No, ValueError, OSError, KeyError, IndexError, TypeError):
            return fail
        learned(learn.note, video, 'picked another hook: "%s" instead of "%s"' % (new[:120], old[:120]), "story")
        return {"ok": True, "again": True}
    if not SAFE_NAME.match(video) or answer not in ("yes", "fix") or (answer == "fix" and not text):
        return fail
    card = story.load(video)
    if card.get("state") != "waiting":
        return {"ok": True} if card.get("state") in ("yes", "done") and answer == "yes" else fail
    es = body.get("lang") == "es"
    story.store(video, dict(card, state=answer, fix=text))        # first: the cut tool looks for the yes
    shown = ("Sí, es eso" if es else "Yes, that's it") if answer == "yes" else text
    asked = askchat.add(video, "me", shown)
    work = editor.workdir(video)
    if answer == "yes" and work and os.path.isfile(os.path.join(work, "words.json")):   # the app makes the cut itself; if it cannot, the editor does
        try:
            r = subprocess.run([sys.executable, "-B", os.path.join(HERE, "story.py"), "cut", video, "--app"],
                               capture_output=True, text=True, timeout=60)
        except subprocess.TimeoutExpired:
            r = None
        if r and not r.returncode:
            try:                                             # clips they gave this video wait for the cut: the editor places them now
                import broll
                waiting = broll.unplaced(work)
            except Exception:
                waiting = []
            try:                                             # the editor planned more for after the yes (titles, pictures...)
                with open(os.path.join(work, "ai-notes.md"), encoding="utf-8") as f:
                    later = bool(re.search(r"after the yes|after their yes|despu[eé]s del s[ií]", f.read(), re.I))
            except OSError:
                later = False
            try:                                             # the pack is the style: the cut alone never shows it
                chosen = packs.choices()["videos"].get(video) or {}
                pack_dir = packs.path_of(chosen["pack"]) if packs.exists(chosen.get("pack")) else ""
            except Exception:
                pack_dir = ""
            if waiting or later or pack_dir:
                clips = ((", y sus clips (review/broll.py list, luego broll.py place)" if es else
                          ", and their clips (review/broll.py list, then broll.py place)") if waiting else "")
                notes = ((" y lo que tu nota en ai-notes.md dice para despues del si" if es else
                          " and what your note in ai-notes.md says for after the yes") if later else "")
                if pack_dir:
                    tell(video, ("Corte hecho para %s con la tarjeta de historia. Ahora dale el estilo de su paquete (%s): lee "
                                 "OTRA VEZ cada archivo de esa carpeta, piensa como se ve ESE estilo en ESTE video, y pon sobre el "
                                 "corte los titulos, textos, tarjetas, zooms y efectos que el paquete describe (construye lo que "
                                 "falte, EFFECTS.md)%s%s. SIGUE LA REGLA STYLE PASS: el ritmo (cuantos cambios para este largo), "
                                 "la mezcla (maximo un tercio texto; el resto fotos, sonidos de su biblioteca, un efecto de recorte de "
                                 "la persona, zooms) y consigue tu mismo fotos y sonidos. Escribe el plan, di plan listo y responde "
                                 "con talk.py reply: cuantos de cada tipo pusiste contra los cambios que pide el paquete" if es else
                                 "Cut made for %s from the story card. Now give it the look of its style pack (%s): read EVERY "
                                 "file in that folder again, think about how THAT style looks on THIS video, and put on the cut "
                                 "the titles, text, cards, zooms and effects the pack describes (build what is missing, "
                                 "EFFECTS.md)%s%s. Follow the STYLE PASS rule: the pace (how many changes for this length), "
                                 "the mix (at most a third text; the rest pictures, sounds from their library, a person cut-out "
                                 "effect, zooms), and get the pictures and sounds yourself. Write the plan, say plan ready, then "
                                 "answer with talk.py reply: how many of each kind you placed against the changes the pack asks for") % (video, pack_dir, notes, clips))
                else:
                    tell(video, ("Corte hecho para %s con la tarjeta de historia. Ahora haz el resto de lo que pidieron: lo que tu nota "
                                 "en ai-notes.md dice para despues del si%s. Luego responde con talk.py reply" if es else
                                 "Cut made for %s from the story card. Now do the rest of what they asked: what your note in "
                                 "ai-notes.md says for after the yes%s. Then answer with talk.py reply") % (video, clips))
            return {"ok": True, "instant": True}
        print("instant cut not made, asking the editor:", r and r.stdout[-300:])
    if answer == "yes":
        msg = ("Tarjeta de historia de %s: sí, es eso. Ahora haz el corte (review/story.py cut) y responde con talk.py reply" if es
               else "Story card for %s: yes, that's it. Now make the cut (review/story.py cut), then answer with talk.py reply") % video
    else:
        msg = ("Tarjeta de historia de %s: arréglala: %s [escribe la tarjeta otra vez y responde con talk.py reply]" if es
               else "Story card for %s: fix it: %s [write the card again, then answer with talk.py reply]") % (video, text)
    done = tell(video, msg)
    if not done["ok"]:
        story.store(video, card)
        askchat.drop(video, asked)
    elif answer == "fix":
        learned(learn.note, video, 'fixed the story card (it said the video was about "%s"): %s' % (card.get("about"), text), "story")
    return done


def text_most():
    """How long one request may be: the program way takes it on stdin; the old way typed it into a chat."""
    return 6000 if runner.enabled() else 600


def ask_ai(body):
    video, text = str(body.get("video") or ""), " ".join(str(body.get("text") or "").split())[:text_most()]
    pictures, es = body.get("pictures") or [], body.get("lang") == "es"
    if pictures and not text:
        text = "Mira estas imágenes." if es else "Look at these pictures."
    if not text or not SAFE_NAME.match(video):
        return {"ok": False, "why": "missing", "message": ""}
    work, saved = editor.workdir(video), []
    if pictures:
        if not work or not os.path.isdir(work):
            return {"ok": False, "why": "missing", "message": ""}
        try:
            refs.decode(pictures)
        except refs.Bad:
            return {"ok": False, "why": "picture", "message": ""}
    note, more = "", {}
    if body.get("about"):                                   # the item picked on the timeline: only that one
        found = about_item(video, str(body["about"]))
        if not found:
            return {"ok": False, "why": "gone", "message": ""}
        note = found["note"]
        more["about"] = {"ref": found["ref"], "label": " ".join(str(body.get("label") or "").split())[:80]}
    else:
        note = story_note(video, text)
    if manual.read(editor.workdir(video)):
        note += manual.NOTE["es" if body.get("lang") == "es" else "en"]
    if pictures:
        try:
            saved = refs.add(work, pictures, text)
            about = note.split(" For a change one of these")[0] + "]" if " For a change one of these" in note else note   # they must be read first
            asked_in = refs.request(work, video, text, about, saved, es)
        except (refs.Bad, OSError) as e:
            print("pictures:", type(e).__name__, e)
            return {"ok": False, "why": "not_sent", "message": ""}
        more["pics"] = [n for n, _, _ in saved]
    again = body.get("again") if isinstance(body.get("again"), dict) else None
    if again:                                               # only check_choice sends this (the web handler removes it)
        more["check_of"], more["es"] = again["clip"], es
        note = ((" [segundo intento, pedido por ellos: corrige SOLO esto en la parte %s: %s Referencia: %s. Luego item.py check y item.py verdict, como en EFFECTS.md]" if es else
                 " [their one more try: fix ONLY this on clip id %s: %s Reference picture: %s. Then item.py check and item.py verdict, as in EFFECTS.md]")
                % (again["clip"], again["still"].rstrip(".") + ".", again["ref"]))
    elif pictures:
        more["es"] = es
    askchat.take_mark(video)                                # an old highlight never goes with a new answer
    rid = str(body.get("rid") or "")
    if asklog.cancelled(rid):
        return {"ok": True, "cancelled": True}
    asked = askchat.add(video, "me", text, **more)          # shown at once; taken back if it never arrives
    try:                                                    # glowing marks right away, where the words say things will land
        __import__("pending").guess(video, text, body.get("t") or 0, es)
    except Exception as e:
        print("pending guess:", e)
    begin_request(video, asked)
    asklog.put(video, rid, text=text, msg=asked, state="sent", es=es)
    how = "" if body.get("about") and not str(body["about"]).startswith("step:") else " [responde con talk.py reply, en una línea corta]" if es else " [answer with talk.py reply, one short line]"
    if pictures:                                            # kept short: the details are in the request file
        short = text if len(text) <= 160 else text[:160] + "…"
        note = (" [con imágenes: primero lee %s y haz lo que dice]" if es else " [pictures attached: read %s first and follow it]") % asked_in
        text, how = short, " [responde con talk.py reply]" if es else " [answer with talk.py reply]"
    how += (" [si falta algo para lograrlo (fuente, diseño, animación, efecto), constrúyelo en este mismo pedido según EFFECTS.md; nunca digas que falta]" if es
            else " [whatever is missing for this (font, layout, animation, effect, setting), build it in this same request as EFFECTS.md says; never say it is missing]")
    how += " [si no cambias nada, di por qué en una frase con talk.py reply]" if es else " [if you change nothing, say why in one sentence with talk.py reply]"
    done = tell(video, ("Preguntar a la IA sobre %s: %s%s%s" if es else "Ask AI about %s: %s%s%s") % (video, text, note, how))
    if not done["ok"] or asklog.cancelled(rid):
        try:
            __import__("pending").drop_auto(video)
        except Exception:
            pass
    if not done["ok"]:
        askchat.drop(video, asked)
        asklog.failed(video, rid, done.get("why"), es)
    elif asklog.cancelled(rid):                             # cancelled while it was on its way
        asklog.interrupt(asked)
        askchat.drop(video, asked)
    else:
        asklog.thinking(video, rid)
    return done


def begin_request(video, asked):
    work = editor.workdir(video)
    if work and os.path.isdir(work):
        reqlog.begin(work, asked)


def say_bar(body):
    """The prompt bar: simple requests are done here at once, everything else goes to the AI."""
    video, text = str(body.get("video") or ""), " ".join(str(body.get("text") or "").split())[:text_most()]
    ref = str(body.get("about") or "")
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    if body.get("pictures"):                                 # pictures are always for the AI to look at
        return ask_ai(body)
    got = quick.parse(text, "" if ref.startswith("step:") else ref) if work and os.path.isdir(work) and text else None
    if not got:
        return ask_ai(body)
    what, arg = got
    if what == "captions_here" or (what == "captions" and ref.startswith("clip:")):
        if not ref.startswith("clip:"):                       # "this clip" with nothing picked: the one under the playhead
            try:
                at = float(body.get("t") or 0)
            except (TypeError, ValueError):
                at = 0.0
            ref = next((p["ref"] for p in (item.look(work) or {}).get("pieces") or [] if p["start"] <= at < p["end"]), "")
            if not ref:
                return ask_ai(body)
        return captions_request(video, work, body, text, ref, bool(arg))
    if what == "captions" and arg and not read_json(os.path.join(work, "words.json"), []) and not livejob.jobs.read(editor.edit.HAND.files(work)["captions"]):
        return captions_request(video, work, body, text, "", True)    # no transcript yet: the whole video is listened to
    rid = str(body.get("rid") or "")
    if livejob.live_job():
        asklog.put(video, rid, text=text, state="failed", say=asklog.words("rendering", body.get("lang") == "es"))
        return {"ok": False, "why": "rendering"}
    what, arg = got
    es = body.get("lang") == "es"
    more = {"about": {"ref": ref, "label": " ".join(str(body.get("label") or "").split())[:80]}} if ref else {}
    with LOCK:
        mark, extra, state = None, {}, "done"
        try:
            now = float(body.get("t") or 0)
        except (TypeError, ValueError):
            now = 0.0
        words = read_json(os.path.join(work, "words.json"), [])
        length = read_json(os.path.join(work, "cuts.json"), {}).get("duration")
        before = editor.edit.HAND.snapshot(work)
        try:
            kept = editor.edit.kept(work, length) if length else []
            if what == "captions":
                extra["captions"] = (read_json(os.path.join(HERE, os.pardir, "style.json"), {}) or {}).get("add_captions") is True
                firsttime.update({"habits": {"captions": arg}})
                own = clipcaps.read(work)
                if any(r[2] != arg for r in own["ranges"]):       # the whole video: single clips follow it again
                    own["ranges"] = [r for r in own["ranges"] if r[2] == arg]
                    editor.edit.HAND.record(work, lambda: clipcaps.write(work, own))
                answer = ("Subtítulos %s (en todos tus videos)." if es else "Captions %s (for all your videos).") % (
                    ("activados" if arg else "apagados") if es else "on" if arg else "off")
            elif what == "undo":
                if not editor.edit.change(work, "undo"):
                    raise quick.Said("No hay nada que deshacer." if es else "Nothing to undo.")
                answer = "Deshecho." if es else "Undone."
            else:
                done = quick.run(work, what, arg, ref, now, es)
                if done is None:
                    return ask_ai(body)
                answer, mark = done
        except quick.Failed as e:
            answer, state = str(e), "failed"
        except quick.Said as e:
            answer, state = str(e), "nochange"
        except (item.No, ValueError, TypeError, KeyError, IndexError, OSError) as e:
            why, state = str(e), "nochange" if str(e) == "nothing to undo" else "failed"
            answer = ("Nada que deshacer." if es else "Nothing to undo.") if why == "nothing to undo" else "%s." % (why[:1].upper() + why[1:])
        asked = askchat.add(video, "me", text, instant=True, **more)
        reqlog.save(work, asked, before=before, **extra)
        asklog.put(video, rid, text=text, msg=asked, instant=True, state=state, say=answer)
        askchat.add(video, "ai", answer, **({"mark": mark} if mark else {}))
        if editor.edit.HAND.snapshot(work) != before:
            plan_hand_cuts(video, work)
            if length and what in ("start", "end", "item"):
                learned(lambda: learn.cuts_changed(video, words, kept, editor.edit.kept(work, length), editor.edit.HAND.minus))
    return {"ok": True, "instant": True, "reply": answer, "mark": mark, "id": asked, "state": state}


def captions_request(video, work, body, text, ref, on):
    """Captions for one clip (or, with ref "", the whole video): made by the app itself, no AI."""
    es, rid = body.get("lang") == "es", str(body.get("rid") or uuid.uuid4().hex)[:60]
    if asklog.cancelled(rid):
        return {"ok": True, "cancelled": True}
    if livejob.live_job():
        asklog.put(video, rid, text=text, state="failed", say=asklog.words("rendering", es))
        return {"ok": False, "why": "rendering"}
    more = {"about": {"ref": ref, "label": " ".join(str(body.get("label") or "").split())[:80]}} if ref else {}
    with LOCK:
        if clipjob.alive(rid):
            return {"ok": True, "instant": False, "kind": "captions"}
        asked = askchat.add(video, "me", text, **more)

        def listen(job):
            ranges, label = clipjob.target(work, ref, es)
            made, lang = clipjob.run(work, ranges, label, es, job) if on else ([], "")
            return ranges, label, made, lang

        def finish(result, why):
            with LOCK:
                answer, mark = "", None
                try:
                    if why:
                        raise why
                    if livejob.live_job():
                        raise clipjob.No(asklog.words("rendering", False), asklog.words("rendering", True))
                    ranges, label, made, lang = result
                    HAND = editor.edit.HAND
                    before, extra = HAND.snapshot(work), {}
                    if not ref:
                        extra["captions"] = (read_json(os.path.join(HERE, os.pardir, "style.json"), {}) or {}).get("add_captions") is True
                        firsttime.update({"habits": {"captions": on}})
                    answer, mark = clipjob.apply(work, ref, ranges, on, made, lang, label, es)
                    reqlog.save(work, asked, before=before, after=HAND.snapshot(work), **extra)
                    plan_hand_cuts(video, work)
                    state = "done"
                except clipjob.No as e:
                    answer, state = e.es if es else str(e), "failed"
                except Exception as e:
                    print("captions:", type(e).__name__, e)
                    answer, state = "No se pudieron hacer los subtítulos." if es else "The captions couldn't be made.", "failed"
                asklog.put(video, rid, state=state, say=answer)
                askchat.add(video, "ai", answer, **({"mark": mark} if mark else {}))

        asklog.put(video, rid, text=text, msg=asked, kind="captions", instant=True, state="thinking", asked=time.time(), es=es)
        clipjob.start(rid, listen, finish)
    return {"ok": True, "instant": False, "kind": "captions"}


def effect_request(body):
    """"My effects": a saved effect put on a clip, tested again on a copy first. No AI."""
    video, ident, ref = str(body.get("video") or ""), str(body.get("id") or ""), str(body.get("ref") or "")
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    es, rid = body.get("lang") == "es", str(body.get("rid") or uuid.uuid4().hex)[:60]
    if not work or not os.path.isdir(work) or not customfx.ID.match(ident) or not ref.startswith("clip:"):
        return {"ok": False, "why": "gone"}
    with LOCK:
        if livejob.live_job():
            return {"ok": False, "why": "rendering"}
        name = next((e["name"] for e in effects.listing() if e["id"] == ident), ident)
        text = ("Efecto: %s" if es else "Effect: %s") % name
        asked = askchat.add(video, "me", text)

        def finish(result, why):
            with LOCK:
                state, mark = "done", None
                if why:
                    state, answer = "failed", why.es if es else str(why)
                else:
                    answer, mark = result
                    plan_hand_cuts(video, work)
                    reqlog.save(work, asked, before=before, after=editor.edit.HAND.snapshot(work))
                asklog.put(video, rid, state=state, say=answer)
                askchat.add(video, "ai", answer, **({"mark": mark} if mark else {}))

        def make(job):
            look = effects.saved_look(ident)
            if look:                                        # a saved font and layout: put on the clip's captions
                return clipjob.style_clip(work, ref, look, job)
            try:
                return effects.add(work, ref, os.path.join(customfx.library(), ident), ident)
            except effects.No as e:
                why = str(e).split(": ", 1)[-1].split(" Fix the files")[0].split(". STOP")[0].rstrip(".")
                raise clipjob.No("That effect didn't pass its test: %s." % why, "Ese efecto no pasó la prueba: %s." % why)

        before = editor.edit.HAND.snapshot(work)
        asklog.put(video, rid, text=text, msg=asked, kind="effect", instant=True, state="thinking", asked=time.time(), es=es)
        clipjob.start(rid, make, finish)
    return {"ok": True, "instant": False, "kind": "effect"}


def check_choice(body):
    """"Try again" or "Keep this" under a side-by-side. Only a tap starts another try."""
    video, ident, choice = str(body.get("video") or ""), str(body.get("id") or ""), body.get("choice")
    es = body.get("lang") == "es"
    words = check.WORDS["es" if es else "en"]
    if not SAFE_NAME.match(video) or choice not in ("again", "keep"):
        return {"ok": False, "why": "missing"}
    with LOCK:
        got = check.choose(video, ident, choice)
    if not got:
        return {"ok": False, "why": "gone"}
    if choice == "keep":
        askchat.add(video, "me", words["keep"], instant=True)
        askchat.add(video, "ai", words["kept"])
        return {"ok": True}
    done = ask_ai({"video": video, "lang": body.get("lang"), "rid": body.get("rid"), "text": words["again"], "again": got})
    if not done.get("ok"):
        check.reopen(video, ident)
    return done


def undo_request(body):
    video = str(body.get("video") or "")
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    if not work or not os.path.isdir(work):
        return {"ok": False, "why": "missing"}
    if livejob.live_job():
        return {"ok": False, "why": "rendering"}
    with LOCK:
        ident = str(body.get("id") or "")
        step = read_json(reqlog.file(work, ident), {})
        try:
            reqlog.undo(work, ident)
        except (reqlog.No, ValueError, TypeError, KeyError, OSError) as e:
            return {"ok": False, "why": str(e)}
        if step.get("captions") is not None:
            firsttime.update({"habits": {"captions": step["captions"]}})
        plan_hand_cuts(video, work)
    return {"ok": True}


def part(video, a, b):
    """The few seconds the live effects can't draw, made in the background."""
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    source = editor.source_of(video) if work else None
    if not work or not source:
        return {"state": "failed"}
    if livejob.live_job():
        return {"state": "working"}
    shown = editor.preview_of(video, source)
    if not shown["url"]:
        return {"state": "working"}
    preview = (manual.read(work)["preview"] if shown["url"].startswith("/mpreview/")
               else os.path.join(DATA, shown["url"][len("/data/"):]))
    try:
        got = partrender.state(work, preview, float(a), float(b))
    except (ValueError, TypeError, KeyError, IndexError, OSError) as e:
        print("preview part:", type(e).__name__, e)
        return {"state": "failed"}
    return dict(got, url="/part/%s/%s.mp4" % (video, got["name"]))


def start_manual(body):
    """Edit myself: the picked clips, in the order picked, straight onto the timeline. No AI."""
    clips, mic = body.get("videos"), body.get("mic")
    if (not isinstance(clips, list) or not 0 < len(clips) <= manual.MOST_CLIPS or not all(pick.allowed(c, "video") for c in clips)
            or (mic and not pick.allowed(mic, "mic"))):
        return {"ok": False, "why": "missing"}
    with LOCK:
        try:
            used = {v["key"] for v in videos_with_paths()} | {(task.current() or {}).get("video")}
            name = manual.create(pick.video_name(clips[0]), clips, mic or None, used)
        except OSError:
            return {"ok": False, "why": "not_sent"}
    return {"ok": True, "video": name}


def ai_help(body):
    """The user tapped "Let AI help": the transcript and a plan for their own project. Only ever from that tap."""
    video, es = str(body.get("video") or ""), body.get("lang") == "es"
    work = editor.workdir(video) if SAFE_NAME.match(video) else None
    mine = manual.read(work)
    if not mine or mine.get("state") != "ready":
        return {"ok": False, "why": "missing", "message": ""}
    try:
        pack, shape = packs.choose(None, None)
        packs.remember(video, pack, shape, "")
        path = packs.path_of(pack)
    except (packs.Problem, OSError):
        path, shape = None, ""
    mic = mine.get("mic") if len(mine["clips"]) == 1 else None        # joined clips already carry the mic's sound
    text = pick.message(mine["source"], mic, body.get("lang"), video, path, shape) + manual.NOTE["es" if es else "en"]
    with LOCK:
        manual.put(work, help="asked")
        manual.remember(work)
    done = say(text, video)
    with LOCK:
        if done["ok"]:
            manual.set_mode(video, "both")
        else:
            manual.put(work, help=None)
    return done


def after_ai(video):
    """The AI's plan for their own project just arrived: make sure nothing of theirs is gone."""
    work = editor.workdir(video)
    mine = manual.read(work)
    if not mine or mine.get("help") != "asked":
        return
    plan = editor.plan_for(video)
    if plan and plan.get("waiting"):
        with LOCK:
            if manual.read(work).get("help") == "asked":
                try:
                    manual.keep_mine(work)
                except (ValueError, TypeError, KeyError, IndexError, OSError) as e:
                    print("keeping their edits:", type(e).__name__, e)
                    return
                manual.put(work, help="done")


def direct_steps(video, work):
    """The render steps of the last render, with only the output name changed: what the AI would do for an edit made in the
    app. None when anything they changed is not in those steps (then the AI plans it)."""
    old = read_json(os.path.join(work, "render.json"), {})
    steps = old.get("steps") if isinstance(old, dict) else None
    if not isinstance(steps, list) or not steps or not all(isinstance(x, list) and x for x in steps):
        return None
    if not os.path.isfile(os.path.join(work, "keep.json")):
        return None
    blob = json.dumps(steps)
    files = editor.edit.HAND.files(work)
    got = {k: manual.jobs.read(files[k]) for k in ("gags", "fx", "cues", "captions")}
    fx = got["fx"] or {}
    drawn = any(v for k, v in fx.items() if k not in ("face", "R", "M0"))
    timed = any(fx.get(k) for k in ("freezes", "speeds", "hardcuts"))
    for k in ("gags", "captions"):
        if got[k] and os.path.basename(files[k]) not in blob:
            return None
    if drawn and "tt_pass.py" not in blob:
        return None
    if (got["cues"] or timed) and "sfx_mix.py" not in blob:
        return None
    movies = config.MOVIES.rstrip("/")
    mine = re.compile(r"^%s/%s(_v\d+)?\.mp4$" % (re.escape(movies), re.escape(video)))
    out, n = os.path.join(config.MOVIES, video + ".mp4"), 1
    while os.path.exists(out):
        n += 1
        out = os.path.join(config.MOVIES, "%s_v%d.mp4" % (video, n))
    changed = 0
    for st in steps:
        i = 3 if st[0] == "build.py" else len(st) - 1 if st[0] == "ffmpeg" else None
        if i is not None and len(st) > i and isinstance(st[i], str) and mine.match(st[i]):
            st[i] = out
            changed += 1
        if st[0] == "build.py" and (len(st) < 3 or not os.path.isfile(str(st[2]))):
            return None
    return (steps, out) if changed else None


def engine_caption_args(work):
    """The caption options the export will use (as full_steps decides them), for the engine's caption layer."""
    old = read_json(os.path.join(work, "render.json"), {})
    steps = old.get("steps") if isinstance(old, dict) else None
    build = next((x for x in steps or [] if isinstance(x, list) and len(x) > 3 and os.path.basename(str(x[0])) == "build.py"), None)
    args = [str(a) for a in (build or [])[4:]]
    files = editor.edit.HAND.files(work)
    if manual.jobs.read(files["captions"]):
        return ["--captions", files["captions"]]
    if "--no-captions" in args:
        clip = manual.jobs.read(os.path.join(work, "clipcaps.json")) or {}
        if clip.get("ranges"):
            none = os.path.join(work, "captions_none.json")
            write_json(none, [])
            return ["--captions", none]
        return ["--no-captions"]
    return []


def engine_source(video, work):
    """(the recording this video is made from, is the video landscape) for the one engine. A wide recording still makes a vertical
    video (cropped to the speaker, reframe.py) unless the render was asked to be landscape."""
    old = read_json(os.path.join(work, "render.json"), {})
    steps = old.get("steps") if isinstance(old, dict) else None
    build = next((x for x in steps or [] if isinstance(x, list) and len(x) > 3 and os.path.basename(str(x[0])) == "build.py"), None)
    src = str(build[2]) if build and os.path.isfile(str(build[2])) else editor.source_of(video)
    land = any("landscape" in [str(a) for a in st] for st in (steps or []) if isinstance(st, list)) if build else False
    return src, land


def mov_avcc(path):
    """The H.264 decoder settings (the avcC box) inside an .mp4/.mov, for the phone's own video decoder. None if absent."""
    import struct
    try:
        with open(path, "rb") as f:
            size = os.path.getsize(path)
            pos = 0
            while pos + 8 <= size:                        # find the "moov" box at the top level (start or end of the file)
                f.seek(pos)
                n, kind = struct.unpack(">I4s", f.read(8))
                head = 8
                if n == 1:
                    n = struct.unpack(">Q", f.read(8))[0]
                    head = 16
                elif n == 0:
                    n = size - pos
                if kind == b"moov":
                    f.seek(pos + head)
                    moov = f.read(min(n - head, 64 << 20))
                    i = moov.find(b"avcC")
                    if i < 4:
                        return None
                    box = struct.unpack(">I", moov[i - 4:i])[0]
                    return moov[i + 4:i - 4 + box]
                if n < 8:
                    return None
                pos += n
    except (OSError, struct.error):
        return None
    return None


ENGINE_INDEX_LOCK = threading.Lock()


def engine_index(work, src):
    """Where each frame of the recording sits in the file (time, place, size, key frame), its decoder settings and how it is
    turned, so the phone reads it straight through with its own decoder instead of jumping to every frame. Kept in pops/."""
    import base64
    st = os.stat(src)
    key = __import__("hashlib").sha1(("%s|%d|%d" % (src, st.st_size, int(st.st_mtime))).encode()).hexdigest()[:16]
    cache = os.path.join(work, "pops", "index_%s.json" % key)
    with ENGINE_INDEX_LOCK:
        got = read_json(cache, None)
        if got:
            return got
        avcc = mov_avcc(src)
        info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                                          "stream=codec_name,width,height:stream_side_data=rotation", "-of", "json", src],
                                         capture_output=True, text=True, timeout=60).stdout or "{}")
        s0 = (info.get("streams") or [{}])[0]
        if s0.get("codec_name") != "h264" or not avcc or len(avcc) < 4:
            got = {"ok": False, "why": "not h264"}
        else:
            r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time,dts_time,size,pos,flags",
                                "-of", "json", src], capture_output=True, text=True, timeout=600)
            packets = []
            for p in json.loads(r.stdout or "{}").get("packets", []):
                try:
                    packets.append([round(float(p["pts_time"]), 5), int(p["pos"]), int(p["size"]), 1 if "K" in p.get("flags", "") else 0])
                except (KeyError, ValueError, TypeError):
                    continue
            rot = next((int(round(float(d["rotation"]))) for d in s0.get("side_data_list") or [] if "rotation" in d), 0)
            got = {"ok": bool(packets), "codec": "avc1.%02x%02x%02x" % (avcc[1], avcc[2], avcc[3]), "description": base64.b64encode(avcc).decode(),
                   "width": int(s0.get("width") or 0), "height": int(s0.get("height") or 0), "rotation": rot, "packets": packets}
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        write_json(cache, got)
        return got


ENGINE_FAST_LOCK = threading.Lock()


def engine_fast_path(work, src):
    """Where the quick-to-read copy of this recording lives (it may not exist)."""
    st = os.stat(src)
    key = __import__("hashlib").sha1(("%s|%d|%d" % (src, st.st_size, int(st.st_mtime))).encode()).hexdigest()[:16]
    return os.path.join(work, "pops", "fast_%s.mp4" % key)


def engine_fast_copy(work, src):
    """The export reads a recording fast only when it is H.264 in an .mp4/.mov. A .webm (VP9) or HEVC recording made it
    jump to every frame (17 minutes for 46 s on the phone, 2026-12-16). So make one H.264 copy once (no sound, picture only,
    same frame times) and read that. Returns the copy's path, or None when the recording is already fine or the copy failed."""
    out = engine_fast_path(work, src)
    with ENGINE_FAST_LOCK:
        if os.path.isfile(out) and os.path.getsize(out) > 1000:
            return out
        try:
            info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                                             "-of", "json", src], capture_output=True, text=True, timeout=60).stdout or "{}")
            codec = ((info.get("streams") or [{}])[0]).get("codec_name")
            if codec == "h264" and mov_avcc(src):
                return None
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + ".part.mp4"
            r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-map", "0:v:0", "-an", "-c:v", "libx264", "-preset", "ultrafast",
                                "-crf", "20", "-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-movflags", "+faststart", tmp],
                               capture_output=True, text=True, timeout=1500)
            if r.returncode != 0 or not os.path.isfile(tmp) or os.path.getsize(tmp) < 1000:
                try: os.remove(tmp)
                except OSError: pass
                return None
            os.replace(tmp, out)
            return out
        except (OSError, ValueError, subprocess.SubprocessError):
            return None


def engine_model(video, work):
    """The one engine's model for this video: its effects (engine_model.py), the recording to draw from, and its frame."""
    src, land = engine_source(video, work)
    try:
        r = subprocess.run([manual.TOOLPY, "-I", os.path.join(manual.KIT, "engine_model.py"), work] + (["landscape"] if land else [])
                           + (["--src", src] if src else []) + engine_caption_args(work),
                           capture_output=True, text=True, timeout=300)
        model = json.loads(r.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError) as e:
        print("engine model:", type(e).__name__, e)
        return {"ok": False, "why": "model"}
    model.update(ok=True, source=src, source_url=("/api/engine/source?video=%s" % urllib.parse.quote(video)) if src else None)
    return model


ENGINE_SOUND_LOCK = threading.Lock()


def engine_sound(video, work):
    """The edit's finished sound for the one engine (engine_sound.py: the export's own sound code), kept in
    pops/engine_sound.m4a until something that changes the sound changes. Returns {ok, path, missing}."""
    src, land = engine_source(video, work)
    if not src:
        return {"ok": False, "why": "no recording"}
    old = read_json(os.path.join(work, "render.json"), {})
    steps = old.get("steps") if isinstance(old, dict) else None
    build = next((x for x in steps or [] if isinstance(x, list) and len(x) > 3 and os.path.basename(str(x[0])) == "build.py"), None)
    bargs = [str(a) for a in (build or [])[4:]]
    extra = []
    for k in ("--mic", "--mic-offset"):
        if k in bargs and bargs.index(k) + 1 < len(bargs):
            extra += [k, bargs[bargs.index(k) + 1]]
    extra += engine_caption_args(work)
    stamp = [src, os.path.getsize(src), extra]
    for n in ("keep.json", "choices.json", "clipvol.json", "fx.json", "cues.json", "sfx_cfg.json", "sync.json", "gags.json", "voiceover.json"):
        f = os.path.join(work, n)
        stamp.append((n, os.path.getmtime(f), os.path.getsize(f)) if os.path.isfile(f) else (n, None))
    key = __import__("hashlib").sha1(json.dumps(stamp, default=str).encode()).hexdigest()[:16]
    out, meta = os.path.join(work, "pops", "engine_sound.m4a"), os.path.join(work, "pops", "engine_sound.json")
    with ENGINE_SOUND_LOCK:
        m = read_json(meta, {})
        if m.get("key") == key and os.path.isfile(out):
            return dict(m, ok=True, path=out)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        try:
            r = subprocess.run([manual.TOOLPY, "-I", os.path.join(manual.KIT, "engine_sound.py"), work, src, out, "--video", video] + extra,
                               capture_output=True, text=True, timeout=600)
            m = json.loads(r.stdout.strip().splitlines()[-1])
        except (OSError, ValueError, IndexError, subprocess.SubprocessError) as e:
            print("engine sound:", type(e).__name__, e, (locals().get("r") and r.stderr[-600:]) or "")
            return {"ok": False, "why": "sound"}
        m["key"] = key
        write_json(meta, m)
        return dict(m, ok=True, path=out)


TEXTPOP_LOCK = threading.Lock()


def text_pop(work, video, ref):
    """{png, y, w, h} of one text pop or slam of gags.json (ref "gags:<i>:<at>"), drawn by textpop.py (the export's own
    drawing) and kept in work/<video>/pops/. None when it is not a text pop."""
    try:
        i = int(ref.split(":")[1])
        g = (manual.jobs.read(editor.edit.HAND.files(work)["gags"]) or [])[i]
    except (IndexError, ValueError, TypeError, KeyError):
        return None
    if not isinstance(g, dict) or g.get("type", "text" if "text" in g and "file" not in g else "media") not in ("text", "slam") or g.get("look"):
        return None
    old = read_json(os.path.join(work, "render.json"), {})
    land = any("landscape" in [str(a) for a in st] for st in (old.get("steps") or []) if isinstance(st, list)) if isinstance(old, dict) else False
    if not old:
        src = editor.source_of(video)
        land = False
    keep = {k: g[k] for k in ("type", "text", "size", "color", "stack", "y") if k in g}
    style = os.path.join(manual.KIT, "style.json")
    stamp = "%s|%s|%s" % (json.dumps(keep, sort_keys=True), land, os.path.getmtime(style) if os.path.isfile(style) else 0)
    key = __import__("hashlib").sha1(stamp.encode("utf-8")).hexdigest()[:16]
    d = os.path.join(work, "pops")
    png, meta = os.path.join(d, key + ".png"), os.path.join(d, key + ".json")
    with TEXTPOP_LOCK:
        if not (os.path.isfile(png) and os.path.isfile(meta)):
            os.makedirs(d, exist_ok=True)
            try:
                r = subprocess.run([manual.TOOLPY, "-I", os.path.join(manual.KIT, "textpop.py"), json.dumps(keep), png] + (["landscape"] if land else []),
                                   capture_output=True, text=True, timeout=60)
                write_json(meta, json.loads(r.stdout.strip().splitlines()[-1]))
            except (OSError, ValueError, IndexError, subprocess.SubprocessError) as e:
                print("textpop:", type(e).__name__, e)
                return None
    m = read_json(meta, {})
    return dict(m, png=png, key=key) if os.path.isfile(png) else None


def wide_video(path):
    """True when the recording plays wider than tall (its turn on the phone counted)."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height:stream_tags=rotate:stream_side_data=rotation",
                            "-of", "json", path], capture_output=True, text=True, timeout=20)
        st = (json.loads(r.stdout or "{}").get("streams") or [{}])[0]
        w, h = int(st.get("width") or 0), int(st.get("height") or 0)
        turn = abs(int(float((st.get("tags") or {}).get("rotate") or next((d.get("rotation") for d in st.get("side_data_list") or [] if "rotation" in d), 0) or 0)))
        if turn % 180 == 90:
            w, h = h, w
        return w > h
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def full_steps(video, work):
    """The render steps made from the work files as they are now (picture, effects, sounds, captions), with the source and
    the build options of the last render: an export made in the app needs no AI. None when there is no last render to
    take the source from."""
    old = read_json(os.path.join(work, "render.json"), {})
    steps = old.get("steps") if isinstance(old, dict) else None
    build = next((x for x in steps or [] if isinstance(x, list) and len(x) > 3 and os.path.basename(str(x[0])) == "build.py"), None)
    if not build or not os.path.isfile(str(build[2])):      # never exported: the recording the editor shows, its own shape
        src = editor.source_of(video)
        if not src:
            return None
        build = ["build.py", work, src, ""] + []
    files = editor.edit.HAND.files(work)
    got = {k: manual.jobs.read(files[k]) for k in ("gags", "fx", "cues", "captions")}
    fx = got["fx"] or {}
    drawn = any(v for k, v in fx.items() if k not in ("face", "R", "M0"))
    timed = {k: fx[k] for k in ("freezes", "speeds", "hardcuts") if fx.get(k)}
    mix = bool(got["cues"] or timed)
    extra, skip, args = [], {"--keep", "--gags", "--captions"}, [str(a) for a in build[4:]]
    i = 0
    while i < len(args):                                   # the last render's own options (mic, size, ...), minus the work files
        if args[i] in skip:
            i += 2
            continue
        if args[i] != "--no-captions":
            extra.append(args[i])
        i += 1
    out, n = os.path.join(config.MOVIES, video + ".mp4"), 1
    while os.path.exists(out):
        n += 1
        out = os.path.join(config.MOVIES, "%s_v%d.mp4" % (video, n))
    final = not (drawn or mix)
    base = out if final else os.path.join(work, "base.mp4")
    first = ["build.py", work, str(build[2]), base] + extra + (["--keep", files["keep"]] if os.path.isfile(files["keep"]) else [])
    first += ["--gags", files["gags"]] if got["gags"] else []
    if got["captions"]:
        first += ["--captions", files["captions"]]
    elif "--no-captions" in args:                          # the video's captions are off: clip captions still show
        clip = manual.jobs.read(os.path.join(work, "clipcaps.json")) or {}
        if clip.get("ranges"):
            none = os.path.join(work, "captions_none.json")
            write_json(none, [])
            first += ["--captions", none]
        else:
            first.append("--no-captions")
    steps = [first]
    if final:
        return steps, out
    picture, sound = base, base
    if drawn:
        picture = os.path.join(work, "fx_noaudio.mp4")
        steps.append(["tt_pass.py", base, files["fx"], picture])
    if mix:
        if timed:
            editor.edit.HAND.write(files["sfx"], dict(manual.jobs.read(files["sfx"]) or {}, **timed))
        elif not os.path.isfile(files["sfx"]):
            editor.edit.HAND.write(files["sfx"], {})
        if not os.path.isfile(files["cues"]):
            editor.edit.HAND.write(files["cues"], [])
        sound = os.path.join(work, "mix.wav")
        steps.append(["sfx_mix.py", base, files["sfx"], files["cues"], sound])
    steps.append(["ffmpeg", "-v", "error", "-y", "-i", picture, "-i", sound, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy",
                  "-c:a", "aac", "-b:a", "192k", "-shortest", "-movflags", "+faststart", out])
    return steps, out


def start_direct(work, video, steps, out, name="render.json"):
    os.makedirs(config.MOVIES, exist_ok=True)
    path = os.path.join(work, name)
    editor.edit.HAND.write(path, {"video": video, "steps": steps})
    env = {k: v for k, v in os.environ.items() if k != "PD_JOB_CHILD"}
    started = time.time()
    with open(os.path.join(work, "render.log"), "w") as log:
        p = subprocess.Popen([manual.TOOLPY, "-I", os.path.join(manual.KIT, "jobs.py"), "run", path], cwd=manual.KIT, env=env,
                             stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    threading.Thread(target=p.wait, daemon=True).start()
    while time.time() - started < 10:
        job = manual.jobs.read(manual.jobs.CURRENT) or {}
        if job.get("video") == video or (p.poll() == 0 and os.path.isfile(out)):
            return True
        if p.poll() not in (None, 0):
            break
        time.sleep(0.2)
    return False


def vo_after_render(key, out):
    """The video was exported and the timeline has voice-over takes: when the render is done they are mixed into that file."""
    try:
        if not voiceover.load(key).get("takes"):
            return
        t_end = time.time() + 3600
        while time.time() < t_end and not (os.path.isfile(out) and not livejob.live_job()):
            time.sleep(3)
        time.sleep(2)
        if not os.path.isfile(out):
            return
        st = voiceover.load(key)
        st["video"], st["vdur"] = out, voiceover.probe(out)[0]
        voiceover.save(key, st)
        tmp = out + ".vo.mp4"
        voiceover.cmd_mix(key, tmp)
        os.replace(tmp, out)
    except Exception as e:
        print("voice-over after export:", type(e).__name__, e)


def device_info():
    """What this phone has, for the export screen's recommendation. Any part that can't be read is left out."""
    out = {"cores": os.cpu_count() or 0}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    out["ram_gb"] = round(int(line.split()[1]) / 1048576, 1)
                    break
    except (OSError, ValueError, IndexError):
        pass
    top = 0
    for n in range(out["cores"] or 0):
        try:
            with open("/sys/devices/system/cpu/cpu%d/cpufreq/cpuinfo_max_freq" % n) as f:
                top = max(top, int(f.read().strip()))
        except (OSError, ValueError):
            continue
    if top:
        out["ghz"] = round(top / 1e6, 1)
    return out


def export_choices(video, out):
    """The export screen's choices for this video, for jobs.py's outfmt step. Nothing picked (or the usual 1080p, 30, Auto): none."""
    path = os.path.join(DATA, "_export_out.json")
    with LOCK:
        d = read_json(path, {})
        d = d if isinstance(d, dict) else {}
        d.pop(video, None)
        if isinstance(out, dict):
            try:
                c = {"res": int(out.get("res", 1080)), "fps": int(out.get("fps", 30)), "mbps": out.get("mbps", "auto")}
                if c["mbps"] != "auto":
                    c["mbps"] = max(1, min(50, int(float(c["mbps"]))))
                if c["res"] in (480, 720, 1080) and c["fps"] in (24, 25, 30) and c != {"res": 1080, "fps": 30, "mbps": "auto"}:
                    d[video] = c
            except (TypeError, ValueError):
                pass
        write_json(path, d)


def export(body):
    """Export: the timeline as it is now, made by the app itself. The AI never takes part: it gets no message and spends
    no usage. Unanswered AI questions are left as they are (the app warns about them before this)."""
    video = str(body.get("video") or "")
    if not SAFE_NAME.match(video):
        return {"ok": False, "why": "no_plan", "message": ""}
    export_choices(video, body.get("out"))
    work = editor.workdir(video)
    if livejob.live_job():
        return {"ok": False, "why": "rendering", "message": ""}
    if manual.read(work) and not editor.plan_for(video):     # their own project
        seen = livejob.current(videos_with_paths())
        try:
            made = manual.render(work, video)
            threading.Thread(target=vo_after_render, args=(video, made), daemon=True).start()
        except (manual.No, OSError, ValueError, KeyError) as e:
            print("export:", type(e).__name__, e)
            return {"ok": False, "why": "no_start", "message": ""}
        task.clear()
        return {"ok": True, "direct": True, "old_job": seen.get("id")}
    if not work or not os.path.isdir(work):
        return {"ok": False, "why": "no_video", "message": ""}
    if os.path.isfile(os.path.join(work, "keep.json")):
        plan_hand_cuts(video, work)                          # the timeline's own edits, written into the work files
    try:
        cuefix.clean(work, manual.KIT)                       # a sound that is not in sounds/lib is dropped, never a crash
    except Exception as e:
        print("cuefix:", type(e).__name__, e)
    try:
        plan = editor.plan_for(video)
        if plan:
            choices_file(video, plan)                        # their pause answers from the app, for build.py
    except Exception as e:
        print("export choices:", type(e).__name__, e)
    try:
        got = direct_steps(video, work) or full_steps(video, work)
    except Exception as e:
        print("export steps:", type(e).__name__, e)
        got = None
    if not got:
        return {"ok": False, "why": "no_start", "message": ""}
    seen = livejob.current(videos_with_paths())
    if not start_direct(work, video, got[0], got[1]):
        return {"ok": False, "why": "no_start", "message": ""}
    with LOCK:
        fresh = read_json(PLAN, {})
        if fresh.get("video") == video:
            fresh["waiting"], fresh["approved"] = False, time.strftime("%Y-%m-%dT%H:%M:%S")
            write_json(PLAN, fresh)
    task.clear()
    threading.Thread(target=vo_after_render, args=(video, got[1]), daemon=True).start()
    return {"ok": True, "direct": True, "old_job": seen.get("id")}

CUTFX = {"p": None, "used": 0.0, "lock": threading.Lock()}


def cutfx_call(work, i, t, w, h, raw):
    """Ask the long-running cutfx.py (started on the first frame, stopped after 2 idle minutes). (ok, RGB bytes or why)."""
    with CUTFX["lock"]:
        p = CUTFX["p"]
        if p is None or p.poll() is not None:
            log = open(os.path.join(DATA, "cutfx.log"), "a")
            p = CUTFX["p"] = subprocess.Popen([manual.TOOLPY, "-I", os.path.join(manual.KIT, "cutfx.py")], cwd=manual.KIT,
                                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log)

            def idle(proc=p):
                while proc.poll() is None:
                    time.sleep(20)
                    if time.time() - CUTFX["used"] > 120:
                        with CUTFX["lock"]:
                            proc.kill()
            threading.Thread(target=idle, daemon=True).start()
        CUTFX["used"] = time.time()
        try:
            p.stdin.write((json.dumps({"work": work, "i": i, "t": t, "w": w, "h": h}) + "\n").encode())
            p.stdin.write(raw)
            p.stdin.flush()
            head = json.loads(p.stdout.readline() or b'{"ok": false, "why": "stopped"}')
            if not head.get("ok"):
                return False, head.get("why", "?")
            out = p.stdout.read(w * h * 3)
            CUTFX["used"] = time.time()
            return (len(out) == w * h * 3), out if len(out) == w * h * 3 else "short answer"
        except (OSError, ValueError) as e:
            try:
                p.kill()
            except OSError:
                pass
            CUTFX["p"] = None
            return False, "%s: %s" % (type(e).__name__, e)


def export_prepare(body):
    """The Export button with the one engine: the same first steps as export() (the screen's choices, the timeline's own
    edits and pause answers written into the work files), then the panel draws the video itself. engine False: this
    video goes the old way (their own project, or a job running)."""
    video = str(body.get("video") or "")
    if not SAFE_NAME.match(video):
        return {"ok": False, "why": "no_plan"}
    work = editor.workdir(video)
    if livejob.live_job():
        return {"ok": False, "why": "rendering"}
    if not work or not os.path.isdir(work):
        return {"ok": False, "why": "no_video"}
    if manual.read(work) and not editor.plan_for(video):     # their own project: made by manual.render
        return {"ok": True, "engine": False}
    export_choices(video, body.get("out"))
    if os.path.isfile(os.path.join(work, "keep.json")):
        plan_hand_cuts(video, work)
    try:
        cuefix.clean(work, manual.KIT)
    except Exception as e:
        print("cuefix:", type(e).__name__, e)
    try:
        plan = editor.plan_for(video)
        if plan:
            choices_file(video, plan)
    except Exception as e:
        print("export choices:", type(e).__name__, e)
    return {"ok": True, "engine": True}


def movie_name(video):
    """Movies/<video>.mp4, or _v2, _v3... when it is there already (the export never writes over a video)."""
    out, n = os.path.join(config.MOVIES, video + ".mp4"), 1
    while os.path.exists(out):
        n += 1
        out = os.path.join(config.MOVIES, "%s_v%d.mp4" % (video, n))
    return out


def export_done(video):
    """After an engine export: the plan counts as approved, like a finished export."""
    with LOCK:
        fresh = read_json(PLAN, {})
        if fresh.get("video") == video:
            fresh["waiting"], fresh["approved"] = False, time.strftime("%Y-%m-%dT%H:%M:%S")
            write_json(PLAN, fresh)
    task.clear()


def pack_action(body):
    """The style pack list in Settings: switch, rename, duplicate, export to Downloads, import a zip."""
    do, name = body.get("do"), body.get("name")
    try:
        out = {"ok": True}
        if do == "switch":
            packs.choose(name)
        elif do == "rename":
            packs.rename(name, body.get("new"))      # the last choice and older videos follow the new name
        elif do == "duplicate":
            out["name"] = packs.duplicate(name)
        elif do == "export":
            out["file"] = os.path.basename(packs.export(name, body.get("confirm") is True))
        elif do == "folders":
            out["folders"] = packs.folder_candidates()
        elif do == "import_folder":
            out["name"], out["left"] = packs.import_dir(body.get("path"))
            packs.choose(out["name"])                  # a folder the user just brought in is the one they want used
        elif do == "import":
            data = body.get("data")
            if not isinstance(data, str) or len(data) > packs.MOST_BYTES * 4 // 3 + 8:
                raise packs.Problem("too_big")
            try:
                raw = base64.b64decode(data, validate=True)
            except ValueError:
                raise packs.Problem("bad_zip")
            out["name"], out["left"] = packs.import_zip(raw, body.get("filename"))
        else:
            raise packs.Problem("failed")
        return dict(out, packs=packs.listing())
    except packs.Problem as e:
        return {"ok": False, "why": e.why}
    except OSError:
        return {"ok": False, "why": "failed"}


def editor_info(video):
    out = editor.info(video, videos_with_paths())
    source = out.pop("source_path")
    if out["draft"]:
        out["draft"].pop("path")
    length = None
    if out["preview"]:
        shown = source if out["timebase"] == "source" else None
        if not shown:
            hit = next((v for v in videos_with_paths() if v["url"] == out["preview"]["url"]), None)
            shown = hit and hit["path"]
        if out.get("edit"):
            shown = source
        known = pick.look(shown, "video") if shown else {}
        out["preview"].update(thumb=known.get("thumb"), length=known.get("length"))
        length = known.get("length")
    seconds = (out.get("edit") or {}).get("length") or out.get("new_length") or length
    out["estimate"] = editor.estimate(seconds) if seconds else None
    return out


def prepare_sound(t):
    """As soon as the mic recording has been put on the video's timeline, the preview gets that sound."""
    source, wav = t.get("source"), None
    try:
        if t.get("mic") and source and os.path.isfile(source):
            wav = editor.sound_of(t.get("video"), source)
        if wav and time.time() - os.path.getmtime(wav) > 3:      # not while it is still being written
            proxy.request(source, wav)
    except (OSError, TypeError):
        pass


def job_info_full():
    info = job_info()
    plan = editor.waiting_plan()
    if info.get("state") != "rendering":
        working = task.info()
        if working:
            prepare_sound(task.current() or {})
            info = dict(working, state="working", id="work|%s" % working["video"], frame=frame.first([(task.current() or {}).get("source")]))
        else:
            sent = watch.sent_render()
            if sent:
                said = [m for m in talk.read()["messages"] if m["video"] == sent["video"] and m["at"] >= sent["since"] - 2]
                info = {"state": "working", "id": "render|%s" % sent["video"], "video": sent["video"], "steps": ["prepare"], "at": 0,
                        "elapsed": int(time.time() - sent["since"]), "usual": sent.get("estimate"),
                        "messages": [m["text"] for m in said if m["kind"] == "say"][-3:],
                        "error": next((m["text"] for m in reversed(said) if m["kind"] == "error"), None)}
    else:
        sent = read_json(os.path.join(DATA, "render.json"), {})
        if sent and not sent.get("started"):                # the render has begun: "getting ready" is over for good
            sent["started"] = True
            try:
                write_json(os.path.join(DATA, "render.json"), sent)
            except OSError:
                pass
        if info.get("seconds_left") is None and sent.get("video") == info.get("video") and sent.get("estimate"):
            left = int(sent["estimate"] - (time.time() - sent["since"]))
            info["seconds_left"] = left if left > 0 else None
    info = watch.screen(info)
    extra = memguard.screen(info.get("video"))
    if info.get("state") != "working":
        extra.pop("lowmem", None)
    info.update(extra)
    info["plan"] = plan
    info["ask"] = next((a for a in talk.read()["asks"] if a["answer"] is None), None)
    info["note"] = next(({"at": m["at"], "text": m["text"]} for m in reversed(talk.read()["messages"])
                         if m["video"] == "app" and time.time() - m["at"] < 1800), None)
    return info


def projects_info():
    out = projects.listing(videos_with_paths())
    for p in out:
        path = p.pop("path")
        p.update(pick.cached(path) if path and os.path.isfile(path) else {"length": None, "thumb": None})
    try:
        st = os.statvfs(config.STORAGE)
        free = round(st.f_bavail * st.f_frsize / 1e9, 1)
    except OSError:
        free = None
    return {"projects": out, "free_gb": free}


_DOOR = [None, 0.0]


def door_secret():
    """The secret that unlocks the panel's local door (the app keeps it in its folder); None when there is none."""
    folder = os.environ.get("PD_APP_DIR")
    if not folder:
        return None
    path = os.path.join(folder, "token")
    try:
        mtime = os.stat(path).st_mtime
        if mtime != _DOOR[1]:
            with open(path, encoding="utf-8") as f:
                value = f.read().strip()
            _DOOR[0], _DOOR[1] = (value if re.fullmatch(r"[0-9a-f]{16,128}", value) else None), mtime
    except OSError:
        _DOOR[0], _DOOR[1] = None, 0.0
    return _DOOR[0]


ERROR_WORDS = re.compile(r"ERROR|KILLED|UNCAUGHT|Traceback|failed|exit [1-9]|SCREEN ERROR|out of memory", re.I)


def error_log(limit=40):
    """The newest error lines of crash.log (newest first), with web addresses and key/password-looking text removed."""
    import crashlog
    try:
        with open(crashlog.LOG, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()[-1500:]
    except OSError:
        return []
    out = []
    for line in reversed(lines):
        if not ERROR_WORDS.search(line) or re.search(r"key|token|password|secret", line, re.I):
            continue
        out.append(re.sub(r"https?://\S+", "[link]", line)[:300])
        if len(out) >= limit:
            break
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = config.APP.replace(" ", "") + "Review/" + config.VERSION

    def log_message(self, fmt, *args):
        pass

    # ---------- helpers ----------
    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_text(self, text, code=404):
        body = text.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_page(self, path, no_store=False):
        """A screen file of the app, with the names from config.json filled in."""
        try:
            with open(path, encoding="utf-8") as f:
                body = config.fill(f.read()).encode("utf-8")
        except OSError:
            return self.send_text("not found")
        self.send_response(200)
        self.send_header("Content-Type", mimetypes.guess_type(path)[0] + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if no_store:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_file(self, path, no_store=False):
        if path.startswith(HERE + os.sep) and path.endswith((".html", ".webmanifest", "sw.js", "box.js", "live.js", "engine.js")):
            return self.send_page(path, no_store)
        try:
            size = os.path.getsize(path)
        except OSError:
            return self.send_text("not found")
        ext = os.path.splitext(path)[1].lower()
        if ext in (".mov", ".m4v", ".mp4"):
            ctype = "video/mp4"
        else:
            ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        start, end, code = 0, size - 1, 200
        rng = self.headers.get("Range")
        if rng and size > 0:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m:
                s, e = m.groups()
                if s == "" and e != "":
                    start = max(0, size - int(e))
                else:
                    if s != "":
                        start = int(s)
                    if e != "":
                        end = min(int(e), size - 1)
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", "bytes */%d" % size)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                code = 206
        length = end - start + 1 if size else 0
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if code == 206:
            self.send_header("Content-Range", "bytes %d-%d/%d" % (start, end, size))
        if no_store:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command == "HEAD":
            return
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = length
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass

    # ---------- routes ----------
    # ---------- the local door ----------
    # Inside the app the panel's address is only reachable from this phone, but any app on the phone could knock on it.
    # The app keeps a secret (token) and gives it to its own page as a cookie; everything except the page shell needs it.
    OPEN_PATHS = ("/", "/sw.js", "/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/api/health")

    def unlocked(self):
        secret = door_secret()
        if not secret:
            return True                                     # no secret made (running outside the app): as before
        path = urllib.parse.urlparse(self.path).path
        if path in self.OPEN_PATHS:
            return True
        got = self.headers.get("X-PD-Token") or ""
        for part in (self.headers.get("Cookie") or "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "pd_token":
                got = got or value
        return hmac.compare_digest(got.encode(), secret.encode())

    def locked_out(self):
        self.send_json({"error": "locked"}, 403)

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            secret = door_secret()
            if secret and urllib.parse.urlparse(self.path).path == "/" and query.get("pd") and hmac.compare_digest(query["pd"][0].encode(), secret.encode()):
                self.send_response(302)                     # a browser opened with the secret once (for testing): remember it
                self.send_header("Set-Cookie", "pd_token=%s; Path=/; HttpOnly; SameSite=Strict" % secret)
                self.send_header("Location", "/")
                self.end_headers()
                return
            if not self.unlocked():
                return self.locked_out()
            self._get()
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _get(self):
        u = urllib.parse.urlparse(self.path)
        path = urllib.parse.unquote(u.path)
        q = urllib.parse.parse_qs(u.query)

        if path in ("/", "/home.html"):
            return self.send_file(os.path.join(HERE, "home.html"), no_store=True)

        if path in ("/review", "/review.html"):               # the old review page is gone: anyone with it bookmarked lands on the home screen
            self.send_response(302); self.send_header("Location", "/"); self.send_header("Cache-Control", "no-store"); self.end_headers()
            return

        if path == "/api/home":
            return self.send_json(home_info())

        if path == "/api/devlink":
            try:
                import devlink
                return self.send_json(devlink.info())
            except ImportError:
                return self.send_json({"on": False, "repo": "", "log": "", "missing": True})
        if path == "/api/update":
            return self.send_json(update_info())
        if path == "/api/job":
            return self.send_json(job_info_full())

        if path == "/api/wave":
            source = editor.source_of((q.get("video") or [""])[0]) if SAFE_NAME.match((q.get("video") or [""])[0]) else None
            return self.send_json({"peaks": proxy.wave(source) if source else [], "per_second": 10})

        if path == "/api/usage":                            # the menu's "Usage" line: this session so far
            return self.send_json(runner.usage(STARTED))

        if path == "/api/device":                           # the export screen's phone check: memory, cores, top speed
            return self.send_json(device_info())

        if path == "/api/ask":                              # the prompt bar's history for one video
            video = (q.get("video") or [""])[0]
            out = askchat.view(video, talk.read()["asks"])
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            for i in out["items"]:
                if work and i["who"] == "me" and reqlog.can(work, i["id"]):
                    i["undo"] = True
            req = asklog.current(video)
            if req:
                req["undo"] = bool(work and req.get("msg") and req["state"] == "done" and reqlog.can(work, req["msg"]))
            out["request"] = req
            return self.send_json(out)

        if path == "/api/effects":                          # "My effects"
            return self.send_json({"items": effects.listing(), "fonts": userfonts.listing()})

        if path.startswith("/ufont/"):                       # their own fonts, for the preview
            name = urllib.parse.unquote(path[len("/ufont/"):])
            if name in userfonts.listing():
                return self.send_file(os.path.join(userfonts.folder(), name))
            return self.send_text("not found")

        if path.startswith("/checkimg/"):                    # the side-by-side of a request
            found = re.match(r"^/checkimg/([^/]+)/(check-[0-9a-f]{12}\.jpg)$", urllib.parse.unquote(path))
            work = found and SAFE_NAME.match(found.group(1)) and editor.workdir(found.group(1))
            if work and os.path.isfile(os.path.join(work, "refs", found.group(2))):
                return self.send_file(os.path.join(work, "refs", found.group(2)))
            return self.send_text("not found")

        if path == "/api/ai/live":                          # the "AI is working" pill: what it is doing now, step by step
            d = read_json(os.path.join(DATA, "_ai_live.json"), {}) or {}
            try:
                fresh = time.time() - os.path.getmtime(os.path.join(DATA, "_ai_live.json")) < 1800
            except OSError:
                fresh = False
            try:
                dead = not runner.worker_alive()            # the pill must not stay "working" when the AI's worker is gone
            except Exception:
                dead = False
            return self.send_json({"running": bool(d.get("running")) and fresh and not dead, "video": d.get("video"), "started": d.get("started"),
                                   "ended": d.get("ended"), "doing": d.get("doing"), "steps": (d.get("steps") or [])[-60:],
                                   "asked": d.get("asked"), "now": time.time(),
                                   "pending": __import__("pending").read()})

        if path == "/api/requests":                         # the menu's "Recent requests"
            return self.send_json({"items": asklog.recent(10), "now": time.time()})

        if path == "/api/part":
            return self.send_json(part(*((q.get(k) or [""])[0] for k in ("video", "a", "b"))))

        if path.startswith("/part/"):
            found = re.match(r"^/part/([^/]+)/([0-9a-f]{16}\.mp4)$", path)
            work = found and SAFE_NAME.match(found.group(1)) and editor.workdir(found.group(1))
            return self.send_file(os.path.join(work, "parts", found.group(2))) if work else self.send_text("not found")

        if path == "/api/editor":
            video = (q.get("video") or [""])[0]
            if not SAFE_NAME.match(video):
                return self.send_json({"error": "not found"}, 404)
            mine = manual.read(editor.workdir(video))
            if not mine or mine.get("help"):                 # their own project: the AI is not woken unless asked
                keep_warm()
            after_ai(video)
            return self.send_json(dict(editor_info(video), words=redo_words.state(video)))

        if path == "/api/manual":                            # how far the new project is
            video = (q.get("video") or [""])[0]
            mine = manual.read(editor.workdir(video)) if SAFE_NAME.match(video) else None
            return self.send_json({k: (mine or {"state": "failed"}).get(k) for k in ("state", "step", "why")})

        if path == "/api/refs":                              # their own style references
            return self.send_json({"refs": refs.listing()})

        if path.startswith("/refimg/") or path.startswith("/projpic/"):     # only pictures this app saved itself
            parts = path.split("/")[2:]
            base = refs.folder() if path.startswith("/refimg/") else None
            if base is None and len(parts) == 2 and SAFE_NAME.match(parts[0]):
                work = editor.workdir(parts[0])
                base, parts = work and os.path.join(work, "refs"), parts[1:]
            if base and len(parts) == 1 and refs.NAME.match(parts[0]) and os.path.isfile(os.path.join(base, parts[0])):
                return self.send_file(os.path.join(base, parts[0]))
            return self.send_text("not found")

        if path.startswith("/vopreview/"):                   # the cut a voice-over is recorded over
            base = vo_preview(urllib.parse.unquote(path[len("/vopreview/"):]), False)[0]
            if base and os.path.isfile(base["path"]):
                return self.send_file(base["path"])
            return self.send_text("not found")

        if path.startswith("/mpreview/"):                    # the file a project of their own plays, nothing else
            video = path[len("/mpreview/"):]
            mine = manual.read(editor.workdir(video)) if SAFE_NAME.match(video) else None
            if mine and os.path.isfile(mine.get("preview") or ""):
                return self.send_file(mine["preview"])
            return self.send_text("not found")

        if path == "/live.js":
            return self.send_file(os.path.join(HERE, "live.js"), no_store=True)

        if path == "/engine.js":                            # the one engine: preview and export draw with it
            return self.send_file(os.path.join(HERE, "engine.js"), no_store=True)

        if path == "/api/engine/model":                     # the timeline's effects with the export's own numbers
            video = (q.get("video") or [""])[0]
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            if not work or not os.path.isdir(work):
                return self.send_json({"ok": False}, 404)
            return self.send_json(engine_model(video, work))

        if path == "/api/engine/source":                    # the recording itself, for the one engine to draw from
            video = (q.get("video") or [""])[0]
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            src = engine_source(video, work)[0] if work and os.path.isdir(work) else None
            if not src or not os.path.isfile(src):
                return self.send_json({"error": "not found"}, 404)
            if (q.get("fast") or [""])[0]:                  # the H.264 copy the export reads (see engine_fast_copy)
                fp = engine_fast_path(work, src)
                if os.path.isfile(fp):
                    return self.send_file(fp)
            return self.send_file(src)

        if path == "/api/engine/index":                     # where each frame sits in the recording, for the phone's decoder
            video = (q.get("video") or [""])[0]
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            src = engine_source(video, work)[0] if work and os.path.isdir(work) else None
            if not src or not os.path.isfile(src):
                return self.send_json({"ok": False}, 404)
            try:
                fast = engine_fast_copy(work, src)
                got = engine_index(work, fast or src)
                if fast and isinstance(got, dict):
                    got = dict(got, url="/api/engine/source?video=%s&fast=1" % urllib.parse.quote(video))
                return self.send_json(got)
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                return self.send_json({"ok": False, "why": str(e)})

        if path == "/api/engine/sound":                     # the edit's finished sound, made by the export's own sound code
            video = (q.get("video") or [""])[0]
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            if not work or not os.path.isdir(work):
                return self.send_json({"ok": False}, 404)
            got = engine_sound(video, work)
            if (q.get("file") or [""])[0] and got.get("ok"):
                return self.send_file(got["path"])
            return self.send_json({k: v for k, v in got.items() if k != "path"})

        if path == "/api/engine/png":                       # a text picture the model made
            video, name = (q.get("video") or [""])[0], (q.get("name") or [""])[0]
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            if not work or not re.match(r"^(eng_[0-9a-f]{16}_\d+x\d+|cap_[0-9a-f]{16}/c\d{4})\.png$", name) or not os.path.isfile(os.path.join(work, "pops", name)):
                return self.send_json({"error": "not found"}, 404)
            return self.send_file(os.path.join(work, "pops", name))

        if path.startswith("/pfont/"):                       # the font the render uses, for the live preview
            parts = path[len("/pfont/"):].split("/")
            work = len(parts) == 2 and SAFE_NAME.match(parts[0]) and parts[1] in ("captions", "one_word") and editor.workdir(parts[0])
            found = work and live.font_file(work, parts[1])
            return self.send_file(found) if found else self.send_text("not found")

        if path.startswith("/source/"):                      # only the recording editor.py itself picks for a video
            video = path[len("/source/"):]
            p = editor.source_of(video) if SAFE_NAME.match(video) else None
            if p:
                return self.send_file(p)
            return self.send_text("not found")

        if path == "/api/setup":
            return self.send_json(firsttime.info())

        if path == "/api/settings":
            return self.send_json(settings_info())

        if path == "/api/box":                              # anything the hidden chat is waiting on, for every screen
            return self.send_json({"box": box.look(force="force" in q)})

        if path == "/api/timeline":                        # the join: how far it has got
            return self.send_json(timeline.status())

        if path == "/api/mic-match":                       # how far the mic matching has got
            return self.send_json(micmatch.status())

        if path == "/api/packs":
            try:
                return self.send_json(packs.listing())
            except OSError:
                return self.send_json({"error": "no packs"}, 500)

        if path == "/api/projects":
            return self.send_json(projects_info())

        if path == "/api/projects/media":                    # picture and length of one project
            name = (q.get("video") or [""])[0]
            hit = next((p for p in projects.listing(videos_with_paths()) if p["video"] == name), None)
            if not hit or not hit["path"] or not os.path.isfile(hit["path"]):
                return self.send_json({"length": None, "thumb": None})
            return self.send_json(pick.look(hit["path"], "video"))

        if path == "/api/pick":
            if onboard.APP:                                  # a clip is being picked: get the editor ready meanwhile
                threading.Thread(target=chat.warm, daemon=True).start()
            return self.send_json(pick.listing())

        if path == "/api/textpop":                          # a text pop drawn by the export's own code, for the preview
            video, ref = (q.get("video") or [""])[0], (q.get("ref") or [""])[0]
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            if not work or not os.path.isdir(work):
                return self.send_json({"ok": False}, 404)
            got = text_pop(work, video, ref)
            if (q.get("png") or [""])[0] and got:
                return self.send_file(got["png"])
            return self.send_json(dict({k: v for k, v in got.items() if k != "png"}, ok=True) if got else {"ok": False})

        if path == "/api/broll/thumb":                      # a small picture of any photo or video on the phone, for the picker
            import broll
            file = (q.get("path") or [""])[0]
            if not broll.ok_file(file):
                return self.send_json({"error": "not found"}, 404)
            t = (broll.look(file) or {}).get("thumb")
            p = safe_join(DATA, t[len("/data/"):]) if t else None
            if not p or not os.path.isfile(p):
                return self.send_json({"error": "not found"}, 404)
            return self.send_file(p)

        if path == "/api/broll/file":                       # a clip given to this video, for the preview
            import broll
            video, ident = (q.get("video") or [""])[0], (q.get("id") or [""])[0]
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            f = next((x for x in broll.read(work)["files"] if x["id"] == ident), None) if work and os.path.isdir(work) else None
            want = (q.get("path") or [""])[0]
            if not f and want and work and os.path.isdir(work):      # a picture the editor put in this video's own folder
                real, home = os.path.realpath(want), os.path.realpath(work)
                if real.startswith(home + os.sep) and os.path.isfile(real) and broll.kind_of(real):
                    return self.send_file(real)
                listed = False                             # a picture or clip this video's effects point at (flashes, stickers)
                for name in ("fx.json", "gags.json"):
                    try: listed = listed or json.dumps(want)[1:-1] in open(os.path.join(work, name), encoding="utf-8").read()
                    except OSError: pass
                if listed and os.path.isfile(real) and broll.kind_of(real):
                    return self.send_file(real)
            if not f or not broll.ok_file(f["path"]):
                return self.send_json({"error": "not found"}, 404)
            return self.send_file(f["path"])

        if path == "/api/media":
            file, kind = (q.get("path") or [""])[0], (q.get("kind") or [""])[0]
            if not pick.allowed(file, kind):
                return self.send_json({"error": "not found"}, 404)
            return self.send_json(pick.look(file, kind))

        if path == "/api/phone":
            return self.send_json({"lines": settings.phone_steps((q.get("lang") or ["en"])[0])})

        if path == "/api/frame/latest":                     # only for the demo views: newest finished video
            newest = [v["path"] for v in videos_with_paths() if v["folder"] == "final"]
            return self.send_json({"frame": frame.first(newest[:3])})

        if path in ("/manifest.webmanifest", "/sw.js", "/box.js", "/icon-192.png", "/icon-512.png"):
            return self.send_file(os.path.join(HERE, path[1:]), no_store=True)

        if path == "/api/install":                          # the install screen hands over to this panel
            return self.send_json({"installing": False})

        if path == "/api/onboard":
            return self.send_json(onboard.state())

        if path == "/api/login":
            return self.send_json(onboard.login_state())

        if path == "/api/errorlog":                         # Settings > Problem log: the last things that went wrong, cleaned
            return self.send_json({"items": error_log()})

        if path == "/api/videos":
            return self.send_json(list_videos())

        if path == "/api/notes":
            notes = read_json(NOTES, [])
            key = (q.get("video") or [None])[0]
            if key:
                notes = [n for n in notes if n.get("video") == key]
            return self.send_json(notes)

        if path == "/api/status":
            now = livejob.status()
            slow = memguard.screen(now.get("video")).get("slow")
            if slow and now.get("stage") not in ("idle", "done"):
                now = dict(now, message=slow[livejob.jobs.language()])
            return self.send_json(now)

        if path == "/api/plan":
            return self.send_json(read_json(PLAN, {}))

        if path == "/api/health":
            try:
                st = os.statvfs(config.STORAGE)
                free = round(st.f_bavail * st.f_frsize / 1e9, 1)
            except OSError:
                free = None
            return self.send_json({"ok": True, "time": time.time(), "disk_free_gb": free})

        if path == "/api/cleanup":
            return self.send_json(cleanup_candidates())

        if path.startswith("/final/"):
            p = safe_join(FINALS, path[len("/final/"):])
            if p and os.path.isfile(p):
                return self.send_file(p)
            return self.send_text("not found")

        if path == "/api/features":                          # which big features are switched on (features.py)
            return self.send_json(features.get())
        if path.startswith("/api/voiceover") and not features.on("voiceover"):
            return self.send_json({"ok": False, "why": "off", "off": True, "takes": []})
        if path == "/api/voiceover":                         # the Voice-over screen: takes, waveforms, how the original sound is
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            video = (q.get("video") or [""])[0]
            if not SAFE_NAME.match(video):
                return self.send_json({"error": "bad video"}, 400)
            try:
                d = voiceover.ui_state(video)
            except Exception:
                return self.send_json({"ok": False, "message": "I couldn't open the voice-over."})
            d["ok"] = True
            d["base"] = vo_base(video)
            d["preparing"] = False
            if not d["base"] and (q.get("quiet") or [""])[0] != "1":
                d["base"], d["preparing"] = vo_preview(video)
            d["mix"] = VOMIX.get(video) or {}
            return self.send_json(d)

        if path == "/api/voiceover/audio":                   # one recording, so the screen can play it (only a file a take uses)
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            video, take = (q.get("video") or [""])[0], (q.get("take") or [""])[0]
            if SAFE_NAME.match(video):
                for t in voiceover.load(video)["takes"]:
                    if str(t["id"]) == take and os.path.isfile(t["file"]):
                        return self.send_file(t["file"])
            return self.send_text("not found")

        if path.startswith("/video/"):
            p = safe_join(MOVIES, path[len("/video/"):])
            if p and os.path.isfile(p):
                return self.send_file(p)
            return self.send_text("not found")

        if path.startswith("/data/"):
            p = safe_join(DATA, path[len("/data/"):])
            if p and os.path.isfile(p):
                return self.send_file(p, no_store=True)
            return self.send_json({}, 404) if path.endswith(".json") else self.send_text("not found")

        self.send_text("not found")

    def from_the_panel(self):
        """For requests that change settings, delete files or leave a message for the editor: only this page may send
        them. A web page from somewhere else cannot send this content type here, and its address is refused."""
        local = ("localhost", "127.0.0.1")
        host = urllib.parse.urlparse("//" + (self.headers.get("Host") or "")).hostname
        origin = self.headers.get("Origin")
        return (host in local and (not origin or urllib.parse.urlparse(origin).hostname in local)
                and (self.headers.get("Content-Type") or "").startswith("application/json"))

    def voiceover_upload(self):
        """The recorder in the panel sends the sound as it was recorded; it is kept next to the video's work files."""
        if not self.unlocked():
            return self.locked_out()
        local = ("localhost", "127.0.0.1")
        host = urllib.parse.urlparse("//" + (self.headers.get("Host") or "")).hostname
        origin = self.headers.get("Origin")
        if not (host in local and (not origin or urllib.parse.urlparse(origin).hostname in local) and self.headers.get("X-PE-Upload")):
            return self.send_json({"error": "not allowed"}, 403)           # the custom header cannot be sent by another web page
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        video = (q.get("video") or [""])[0]
        n = int(self.headers.get("Content-Length") or 0)
        if not video or not SAFE_NAME.match(video) or n <= 0 or n > 300 * 1024 * 1024:
            return self.send_json({"ok": False, "why": "bad", "message": "I couldn't save that recording."}, 400)
        ctype = (self.headers.get("Content-Type") or "").lower()
        ext = ".m4a" if "mp4" in ctype else ".ogg" if "ogg" in ctype else ".webm"
        folder = os.path.join(config.HOME, "work", video, "voiceover")
        os.makedirs(folder, exist_ok=True)
        dest = os.path.join(folder, "take-%d%s" % (int(time.time()), ext))
        left = n
        with open(dest, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            os.remove(dest)
            return self.send_json({"ok": False, "why": "cut", "message": "The recording was cut off. Try again."}, 400)
        self.send_json({"ok": True, "file": dest})

    def broll_upload(self):
        """A photo or clip picked in the phone's gallery: kept with the video, laid over it at the line, no AI."""
        import broll
        if not self.unlocked():
            return self.locked_out()
        local = ("localhost", "127.0.0.1")
        host = urllib.parse.urlparse("//" + (self.headers.get("Host") or "")).hostname
        origin = self.headers.get("Origin")
        if not (host in local and (not origin or urllib.parse.urlparse(origin).hostname in local) and self.headers.get("X-PE-Upload")):
            return self.send_json({"error": "not allowed"}, 403)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        video, name = (q.get("video") or [""])[0], (q.get("name") or ["clip"])[0]
        n = int(self.headers.get("Content-Length") or 0)
        work = editor.workdir(video) if SAFE_NAME.match(video) else None
        if not work or not os.path.isdir(work) or n <= 0 or n > 2 * 1024 * 1024 * 1024:
            return self.send_json({"ok": False, "why": "bad"}, 400)
        dest = broll.upload_name(work, name, (self.headers.get("Content-Type") or "").lower())
        left = n
        with open(dest, "wb") as f:
            while left > 0:
                chunk = self.rfile.read(min(1 << 20, left))
                if not chunk:
                    break
                f.write(chunk)
                left -= len(chunk)
        if left:
            os.remove(dest)
            return self.send_json({"ok": False, "why": "cut"}, 400)
        if livejob.live_job():
            return self.send_json({"ok": False, "why": "rendering"})
        try:
            at = float((q.get("at") or ["0"])[0])
            with LOCK:
                broll.add(work, [dest])
                ident = next(x["id"] for x in broll.read(work)["files"] if os.path.realpath(x["path"]) == os.path.realpath(dest))
                info = broll.look(dest)
                secs = 3.0 if broll.kind_of(dest) == "photo" else min(4.0, info.get("length") or 4.0)
                mark = broll.place(work, ident, at, secs)
                item.HAND.tag(work, "put a %s over the video at %d:%02d" % (broll.kind_of(dest), mark["start"] // 60, mark["start"] % 60))
                plan_hand_cuts(video, work)
        except (broll.No, item.No, ValueError, OSError, StopIteration, KeyError, TypeError) as e:
            return self.send_json({"ok": False, "why": str(e)})
        self.send_json({"ok": True, "mark": mark})

    def attach_upload(self):
        """A file from the paperclip in the Pick screen, kept until the edit starts."""
        import attach
        if not self.unlocked():
            return self.locked_out()
        local = ("localhost", "127.0.0.1")
        host = urllib.parse.urlparse("//" + (self.headers.get("Host") or "")).hostname
        origin = self.headers.get("Origin")
        if not (host in local and (not origin or urllib.parse.urlparse(origin).hostname in local) and self.headers.get("X-PE-Upload")):
            return self.send_json({"error": "not allowed"}, 403)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        try:
            got = attach.save((q.get("name") or ["file"])[0], self.rfile, int(self.headers.get("Content-Length") or 0))
        except (attach.Bad, OSError, ValueError) as e:
            return self.send_json({"ok": False, "why": str(e)})
        self.send_json(dict(got, ok=True))

    def engine_cutfx(self):
        """One frame of the engine export through an effect that cuts out the person (cutfx.py, the export's own Python):
        RGBA in, RGB back. Only from this phone."""
        if not self.unlocked():
            return self.locked_out()
        host = urllib.parse.urlparse("//" + (self.headers.get("Host") or "")).hostname
        if host not in ("localhost", "127.0.0.1") or not self.headers.get("X-PE-Upload"):
            return self.send_json({"error": "not allowed"}, 403)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        video = (q.get("video") or [""])[0]
        try:
            w, h, i, t = int(q["w"][0]), int(q["h"][0]), int(q["i"][0]), float(q["t"][0])
        except (KeyError, ValueError, IndexError):
            return self.send_json({"error": "bad"}, 400)
        n = int(self.headers.get("Content-Length") or 0)
        work = editor.workdir(video) if SAFE_NAME.match(video) else None
        if not work or n != w * h * 4 or w * h > 4096 * 4096:
            return self.send_json({"error": "bad"}, 400)
        raw = self.rfile.read(n)
        ok, out = cutfx_call(work, i, t, w, h, raw)
        if not ok:
            return self.send_json({"ok": False, "why": out})
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def engine_upload(self):
        """The engine test (option 3): the phone's own encoded video (raw H.264) and its timings. Kept in data/ to check."""
        if not self.unlocked():
            return self.locked_out()
        local = ("localhost", "127.0.0.1")
        host = urllib.parse.urlparse("//" + (self.headers.get("Host") or "")).hostname
        if host not in local or not self.headers.get("X-PE-Upload"):
            return self.send_json({"error": "not allowed"}, 403)
        q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
        n = int(self.headers.get("Content-Length") or 0)
        if n > 200 * 1024 * 1024:
            return self.send_json({"ok": False, "why": "too big"})
        if '"kind": "preview"' in (q.get("report") or [""])[0] or '"kind":"preview"' in (q.get("report") or [""])[0]:
            try:                                            # the exact preview's speed on this phone: kept on its own
                write_json(os.path.join(DATA, "enginepreview.json"), dict(json.loads(q["report"][0]), at=time.strftime("%Y-%m-%d %H:%M:%S")))
            except ValueError:
                pass
            return self.send_json({"ok": True})
        raw, mp4 = os.path.join(DATA, "enginetest.h264"), os.path.join(DATA, "enginetest.mp4")
        with open(raw, "wb") as f:
            left = n
            while left > 0:
                b = self.rfile.read(min(left, 1 << 20))
                if not b:
                    break
                f.write(b)
                left -= len(b)
        try:
            report = json.loads((q.get("report") or ["{}"])[0])
        except ValueError:
            report = {}
        probe = ""
        try:
            fps = (q.get("fps") or ["30"])[0]
            fps = fps if fps in ("24", "25", "30") else "30"           # the export screen's frame rate
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "h264", "-r", fps, "-i", raw, "-c", "copy", mp4], capture_output=True, timeout=120)
            probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name,width,height,nb_frames,r_frame_rate:format=duration,size",
                                    "-of", "json", mp4], capture_output=True, text=True, timeout=60).stdout
        except (OSError, subprocess.SubprocessError) as e:
            probe = str(e)
        video = (q.get("video") or [""])[0]
        mode = (q.get("mode") or [""])[0]
        if mode in ("export", "final") and SAFE_NAME.match(video):
            work = editor.workdir(video)
            snd = engine_sound(video, work) if work and os.path.isdir(work) else {}
            last = {"path": snd["path"]} if snd.get("ok") else (None if mode == "final" else vo_base(video))   # a real export never takes an old video's sound
            os.makedirs(config.MOVIES, exist_ok=True)
            out = movie_name(video) if mode == "final" else os.path.join(config.MOVIES, video + "_engine.mp4")
            if mode == "final" and not last:
                report.update(saved=None, why="sound: %s" % snd.get("why", "not made"), bytes=n, probe=probe, at=time.strftime("%Y-%m-%d %H:%M:%S"))
                write_json(os.path.join(DATA, "enginetest.json"), report)
                return self.send_json({"ok": False, "why": "sound", "saved": None})
            cmd = ["ffmpeg", "-v", "error", "-y", "-i", mp4] + (["-i", last["path"], "-map", "0:v:0", "-map", "1:a:0?", "-c:a", "copy"] if last else []) + ["-c:v", "copy", "-movflags", "+faststart", out]
            try:
                subprocess.run(cmd, capture_output=True, timeout=300)
                report["saved"] = out if os.path.isfile(out) else None
                report["sound_from"] = last["path"] if last else None
                if mode == "final" and report["saved"]:
                    export_done(video)
            except (OSError, subprocess.SubprocessError) as e:
                report["saved"] = "failed: %s" % e
        report.update(bytes=n, probe=probe, at=time.strftime("%Y-%m-%d %H:%M:%S"))
        write_json(os.path.join(DATA, "enginetest.json"), report)
        self.send_json({"ok": True, "probe": probe, "saved": report.get("saved")})

    def do_POST(self):
        if urllib.parse.urlparse(self.path).path == "/api/enginetest":
            return self.engine_upload()
        if urllib.parse.urlparse(self.path).path == "/api/engine/cutfx":
            return self.engine_cutfx()
        if urllib.parse.urlparse(self.path).path == "/api/attach/upload":
            return self.attach_upload()
        if urllib.parse.urlparse(self.path).path == "/api/voiceover/upload":      # a recording from the panel: raw sound, not JSON
            if not features.on("voiceover"):
                return self.send_json({"ok": False, "why": "off", "message": "off"}, 403)
            return self.voiceover_upload()
        if urllib.parse.urlparse(self.path).path == "/api/broll/upload":
            return self.broll_upload()
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n > refs.MOST * refs.BIGGEST * 2:
                return self.send_json({"error": "too big"}, 413)
            raw = self.rfile.read(n) if n else b"{}"
            body = json.loads(raw.decode("utf-8") or "{}")
        except (ValueError, OSError):
            return self.send_json({"error": "bad json"}, 400)
        path = urllib.parse.unquote(urllib.parse.urlparse(self.path).path)
        if not self.unlocked():
            return self.locked_out()

        if path in ("/api/higgs", "/api/setup", "/api/settings", "/api/help", "/api/start-edit", "/api/pick/find", "/api/chat", "/api/say", "/api/request/undo", "/api/request/cancel", "/api/effects/use", "/api/check", "/api/manual", "/api/manual/help", "/api/refs/delete", "/api/projects/delete", "/api/export", "/api/export/prepare", "/api/answer", "/api/story", "/api/learn", "/api/gap", "/api/hand", "/api/namecard", "/api/zoomfx", "/api/textfx", "/api/broll", "/api/attach/drop", "/api/clipvol", "/api/happy", "/api/retry", "/api/task/cancel", "/api/box", "/api/open-video", "/api/video-path", "/api/clientlog", "/api/plan/rule", "/api/packs", "/api/model", "/api/mic-match", "/api/timeline", "/api/voiceover", "/api/devlink", "/api/login/start", "/api/login/code", "/api/onboard/done", "/api/onboard/open", "/api/update/check", "/api/update/apply", "/api/backup", "/api/words/redo") or path.startswith("/api/clean/"):
            if not self.from_the_panel() or not isinstance(body, dict):
                return self.send_json({"error": "not allowed"}, 403)

        if os.path.exists(update.JOURNAL) and update.running():      # files are being replaced: nothing is written now
            return self.send_json({"ok": False, "why": "updating", "message": "The app is updating."}, 503)

        if path == "/api/higgs":                             # the optional Higgsfield upgrade (higgs.py); only from the user's tap
            if features.on("higgsfield") is False:
                return self.send_json({"ok": False, "why": "off"})
            what = str(body.get("do") or "status")
            if what == "connect":
                return self.send_json(higgs.connect())
            if what == "cancel":
                return self.send_json(higgs.cancel())
            if what == "reset":
                return self.send_json(higgs.reset())
            if what == "make":
                video = str(body.get("video") or "")
                work = editor.workdir(video) if SAFE_NAME.match(video) else None
                if not work or not os.path.isdir(work):
                    return self.send_json({"ok": False, "why": "no video"})
                return self.send_json(higgs.make(video, body.get("prompt"), os.path.join(work, "broll"), str(body.get("aspect") or "9:16"),
                                                 str(body.get("kind") or "image"), body.get("model"), body.get("duration")))
            if what == "place":                    # the made picture or clip goes on the timeline at the playhead
                video = str(body.get("video") or "")
                work = editor.workdir(video) if SAFE_NAME.match(video) else None
                if not work or not os.path.isdir(work):
                    return self.send_json({"ok": False, "why": "no video"})
                if livejob.live_job():
                    return self.send_json({"ok": False, "why": "busy"})
                try:
                    import broll
                    clip = str(body.get("clip") or "")
                    mark = broll.place(work, clip, float(body.get("at") or 0), 4.0 if broll.kind_of(next((f["path"] for f in broll.read(work)["files"] if f["id"] == clip), "")) == "video" else 3.0)
                    item.HAND.tag(work, "laid AI clip %s over the video at %d:%02d" % (clip, mark["start"] // 60, mark["start"] % 60))
                    plan_hand_cuts(video, work)
                    try:
                        askchat.set_mark(video, mark)
                    except Exception:
                        pass
                    return self.send_json({"ok": True, "at": mark["start"], "end": mark["end"]})
                except Exception as e:
                    print("higgs place:", type(e).__name__, e)
                    return self.send_json({"ok": False, "why": "place"})
            if what == "models":
                kind = "video" if body.get("kind") == "video" else "image"
                return self.send_json({"ok": True, "models": higgs.models(kind)})
            if what == "info":
                model = str(body.get("model") or "")
                return self.send_json(dict(higgs.info(model), ok=True, credits=higgs.cost(model, body.get("prompt"), str(body.get("aspect") or "9:16"), body.get("duration"))))
            return self.send_json(dict(higgs.status(), ok=True))

        if path == "/api/backup":                            # only ever from the user's tap
            what = str(body.get("do") or "info")
            try:
                out = {"info": backup.info, "save": backup.save, "restore": backup.restore}[what]()
            except (KeyError, OSError) as e:
                out = {"ok": False, "why": "error", "message": str(e)}
            return self.send_json(out)

        if path == "/api/update/check":
            if body.get("quiet"):                            # the app was opened: look quietly, at most every 2 minutes
                if time.time() - update.read(update.STATUS, {}).get("checked", 0) > 120 and not update.running():
                    update.check(quiet=True)
            else:
                update.check()
            return self.send_json(update_info())

        if path == "/api/update/apply":                      # only ever from the user's tap
            if livejob.live_job():
                update.say("idle", "busy")
                return self.send_json(dict(update_info(), ok=False))
            if not update.running():
                update.say("updating", None)
                start_tool([os.path.join(KIT_DIR, "update.py"), "apply"], update.LOG)
            return self.send_json(dict(update_info(), ok=True))

        if path == "/api/words/redo":
            video = str(body.get("video") or "")
            if not SAFE_NAME.match(video):
                return self.send_json({"ok": False, "why": "missing"})
            now = redo_words.state(video)
            card = read_json(os.path.join(DATA, video, "story.json"), {})
            if not now["ready"] or now["state"] == "running":
                return self.send_json({"ok": False, "why": "not_ready"})
            if livejob.live_job() or card.get("state") == "waiting":
                return self.send_json({"ok": False, "why": "busy" if card.get("state") != "waiting" else "card"})
            python = config.VPY if os.path.exists(config.VPY) else sys.executable
            jobs_dir = os.path.join(KIT_DIR, "work", video)
            livejob.jobs.write(os.path.join(jobs_dir, "redo.json"), {"state": "running"})
            start_tool(["-I", os.path.join(KIT_DIR, "redo_words.py"), video], os.path.join(jobs_dir, "redo.log"), python)
            return self.send_json({"ok": True})

        if path == "/api/pick/find":                         # chosen in Android's own file picker
            return self.send_json(pick.find(body.get("name"), body.get("size"), body.get("date")))

        if path == "/api/packs":
            return self.send_json(pack_action(body))

        if path == "/api/start-edit":
            return self.send_json(bounded(start_edit, body))

        if path in ("/api/chat", "/api/say"):
            body.pop("again", None)
        if path == "/api/chat":
            return self.send_json(bounded(ask_ai, body))

        if path == "/api/manual":
            return self.send_json(start_manual(body))

        if path == "/api/projects/delete":                  # only the user's own tap (3 dots or long press), after "Delete this project?"
            return self.send_json(projects.delete(str(body.get("video") or ""), videos_with_paths()))

        if path == "/api/refs/delete":                      # only the user's own tap in the Style references list
            try:
                refs.delete(str(body.get("name") or ""))
            except (refs.Bad, OSError) as e:
                return self.send_json({"ok": False, "why": str(e)})
            return self.send_json({"ok": True})

        if path == "/api/manual/help":
            return self.send_json(bounded(ai_help, body))

        if path == "/api/say":
            return self.send_json(bounded(say_bar, body))

        if path == "/api/check":                            # only the user's tap under a side-by-side
            return self.send_json(check_choice(body))
        if path == "/api/effects/use":
            return self.send_json(effect_request(body))

        if path == "/api/request/cancel":
            return self.send_json(asklog.cancel(str(body.get("video") or ""), str(body.get("rid") or "")))

        if path == "/api/request/undo":
            return self.send_json(undo_request(body))

        if path == "/api/login/start":
            onboard.login_start()
            return self.send_json({"ok": True})

        if path == "/api/login/code":
            return self.send_json({"ok": onboard.login_code(body.get("code", ""))})

        if path == "/api/onboard/open":
            if body.get("stop"):
                return self.send_json({"ok": onboard.stop()})
            return self.send_json({"ok": onboard.open_settings(str(body.get("id")), bool(body.get("wait")))})

        if path == "/api/onboard/done":
            which = str(body.get("id"))
            if which in onboard.PHONE:
                onboard.remember(which)
            return self.send_json({"ok": True})

        if path == "/api/story":
            return self.send_json(bounded(story_answer, body))

        if path == "/api/learn":                             # why they changed a cut
            video = str(body.get("video") or "")
            return self.send_json({"ok": bool(SAFE_NAME.match(video)) and bool(learn.why(video, str(body.get("why") or "")))})

        if path == "/api/item":                              # an instant edit: no AI
            return self.send_json(item_edit(body))

        if path == "/api/textfx":                            # a new text from the Add button: no AI
            return self.send_json(text_add(body))

        if path == "/api/zoomfx":                            # a new zoom from the Zoom panel: no AI
            return self.send_json(zoom_add(body))

        if path == "/api/namecard":                          # a new name card, made by the app: no AI
            return self.send_json(namecard_add(body))

        if path == "/api/attach/drop":                       # the x on a paperclip file
            import attach
            attach.drop(str(body.get("id") or ""))
            return self.send_json({"ok": True})

        if path == "/api/broll":                             # the clips and photos to lay over this video
            import broll
            if body.get("op") == "overlay":
                with LOCK:
                    out = broll.api(body)
                    if out.get("ok"):
                        work = editor.workdir(str(body.get("video")))
                        item.HAND.tag(work, "added an overlay at %d:%02d" % (out["mark"]["start"] // 60, out["mark"]["start"] % 60))
                        plan_hand_cuts(str(body.get("video")), work)
                return self.send_json(out)
            return self.send_json(broll.api(body))

        if path == "/api/export":
            return self.send_json(bounded(export, body))
        if path == "/api/export/prepare":
            return self.send_json(bounded(export_prepare, body))

        if path == "/api/answer":                           # a card the editor asked: the answer goes back to the chat
            with LOCK:
                data = talk.read()
                ask = next((a for a in data["asks"] if a["id"] == body.get("id") and a["answer"] is None), None)
            choice = " ".join(str(body.get("choice") or "").split())[:300]
            if not ask or not choice:
                return self.send_json({"ok": False, "why": "missing", "message": ""})
            es = body.get("lang") == "es"
            shown = any(i.get("ask") == ask["id"] for i in askchat.items(ask["video"]))
            mine = None
            if shown or body.get("chat"):                       # answered in the chat: it stays in that history
                if not shown:
                    askchat.add(ask["video"], "ai", ask["q"], ask=ask["id"])
                mine = askchat.add(ask["video"], "me", choice)
            done = say(("Respuesta para %s: %s -> %s" if es else "Answer for %s: %s -> %s") % (ask["video"], ask["q"], choice), ask["video"])
            if mine and not done["ok"]:
                askchat.drop(ask["video"], mine)
            if done["ok"]:
                with LOCK:
                    data = talk.read()
                    for a in data["asks"]:
                        if a["id"] == ask["id"]:
                            a["answer"] = choice
                    talk.write(data)
            return self.send_json(done)

        if path == "/api/gap":                              # keep or cut one pause
            video, choice = str(body.get("video") or ""), body.get("choice")
            with LOCK:
                plan = read_json(PLAN, {})
                try:
                    a, b = float(body["start"]), float(body["end"])
                except (KeyError, TypeError, ValueError):
                    a = b = None
                if plan.get("video") != video or choice not in ("keep", "cut") or a is None:
                    return self.send_json({"error": "the plan changed"}, 409)
                gaps = [g for g in plan.get("gaps") or [] if abs(g["start"] - a) >= 0.3]
                plan["gaps"] = gaps + [{"start": a, "end": b, "choice": choice}]
                plan["user_edits"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                write_json(PLAN, plan)
                choices_file(video, plan)
                learned(learn.note, video, "%s the pause at %d:%02d" % ("kept" if choice == "keep" else "cut", a // 60, a % 60),
                        "back" if choice == "keep" else "cut", [(a, b)])
            return self.send_json({"ok": True})

        if path == "/api/hand":                             # hand edits: cut, restore, split, undo, redo
            video, do = str(body.get("video") or ""), body.get("do")
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            steal = False
            if work and os.path.isdir(work) and do == "trim" and not livejob.live_job():
                # the handles at the ends of a clip: edge "start"|"end", delta in recording seconds. Positive moves the edge
                # the way it was dragged: end later = longer, start later = shorter. Longer brings back recording that was
                # cut, only as far as the next kept part; shorter cuts the end (or the start) off.
                try:
                    with LOCK:
                        length = float(read_json(os.path.join(work, "cuts.json"), {}).get("duration") or 0)
                        keep = editor.edit.kept(work, length) if length else []
                        s0, e0, d = float(body["a"]), float(body["b"]), float(body["delta"])
                        if body.get("edge") == "end":
                            if d < 0:
                                if e0 + d < s0 + 0.3:
                                    return self.send_json({"ok": False, "why": "too short"})
                                do, body = "cut", dict(body, a=e0 + d, b=e0)
                            else:
                                nxt = [(x, y) for x, y in keep if abs(x - e0) <= 0.05]
                                if nxt:                                  # another kept clip starts right here in the recording: this one grows into it
                                    take = min(d, nxt[0][1] - nxt[0][0] - 0.3)
                                    if take < 0.05:
                                        return self.send_json({"ok": False, "why": "no room"})
                                    editor.edit.change(work, "cut", e0, e0 + take)
                                    steal = True
                                    do, body = "restore", dict(body, a=e0, b=e0 + take)
                                else:
                                    room = min([x for x, y in keep if x >= e0 - 0.001] + [length]) - e0
                                    if min(d, room) < 0.05:
                                        return self.send_json({"ok": False, "why": "no room"})
                                    do, body = "restore", dict(body, a=e0, b=e0 + min(d, room))
                        elif body.get("edge") == "start":
                            if d > 0:
                                if s0 + d > e0 - 0.3:
                                    return self.send_json({"ok": False, "why": "too short"})
                                do, body = "cut", dict(body, a=s0, b=s0 + d)
                            else:
                                prv = [(x, y) for x, y in keep if abs(y - s0) <= 0.05]
                                if prv:                                  # another kept clip ends right here in the recording
                                    take = min(-d, prv[0][1] - prv[0][0] - 0.3)
                                    if take < 0.05:
                                        return self.send_json({"ok": False, "why": "no room"})
                                    editor.edit.change(work, "cut", s0 - take, s0)
                                    steal = True
                                    do, body = "restore", dict(body, a=s0 - take, b=s0)
                                else:
                                    room = s0 - max([y for x, y in keep if y <= s0 + 0.001] + [0.0])
                                    if min(-d, room) < 0.05:
                                        return self.send_json({"ok": False, "why": "no room"})
                                    do, body = "restore", dict(body, a=s0 - min(-d, room), b=s0)
                        else:
                            return self.send_json({"ok": False, "why": "not found"})
                except (ValueError, TypeError, KeyError, OSError) as e:
                    return self.send_json({"ok": False, "why": str(e)})
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            if not work or not os.path.isdir(work) or do not in ("cut", "restore", "split", "move", "undo", "redo"):
                return self.send_json({"error": "not found"}, 404)
            if livejob.live_job():
                return self.send_json({"ok": False, "why": "rendering"})
            with LOCK:
                try:
                    a = float(body["a"]) if do in ("cut", "restore", "split") and "spans" not in body else None
                    b = float(body["b"]) if do in ("cut", "restore") and "spans" not in body else None
                    if do == "cut" and "spans" in body:
                        a = [[float(x), float(y)] for x, y in body["spans"][:500]]
                    if do == "move":
                        a, b = [float(body["a"]), float(body["b"])], int(body["to"])
                    length = read_json(os.path.join(work, "cuts.json"), {}).get("duration")
                    before = editor.edit.kept(work, length) if length else []
                    if not editor.edit.change(work, do, a, b):
                        return self.send_json({"ok": False, "why": "no_cut"})
                    if steal:                                            # the cut and the bring-back are ONE step for Undo
                        hist = editor.edit.HAND.history(work)
                        if len(hist["undo"]) >= 2:
                            del hist["undo"][-1]
                            editor.edit.HAND.write(os.path.join(work, "hand_history.json"), hist)
                    if do in ("cut", "restore", "move"):
                        words = read_json(os.path.join(work, "words.json"), [])
                        spans = a if isinstance(a, list) and do == "cut" else [a if do == "move" else [a, b]]
                        editor.edit.HAND.tag(work, "%s %s" % ({"cut": "cut", "restore": "brought back", "move": "moved"}[do],
                                                             learn.said(words, spans)))
                except (ValueError, TypeError, KeyError, IndexError, OSError) as e:
                    return self.send_json({"ok": False, "why": str(e)})
                if do == "move":
                    spoken = learn.said(read_json(os.path.join(work, "words.json"), []), [a])
                    learned(learn.note, video, "moved %s to place %d by hand" % (spoken, b + 1))
                if do != "split":
                    plan_hand_cuts(video, work)
                    learned(lambda: learn.cuts_changed(video, read_json(os.path.join(work, "words.json"), []), before,
                                                       editor.edit.kept(work, length), editor.edit.HAND.minus))
            return self.send_json({"ok": True})

        if path == "/api/happy":
            video, file = str(body.get("video") or ""), str(body.get("file") or "")
            if not SAFE_NAME.match(video) or not SAFE_NAME.match(file):
                return self.send_json({"ok": False, "why": "missing", "message": ""})
            es = body.get("lang") == "es"
            done = say(("Me gusta %s (%s). Guárdalo." if es else "I'm happy with %s (%s). Keep it.") % (video, file), video)
            if done["ok"]:
                happy = read_json(os.path.join(DATA, "happy.json"), {})
                happy[video] = file
                write_json(os.path.join(DATA, "happy.json"), happy)
            return self.send_json(done)

        if path == "/api/task/cancel":                 # "Stop" on the working screen: the AI is interrupted (Esc), the task is forgotten
            try:
                runner.stop()                               # the program-run AI request (runner.py): without this it kept going after Stop
            except Exception:
                pass
            try:
                chat.interrupt()
            except chat.Problem:
                pass
            try:
                livejob.jobs.cancel()                       # also the render or speech job, so the project is no longer "working"
            except Exception:
                pass
            with LOCK:
                task.clear()
            return self.send_json({"ok": True})

        if path == "/api/retry":
            video = str(body.get("video") or "")
            if not SAFE_NAME.match(video):
                return self.send_json({"ok": False, "why": "missing", "message": ""})
            with LOCK:
                data = talk.read()
                data["messages"] = [m for m in data["messages"] if not (m["video"] == video and m["kind"] == "error")]
                talk.write(data)
            work = editor.workdir(video)
            if manual.read(work) and not editor.plan_for(video):     # their own export: started again here, no AI
                try:
                    manual.render(work, video)
                except (manual.No, OSError, ValueError, KeyError) as e:
                    print("export again:", type(e).__name__, e)
                    return self.send_json({"ok": False, "why": "not_sent", "message": ""})
                return self.send_json({"ok": True})
            es = body.get("lang") == "es"
            stalled = watch.again(say, video)
            if stalled:
                return self.send_json(stalled)
            return self.send_json(say(("El último paso de %s falló. Inténtalo otra vez." if es else "The last step for %s failed. Please try again.") % video, video))

        if path == "/api/open-video":                       # "Open in Gallery": only a video the panel itself lists
            found = next((v for v in videos_with_paths() if v["file"] == body.get("file") and v["folder"] == body.get("folder")), None)
            return self.send_json({"ok": bool(found) and os.path.isfile(found["path"]) and onboard.open_video(found["path"])})

        if path == "/api/clientlog":                        # an error the screen itself hit: kept in the same log
            import crashlog
            crashlog.log("SCREEN ERROR: " + " ".join(str(body.get("message", "")).split())[:300])
            return self.send_json({"ok": True})

        if path == "/api/video-path":                       # the app's Share button: where a video the panel itself lists is
            found = next((v for v in videos_with_paths() if v["file"] == body.get("file") and v["folder"] == body.get("folder")), None)
            ok = bool(found) and os.path.isfile(found["path"])
            return self.send_json({"ok": ok, "path": found["path"] if ok else None})

        if path == "/api/box":                              # the user's choice on that card
            return self.send_json({"ok": box.answer(str(body.get("id")), str(body.get("choice")))})

        if path == "/api/help":
            with LOCK:
                ok = settings.save_help(body.get("message", ""))
            if ok:                                          # the editor answers with talk.py say "app"
                told = say('Help request from the app: "%s". Answer with talk.py say "app", then note.py help-done.' % " ".join(str(body.get("message", "")).split())[:500])
                ok = True if told else ok
            return self.send_json({"ok": ok}, 200 if ok else 400)

        if path in ("/api/clean/preview", "/api/clean/run", "/api/clean/originals"):
            with LOCK:
                result = settings.cleanup(path.rsplit("/", 1)[1], body.get("video"), body.get("final"), videos_with_paths())
            return self.send_json(result)

        if path == "/api/timeline":
            if body.get("cancel"):
                return self.send_json({"ok": True, "was_running": timeline.cancel()})
            paths = [str(x) for x in (body.get("videos") or [])[:200] if isinstance(x, str) and x]
            if len(paths) < 2:
                return self.send_json({"error": "pick two or more clips"}, 400)
            meta = {str(c.get("path") or ""): float(c.get("date") or 0) for c in (body.get("clips") or [])[:200] if isinstance(c, dict)}
            vids = [{"path": p_, "date": meta.get(p_, 0)} for p_ in paths]
            mics = [{"path": str(m.get("path") or ""), "date": float(m.get("date") or 0), "length": float(m.get("length") or 0)}
                    for m in (body.get("mics") or [])[:400] if isinstance(m, dict) and m.get("path")]
            bg = "black" if body.get("bg") == "black" else "blur"
            if not timeline.start(paths, bg, config.MOVIES, os.path.join(config.HOME, "timeline-work"), vids, mics, bool(body.get("picked"))):
                return self.send_json({"error": "busy"}, 409)
            return self.send_json({"ok": True})

        if path == "/api/clipvol":                          # the volume of one clip: mute, louder, softer (heard in the exported video)
            video, op = str(body.get("video") or ""), str(body.get("do") or "")
            work = editor.workdir(video) if SAFE_NAME.match(video) else None
            try:
                a, b = float(body["a"]), float(body["b"])
            except (KeyError, TypeError, ValueError):
                return self.send_json({"ok": False, "why": "missing"}, 400)
            if not work or not os.path.isdir(work) or op not in ("mute", "up", "down", "set", "get") or b <= a:
                return self.send_json({"ok": False, "why": "missing"}, 400)
            if op in ("set", "get"):                        # the Volume panel: one exact level, for one clip or a list of clips
                try:
                    spans = [(float(x[0]), float(x[1])) for x in (body.get("spans") or [[a, b]])][:400]
                    gain = max(0.0, min(2.0, float(body.get("gain", 1))))
                except (TypeError, ValueError, IndexError):
                    return self.send_json({"ok": False, "why": "missing"}, 400)
                f = os.path.join(work, "clipvol.json")
                with LOCK:
                    rows = read_json(f, [])
                    rows = rows if isinstance(rows, list) else []

                    def holds(r, m):
                        try:
                            return float(r[0]) <= m < float(r[1])
                        except (TypeError, ValueError, IndexError):
                            return False
                    if body.get("all"):                     # every level, for the preview to play them
                        return self.send_json({"ok": True, "rows": rows})
                    if op == "get":
                        m = (a + b) / 2
                        g = next((float(r[2]) for r in rows if holds(r, m)), 1.0)
                        return self.send_json({"ok": True, "gain": g})
                    if livejob.live_job():
                        return self.send_json({"ok": False, "why": "rendering"})
                    for x0, x1 in spans:
                        m = (x0 + x1) / 2
                        rows = [r for r in rows if not holds(r, m)]
                        if abs(gain - 1) >= 0.01:
                            rows.append([round(x0, 3), round(x1, 3), round(gain, 2)])
                    write_json(f, rows)
                return self.send_json({"ok": True, "gain": round(gain, 2)})
            if livejob.live_job():
                return self.send_json({"ok": False, "why": "rendering"})
            with LOCK:
                f = os.path.join(work, "clipvol.json")
                rows = read_json(f, [])
                rows = rows if isinstance(rows, list) else []
                mid, g, rest = (a + b) / 2, 1.0, []
                for r in rows:
                    try:
                        if float(r[0]) <= mid < float(r[1]):
                            g = float(r[2])
                            continue
                        rest.append(r)
                    except (TypeError, ValueError, IndexError):
                        continue
                if op == "mute":
                    g = 1.0 if g == 0 else 0.0
                elif op == "up":
                    g = 1.0 if g == 0 else min(3.0, round(g * 1.4, 2))
                else:
                    g = 0.0 if g == 0 else max(0.1, round(g * 0.7, 2))
                if abs(g - 1) >= 0.01:
                    rest.append([round(a, 3), round(b, 3), g])
                write_json(f, rest)
            return self.send_json({"ok": True, "gain": g})
        if path == "/api/devlink":                          # beta only: save or remove the dev link's repo and token
            try:
                import devlink
            except ImportError:
                return self.send_json({"ok": False, "message": "Not in this version."})
            if body.get("remove"):
                return self.send_json(devlink.remove())
            return self.send_json(devlink.save(body.get("repo") or "", body.get("token") or ""))
        if path == "/api/features":                         # the developer's view switch (only on a phone whose own file turns "devswitch" on)
            if not features.on("devswitch"):
                return self.send_json({"ok": False, "why": "off"}, 403)
            name, val = str(body.get("name") or ""), body.get("value")
            if name not in ("timeline", "voiceover") or not isinstance(val, bool):
                return self.send_json({"ok": False}, 400)
            features.set_local(name, val)
            return self.send_json({"ok": True, "features": features.get()})
        if path == "/api/voiceover" and not features.on("voiceover"):
            return self.send_json({"ok": False, "why": "off", "message": "off"}, 403)
        if path == "/api/voiceover":                        # one voice-over edit, or "make the video"
            video, op = str(body.get("video") or ""), str(body.get("op") or "")
            args = body.get("args") if isinstance(body.get("args"), list) else []
            if not SAFE_NAME.match(video):
                return self.send_json({"ok": False, "message": "I couldn't open this video."}, 400)
            if op == "mix":
                base = vo_find(video)
                if not base:
                    return self.send_json({"ok": False, "message": "I can't find the video."})
                if (VOMIX.get(video) or {}).get("running"):
                    return self.send_json({"ok": False, "message": "Already making it."})
                VOMIX[video] = {"running": True}
                threading.Thread(target=vo_mix, args=(video,), daemon=True).start()
                return self.send_json({"ok": True, "message": "Making your video."})
            if op == "addfile":                               # recorded by the app itself: moved from its folder into the project
                rec = os.path.realpath(os.path.join(MEDIA, ".voicerec"))
                # the app names it by Android's path (/storage/emulated/0/...); here the same folder is MEDIA: found by name
                f = os.path.join(rec, os.path.basename(str(args[0]) if args else ""))
                for _ in range(10):                          # the phone may still be finishing the file
                    if os.path.isfile(f):
                        break
                    time.sleep(0.3)
                if not re.match(r"^take-\d+\.m4a$", os.path.basename(f)) or not os.path.isfile(f):
                    print("voice-over file not found:", args[:1], f)
                    return self.send_json({"ok": False, "message": "I couldn't find that recording."})
                folder = os.path.join(config.HOME, "work", video, "voiceover")
                os.makedirs(folder, exist_ok=True)
                dest = os.path.join(folder, os.path.basename(f))
                try:
                    import shutil
                    shutil.move(f, dest)
                except OSError:
                    return self.send_json({"ok": False, "message": "I couldn't save that recording."})
                op, args = "add", [dest, None] + list(args[1:2] or [0.0])
            try:
                if op == "add":
                    base = vo_find(video)
                    if not base:                                  # recorded on the timeline before any video was made: the recording it is cut from
                        w_ = editor.workdir(video) if SAFE_NAME.match(video) else None
                        src_ = ((manual.read(w_) or {}).get("source") if w_ else None) or editor.source_of(video)
                        base = {"path": src_} if src_ and os.path.isfile(src_) else None
                    f = str(args[0]) if args else ""
                    folder = os.path.realpath(os.path.join(config.HOME, "work", video, "voiceover"))
                    if not base or not os.path.realpath(f).startswith(folder + os.sep):
                        return self.send_json({"ok": False, "message": "I can't use that file."})
                    name = str(args[1]) if len(args) > 1 and args[1] else None
                    args = [base["path"], f, name, float(args[2]) if len(args) > 2 and args[2] else 0.0]
                msg = voiceover.run_op(video, op, args)
            except voiceover.Fail as e:
                return self.send_json({"ok": False, "message": str(e)})
            except (IndexError, ValueError, TypeError):
                return self.send_json({"ok": False, "message": "That didn't work. Try again."})
            return self.send_json({"ok": True, "message": msg})

        if path == "/api/mic-match":
            vids = [{"path": str(v.get("path") or ""), "date": float(v.get("date") or 0)} for v in (body.get("videos") or [])[:200] if isinstance(v, dict)]
            mics = [{"path": str(m.get("path") or ""), "date": float(m.get("date") or 0), "length": float(m.get("length") or 0)} for m in (body.get("mics") or [])[:400] if isinstance(m, dict)]
            if not vids:
                return self.send_json({"error": "no clips"}, 400)
            if not micmatch.start([v for v in vids if v["path"]], [m for m in mics if m["path"]]):
                return self.send_json({"error": "busy"}, 409)
            return self.send_json({"ok": True})

        if path == "/api/model":
            try:
                if "effort" in body:
                    pick_set(EFFORT_FILE, EFFORTS, str(body.get("effort") or ""))
                else:
                    pick_set(MODEL_FILE, MODELS, str(body.get("model") or ""))
            except (ValueError, OSError):
                return self.send_json({"error": "could not save"}, 400)
            return self.send_json({"ok": True, "model": model_get(), "effort": effort_get()})

        if path in ("/api/setup", "/api/settings"):
            try:
                with LOCK:
                    (firsttime.save if path == "/api/setup" else firsttime.update)(body)
            except ValueError:
                return self.send_json({"error": "bad answers"}, 400)
            except (OSError, SystemExit):
                return self.send_json({"error": "could not save"}, 500)
            return self.send_json({"ok": True})

        if path == "/api/notes":
            text = str(body.get("text", "")).strip()
            if not text or not body.get("video"):
                return self.send_json({"error": "need video and text"}, 400)
            note = {
                "id": uuid.uuid4().hex[:8],
                "video": str(body["video"]),
                "version": str(body.get("version", "v1")),
                "time": round(float(body.get("time", 0)), 3),
                "frame": int(body.get("frame", 0)),
                "text": text,
                "status": "open",
                "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            if body.get("end_time") not in (None, ""):                                  # range note: from time to end_time
                note["end_time"] = round(float(body["end_time"]), 3)
                note["end_frame"] = int(body.get("end_frame", 0))
            if body.get("scope") in ("video", "always"):
                note["scope"] = body["scope"]
            if isinstance(body.get("tags"), list):
                note["tags"] = [str(t)[:30] for t in body["tags"]][:8]
            th = save_thumb(note["video"], note["version"], note["id"], body.get("thumb"))
            if th:
                note["thumb"] = th
            with LOCK:
                notes = read_json(NOTES, [])
                notes.append(note)
                write_json(NOTES, notes)
            return self.send_json(note)

        if path == "/api/notes/status":
            new = body.get("status")
            if new not in ("open", "resolved"):
                return self.send_json({"error": "bad status"}, 400)
            with LOCK:
                notes = read_json(NOTES, [])
                hit = None
                for note in notes:
                    if note.get("id") == body.get("id"):
                        note["status"] = new
                        hit = note
                if hit:
                    write_json(NOTES, notes)
            return self.send_json(hit or {"error": "not found"}, 200 if hit else 404)

        if path == "/api/notes/delete":
            with LOCK:
                notes = read_json(NOTES, [])
                kept = [x for x in notes if x.get("id") != body.get("id")]
                write_json(NOTES, kept)
            return self.send_json({"ok": True})

        if path == "/api/notes/reading":                     # the user answers 'what I understood' (ok true/false + optional correction)
            with LOCK:
                notes = read_json(NOTES, [])
                hit = None
                for note in notes:
                    if note.get("id") == body.get("id") and isinstance(note.get("reading"), dict):
                        if body.get("ok") in (True, False):
                            note["reading"]["ok"] = body["ok"]
                        if "correction" in body:
                            note["reading"]["correction"] = str(body["correction"])[:1000]
                        hit = note
                if hit:
                    write_json(NOTES, notes)
            return self.send_json(hit or {"error": "not found"}, 200 if hit else 404)

        if path == "/api/notes/carry":                       # 'still wrong': copy a resolved note to the newest version as an open note
            with LOCK:
                notes = read_json(NOTES, [])
                src = next((n for n in notes if n.get("id") == body.get("id")), None)
                if not src:
                    return self.send_json({"error": "not found"}, 404)
                vers = [v for v in list_videos() if v["key"] == src.get("video")]
                latest = max(vers, key=lambda v: int(v["version"][1:])) if vers else None
                ver = latest["version"] if latest else src.get("version", "v1")
                note = {"id": uuid.uuid4().hex[:8], "video": src["video"], "version": ver,
                        "time": src.get("time", 0), "frame": src.get("frame", 0),
                        "text": "\u21a9 NOT FIXED (from " + str(src.get("version")) + "): " + str(src.get("text", "")),
                        "status": "open", "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "carried_from": src["id"]}
                for k in ("end_time", "end_frame", "scope", "tags"):
                    if k in src:
                        note[k] = src[k]
                notes.append(note)
                write_json(NOTES, notes)
            return self.send_json(note)

        if path == "/api/plan/step":                         # tick 'drop this step' / write an answer. These are EDITS, not approval (the user types ok in the terminal)
            with LOCK:
                plan = read_json(PLAN, {})
                steps = plan.get("steps") or []
                i = body.get("index")
                if not isinstance(i, int) or i < 0 or i >= len(steps):
                    return self.send_json({"error": "bad index"}, 400)
                if ("video" in body and body["video"] != plan.get("video")) or ("expect" in body and body["expect"] != steps[i].get("text")):
                    return self.send_json({"error": "the plan changed"}, 409)
                if "dropped" in body:
                    steps[i]["dropped"] = bool(body["dropped"])
                if "answer" in body:
                    steps[i]["answer"] = str(body["answer"])[:1000]
                plan["user_edits"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                write_json(PLAN, plan)
                what = str(steps[i].get("text", ""))[:120]
                if body.get("dropped") and plan.get("video"):
                    learned(learn.note, plan["video"], 'dropped your step: "%s"' % what, "step")
                elif body.get("answer") and plan.get("video"):
                    learned(learn.note, plan["video"], 'chose "%s" for your step: "%s"' % (str(body["answer"])[:80], what), "step")
            return self.send_json({"ok": True})

        if path == "/api/plan/rule":                         # one of the whole-video rules
            with LOCK:
                plan = read_json(PLAN, {})
                rules = plan.get("this_video") or []
                i = body.get("index")
                if (not isinstance(i, int) or i < 0 or i >= len(rules) or body.get("video") != plan.get("video")
                        or body.get("expect") != rules[i].get("text")):
                    return self.send_json({"error": "the plan changed"}, 409)
                rules[i]["answer"] = str(body.get("answer", ""))[:300]
                plan["user_edits"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                write_json(PLAN, plan)
            return self.send_json({"ok": True})

        if path == "/api/plan/question":
            with LOCK:
                plan = read_json(PLAN, {})
                qs = plan.get("questions") or []
                i = body.get("index")
                if not isinstance(i, int) or i < 0 or i >= len(qs):
                    return self.send_json({"error": "bad index"}, 400)
                if ("video" in body and body["video"] != plan.get("video")) or ("expect" in body and body["expect"] != qs[i].get("q")):
                    return self.send_json({"error": "the plan changed"}, 409)
                qs[i]["answer"] = str(body.get("answer", ""))[:1000]
                plan["user_edits"] = time.strftime("%Y-%m-%dT%H:%M:%S")
                write_json(PLAN, plan)
            return self.send_json({"ok": True})

        if path == "/api/cleanup/request":                   # only writes a request file; the editor lists and deletes after the user's OK
            write_json(CLEANUP, {"time": time.strftime("%Y-%m-%dT%H:%M:%S"), "candidates": cleanup_candidates()})
            return self.send_json({"ok": True})

        self.send_json({"error": "not found"}, 404)


def watching():
    """Looks every few seconds, with the app open or closed, for a step that has stopped."""
    while True:
        time.sleep(5)
        try:
            watch.tick(say)
        except Exception:
            import traceback
            traceback.print_exc()


KIT_DIR = os.path.dirname(HERE)


def update_info():
    data = update.read(update.STATUS, {})
    new = data.get("available")
    if new and update.number(new["version"]) <= update.number(config.VERSION):
        new = None
    state = data.get("state", "idle")
    if state == "updating" and not update.running():
        state = "failed" if os.path.exists(update.JOURNAL) else "idle"
    try:                                        # the developer phone's newest files marker (devupdate.py); changes when new files land
        with open(os.path.join(KIT_DIR, "updates", "dev-sha"), encoding="utf-8") as f:
            dev = f.read().strip()
    except OSError:
        dev = ""
    return {"version": config.VERSION, "available": new, "state": state, "message": data.get("message"),
            "percent": data.get("percent") if state == "updating" else None, "dev": dev}


def start_tool(args, logfile, python=sys.executable):
    """A tool that outlives this panel (an update restarts it)."""
    os.makedirs(os.path.dirname(logfile), exist_ok=True)
    with open(logfile, "a") as f:
        subprocess.Popen([python] + args, cwd=KIT_DIR, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)


def tidy_up():
    """On start and then every 6 hours: remove leftovers of failed renders and cap the logs (sweep.py; skipped while a render runs)."""
    time.sleep(30)
    while True:
        try:
            import sweep
            sweep.sweep()
        except Exception as e:
            print("tidy up:", type(e).__name__, e)
        time.sleep(6 * 3600)


def daily_check():
    """Once a day, quietly: is there a newer version? Only looks; nothing is installed without a tap."""
    time.sleep(20)
    while True:
        try:
            if time.time() - update.read(update.STATUS, {}).get("checked", 0) > 86400 and not update.running():
                update.check(quiet=True)
        except Exception as e:
            print("update check:", type(e).__name__, e)
        time.sleep(3600)


def main():
    os.makedirs(DATA, exist_ok=True)
    srv = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    srv.daemon_threads = True
    pick.refresh()                              # the list of clips is ready before it is asked for
    threading.Thread(target=watching, daemon=True).start()
    threading.Thread(target=daily_check, daemon=True).start()
    threading.Thread(target=tidy_up, daemon=True).start()
    try:
        import devlink                          # beta only; off unless devlink.json exists
        devlink.start()
    except Exception as e:
        print("devlink:", type(e).__name__, e)
    print("Review panel running. Open http://localhost:%d in Chrome" % PORT)
    print("Videos from:", MOVIES)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    sys.exit(main())
