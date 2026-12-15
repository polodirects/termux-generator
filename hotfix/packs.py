"""Style packs: one folder each in config.json "folder.style_packs", on the phone's storage and outside the kit's own
files. The pack decides the style; the kit decides how things work. Nothing in a pack is ever run.

  <packs>/<name>/pack.json    {"pack": 1, "description": "", "formats": [{"id", "name", "length", "aspect", "captions",
                              "pacing"}], "sources": {"sounds": [], "memes": [], "broll": []}}   (sources only, no media)
  <packs>/<name>/style.json   style settings laid over the kit's style.json while one of this pack's videos is made
  <packs>/<name>/*.md         notes and how-to, read by the AI before it plans

The folder's name is the pack's name. The kit ships one pack, in starter-pack/; it is copied out when there is none.
review/data/style_packs.json remembers the last choice and the pack of each video.
"""
import io
import json
import os
import re
import shutil
import tempfile
import threading
import zipfile

import config

KIT = os.path.dirname(os.path.abspath(__file__))
STARTER = os.path.join(KIT, "starter-pack")
STARTER_NAME = "Starter template"
CHOICES = os.path.join(KIT, "review", "data", "style_packs.json")
ALLOWED = (".json", ".md", ".txt")                   # words and settings only: a pack never carries media or programs
MOST_BYTES, MOST_FILES = 3_000_000, 100
MARK = "@personal-pack" + "-do-not-share"          # written in a private pack's files; the build check looks for it
WARNING_FILE = "PERSONAL PACK - read first.txt"
NAME = re.compile(r"[^\W_](?:[\w \-()]{0,38}[\w\-()])?")
KIT_OWNS = ("language", "setup_answered", "video_kinds", "my_words", "clip_captions",   # style.json parts no pack changes
            "font", "encode")                                          # add_captions is the pack's call; the app's Captions switch is the default when the pack says nothing
LOCK = threading.RLock()


class Problem(Exception):
    """why: name (not usable), taken, gone, bad_zip, too_big, private (export needs the user's yes), failed"""
    def __init__(self, why):
        super().__init__(why)
        self.why = why


def folder():
    return config.STYLES


def valid(name):
    return isinstance(name, str) and bool(NAME.fullmatch(name))


def path_of(name):
    return os.path.join(folder(), name)


def exists(name):
    return (valid(name) and not os.path.islink(path_of(name))
            and os.path.isfile(os.path.join(path_of(name), "pack.json")))


def names():
    try:
        found = [n for n in os.listdir(folder()) if exists(n)]
    except OSError:
        return []
    return sorted(found, key=str.lower)


def files_of(base):
    """(relative path, full path) of every file that belongs to a pack: allowed types, no links, nothing hidden."""
    for root, dirs, found in os.walk(base):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".") and not os.path.islink(os.path.join(root, d)))
        for f in sorted(found):
            p = os.path.join(root, f)
            if not f.startswith(".") and f.lower().endswith(ALLOWED) and not os.path.islink(p):
                yield os.path.relpath(p, base), p


def ensure():
    """There is always at least one pack: with none, the kit's Starter is copied out. Nothing is ever overwritten."""
    with LOCK:
        os.makedirs(folder(), exist_ok=True)
        if names():
            return
        for rel, p in files_of(STARTER):
            dst = os.path.join(path_of(STARTER_NAME), rel)
            if not os.path.exists(dst):
                os.makedirs(os.path.dirname(dst), exist_ok=True)
                shutil.copyfile(p, dst)


def read_json(path, default):
    try:
        if os.path.getsize(path) > MOST_BYTES:
            return default
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError, RecursionError):
        return default
    return got if isinstance(got, type(default)) else default


def private(name):
    """A personal pack: "private": true in pack.json, or its mark in any file. A pack.json that cannot be read counts
    as personal, to be safe."""
    data = read_json(os.path.join(path_of(name), "pack.json"), {})
    if not data or data.get("private"):
        return True
    for _, p in files_of(path_of(name)):
        try:
            with open(p, "rb") as f:
                if MARK.encode() in f.read(MOST_BYTES):
                    return True
        except OSError:
            return True
    return False


