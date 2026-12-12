"""Is a video being made right now? Used by server.py for the start page and the rendering screen.

Reads the files jobs.py writes (jobs/current.json, jobs/last.json) and review/status.json. It never takes the job lock
(a tool that starts at that moment would think another job is running): a job counts as running only while its process
is really alive, so a job Android killed never shows up as "stalled".
"""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
KIT = os.path.dirname(HERE)
sys.path.insert(0, KIT)
import jobs  # noqa: E402

STATUS = os.path.join(HERE, "status.json")
# tool -> which of the 4 steps on the rendering screen it belongs to
# 0 cutting the pauses, 1 adding the style, 2 putting the video together, 3 saving to the phone
RENDER = {"build.py": 0, "hook.py": 1, "gags.py": 1, "tt_pass.py": 1, "split.py": 1, "sfx_mix.py": 2, "ffmpeg": 2, "loudness.py": 2, "outfmt.py": 2}
TOOLS = set(jobs.TOOLS) | {"jobs.py", "sync.py", "render_progress.py"}
RECENT = 30 * 60                                            # a finished video is announced this long
GRACE = {"transcribing": 120, "syncing": 120, "rendering": 30}   # status older than this with nothing running = leftover
# how long each tool takes compared with the cut itself (a join takes seconds)
WEIGHT = {"build.py": 1.0, "gags.py": 0.8, "tt_pass.py": 0.8, "hook.py": 0.2, "split.py": 0.8, "sfx_mix.py": 0.1, "ffmpeg": 0.04, "loudness.py": 0.1, "outfmt.py": 0.6}
IDLE = {"stage": "idle", "percent": 0, "video": "", "message": ""}
_samples = {}                                               # job -> (time, percent) first seen, for the time left


