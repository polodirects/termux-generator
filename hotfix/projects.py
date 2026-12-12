"""The Projects screen: one entry per video, from the editor's jobs and from the media folder's finals. Read only.

  working  a job for this video is running right now
  needs    it waits for the user: a plan to approve or a question, a note reading to confirm, a new render they have
           not said they are happy with, or a job that was interrupted (it continues when the app opens)
  done     its final video is in <media folder>/finals
"""
import os
import re
import shutil
import time

import livejob
import manual
import talk
from livejob import jobs

HERE = os.path.dirname(os.path.abspath(__file__))
VIDEO = (".mp4", ".mov", ".m4v", ".3gp", ".mkv", ".webm")


def mtime(path):
    try:
        return os.path.getmtime(path)
    except OSError:
        return 0


def listing(videos):
    """videos: server.list_videos() with a "path" on each. Returns the projects, newest activity first."""
    found = {}

    def entry(name):
        return found.setdefault(name, {"video": name, "final": None, "render": None, "why": [], "working": None, "date": 0})

    made = jobs.read(jobs.MADE, {}) or {}
    for v in videos:                                        # newest first already
        kit_render = v["folder"] == "movies" and made.get(os.path.realpath(v["path"]), {}).get("done")
        if v["folder"] == "final" or kit_render:
            e = entry(v["key"])
            slot = "final" if v["folder"] == "final" else "render"
            if not e[slot] or v["mtime"] > e[slot]["mtime"]:
                e[slot] = v

    def waits(name, why, since=None):
        """since: when the question was put. A video rendered or finished after it has answered it."""
        e = entry(name)
        latest = max((e[s]["mtime"] for s in ("final", "render") if e[s]), default=0)
        if since is None or since >= latest - 1:
            e["why"].append(why)
            e["date"] = max(e["date"], since or 0)

    plan = jobs.read(os.path.join(HERE, "plan.json"), {}) or {}
    if plan.get("video") and plan.get("waiting"):
        waits(str(plan["video"]), "plan", mtime(os.path.join(HERE, "plan.json")))
    for a in talk.read()["asks"]:
        if a["answer"] is None:
            waits(a["video"], "question")
    status = livejob.status()
    if status.get("stage") == "plan ready" and status.get("video"):
        waits(str(status["video"]), "plan", livejob.number(status.get("updated")))
    for n in jobs.read(os.path.join(HERE, "notes.json"), []) or []:
        reading = n.get("reading")
        if n.get("status") == "open" and isinstance(reading, dict) and reading.get("ok") is None and n.get("video"):
            waits(str(n["video"]), "note")
    happy = jobs.read(os.path.join(HERE, "data", "happy.json"), {}) or {}
    for name, e in list(found.items()):
        if e["render"] and happy.get(name) != e["render"]["file"] and (not e["final"] or e["render"]["mtime"] > e["final"]["mtime"] + 1):
            e["why"].append("approve")

    job = jobs.read(jobs.CURRENT)
    live = livejob.live_job()
    now = livejob.current(videos)
    if live and live.get("video"):
        e = entry(live["video"])
        e["working"] = {"percent": now.get("percent") if now.get("state") == "rendering" else None}
        e["input"] = next((p for p in livejob.frame_sources() if p.lower().endswith(VIDEO) and os.path.isfile(p)), None)
        e["date"] = max(e["date"], mtime(jobs.CURRENT))
    elif job and job.get("video"):
        waits(job["video"], "interrupted", mtime(jobs.CURRENT))
    elif now.get("state") == "rendering" and now.get("video"):          # a render started without jobs.py
        entry(now["video"])["working"] = {"percent": now.get("percent")}

    mine = {n: m for n, _, m in manual.projects() if m.get("state") == "ready"}
    for name, m in mine.items():
        e = entry(name)
        e["date"] = max(e["date"], mtime(os.path.join(jobs.WORK, name, "hand.json")), m.get("created", 0))
        e.setdefault("input", m.get("source"))

    begun = set()                                            # an AI edit with a cut but no video made yet (or an export stopped):
    try:                                                     # it stays on the list, so they can open it again
        names = os.listdir(jobs.WORK)
    except OSError:
        names = []
    for name in names:
        work = os.path.join(jobs.WORK, name)
        if name in mine or not os.path.isfile(os.path.join(work, "keep.json")):
            continue
        e = entry(name)
        e["date"] = max([e["date"]] + [mtime(os.path.join(work, f)) for f in ("keep.json", "hand.json", "gags.json", "history.md")])
        e.setdefault("input", source_of(name))
        begun.add(name)

    out = []
    for name, e in found.items():
        liked = bool(e["render"]) and happy.get(name) == e["render"]["file"]     # accepted; it moves to finals next
        tag = "working" if e["working"] else "needs" if e["why"] else "done" if e["final"] or liked else None
        if name in mine and not e["working"] and not (set(e["why"]) - {"approve"}):
            tag = "editing"                                  # theirs to edit: nothing waits on them
        elif name in begun and not tag:
            tag = "editing"
        if not tag:
            continue
        shown = e["render"] if tag == "needs" and e["render"] and "approve" in e["why"] else e["final"] or e["render"]
        if tag == "done":
            shown = e["final"] or e["render"]
        out.append({"video": name, "mode": manual.mode(name), "tag": tag, "why": sorted(set(e["why"])),
                    "percent": e["working"]["percent"] if e["working"] else None,
                    "date": max(e["date"], shown["mtime"] if shown else 0), "url": shown["url"] if shown else None,
                    "path": shown["path"] if shown else source_of(name) or e.get("input")})
    gone = jobs.read(DELETED, {}) or {}                  # deleted by the user; it shows again only if a newer video of that name appears
    out = [p for p in out if not (p["video"] in gone and p["date"] <= gone[p["video"]] + 2)]
    out.sort(key=lambda p: (p["date"], p["video"]), reverse=True)
    return out