def read(name):
    data = read_json(os.path.join(path_of(name), "pack.json"), {})
    formats = []
    for f in data.get("formats") if isinstance(data.get("formats"), list) else []:
        if isinstance(f, dict) and isinstance(f.get("id"), str) and isinstance(f.get("name"), str):
            formats.append({"id": f["id"][:60], "name": " ".join(f["name"].split())[:60]})
    return {"name": name, "description": str(data.get("description") or "")[:300], "formats": formats, "broken": not data,
            "private": private(name)}


def choices():
    got = read_json(CHOICES, {})
    for key, kind in (("pack", str), ("formats", dict), ("videos", dict)):
        if not isinstance(got.get(key), kind):
            got[key] = kind()
    return got


def save_choices(data):
    os.makedirs(os.path.dirname(CHOICES), exist_ok=True)
    with open(CHOICES + ".part", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(CHOICES + ".part", CHOICES)


def current(data=None):
    """The last used pack, or the Starter, or the first one."""
    data, all_ = data or choices(), names()
    return next((n for n in (data["pack"], STARTER_NAME) if n in all_), all_[0] if all_ else "")


def listing():
    ensure()
    data = choices()
    packs = [read(n) for n in names()]
    for p in packs:
        ids = [f["id"] for f in p["formats"]]
        last = data["formats"].get(p["name"])
        p["format"] = last if last in ids else (ids[0] if ids else "")
    return {"packs": packs, "current": current(data), "folder": folder()}


def choose(name=None, format_id=None):
    """Make a pack (and a format) the last used one. Returns (pack name, format name or "")."""
    with LOCK:
        ensure()
        data = choices()
        name = name or current(data)
        if not exists(name):
            raise Problem("gone")
        formats = read(name)["formats"]
        wanted = format_id or data["formats"].get(name)
        picked = next((f for f in formats if f["id"] == wanted), formats[0] if formats else None)
        data["pack"] = name
        if picked:
            data["formats"][name] = picked["id"]
        save_choices(data)
        return name, picked["name"] if picked else ""


def remember(video, name, format_name, ask):
    with LOCK:
        data = choices()
        data["videos"][video] = {"pack": name, "folder": path_of(name), "format": format_name, "ask": ask}
        save_choices(data)


def free_name(wanted):
    if not os.path.lexists(path_of(wanted)):
        return wanted
    for i in range(2, 1000):
        tail = " %d" % i
        name = wanted[:40 - len(tail)].rstrip() + tail
        if not os.path.lexists(path_of(name)):
            return name
    raise Problem("taken")


def rename(name, new):
    new = " ".join(str(new or "").split())
    with LOCK:
        if not exists(name):
            raise Problem("gone")
        if not valid(new):
            raise Problem("name")
        if new == name:
            return name
        if new.lower() == name.lower():                      # phone storage ignores capitals: go through a third name
            middle = path_of(".renaming-" + name)
            os.rename(path_of(name), middle)
            os.rename(middle, path_of(new))
        elif any(n.lower() == new.lower() for n in os.listdir(folder())):
            raise Problem("taken")
        else:
            os.rename(path_of(name), path_of(new))
        data = choices()
        if data["pack"] == name:
            data["pack"] = new
        if name in data["formats"]:
            data["formats"][new] = data["formats"].pop(name)
        for v in data["videos"].values():
            if v.get("pack") == name:
                v.update(pack=new, folder=path_of(new))
        save_choices(data)
        return new


def put(files, wanted):
    """Write a new pack from (relative path, bytes): complete or not at all."""
    name = free_name(wanted)
    temp = tempfile.mkdtemp(prefix=".new-", dir=folder())
    try:
        for rel, raw in files:
            dst = os.path.join(temp, rel)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, "wb") as f:
                f.write(raw)
        os.rename(temp, path_of(name))
    finally:
        shutil.rmtree(temp, ignore_errors=True)              # only still there when something failed
    return name


def contents(name):
    out = []
    for rel, p in files_of(path_of(name)):
        with open(p, "rb") as f:
            out.append((rel, f.read(MOST_BYTES + 1)))
        if len(out) > MOST_FILES or sum(len(r) for _, r in out) > MOST_BYTES:
            raise Problem("too_big")
    return out


