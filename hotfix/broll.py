"""The clips and photos the user gives one video to lay over it (b-roll): full screen while their voice goes on.
Files stay where they are on the phone (only read, never copied or changed); the list is work/<video>/broll.json.

  broll.py list   "<video>"                           their clips: id, photo or video, length, and a small picture to Read
  broll.py folder "<video>" "<folder>"                add every video and photo in a phone folder (a name like "Mexico",
                                                      or a path); "folders" lists the folders that have any
  broll.py folders
  broll.py place  "<video>" <clip id> <seconds as the app shows> [--seconds 3] [--from <second of the clip>] [--reply "..."]
                                                      lay that clip over the video there (Undo in the app takes it back)
"""
import json
import os
import subprocess
import sys
import threading
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import pick  # noqa: E402

PHOTO = (".jpg", ".jpeg", ".png", ".webp")
VIDEO = pick.EXT["video"]
MOST = 60                                  # clips per video
_lock = threading.Lock()
_folders = {"at": 0, "list": None}


class No(Exception):
    pass


def kind_of(path):
    ext = os.path.splitext(path)[1].lower()
    return "photo" if ext in PHOTO else "video" if ext in VIDEO else None


def ok_file(path):
    """A real photo or video on the phone's shared storage, not hidden, not inside an app's private folder."""
    if not isinstance(path, str) or any(ord(c) < 32 for c in path):
        return False
    real = os.path.realpath(path)
    if not os.path.isfile(real) or not kind_of(real):
        return False
    folder = os.path.dirname(real)
    if os.path.basename(folder) == "broll":                 # a copy the app made when they picked it (work/<video>/broll/<file>)
        import editor
        work = os.path.dirname(folder)
        try:
            if os.path.realpath(editor.workdir(os.path.basename(work))) == work:
                return True
        except Exception:
            pass
    for base in pick.bases():
        root = os.path.realpath(base)
        if real.startswith(root + os.sep):
            parent = root
            for part in real[len(root) + 1:].split(os.sep):
                if pick.skipped(part, parent):
                    return False
                parent = os.path.join(parent, part)
            return True
    return False


def listfile(work):
    return os.path.join(work, "broll.json")


def read(work):
    try:
        with open(listfile(work), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("files"), list) else {"files": []}
    except (OSError, ValueError):
        return {"files": []}


def write(work, d):
    tmp = listfile(work) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    os.replace(tmp, listfile(work))


def look(path):
    """{"length", "thumb"} for a clip or photo, made once (the same small pictures the Pick screen uses)."""
    if kind_of(path) == "video":
        return pick.look(path, "video")
    known = pick.cached(path)
    if known:
        return known
    name = pick.key(path)
    os.makedirs(pick.CACHE, exist_ok=True)
    out, info = os.path.join(pick.CACHE, name + ".jpg"), {"length": None, "thumb": None, "start": None}
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-threads", "1", "-i", path, "-frames:v", "1",
                        "-vf", "scale=240:-2", "-q:v", "6", out], capture_output=True, timeout=25)
        if os.path.getsize(out):
            info["thumb"] = "/data/_thumbs/%s.jpg" % name
            with open(os.path.join(pick.CACHE, name + ".json"), "w", encoding="utf-8") as f:
                json.dump(info, f)
    except (OSError, subprocess.TimeoutExpired):
        pass
    return info


_aspect = {}


def aspect(path):
    """Width / height as it shows (turned the right way), from its small picture. 0.5625 when unknown."""
    if path in _aspect:
        return _aspect[path]
    ar = 0.5625
    try:
        from PIL import Image
        t = (look(path) or {}).get("thumb")
        if t:
            with Image.open(os.path.join(HERE, t.lstrip("/"))) as im:
                ar = round(im.width / max(1, im.height), 4)
    except Exception:
        pass
    _aspect[path] = ar
    return ar