DELETED = os.path.join(HERE, "data", "deleted.json")


def inside(path, base):
    path, base = os.path.realpath(path), os.path.realpath(base)
    return path.startswith(base + os.sep)


def delete(name, videos):
    """The user's own tap: removes one project, which is the videos the editor made for it (finals and renders in the kit's ledger), its
    work folder and its saved notes. NEVER the user's own recordings. Returns {"ok": ...}."""
    if not re.fullmatch(r"[\w\-. ]{1,80}", str(name)) or str(name).strip(".") == "":
        return {"ok": False, "why": "bad"}
    live = livejob.live_job()
    if live and live.get("video") == name:
        return {"ok": False, "why": "busy"}                  # it is rendering right now
    made = jobs.read(jobs.MADE, {}) or {}
    freed = 0
    for v in videos:
        if v["key"] != name or os.path.islink(v["path"]):
            continue
        real = os.path.realpath(v["path"])
        if v["folder"] == "movies" and not made.get(real, {}).get("done"):
            continue                                         # not made by the editor: not ours to delete
        try:
            freed += os.path.getsize(real)
            os.remove(real)
        except OSError:
            pass
    for folder in (os.path.join(jobs.WORK, name), os.path.join(HERE, "data", name)):
        if os.path.isdir(folder) and not os.path.islink(folder) and inside(folder, os.path.dirname(folder)):
            for dp, _, fn in os.walk(folder):
                freed += sum(os.path.getsize(os.path.join(dp, f)) for f in fn if os.path.isfile(os.path.join(dp, f)))
            shutil.rmtree(folder, ignore_errors=True)
    gone = jobs.read(DELETED, {}) or {}
    gone[name] = time.time()
    jobs.write(DELETED, gone)
    return {"ok": True, "freed_mb": round(freed / 1048576)}


def source_of(name):
    """A recording this video is being made from (for its picture before there is a render)."""
    paths = list((jobs.read(os.path.join(jobs.DIR, "sources.json"), {}) or {}).get(name, []))
    job = jobs.read(jobs.CURRENT) or {}
    if job.get("video") == name:
        paths += job.get("sources", [])
    return next((p for p in paths if p.lower().endswith(VIDEO) and os.path.isfile(p)), None)
