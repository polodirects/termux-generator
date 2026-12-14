"""Nothing spins forever. The panel looks every few seconds (with the app open or closed) at what the user asked for:
the edit being prepared, the OK that should start a render, and a render that was cut off.

A step that has stopped is started again by itself; a step that takes more than TIMES its usual time is said so in one
sentence; after TRIES attempts the screen says it is stuck and shows "Try again". A busy editor is never typed into.
What it knows is in data/watch.json, so a restarted panel goes on from there.
"""
import os
import subprocess
import time

import box
import chat
import livejob
import runner
import talk
import task
from livejob import jobs

HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(HERE, "data", "watch.json")
SENT = os.path.join(HERE, "data", "render.json")

TIMES = 3                   # this many times the usual time is too long
TRIES = 2                   # automatic new starts before giving up
DEAD = float(os.environ.get("PD_WATCH_DEAD", "20"))      # editor gone and nothing running for this long = stopped
GAP = float(os.environ.get("PD_WATCH_GAP", "120"))       # time a new start gets before the next one
PREPARE = 60                # usual seconds from the user's OK until the render starts
USUAL = {"got": 30, "sync": 60, "plan": 90}              # usual seconds of the steps before the plan


def working_text(chat_screen):
    return "esc to interrupt" in chat.SGR.sub("", chat_screen)


def editor():
    """"gone", "busy", "idle", or "unknown" (no tmux to ask)."""
    if runner.enabled():
        return "busy" if runner.busy() else "idle"
    try:
        if not chat.running():
            return "gone"
        shown = chat.screen()
        return "idle" if chat.input_box(shown) is not None and not working_text(shown) else "busy"
    except chat.Problem:
        return "unknown"


def saved_video(video, since, wrote, by_name):
    """True when a complete finished video made since then is on the phone: a file in wrote, or (by_name) one carrying
    the video's name. The panel puts its own look at the finished videos here."""
    return False


def answered(sent):
    """True once the render the user's OK asked for has ended, seen or not: its job failed at a render step, or the
    finished video is there. A job that only prepared something (words, sound) answers nothing."""
    video, since = sent.get("video"), sent.get("since", 0) - 1
    last = jobs.read(jobs.LAST, {}) or {}
    ours = last.get("video") == video and (livejob.stamp(last.get("ended")) or 0) >= since
    if ours and not last.get("ok") and os.path.basename((last.get("failed_step") or [""])[0]) in livejob.RENDER:
        return True
    cut = cut_off()
    if cut and cut.get("video") == video:
        return False
    busy = livejob.live_job() or livejob.any_process()      # a file with the name may still be being written
    return saved_video(video, since, (last.get("outputs") or []) if ours else [], not busy)


def sent_render():
    """render.json while the user's OK has not led to a render yet, else None. An answered one is marked for good, so
    that no later job or expired "ready" screen brings it back."""
    sent = jobs.read(SENT, {}) or {}
    if not sent or sent.get("started") or time.time() - sent.get("since", 0) > task.STALE:
        return None
    if answered(sent):
        if (jobs.read(SENT, {}) or {}).get("since") == sent.get("since"):     # not over a newer OK
            try:
                jobs.write(SENT, dict(sent, started=True))
            except OSError:
                pass
        return None
    return sent


def cut_off():
    """The job that was started and is no longer alive, or None."""
    job = jobs.read(jobs.CURRENT)
    if not job or not job.get("steps") or livejob.live_job() or livejob.any_process():
        return None
    return job


def expected():
    """(key, video, since, usual seconds, the message that starts it again) for the step being waited on, or None."""
    t = task.info()
    es = lambda lang: (lang or jobs.language() or "").startswith("es")
    plan = (jobs.read(task.PLAN, {}) or {}) if t else {}
    if t and plan.get("video") == t["video"] and plan.get("waiting"):
        task.clear()                                        # its plan is there, waiting for their OK: done, never sent again
        t = None
    if t:
        full = task.current() or {}
        step = t["steps"][t["at"]]
        usual = USUAL.get(step) or 60 + 3 * (full.get("length") or 120)
        text = full.get("text") or ("Sigue editando %s" if es(full.get("lang")) else "Keep editing %s") % t["video"]
        more = (" (se detuvo a medias: sigue con los archivos que ya están en la carpeta de trabajo)" if es(full.get("lang"))
                else " (it stopped partway: continue from the files already in the work folder)")
        return "work|%s|%s|%s" % (t["video"], step, t["since"]), t["video"], t["since"], usual, text + more
    s = sent_render()
    if s:
        text = s.get("text") or ("ok, haz el render: %s" if es(None) else "ok, render: %s") % s["video"]
        more = (" (se detuvo antes de empezar: sigue y empieza el render)" if es(None)
                else " (it stopped before the render began: carry on and start it)")
        return "render|%s|%s" % (s["video"], s["since"]), s["video"], s["since"], PREPARE, text + more
    return None


def load(key):
    w = jobs.read(FILE, {}) or {}
    if w.get("key") != key:
        w = {"key": key, "first": time.time(), "tries": 0, "tried": 0, "gone": 0, "state": None}
    return w