def add(work, paths):
    """Add these files (already on the phone). Returns how many are new."""
    paths = [os.path.realpath(p) for p in paths if ok_file(p)]
    if not paths:
        raise No("no photo or video there")
    with _lock:
        d = read(work)
        have = {f["path"] for f in d["files"]}
        n = max([int(f["id"][1:]) for f in d["files"] if str(f.get("id", "")).startswith("b")] + [0])
        new = 0
        for p in paths:
            if p in have or len(d["files"]) >= MOST:
                continue
            n += 1
            d["files"].append({"id": "b%d" % n, "path": p, "kind": kind_of(p), "name": os.path.basename(p),
                               "folder": os.path.basename(os.path.dirname(p)), "added": time.time()})
            have.add(p)
            new += 1
        write(work, d)
    return new


def unplaced(work):
    """Ids of the clips they gave this video that are not on it yet."""
    try:
        with open(os.path.join(work, "gags.json"), encoding="utf-8") as f:
            used = {g.get("clip") for g in json.load(f) if isinstance(g, dict)}
    except (OSError, ValueError):
        used = set()
    return [f["id"] for f in read(work)["files"] if f["id"] not in used and os.path.isfile(f["path"])]


def remove(work, ident):
    with _lock:
        d = read(work)
        d["files"] = [f for f in d["files"] if f["id"] != ident]
        write(work, d)


def shown(work):
    """The list with small pictures, for the app and for the AI."""
    out = []
    for f in read(work)["files"]:
        if not os.path.isfile(f["path"]):
            continue
        out.append(dict(f, **look(f["path"])))
    return out


def folders(fresh=False):
    """Phone folders that hold photos or videos: [{"path", "name", "videos", "photos"}], most files first. Kept 60 s."""
    if _folders["list"] is not None and not fresh and time.time() - _folders["at"] < 60:
        return _folders["list"]
    out = []
    for base in pick.bases():
        for dp, dirs, names in os.walk(base):
            dirs[:] = [x for x in dirs if not pick.skipped(x, dp)]
            if dp[len(base):].count(os.sep) > 5:
                dirs[:] = []
            v = sum(1 for x in names if kind_of(x) == "video" and not x.startswith("."))
            p = sum(1 for x in names if kind_of(x) == "photo" and not x.startswith("."))
            if v or p:
                out.append({"path": dp, "name": os.path.relpath(dp, base) if dp != base else os.path.basename(base), "videos": v, "photos": p})
    out.sort(key=lambda x: -(x["videos"] + x["photos"]))
    _folders.update(at=time.time(), list=out)
    return out


_media = {"at": 0, "list": None}


def media(fresh=False):
    """Every photo and video on the phone, newest first: {"videos": [...], "photos": [...]} of {"path", "date"}. Kept 30 s."""
    if _media["list"] is not None and not fresh and time.time() - _media["at"] < 30:
        return _media["list"]
    out = {"videos": [], "photos": []}
    seen = set()
    for base in pick.bases():
        for dp, dirs, names in os.walk(base):
            dirs[:] = [x for x in dirs if not pick.skipped(x, dp)]
            if dp[len(base):].count(os.sep) > 6:
                dirs[:] = []
            for n in names:
                k = kind_of(n)
                if not k or n.startswith("."):
                    continue
                p = os.path.join(dp, n)
                r = os.path.realpath(p)
                if r in seen:
                    continue
                seen.add(r)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if st.st_size < 2048:
                    continue
                out[k + "s"].append({"path": p, "date": st.st_mtime})
    for k in out:
        out[k].sort(key=lambda x: -x["date"])
        out[k] = out[k][:800]
    _media.update(at=time.time(), list=out)
    return out


def overlay(work, paths, t_final):
    """CapCut-style "Add overlay": each picked file goes over the video at the line, one after another, a little smaller than
    the screen so its outline shows. Returns what to highlight (the last one)."""
    if not add(work, paths) and not paths:
        raise No("nothing picked")
    files = {os.path.realpath(f["path"]): f for f in read(work)["files"]}
    mark, at = None, float(t_final)
    for p in paths:
        f = files.get(os.path.realpath(p))
        if not f:
            continue
        info = look(f["path"])
        secs = 3.0 if f["kind"] == "photo" else min(30.0, info.get("length") or 3.0)
        mark = place(work, f["id"], at, secs, 0.0, box=(0.5, 0.5, 0.8))
        at = mark["end"]
    if not mark:
        raise No("no photo or video there")
    return mark


