#!/usr/bin/env python3
"""Updates for an installed copy. Nothing changes unless the user taps Update in the app (or runs "apply").

  python3 update.py check      look at the update address (config.json "update.address", else "site.address" + /updates) for a newer version
  python3 update.py apply      download, check, back up, apply, migrate, health check; rolls back by itself on any failure
  python3 update.py recover    finish the rollback of an update that was cut off (run at every start of the app)
  python3 update.py status     what the app shows

At <site.address in config.json>/updates: update.json {"app", "version", "about": {"en", "es"}, "file", "sha256", "size"}, update.json.sig (made
with the publisher's private key; update_key.pub here checks it) and the file itself (.tar.gz of the kit).
Never touched: style packs, videos, work/, review/data/, and the settings and notes in USER_FILES. Standard library
only, and nothing imported from the kit: the files around this program change while it runs.
"""
import fcntl
import filecmp
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.dirname(HERE) if os.path.basename(HERE) == "updates" else HERE     # updates/runner.py is a saved copy
UPD = os.path.join(HOME, "updates")
STATUS = os.path.join(UPD, "status.json")          # what the app shows
JOURNAL = os.path.join(UPD, "journal.json")        # exists only while files may be half changed
LOG = os.path.join(UPD, "update.log")
# the user's own: written by setup only when missing, never by an update (same list as setup/setup.sh)
USER_FILES = ("CLAUDE.md", "STYLE.md", "style.json", "settings.json", "TEMPLATES.md", "FEEDBACK.md", "STATUS.md", "HUMOR.md",
              "PROJECTS.md", "ENVIRONMENT.md", "sounds/CREDITS.md", "memes/CREDITS.md", "review/notes.json",
              "review/plan.json", "review/status.json")
SETTINGS = ("style.json", "settings.json", "review/data/style_packs.json")        # put back even if a migration wrote them
OFF_LIMITS = ("work", "review/data", "logs", "jobs", "updates", "models", "fonts", "before-migration", ".data-version", ".setup-done")
CODE = (".py", ".sh", ".json", ".html", ".js", ".md", ".txt", ".webmanifest", ".png", ".pub")
MOST_BYTES = 200_000_000
TOOLS = ("build.py", "transcribe.py", "checkcut.py", "gags.py", "hook.py", "tt_pass.py", "sfx_mix.py", "split.py", "sync.py",
         "jobs.py", "redo_words.py")
TEXT = {
    "done": ("Updated to version %s.", "Actualizado a la versión %s."),
    "failed": ("The update didn't work, so I put the previous version back; your videos and settings are unchanged.",
               "La actualización no funcionó, así que regresé a la versión anterior; tus videos y ajustes no cambiaron."),
    "busy": ("A video is being made; update when it's finished.", "Se está haciendo un video; actualiza cuando termine."),
    "net": ("I couldn't reach the update address; check your internet and try again.",
            "No pude llegar a la dirección de actualizaciones; revisa tu internet e intenta otra vez."),
    "bad": ("The update didn't pass its safety check, so nothing was changed.",
            "La actualización no pasó la revisión de seguridad, así que no cambié nada."),
    "cut": ("The update was interrupted before anything changed; tap Update to try again.",
            "La actualización se interrumpió antes de cambiar algo; toca Actualizar para intentar otra vez."),
    "unset": ("Updates aren't set up for this copy yet.", "Las actualizaciones aún no están configuradas en esta copia."),
    "none": ("You have the newest version.", "Ya tienes la versión más nueva."),
}


class Stop(Exception):
    def __init__(self, key, detail=""):
        super().__init__(detail or key)
        self.key = key


# ---------------------------------------------------------------- small things
def door_headers():
    """The secret for the panel's local door (see review/server.py), when this phone has one."""
    try:
        with open(os.path.join(os.environ.get("PD_APP_DIR", ""), "token"), encoding="utf-8") as f:
            return {"X-PD-Token": f.read().strip()}
    except OSError:
        return {}