def save(w):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    jobs.write(FILE, w)


def working_now(now, within=240):
    """True when the AI wrote a step to its log in the last few minutes (logs/ai-last.jsonl grows with every step)."""
    try:
        return now - os.path.getmtime(os.path.join(livejob.KIT, "logs", "ai-last.jsonl")) < within
    except OSError:
        return False


def tick(say, now=None):
    """One look. say: server.say, which starts the editor if needed and types the message."""
    now = now or time.time()
    job = cut_off()
    if job:
        return resume(job, now)
    live = livejob.live_job()
    s = sent_render()
    if live and s and live.get("video") in (s.get("video"), None, ""):
        if any(os.path.basename(step[0]) in livejob.RENDER for step in live["steps"]):
            jobs.write(SENT, dict(s, started=True))          # the render has begun, even with nobody watching
    want = expected()
    if not want:
        return
    key, video, since, usual, message = want
    w = load(key)
    asking = any(a["answer"] is None for a in talk.read()["asks"]) or box.on_screen()
    if asking:                                              # waiting for the user, not stuck
        w.update(state=None, first=now, gone=0)
        return save(w)
    began = max(since if key.startswith("render|") else w["first"], w["tried"])       # when this step (or new start) began
    age = now - began
    if live or livejob.any_process():
        w.update(gone=0, state="slow" if age > TIMES * usual else None)
        return save(w)
    who = editor()
    w["gone"] = (w["gone"] or now) if who == "gone" else 0
    stopped = (who == "gone" and now - w["gone"] >= DEAD and now - since >= DEAD) or (who == "idle" and age > TIMES * usual)
    if stopped and (not w["tried"] or now - w["tried"] >= GAP):
        if w["tries"] >= TRIES:
            w["state"] = "stuck"
        else:
            w.update(tries=w["tries"] + 1, tried=now, gone=0, state="retrying")
            save(w)
            say(message)
            return
    elif who == "busy" and working_now(now):                 # the AI is still doing steps (a long edit): slow, never stuck
        w["state"] = "slow" if age > TIMES * usual else None
    elif who != "gone" and age > TIMES * usual and w["state"] != "stuck":      # a gone editor is started again first
        w["state"] = "stuck" if age > 2 * TIMES * usual else "slow"
    elif w["state"] == "retrying" and who == "busy" and age > 30:
        w["state"] = None
    save(w)


def resume(job, now):
    """A render that was cut off goes on from where it was (jobs.py gives up by itself after repeated failures)."""
    key = "cut|%s" % job.get("created")
    w = load(key)
    if job.get("state") == "stuck":
        w["state"] = "stuck"
    elif now - w["first"] >= DEAD and now - w["tried"] >= GAP:
        w.update(tried=now, tries=w["tries"] + 1, state="retrying")
        save(w)
        try:
            subprocess.run([job["python"], "-I", os.path.abspath(jobs.__file__), "resume"], capture_output=True,
                           timeout=60, cwd=livejob.KIT)
        except (OSError, subprocess.TimeoutExpired, KeyError):
            pass
        return
    save(w)


def screen(info):
    """Adds "stall" (retrying, slow, stuck) to what the app shows, and keeps a cut-off render on the screen."""
    w = jobs.read(FILE, {}) or {}
    job = cut_off()
    if job and info.get("state") in ("idle", "done", "failed") and any(
            os.path.basename(step[0]) in livejob.RENDER for step in job["steps"]):
        info.update(state="working", id="render|%s" % job.get("video"), video=job.get("video") or "", steps=["prepare"],
                    at=0, elapsed=0, usual=None, messages=[], error=None,
                    stall="stuck" if job.get("state") == "stuck" else "retrying")
        return info
    if info.get("state") == "working":
        want = expected()
        if want and w.get("key") == want[0]:
            info["stall"] = w.get("state")
    elif info.get("state") == "rendering":
        sent = jobs.read(SENT, {}) or {}
        try:
            began = os.path.getmtime(jobs.CURRENT)           # when the running step began, not when the OK was tapped
        except OSError:
            began = None
        if (began and sent.get("video") == info.get("video") and sent.get("estimate")
                and time.time() - began > TIMES * sent["estimate"]):
            info["stall"] = "slow"
    return info


def again(say, video):
    """The "Try again" button on a stuck screen. None when there is nothing of this video to start again."""
    job = cut_off()
    if job and job.get("video") == video:
        try:
            subprocess.run([job["python"], "-I", os.path.abspath(jobs.__file__), "resume", "--force"],
                           capture_output=True, timeout=60, cwd=livejob.KIT)
        except (OSError, subprocess.TimeoutExpired, KeyError):
            return {"ok": False, "why": "not_sent"}
        jobs.remove(FILE)
        return {"ok": True}
    want = expected()
    if not want or want[1] != video:
        return None
    w = load(want[0])
    w.update(tries=1, tried=time.time(), gone=0, state="retrying")
    save(w)
    done = say(want[4])
    if not done["ok"]:
        w["state"] = "stuck"
        save(w)
    return done