def cmdline(pid):
    try:
        with open("/proc/%d/cmdline" % int(pid), "rb") as f:
            return [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    except (OSError, ValueError, TypeError):
        return []


def kit_tool(argv, names=TOOLS):
    """True when argv is python running one of this kit's tools."""
    if not argv or not os.path.basename(argv[0]).startswith("python"):
        return False
    for a in argv[1:]:
        if os.path.basename(a) in names:
            if not os.path.isabs(a) or os.path.realpath(os.path.dirname(a)) in (os.path.realpath(KIT), os.path.realpath(HERE)):
                return True
    return False


def any_process(names=TOOLS):
    try:
        pids = [d for d in os.listdir("/proc") if d.isdigit()]
    except OSError:
        return False
    return any(kit_tool(cmdline(p), names) for p in pids)


def live_job():
    job = jobs.read(jobs.CURRENT)
    if not job or not job.get("steps"):
        return None
    for key in ("pid", "step_pid"):
        argv = cmdline(job.get(key))
        if argv and (kit_tool(argv) or os.path.basename(argv[0]) == "ffmpeg"):
            return job
    return None


def stamp(text):
    try:
        return time.mktime(time.strptime(text, "%Y-%m-%d %H:%M:%S"))
    except (TypeError, ValueError):
        return None


def number(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return 0.0


def time_left(key, percent, start=None):
    """Seconds left, from the speed up to the last time the percent moved; it counts down in between. None = unknown
    (nothing to measure yet, or the step is taking longer than that speed said)."""
    now = time.time()
    if key not in _samples:
        _samples.clear()
        _samples[key] = [start or now, 0.0 if start else percent, 0.0 if start else percent, start or now]
    s = _samples[key]                                       # first time, first percent, latest percent, when it moved
    if percent > s[2]:
        s[2], s[3] = percent, now
    t0, p0, p, moved = s
    if p - p0 < 2 or moved - t0 < 5:
        return None
    left = (100 - p) * (moved - t0) / (p - p0) - (now - moved)
    return round(left) if left > 0 else None


def status():
    """review/status.json, cleared first when it is a leftover."""
    s = jobs.read(STATUS, dict(IDLE))
    if not isinstance(s, dict):
        return dict(IDLE)
    stage, age = s.get("stage"), time.time() - number(s.get("updated"))
    old = ((stage in GRACE and age > GRACE[stage] and not live_job() and not any_process())
           or (stage == "done" and age > RECENT))
    if old:
        try:
            jobs.write(STATUS, IDLE)
        except OSError:
            pass
        return dict(IDLE)
    return s


def from_job(job):
    steps, n = job["steps"], len(job["steps"])
    done = min(int(job.get("done", 0)), n)
    i = min(done, n - 1)
    tool = os.path.basename(steps[i][0])
    if tool not in RENDER:                                  # transcribing and checking are not "making the video"
        return None
    render = [k for k, s in enumerate(steps) if os.path.basename(s[0]) in RENDER]
    weight = {k: WEIGHT.get(os.path.basename(steps[k][0]), 1.0) for k in render}
    try:
        began = os.path.getmtime(jobs.CURRENT)              # rewritten when each step starts
    except OSError:
        began = time.time()
    s = jobs.read(STATUS, {}) or {}
    frac = 0.0
    if done < n and s.get("stage") == "rendering" and number(s.get("updated")) >= began - 1:
        frac = max(0.0, min(1.0, number(s.get("percent")) / 100))
    percent = min(99.0, 100 * (sum(weight[k] for k in render if k < done) + frac * weight.get(done, 0)) / sum(weight.values()))
    at = RENDER[tool]
    if done >= n:
        at, percent = 3, 99.0
    elif frac >= 0.995 and tool == "build.py":              # chunks done: now the sound and the join, then the file
        at = 2
        out = jobs.output_of(steps[i])
        path = os.path.join(job.get("cwd", KIT), out) if out else ""
        if i == n - 1 and path and os.path.isfile(path) and os.path.getmtime(path) >= began:
            at = 3
    elif frac >= 0.995 and i == n - 1:
        at = 3
    start = stamp(job.get("created")) if not job.get("resumes") and render[0] == 0 else None
    key = "%s|%s" % (job.get("created"), job.get("resumes"))
    return {"state": "rendering", "id": str(job.get("created")), "video": job.get("video") or "",
            "percent": int(percent), "step": at, "seconds_left": time_left(key, percent, start)}


def finished(videos):
    """The video that was just finished, if any. videos: server.list_videos() with a "path" on each."""
    now = time.time()
    found = None
    last = jobs.read(jobs.LAST)
    if last:
        ended = stamp(last.get("ended"))
        if ended and now - ended < RECENT:
            if not last.get("ok"):
                step = last.get("failed_step") or [""]
                if os.path.basename(step[0]) in RENDER:
                    return {"state": "failed", "id": "failed|" + str(last.get("ended")), "video": last.get("video") or ""}
                return None
            for out in reversed(last.get("outputs") or []):
                want = os.path.realpath(os.path.join(KIT, out))
                found = (next((v for v in videos if os.path.realpath(v["path"]) == want), None)
                         or next((v for v in videos if v["folder"] == "final"
                                  and os.path.basename(v["path"]) == os.path.basename(out)), None))
                if found:
                    break
    if not found:                                           # a render run through render_progress.py, without jobs.py
        s = jobs.read(STATUS, {}) or {}
        up = number(s.get("updated"))
        if s.get("stage") == "done" and now - up < RECENT:
            found = next((v for v in videos if v["key"] == s.get("video") and up - RECENT < v["mtime"] <= up + 5), None)
    if not found:
        return None
    return {"state": "done", "id": "%s|%d" % (os.path.basename(found["path"]), found["mtime"]), "video": found["key"],
            "file": os.path.basename(found["path"]), "folder": found["folder"], "url": found["url"],
            "size": found["size"], "path": found["path"]}


def frame_sources():
    """Complete videos that belong to the render that is running, best first (for the preview picture)."""
    job = live_job()
    if job:
        cwd, done = job.get("cwd", KIT), int(job.get("done", 0))
        unfinished = {os.path.join(cwd, o) for o in map(jobs.output_of, job["steps"][done:]) if o}
        found = list(job.get("sources", []))
        found += [os.path.join(cwd, a) for step in job["steps"] for a in step[1:]]
        return [p for p in found if p not in unfinished]
    for pid in (d for d in os.listdir("/proc") if d.isdigit()):          # a render started without jobs.py
        argv = cmdline(pid)
        if kit_tool(argv, {"render_progress.py"}):
            try:
                cwd = os.readlink("/proc/%s/cwd" % pid)
            except OSError:
                cwd = KIT
            return [os.path.join(cwd, argv[i + 1]) for i, a in enumerate(argv[:-1]) if a == "-i"]
    return []


def current(videos):
    job = live_job()
    if job:
        return from_job(job) or {"state": "idle", "preparing": job.get("video") or ""}
    if any_process({"render_progress.py"}):                 # one render started without jobs.py
        s = jobs.read(STATUS, {}) or {}
        percent = max(0.0, min(99.0, number(s.get("percent"))))
        key = "direct|%s|%s" % (s.get("video"), s.get("started"))
        return {"state": "rendering", "id": key, "video": s.get("video") or "", "percent": int(percent),
                "step": 2, "seconds_left": time_left(key, percent)}
    return finished(videos) or {"state": "idle"}