def add_folder(work, folder):
    """Every photo and video directly in that folder (a path, or a folder name the user said)."""
    path = folder if os.path.isdir(folder) else None
    if not path:
        want = folder.strip().lower().rstrip("/")
        hits = [f for f in folders() if os.path.basename(f["path"]).lower() == want or f["name"].lower() == want]
        if not hits:
            hits = [f for f in folders() if want and want in f["name"].lower()]
        if len(hits) > 1 and len({h["path"] for h in hits}) > 1 and not any(h["name"].lower() == want for h in hits):
            raise No("more than one folder fits: %s" % ", ".join(h["name"] for h in hits[:5]))
        if not hits:
            raise No("there is no folder called %s with photos or videos" % folder)
        path = hits[0]["path"]
    names = sorted(os.listdir(path))
    files = [os.path.join(path, x) for x in names if kind_of(x) and not x.startswith(".")]
    return add(work, files), os.path.basename(path)


def upload_name(work, name, ctype):
    """Where a picked file is kept: work/<video>/broll/<safe name with the right ending>."""
    import re
    base = re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(str(name)))[:60] or "clip"
    if not kind_of(base):
        ext = ".jpg" if "jpeg" in ctype or "jpg" in ctype else ".png" if "png" in ctype else ".webp" if "webp" in ctype \
            else ".mov" if "quicktime" in ctype else ".webm" if "webm" in ctype else ".mp4" if "video" in ctype else ".jpg"
        base += ext
    folder = os.path.join(work, "broll")
    os.makedirs(folder, exist_ok=True)
    stem, ext = os.path.splitext(base)
    dest, k = os.path.join(folder, base), 1
    while os.path.exists(dest):
        k += 1
        dest = os.path.join(folder, "%s-%d%s" % (stem, k, ext))
    return dest


def find(name, size, date):
    """Android's picker gives the page a file's name and size, not where it is: find that photo or video on the phone."""
    name = os.path.basename(str(name))
    if not isinstance(size, int) or size <= 0:             # the gallery often gives a name with no ending (1000028707): size and date decide
        return None
    best, score = None, None
    for base in pick.bases():
        for dp, dirs, names in os.walk(base):
            dirs[:] = [d for d in dirs if not pick.skipped(d, dp)]
            for n in names:
                if not kind_of(n):
                    continue
                p = os.path.join(dp, n)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                if st.st_size != size:
                    continue
                s = (n != name and os.path.splitext(n)[0] != name, abs(st.st_mtime - date) if isinstance(date, (int, float)) else 0)
                if score is None or s < score:
                    best, score = p, s
    return best


def api(body):
    """The app's Clips sheet: {"video", "op": "list"|"add"|"picked"|"folder"|"remove"|"folders", ...}."""
    import editor
    op, video = body.get("op"), str(body.get("video") or "")
    if op == "infolder":                                 # one folder's photos and videos, newest first
        path = str(body.get("folder") or "")
        if not any(f["path"] == path for f in folders()):
            return {"ok": False, "why": "missing"}
        got = []
        for n in os.listdir(path):
            p = os.path.join(path, n)
            if kind_of(n) and not n.startswith(".") and ok_file(p):
                try:
                    got.append((os.stat(p).st_mtime, p))
                except OSError:
                    pass
        return {"ok": True, "items": [{"path": p} for _, p in sorted(got, reverse=True)[:800]]}
    if op == "media":                                    # the picker's grid
        m = media(bool(body.get("fresh")))
        kind = "photos" if body.get("kind") == "photos" else "videos"
        return {"ok": True, "items": [{"path": x["path"]} for x in m[kind]]}
    if op == "folders":
        out = []
        for f in folders()[:80]:
            first = next((os.path.join(f["path"], n) for n in sorted(os.listdir(f["path"]), reverse=True) if kind_of(n) and not n.startswith(".")), None)
            out.append({"path": f["path"], "name": f["name"], "videos": f["videos"], "photos": f["photos"], "cover": first})
        return {"ok": True, "folders": out}
    work = editor.workdir(video) if video else None
    if not work or not os.path.isdir(work):
        return {"ok": False, "why": "missing"}
    try:
        if op == "picked":                               # chosen in Android's own picker: [{"name", "size", "date"}]
            found = [find(x.get("name"), x.get("size"), x.get("date")) for x in (body.get("files") or [])[:MOST] if isinstance(x, dict)]
            found = [p for p in found if p]
            if not found:
                return {"ok": False, "why": "not_here"}
            add(work, found)
        elif op == "folder":
            add_folder(work, str(body.get("folder") or ""))
        elif op == "overlay":
            paths = [p for p in (body.get("paths") or [])[:20] if isinstance(p, str) and ok_file(p)]
            if not paths:
                return {"ok": False, "why": "nothing picked"}
            import editor as _e
            import livejob
            if livejob.live_job():
                return {"ok": False, "why": "rendering"}
            mark = overlay(work, paths, float(body.get("at") or 0.0))
            return {"ok": True, "mark": mark}
        elif op == "remove":
            remove(work, str(body.get("id") or ""))
        elif op != "list":
            return {"ok": False, "why": "missing"}
    except No as e:
        return {"ok": False, "why": str(e)}
    return {"ok": True, "files": [{k: f.get(k) for k in ("id", "kind", "name", "folder", "length", "thumb")} for f in shown(work)]}