def duplicate(name):
    with LOCK:
        if not exists(name):
            raise Problem("gone")
        new = put(contents(name), name[:35].rstrip() + " copy")
        fonts = os.path.join(path_of(name), "fonts")        # the user's own copy keeps its fonts; a zip never has them
        if os.path.isdir(fonts) and not os.path.islink(fonts):
            os.makedirs(os.path.join(path_of(new), "fonts"), exist_ok=True)
            for f in os.listdir(fonts):
                p = os.path.join(fonts, f)
                if f.lower().endswith((".ttf", ".otf")) and os.path.isfile(p) and not os.path.islink(p):
                    shutil.copyfile(p, os.path.join(path_of(new), "fonts", f))
        return new


def export(name, yes_personal=False):
    """One zip in Downloads; an older one is never overwritten. Returns its path. A personal pack is only exported
    after the user has read the warning and said yes (yes_personal)."""
    with LOCK:
        if not exists(name):
            raise Problem("gone")
        personal = private(name)
        if personal and yes_personal is not True:
            raise Problem("private")
        files = [(r, raw) for r, raw in contents(name) if r not in (WARNING_FILE, "LEARNED.md")]   # notes quote what was said
        if personal:
            files.insert(0, (WARNING_FILE, ("This is a PERSONAL style pack: someone's own rules, notes and folder places.\n"
                                            "Do not pass it on without its owner's yes.\n%s\n" % MARK).encode()))
        os.makedirs(config.DOWNLOADS, exist_ok=True)
        for i in range(1, 1000):
            out = os.path.join(config.DOWNLOADS, "%s style pack%s.zip" % (name, "" if i == 1 else " %d" % i))
            if not os.path.lexists(out):
                break
        else:
            raise Problem("failed")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for rel, raw in files:
                z.writestr("%s/%s" % (name, rel.replace(os.sep, "/")), raw)
        with open(out, "xb") as f:
            f.write(buf.getvalue())
        return out


def import_zip(raw, filename=""):
    """A pack from a zip: pack.json at the top or inside one folder. Only words and settings are taken out; anything
    else is left in the zip. Returns (the new pack's name, how many files were left out)."""
    if len(raw) > MOST_BYTES:
        raise Problem("too_big")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            entries = [e for e in z.infolist() if not e.is_dir()]
            if len(entries) > MOST_FILES * 3:
                raise Problem("too_big")
            tops = sorted((e.filename for e in entries if e.filename.split("/")[-1] == "pack.json" and e.filename.count("/") <= 1),
                          key=lambda n: n.count("/"))
            if not tops:
                raise Problem("bad_zip")
            top = tops[0][:-len("pack.json")]
            files, left, size = [], 0, 0
            for e in entries:
                rel = e.filename[len(top):] if e.filename.startswith(top) else ""
                parts = rel.split("/")
                if (not rel or len(parts) > 3 or any(not p or p.startswith(".") or "\\" in p or "\0" in p or len(p) > 80 for p in parts)
                        or not rel.lower().endswith(ALLOWED)):
                    left += 1
                    continue
                with z.open(e) as f:
                    data = f.read(MOST_BYTES + 1)             # the real size, whatever the zip claims
                size += len(data)
                if size > MOST_BYTES or len(files) >= MOST_FILES:
                    raise Problem("too_big")
                files.append((rel, data))
    except Problem:
        raise
    except Exception:                                        # damaged, password protected, an unknown packing method
        raise Problem("bad_zip")
    try:
        if not isinstance(json.loads(dict(files)["pack.json"].decode("utf-8")), dict):
            raise ValueError
    except (KeyError, ValueError, RecursionError):
        raise Problem("bad_zip")
    wanted = top.rstrip("/") or re.sub(r"( style pack( \d+)?)?\.zip$", "", os.path.basename(str(filename)), flags=re.I)
    wanted = " ".join(re.sub(r"[^\w \-()]", " ", wanted).split())[:40].strip(" _")
    with LOCK:
        ensure()
        try:
            return put(files, wanted if valid(wanted) else "Imported"), left
        except OSError:
            raise Problem("failed")


IMPORT_PLACES = ("PocketEditor/import", "Download", "Documents", "")      # under the phone's storage; "" = the storage itself
HINTS = ("import", "style", "pack")                                   # a folder with one of these in its name is offered