def read(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".pd-part", "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".pd-part", path)


def log(text):
    os.makedirs(UPD, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write("%s  %s\n" % (time.strftime("%F %T"), text))
    print(text, flush=True)


def config():
    return read(os.path.join(HOME, "config.json"), {})


def say(state, key=None, *args, **more):
    data = read(STATUS, {})
    data.update(more, state=state)
    if state != "updating":
        data.pop("percent", None)
    data["message"] = {"en": TEXT[key][0] % args, "es": TEXT[key][1] % args} if key else None
    write(STATUS, data)


def step(percent):
    """How far the update is, in percent (the app shows it). Only goes forward, only written when the whole number changes."""
    data = read(STATUS, {})
    p = int(min(99, max(0, percent)))
    if data.get("state") == "updating" and p > int(data.get("percent") or 0):
        data["percent"] = p
        write(STATUS, data)


def number(version):
    if not re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,3}", str(version)):
        raise Stop("bad", "not a version number: %r" % version)
    return tuple(int(x) for x in str(version).split("."))


def locked():
    """The lock of a running update, or None when another one holds it."""
    os.makedirs(UPD, exist_ok=True)
    f = open(os.path.join(UPD, "lock"), "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def running():
    """True while an update is being applied or rolled back."""
    f = locked()
    if f:
        f.close()
    return f is None


def video_job():
    """The video job lock (held until the update ends, so no render can start), or None while a video is being made."""
    os.makedirs(os.path.join(HOME, "jobs"), exist_ok=True)
    f = open(os.path.join(HOME, "jobs", "lock"), "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == os.getpid():
            continue
        try:
            with open("/proc/%s/cmdline" % pid, "rb") as c:
                argv = [a.decode("utf-8", "replace") for a in c.read().split(b"\0") if a]
            cwd = os.readlink("/proc/%s/cwd" % pid)
        except OSError:
            continue
        if not argv:
            continue
        ours = any(os.path.basename(a) in TOOLS and os.path.realpath(os.path.join(cwd, a)).startswith(os.path.realpath(HOME) + os.sep)
                   for a in argv[:4])
        ffmpeg = os.path.basename(argv[0]) == "ffmpeg" and any(HOME in a for a in argv + [cwd])
        if ours or ffmpeg:
            f.close()
            return None
    return f


# ---------------------------------------------------------------- looking
def address():
    site = config().get("site.address", "").rstrip("/")          # the one place the web address is written
    own = config().get("update.address", "").rstrip("/")          # where the signed updates are published (GitHub); else <site>/updates
    base = os.environ.get("PD_UPDATE_ADDRESS") or own or (site + "/updates" if site else "")
    u = urllib.parse.urlparse(base)
    local = u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost")       # tests only
    if not (local or (u.scheme == "https" and u.hostname and u.hostname != "your-domain")):     # not filled in yet
        raise Stop("unset")
    return base.rstrip("/") + "/"


def fetch(url, most, tick=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "kit-updater"}), timeout=30) as r:
            if urllib.parse.urlparse(url).scheme == "https" and not r.geturl().startswith("https://"):
                raise Stop("bad", "sent to an address that is not https")
            out, end = io.BytesIO(), time.time() + 900
            while True:
                piece = r.read(65536)
                if not piece:
                    return out.getvalue()
                out.write(piece)
                if tick:
                    tick(out.tell())
                if out.tell() > most or time.time() > end:
                    raise Stop("bad", "too big or too slow: " + url)
    except (OSError, ValueError) as e:
        raise Stop("net", "%s: %s" % (url, e))


def signed(manifest, signature):
    os.makedirs(UPD, exist_ok=True)
    paths = os.path.join(UPD, "manifest.part"), os.path.join(UPD, "manifest.sig.part")
    for p, raw in zip(paths, (manifest, signature)):
        with open(p, "wb") as f:
            f.write(raw)
    try:
        r = subprocess.run(["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", os.path.join(HOME, "update_key.pub"), "-rawin",
                            "-in", paths[0], "-sigfile", paths[1]], capture_output=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Stop("bad", "the signature could not be checked: %s" % e)
    return r.returncode == 0


def look():
    """(manifest of a newer version or None, base address). Only a manifest with a good signature is believed."""
    base = address()
    raw = fetch(base + "update.json", 100_000)
    if not signed(raw, fetch(base + "update.json.sig", 10_000)):
        raise Stop("bad", "the signature does not match")
    try:
        m = json.loads(raw.decode("utf-8"))
        about = {k: " ".join(str(m["about"].get(k) or m["about"]["en"]).split())[:200] for k in ("en", "es")}
        ok = (m["app"] == config()["internal.home"] and re.fullmatch(r"[\w.\-]{1,80}\.tar\.gz", m["file"])
              and re.fullmatch(r"[0-9a-f]{64}", m["sha256"]) and 0 < int(m["size"]) <= MOST_BYTES)
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        raise Stop("bad", "update.json is not right: %r" % e)
    if not ok:
        raise Stop("bad", "update.json is for something else or is not right")
    m["about"] = about
    return (m if number(m["version"]) > number(config()["product.version"]) else None), base


def check(quiet=False):
    try:
        m, _ = look()
    except Stop as e:
        log("check: %s" % e)
        if not quiet:
            say("idle", e.key, checked=time.time())
        else:
            write(STATUS, dict(read(STATUS, {}), checked=time.time()))
        return None
    say("idle", None if m or quiet else "none", checked=time.time(),
        available={"version": m["version"], "about": m["about"]} if m else None)
    return m


# ---------------------------------------------------------------- applying
def unpack(raw, into):
    """Only plain files and folders, only inside the new folder, nothing where the user's things live."""
    shutil.rmtree(into, ignore_errors=True)
    os.makedirs(into)
    files, total = [], 0
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as t:
        for item in t:
            name = os.path.normpath(item.name)
            if name == "." and item.isdir():
                continue
            if name.startswith(("/", "..")) or "\0" in name or not (item.isfile() or item.isdir()):
                raise Stop("bad", "a file that does not belong: %r" % item.name)
            if any(name == o or name.startswith(o + "/") for o in OFF_LIMITS):
                raise Stop("bad", "writes where it may not: %s" % name)
            if item.isdir():
                continue
            total += item.size
            if total > MOST_BYTES or len(files) > 5000:
                raise Stop("bad", "too many or too big files")
            dst = os.path.join(into, name)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with t.extractfile(item) as src, open(dst, "wb") as f:
                shutil.copyfileobj(src, f)
            os.chmod(dst, 0o755 if item.mode & 0o100 else 0o644)
            files.append(name)
    return files


def complete(staging, files, version):
    for need in ("config.json", "update.py", "update_key.pub", "migrate.py", "healthcheck.py", "review/server.py", "setup/setup.sh"):
        if need not in files:
            raise Stop("bad", "missing from the update: " + need)
    if read(os.path.join(staging, "config.json"), {}).get("product.version") != version:
        raise Stop("bad", "the files are not version %s" % version)
    for name in files:
        path = os.path.join(staging, name)
        if name.endswith(".py"):
            try:
                with open(path, "rb") as f:
                    compile(f.read(), name, "exec")
            except (SyntaxError, ValueError) as e:
                raise Stop("bad", "%s cannot be read: %s" % (name, e))
        elif name.endswith(".sh") and subprocess.run(["bash", "-n", path], capture_output=True).returncode:
            raise Stop("bad", name + " cannot be read")


def put(src, dst):
    """All or nothing, with the source's permissions."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    shutil.copyfile(src, dst + ".pd-part")
    os.chmod(dst + ".pd-part", os.stat(src).st_mode & 0o777)
    os.replace(dst + ".pd-part", dst)


def tree(folder, skip=()):
    out = []
    for root, dirs, files in os.walk(folder):
        rel = os.path.relpath(root, folder)
        dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git") and os.path.normpath(os.path.join(rel, d)) not in skip]
        out += [os.path.normpath(os.path.join(rel, f)) for f in files if not os.path.islink(os.path.join(root, f))]
    return out


def places():
    c = config()
    packs = os.environ.get("PD_STYLES") or c.get("folder.style_packs", "")
    launcher = os.path.join(os.path.dirname(HOME), ".local", "bin", c.get("internal.launcher", "-"))
    venv = os.environ.get("PD_VENV") or "%s/%s" % (c.get("internal.ubuntu_home"), c.get("internal.venv"))
    return packs, launcher, venv


def backup(new_files, old, new):
    packs, launcher, venv = places()
    keep = os.path.join(UPD, "backup-" + old)
    shutil.rmtree(keep, ignore_errors=True)
    current = [f for f in tree(HOME, skip=("work", "updates", "logs", "jobs", "models", "review/data", "before-migration"))
               if f.endswith(CODE) or f in (".data-version",)]
    current += [f for f in set(list(new_files) + list(SETTINGS)) if f not in current and os.path.isfile(os.path.join(HOME, f))]
    for f in current:
        put(os.path.join(HOME, f), os.path.join(keep, "home", f))
    had_packs = os.path.isdir(packs)
    if had_packs:
        shutil.copytree(packs, os.path.join(keep, "packs"), symlinks=True)
    if os.path.isfile(launcher):
        put(launcher, os.path.join(keep, "launcher"))
    added = [f for f in list(new_files) + [".data-version"] + list(SETTINGS) if not os.path.lexists(os.path.join(HOME, f))]
    pip = [r for r in ("setup/requirements.txt", "setup/requirements-later.txt") if r in new_files and not (
        os.path.isfile(os.path.join(HOME, r)) and filecmp.cmp(os.path.join(HOME, r), os.path.join(UPD, "staging", r), shallow=False))]
    return {"old": old, "new": new, "backup": keep, "added": added, "packs": packs if had_packs else None, "pip": pip,
            "launcher": launcher, "venv": venv}


def same_folder(saved, live):
    """Make live exactly like saved again (only what differs is written)."""
    want = set(tree(saved))
    for f in want:
        dst = os.path.join(live, f)
        if not (os.path.isfile(dst) and filecmp.cmp(os.path.join(saved, f), dst, shallow=False)):
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copyfile(os.path.join(saved, f), dst)       # the phone's storage allows no permission changes
    for f in set(tree(live)) - want:
        os.remove(os.path.join(live, f))
    for root, dirs, files in os.walk(live, topdown=False):
        if root != live and not os.path.isdir(os.path.join(saved, os.path.relpath(root, live))) and not os.listdir(root):
            os.rmdir(root)


def run(cmd, timeout, what):
    log("%s: %s" % (what, " ".join(cmd)))
    try:
        with open(LOG, "a") as f:
            r = subprocess.run(cmd, cwd=HOME, stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Stop("failed", "%s: %s" % (what, e))
    if r.returncode:
        raise Stop("failed", "%s ended with %d" % (what, r.returncode))


def pip_install(venv, changed):
    py = os.path.join(venv, "bin", "python")
    if not changed or not os.path.exists(py):
        return
    for name, marker in (("requirements.txt", ".pd-installed"), ("requirements-later.txt", ".pd-extras")):
        req = os.path.join(HOME, "setup", name)
        if "setup/" + name not in changed or not os.path.exists(os.path.join(venv, marker)) or not os.path.exists(req):
            continue
        with open(os.path.join(venv, ".pd-extras.lock"), "a") as lock:       # not beside the background download
            fcntl.flock(lock, fcntl.LOCK_EX)
            run([py, "-m", "pip", "install", "--no-cache-dir", "--progress-bar", "off", "--timeout", "60", "-r", req], 1800, "packages")
        with open(req, "rb") as f, open(os.path.join(venv, marker), "w") as m:
            m.write(hashlib.sha256(f.read()).hexdigest() + "\n")


def health(venv):
    """The names of the checks that find a problem."""
    py = os.path.join(venv, "bin", "python")
    py = py if os.path.exists(py) else sys.executable
    skip = os.environ.get("PD_UPDATE_HEALTH", "--no-panel --no-ai").split()
    try:
        r = subprocess.run([py, "-B", os.path.join(HOME, "healthcheck.py")] + skip, cwd=HOME, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=900)
    except (OSError, subprocess.TimeoutExpired) as e:
        return {"the health check could not run: %s" % e}
    bad = {line.split(":")[0].strip() for line in r.stdout.splitlines() if line.startswith("PROBLEM")}
    log("health check:\n" + r.stdout[-3000:] + r.stderr[-1000:])
    return bad or ({"the health check stopped"} if r.returncode else set())


def panel_pids():
    want = os.path.realpath(os.path.join(HOME, "review", "server.py"))
    out = []
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                with open("/proc/%s/cmdline" % pid, "rb") as c:
                    argv = [a.decode("utf-8", "replace") for a in c.read().split(b"\0") if a]
            except OSError:
                continue
            if len(argv) > 1 and "python" in os.path.basename(argv[0]) and os.path.realpath(argv[1]) == want:
                out.append(int(pid))
    return out


def restart_panel(version):
    """Stop the panel (its keeper starts it again) and wait until the new one answers. None = it was not running."""
    old = panel_pids()
    if not old:
        return None
    for pid in old:
        try:
            os.kill(pid, 15)
        except OSError:
            pass
    port = os.environ.get("PORT") or config().get("internal.port")
    end = time.time() + 60
    while time.time() < end:
        time.sleep(1)
        if set(panel_pids()) - set(old):
            try:
                with urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%s/api/update" % port, headers=door_headers()), timeout=5) as r:
                    if json.load(r).get("version") == version:
                        return True
            except (OSError, ValueError):
                pass
    return False


def roll_back(j):
    log("rolling back to %s" % j["old"])
    keep = os.path.join(j["backup"], "home")
    for f in j["added"]:
        try:
            os.remove(os.path.join(HOME, f))
        except FileNotFoundError:
            pass
    for f in tree(keep):
        dst = os.path.join(HOME, f)
        if not (os.path.isfile(dst) and filecmp.cmp(os.path.join(keep, f), dst, shallow=False)):
            put(os.path.join(keep, f), dst)
    if j["packs"]:
        same_folder(os.path.join(j["backup"], "packs"), j["packs"])
    if os.path.isfile(os.path.join(j["backup"], "launcher")):
        put(os.path.join(j["backup"], "launcher"), j["launcher"])
    try:
        pip_install(j["venv"], j["pip"])
    except Stop as e:                   # the files are back; the next setup run puts the packages right
        log("packages not put back: %s" % e)
        for name, marker in (("requirements.txt", ".pd-installed"), ("requirements-later.txt", ".pd-extras")):
            if "setup/" + name in j["pip"] and os.path.exists(os.path.join(j["venv"], marker)):
                with open(os.path.join(j["venv"], marker), "w") as f:
                    f.write("stale\n")
    restart_panel(j["old"])
    os.remove(JOURNAL)
    say("failed", "failed", checked=time.time())


def apply():
    mine = locked()
    if mine is None:
        return 1
    if os.path.exists(JOURNAL):                 # an earlier one was cut off
        roll_back(read(JOURNAL))
        return 1
    job = video_job()
    if job is None:
        say("idle", "busy")
        return 1
    staging = os.path.join(UPD, "staging")
    try:
        say("updating", None, percent=1)
        m, base = look()
        if m is None:
            say("idle", "none", available=None)
            return 0
        old = config()["product.version"]
        log("update %s -> %s" % (old, m["version"]))
        step(3)
        raw = fetch(base + m["file"], int(m["size"]), lambda n: step(3 + 27.0 * n / max(1, int(m["size"]))))
        if len(raw) != int(m["size"]) or hashlib.sha256(raw).hexdigest() != m["sha256"]:
            raise Stop("bad", "the download is not complete (%d of %s bytes)" % (len(raw), m["size"]))
        step(30)
        files = unpack(raw, staging)
        complete(staging, files, m["version"])
        step(38)
        before = health(places()[2])
        step(48)
        j = backup(files, old, m["version"])
        step(55)
        shutil.copyfile(os.path.abspath(__file__), os.path.join(UPD, "runner.py"))    # the copy that can always roll back
        write(JOURNAL, j)
    except Stop as e:
        log("stopped before changing anything: %s" % e)
        say("failed", e.key if e.key != "failed" else "bad")
        return 1
    except Exception as e:                      # nothing has been changed yet
        log("stopped before changing anything: %r" % e)
        say("failed", "bad")
        return 1
    try:
        for f in files:
            if f in USER_FILES and os.path.exists(os.path.join(HOME, f)):
                continue
            put(os.path.join(staging, f), os.path.join(HOME, f))
        step(65)
        run([sys.executable, "-B", os.path.join(HOME, "config.py"), "render", HOME], 120, "names in notes")
        if os.path.isfile(j["launcher"]):
            run([sys.executable, "-B", os.path.join(HOME, "config.py"), "fill", os.path.join(HOME, "setup", "launch.sh"), j["launcher"]],
                60, "launcher")
        step(70)
        pip_install(j["venv"], j["pip"])
        step(82)
        run([sys.executable, "-B", os.path.join(HOME, "migrate.py")], 900, "migrations")
        step(88)
        for f in SETTINGS:                       # the user's settings and style packs end as they were
            saved, live = os.path.join(j["backup"], "home", f), os.path.join(HOME, f)
            if os.path.isfile(saved) and not (os.path.isfile(live) and filecmp.cmp(saved, live, shallow=False)):
                put(saved, live)
        if j["packs"]:
            same_folder(os.path.join(j["backup"], "packs"), j["packs"])
        step(93)
        new = health(j["venv"]) - before
        if new:
            raise Stop("failed", "the health check found: %s" % ", ".join(sorted(new)))
        step(96)
        if restart_panel(m["version"]) is False:
            raise Stop("failed", "the app's screens did not come back")
    except BaseException as e:
        log("failed: %r" % e)
        roll_back(j)
        return 1
    os.remove(JOURNAL)
    shutil.rmtree(staging, ignore_errors=True)
    for name in os.listdir(UPD):                 # only the latest backup is kept
        if name.startswith("backup-") and os.path.join(UPD, name) != j["backup"]:
            shutil.rmtree(os.path.join(UPD, name), ignore_errors=True)
    say("done", "done", m["version"], available=None, checked=time.time())
    log("updated to %s" % m["version"])
    return 0


def recover():
    if not os.path.exists(JOURNAL):
        if read(STATUS, {}).get("state") == "updating" and not running():
            say("failed", "cut")                 # cut off before anything was changed
        return 0
    mine = locked()
    if mine is None:                             # that update is still running
        return 0
    j = read(JOURNAL)
    if j:
        log("an update was cut off")
        roll_back(j)
    return 0


def main():
    what = sys.argv[1] if len(sys.argv) > 1 else "status"
    if what == "check":
        check(quiet="--quiet" in sys.argv)
        print(json.dumps(read(STATUS, {})))
    elif what == "apply":
        return apply()
    elif what == "recover":
        return recover()
    elif what == "status":
        print(json.dumps(dict(read(STATUS, {}), version=config().get("product.version"))))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