def place(work, ident, t_final, secs=3.0, src=0.0, box=None):
    """Lay clip <ident> over the video at that time of the timeline: full screen, muted, their voice goes on."""
    import item
    f = next((x for x in read(work)["files"] if x["id"] == ident), None)
    if not f or not os.path.isfile(f["path"]):
        raise No("there is no clip %s (broll.py list shows them)" % ident)
    info = look(f["path"])
    before = item.look(work)
    if not before:
        raise No("no video yet")
    t_final = max(0.0, min(float(t_final), before["length"] - 0.5))
    secs = min(max(float(secs), 0.5), 30.0, max(0.5, before["length"] - t_final))
    if f["kind"] == "video" and info.get("length"):
        src = min(max(0.0, float(src)), max(0.0, info["length"] - 0.5))
        secs = min(secs, max(0.5, info["length"] - src))
    at = item.base_time(work, t_final)
    path = item.HAND.files(work)["gags"]
    made = []

    def put():
        data = item.HAND.read(path) or []
        if not isinstance(data, list):
            raise item.No("this video's effects file is not a list")
        g = {"type": "broll", "file": f["path"], "at": at, "dur": round(secs, 3), "clip": ident}
        if f["kind"] == "video":
            g["src"] = round(src, 3)
        if box:
            g["bx"], g["by"], g["bs"] = box
        data.append(g)
        made.append(len(data) - 1)
        item.save(path, data)

    item.HAND.record(work, put)
    ref = "gags:%d:%.3f" % (made[0], at)
    now = item.find(item.look(work) or {}, ref)
    if not now:
        raise No("it could not be shown")
    return dict(now, removed=False, was=[now["start"], now["end"]])


def cards(work, ids, t_final, secs=4.0):
    """Pictures from this video's clips as floating cards around the speaker, popping in one after another (engine.js cards)."""
    import item
    files = []
    for ident in ids:
        f = next((x for x in read(work)["files"] if x["id"] == ident), None)
        if not f or not os.path.isfile(f["path"]):
            raise No("there is no clip %s (broll.py list shows them)" % ident)
        if f["kind"] != "photo":
            raise No("cards need pictures, and %s is a video" % ident)
        files.append(f["path"])
    if not 2 <= len(files) <= 6:
        raise No("cards need 2 to 6 pictures")
    before = item.look(work)
    if not before:
        raise No("no video yet")
    t_final = max(0.0, min(float(t_final), before["length"] - 1.0))
    secs = min(max(float(secs), 2.0), 8.0, max(1.0, before["length"] - t_final))
    at = item.base_time(work, t_final)
    path = item.HAND.files(work)["gags"]
    made = []

    def put():
        data = item.HAND.read(path) or []
        if not isinstance(data, list):
            raise item.No("this video's effects file is not a list")
        data.append({"type": "cards", "files": files, "at": at, "dur": round(secs, 3)})
        made.append(len(data) - 1)
        item.save(path, data)

    item.HAND.record(work, put)
    now = item.find(item.look(work) or {}, "gags:%d:%.3f" % (made[0], at))
    if not now:
        raise No("it could not be shown")
    return dict(now, removed=False, was=[now["start"], now["end"]])