def folder_candidates():
    """Folders on the phone the user can import as a pack: [{"path", "name", "n"}]. Only offered, never read, until they tap one."""
    root = os.path.realpath(config.STORAGE)
    found, seen = [], set()
    def count(base):
        return sum(1 for _ in files_of(base))
    for place in IMPORT_PLACES:
        top = os.path.join(root, place) if place else root
        depth = 1 if place == "PocketEditor/import" else (3 if place == "" else 1)
        stack = [(top, 0)]
        while stack and len(found) < 12:
            base, d = stack.pop()
            try:
                subs = sorted(s for s in os.listdir(base) if not s.startswith(".") and s != "Android"
                              and os.path.isdir(os.path.join(base, s)) and not os.path.islink(os.path.join(base, s)))
            except OSError:
                continue
            for s in subs:
                full = os.path.realpath(os.path.join(base, s))
                if full in seen or full.startswith(os.path.realpath(folder()) + os.sep) or full == os.path.realpath(folder()):
                    continue
                hit = place == "PocketEditor/import" or any(h in s.lower() for h in HINTS)
                if hit:
                    n = count(full)
                    if n:
                        seen.add(full)
                        found.append({"path": full, "name": s, "n": n})
                if d + 1 < depth:
                    stack.append((full, d + 1))
    return found


def import_dir(path):
    """A pack from a folder offered by folder_candidates(): words and settings only, small files first.
    Returns (the new pack's name, how many files were left out)."""
    real = os.path.realpath(str(path or ""))
    if real not in {c["path"] for c in folder_candidates()}:
        raise Problem("gone")
    entries, left = [], 0
    for rel, full in files_of(real):
        parts = rel.split(os.sep)
        try:
            size = os.path.getsize(full)
        except OSError:
            left += 1
            continue
        if len(parts) > 3 or any(len(x) > 80 or "\\" in x for x in parts) or size > 400_000:
            left += 1
            continue
        entries.append((size, rel.replace(os.sep, "/"), full))
    entries.sort()
    files, total = [], 0
    for size, rel, full in entries:
        if total + size > MOST_BYTES or len(files) >= MOST_FILES - 2:
            left += 1
            continue
        try:
            with open(full, "rb") as f:
                data = f.read(size + 1)
        except OSError:
            left += 1
            continue
        files.append((rel, data))
        total += len(data)
    if not files:
        raise Problem("bad_zip")
    have = dict(files)
    if "pack.json" not in have:
        files.append(("pack.json", json.dumps({"pack": 1, "private": True,
                      "description": "Imported from a folder on this phone."}).encode("utf-8")))
    if "style.json" not in have:                                      # the kit reads style.json at the top of a pack
        deeper = sorted((r for r in have if r.endswith("/style.json")), key=lambda r: r.count("/"))
        if deeper:
            files.append(("style.json", have[deeper[0]]))
    wanted = " ".join(re.sub(r"[^\w \-()]", " ", os.path.basename(real)).split())[:40].strip(" _")
    with LOCK:
        ensure()
        try:
            return put(files, wanted if valid(wanted) else "Imported"), left
        except OSError:
            raise Problem("failed")


def style_for(argv):
    """The style.json of the pack chosen for the video a tool is working on (known by its work folder in the
    command), or {}."""
    base = dir_for(argv)
    return read_json(os.path.join(base, "style.json"), {}) if base else {}


def dir_for(argv):
    """The folder of that pack, or None."""
    work = os.path.realpath(os.path.join(KIT, "work")) + os.sep
    videos = None
    for arg in argv[1:]:
        real = os.path.realpath(arg) if arg and "\0" not in arg and len(arg) < 1000 else ""
        if real.startswith(work):
            videos = choices()["videos"] if videos is None else videos
            chosen = videos.get(real[len(work):].split(os.sep)[0])
            if chosen and exists(chosen.get("pack")):
                return path_of(chosen["pack"])
    return None


def overlay(base, extra, top=True):
    """base with the pack's values on top: only settings the kit has, and only values of the same kind."""
    out = dict(base)
    for k, v in extra.items():
        if k not in base or (top and k in KIT_OWNS):
            continue
        was = base[k]
        if isinstance(was, dict):
            if isinstance(v, dict):
                out[k] = overlay(was, v, False)
        elif was is None or type(v) is type(was) or (type(was) in (int, float) and type(v) in (int, float)):
            out[k] = v
    return out