def main(argv):
    reply = None
    if "--reply" in argv:
        i = argv.index("--reply")
        reply, argv = " ".join(argv[i + 1:i + 2]), argv[:i] + argv[i + 2:]
    if argv[:1] == ["folders"]:
        for f in folders(True)[:40]:
            print("%s  (%d videos, %d photos)" % (f["name"], f["videos"], f["photos"]))
        return 0
    if len(argv) < 2 or argv[0] not in ("list", "folder", "place", "cards"):
        print(__doc__)
        return 2
    import server
    video = argv[1]
    work = server.editor.workdir(video) if server.SAFE_NAME.match(video) else None
    try:
        if work and not os.path.isdir(work) and argv[0] == "folder":      # asked before the video is in the app: keep the list ready
            os.makedirs(work, exist_ok=True)
        if not work or not os.path.isdir(work):
            raise No("there is no video with that name")
        if argv[0] == "list":
            files = shown(work)
            if not files:
                print("No clips yet. They add them with the Clips button, or name a phone folder (broll.py folder).")
            for f in files:
                print("%s  %s  %s  %s/%s  picture: %s" % (f["id"], f["kind"], "%.1fs" % f["length"] if f.get("length") else "-",
                                                         f["folder"], f["name"], os.path.join(HERE, f["thumb"].lstrip("/")) if f.get("thumb") else "none"))
            print("Read the pictures, then place each clip where they talk about what it shows (2-4 s each, not over the hook).")
            return 0
        if argv[0] == "folder":
            if len(argv) != 3:
                raise No("say which folder")
            n, name = add_folder(work, argv[2])
            print("DONE: %d new clips from %s. Now: broll.py list" % (n, name))
            return 0
        if argv[0] == "cards":
            if len(argv) < 5:
                raise No("cards needs the time and 2 to 6 picture ids")
            rest = argv[3:]
            secs = 4.0
            if "--seconds" in rest:
                i = rest.index("--seconds")
                secs, rest = float(rest[i + 1]), rest[:i] + rest[i + 2:]
            if server.livejob.live_job():
                raise No("the video is being made right now")
            mark = cards(work, rest[1:], float(rest[0]), secs)
            import item
            item.HAND.tag(work, "laid picture cards over the video at %d:%02d" % (mark["start"] // 60, mark["start"] % 60))
            server.plan_hand_cuts(video, work)
            import askchat
            askchat.set_mark(video, mark)
            print("Done: %d picture cards float over the video at %d:%02d." % (len(rest) - 1, mark["start"] // 60, mark["start"] % 60))
            if reply:
                import talk
                if not talk.main(["reply", video, reply]):
                    print("Your answer is in the app. END YOUR TURN now: no other command, no summary.")
            return 0
        if len(argv) < 4:
            raise No("place needs the clip id and the time")
        secs, src = 3.0, 0.0
        rest = argv[4:]
        if "--seconds" in rest:
            secs = float(rest[rest.index("--seconds") + 1])
        if "--from" in rest:
            src = float(rest[rest.index("--from") + 1])
        if server.livejob.live_job():
            raise No("the video is being made right now")
        mark = place(work, argv[2], float(argv[3]), secs, src)
        import item
        item.HAND.tag(work, "laid clip %s over the video at %d:%02d" % (argv[2], mark["start"] // 60, mark["start"] % 60))
        server.plan_hand_cuts(video, work)
        import askchat
        askchat.set_mark(video, mark)
    except (No, ValueError, OSError, KeyError, TypeError, IndexError) as e:
        print("NOT DONE: %s" % e)
        return 1
    except Exception as e:                                 # item.No and the like
        print("NOT DONE: %s" % e)
        return 1
    answer = "Done: clip %s is over the video at %d:%02d." % (argv[2], mark["start"] // 60, mark["start"] % 60)
    print(answer + " Place the next one, or answer and end your turn.")
    if reply:
        import talk
        if not talk.main(["reply", video, reply]):
            print("Your answer is in the app. END YOUR TURN now: no other command, no summary.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
