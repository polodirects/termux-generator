#!/usr/bin/env python3
"""Does every part of this kit work? Plain words, one line per check.

  python3 healthcheck.py                the whole installed editor
  python3 healthcheck.py --kit          only the kit's own files (for the downloaded or developer copy)
  python3 healthcheck.py --no-panel     skip starting a panel (during setup)
  python3 healthcheck.py --no-ai        skip the AI chat (during setup, before the login)
  python3 healthcheck.py --outside      an install looked at from another Linux: its own video and AI tools are not checked
  python3 healthcheck.py --if-updated   only when the version changed since the last good check
Exit code 0 = no problem found. The report is also saved in logs/health.txt.
"""
import glob
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

K = os.path.dirname(os.path.abspath(__file__))
sys.dont_write_bytecode = True
RESULTS = []


def door_headers():
    """The secret for the panel's local door (see review/server.py), when this phone has one."""
    try:
        with open(os.path.join(os.environ.get("PD_APP_DIR", ""), "token"), encoding="utf-8") as f:
            return {"X-PD-Token": f.read().strip()}
    except OSError:
        return {}


def say(state, what, why=""):
    RESULTS.append(state)
    line = "%-8s %s%s" % (state, what, (": " + why) if why else "")
    print(line, flush=True)
    REPORT.append(line)


REPORT = []


def run(cmd, timeout=120, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kw)


def check(what, fn):
    try:
        out = fn()
    except Exception as e:      # a check must never stop the others
        say("PROBLEM", what, "%s: %s" % (type(e).__name__, str(e)[-300:]))
        return
    if out is None:
        say("OK", what)
    else:
        say(out[0], what, out[1])


def kit_files():
    skip = {"work", "jobs", "logs", "updates", "before-migration", "__pycache__", "models", "fonts", "data", "design", ".git"}
    for root, dirs, files in os.walk(K):
        dirs[:] = [d for d in dirs if d not in skip]
        for f in files:
            if f.endswith((".py", ".sh", ".json", ".html", ".js", ".webmanifest", ".md", ".txt")):
                yield os.path.join(root, f)


def c_config():
    import config
    for k, v in config.C.items():
        if not isinstance(v, str) or not v or '"' in v:
            return "PROBLEM", "setting %s is empty or has a quote mark" % k
    sh = run(["bash", "-c", '. "$1/setup/config.sh" && printf "%s|%s|%s" "$CFG_APP" "$CFG_MEDIA" "$CFG_HOME"', "-", K])
    if sh.stdout != "|".join((config.APP, config.C["folder.media"], config.HOME)):
        return "PROBLEM", "shell scripts and Python read different values (config.json must keep one setting per line)"


def c_hardcoded():
    """Names and folders may be written in config.json only (and old ones in migrations/)."""
    import config
    words = [config.APP, config.C["folder.media"], os.path.basename(config.C["folder.media"]), "Pocket Director", "PocketDirector", "pocket-director",
             "/sdcard", "/root/", "/data/data/"]
    allowed_files = {"config.json", "config.py", "healthcheck.py", "MANIFEST.md", "CHANGES-APK.md"}
    found = []
    filled = set() if "--kit" in sys.argv else set(config.rendered_files(K))       # an installed copy's notes are filled in
    for p in kit_files():
        if p in filled or p.endswith(("last_pick.json", "status.json", "notes.json", "plan.json", "settings.json")):
            continue
        rel = os.path.relpath(p, K)
        if rel in allowed_files or rel.startswith("migrations" + os.sep):
            continue
        for n, line in enumerate(open(p, encoding="utf-8", errors="replace"), 1):
            if line.startswith("#!"):
                continue
            if rel == os.path.join("setup", "config.sh"):
                line = line.replace(config.FALLBACK_PREFIX, "")     # the one fallback, used when PREFIX is empty
            for w in words:
                if w in line:
                    found.append("%s line %d (%s)" % (rel, n, w))
                    break
    if found:
        return "PROBLEM", "%d places write a name or folder directly, e.g. %s" % (len(found), "; ".join(found[:4]))


SHARED_FOLDERS = {"migrations", "review", "setup", "sounds", "memes", "starter-pack", "logs", "__pycache__", ".git"}


def c_update_key():
    """Updates are checked with the public key; the private one must never be inside the kit."""
    mark = "PRIVATE " + "KEY"
    for p in [os.path.join(r, f) for r, _, fs in os.walk(K) for f in fs if f.endswith((".pem", ".pub", ".key", ".txt", ".json"))]:
        with open(p, encoding="utf-8", errors="replace") as f:
            if mark in f.read():
                return "PROBLEM", "a private key is inside the kit: " + os.path.relpath(p, K)
    try:
        with open(os.path.join(K, "update_key.pub"), encoding="utf-8") as f:
            ok = "BEGIN PUBLIC KEY" in f.read()
    except OSError:
        ok = False
    if not ok:
        return "PROBLEM", "update_key.pub is missing: updates could not be checked"


STARTER_FORMATS = ["Starter short"]
STARTER_SIGNATURE_ON = {"step_shrink", "one_word", "hook_slide"}     # the Starter template turns these on (the owner chose it 2026-12-15)
# nothing that points at one person: a web address, a folder on somebody's phone or computer, an email or handle
PERSONAL = re.compile(r"https?://|www\.|(?<![\w.])/(?:sdcard|storage|root|data|home|mnt)/|[\w.+-]*@[\w-]{2,}")


def starter_problems(packs):
    """What stops starter-pack/ from being the free Starter: [] when it is fine."""
    wrong, words = [], {}
    for root, dirs, files in os.walk(packs.STARTER):
        for f in files:
            p = os.path.join(root, f)
            rel = os.path.relpath(p, packs.STARTER)
            if os.path.islink(p) or not (rel in ("pack.json", "style.json") or rel.endswith(".md")):
                wrong.append("a file that does not belong: " + rel)
                continue
            with open(p, encoding="utf-8", errors="replace") as fh:
                words[rel] = fh.read()
    data = packs.read_json(os.path.join(packs.STARTER, "pack.json"), {})
    style = packs.read_json(os.path.join(packs.STARTER, "style.json"), {})
    if not data or not style:
        return wrong + ["pack.json or style.json cannot be read"]
    if [f.get("name") for f in data.get("formats", [])] != STARTER_FORMATS:
        wrong.append("its formats must be " + ", ".join(STARTER_FORMATS))
    if "private" in data or any(data.get("sources", {}).values()):
        wrong.append("it must not be private or list any sources")
    on = [k for k, v in style.get("signature", {}).items() if (not isinstance(v, dict) or v.get("on") is not False) and k not in STARTER_SIGNATURE_ON]
    if on or "fonts" in style:
        wrong.append("only the template's own signature effects may be on (%s) and it must not set fonts" % ", ".join(sorted(STARTER_SIGNATURE_ON)))
    if "add_captions" in style:
        wrong.append("it must not turn captions on or off: the app's Captions switch does")
    text = "\n".join(words.values())
    if PERSONAL.search(text):
        wrong.append("a web address, folder or handle: " + PERSONAL.search(text).group(0))
    for name in packs.names():                          # no personal pack's name or sentences, on a machine that has one
        if not packs.private(name):
            continue
        if re.search(r"(?<!\w)%s(?!\w)" % re.escape(name), text, re.I):
            wrong.append("the name of a personal pack")
        for _, p in packs.files_of(packs.path_of(name)):
            if p.endswith(".md"):
                with open(p, encoding="utf-8", errors="replace") as f:
                    if any(len(line.strip()) >= 40 and line.strip() in text for line in f):
                        wrong.append("a line copied from a personal pack")
                        break
    return wrong


def c_packs():
    """A user's style packs are never part of the kit: they live outside it, and the kit carries only the Starter."""
    import config
    import packs
    here, where = os.path.realpath(K), os.path.realpath(config.STYLES)
    if (where + os.sep).startswith(here + os.sep) or (here + os.sep).startswith(where + os.sep):
        return "PROBLEM", "the style packs folder must be outside the editor's own files: %s" % where
    if not os.path.isfile(os.path.join(packs.STARTER, "pack.json")):
        return "PROBLEM", "the Starter pack is missing"
    if "--kit" not in sys.argv:
        packs.ensure()
        return None
    wrong = starter_problems(packs)
    if wrong:
        return "PROBLEM", "the Starter pack: " + "; ".join(wrong[:5])
    found = ["folder " + d for d in sorted(os.listdir(K)) if os.path.isdir(os.path.join(K, d)) and d not in SHARED_FOLDERS]
    for root, dirs, files in os.walk(K):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        rel = os.path.relpath(root, K)
        for f in files:
            starter = rel == "starter-pack" or rel.startswith("starter-pack" + os.sep)
            if ((f in ("pack.json", "style pack.zip") and rel != "starter-pack") or f.lower().endswith(".zip")
                    or f == os.path.basename(packs.CHOICES) or (starter and not f.lower().endswith(packs.ALLOWED))):
                found.append(os.path.normpath(os.path.join(rel, f)))
    # a personal pack's mark, "private": true, or an exact copy of one of its files anywhere in the kit
    own = {}
    for name in packs.names():
        if packs.private(name):
            for root, dirs, files in os.walk(packs.path_of(name)):           # its fonts too, not only its words
                for f in files:
                    with open(os.path.join(root, f), "rb") as fh:
                        raw = fh.read()
                    if len(raw) > 200:
                        own[raw] = name
    for root, dirs, files in os.walk(K):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for f in files:
            p = os.path.join(root, f)
            if os.path.getsize(p) > packs.MOST_BYTES and not f.lower().endswith((".ttf", ".otf")):
                continue
            with open(p, "rb") as fh:
                raw = fh.read()
            if (packs.MARK.encode() in raw or raw in own
                    or (f == "pack.json" and re.search(rb'"private"\s*:\s*true', raw))):
                found.append(os.path.relpath(p, K) + " (from a personal pack)")
    if found:
        return "PROBLEM", "personal packs or files that must not be shared: " + ", ".join(sorted(set(found))[:6])


def c_parse():
    bad = []
    for p in kit_files():
        if p.endswith(".py"):
            try:
                compile(open(p, encoding="utf-8").read(), p, "exec")
            except SyntaxError as e:
                bad.append("%s line %s" % (os.path.relpath(p, K), e.lineno))
        elif p.endswith(".sh") and run(["bash", "-n", p]).returncode:
            bad.append(os.path.relpath(p, K))
        elif p.endswith((".json", ".webmanifest")):
            try:
                json.load(open(p, encoding="utf-8"))
            except ValueError:
                bad.append(os.path.relpath(p, K))
    if bad:
        return "PROBLEM", "broken files: " + ", ".join(bad)


def c_placeholders():
    """Every {{NAME}} a screen or note uses must exist; installed notes must be filled in."""
    import config
    known = set(config.values())
    unknown = sorted({m for p in kit_files() if not p.endswith(".py") for m in re.findall(r"\{\{([A-Z_]+)\}\}", open(p, encoding="utf-8").read())} - known)
    if unknown:
        return "PROBLEM", "unknown placeholders: " + ", ".join(unknown)
    if "--kit" not in sys.argv:
        left = [os.path.relpath(p, K) for p in config.rendered_files(K) if re.search(r"\{\{[A-Z_]+\}\}", open(p, encoding="utf-8").read())]
        if left:
            return "PROBLEM", "names not filled in: %s (run: python3 config.py render <folder>)" % ", ".join(left)


def c_folders():
    import config
    need = [config.MEDIA, os.path.join(config.MEDIA, "inbox"), os.path.join(config.MEDIA, "finals"), config.MOVIES]
    gone = [p for p in need if not os.path.isdir(p)]
    if gone:
        return "PROBLEM", "missing folders: " + ", ".join(gone)
    with tempfile.NamedTemporaryFile(dir=config.MEDIA):
        pass


def c_migrations():
    import migrate
    last = migrate.steps()[-1][0] if migrate.steps() else 0
    if migrate.done(K) < last:
        return "PROBLEM", "this install is on step %d of %d (see logs/migrations.log)" % (migrate.done(K), last)


def c_panel():
    import config
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = dict(os.environ, PORT=str(port), PD_APP="0")
    p = subprocess.Popen([sys.executable, os.path.join(K, "review", "server.py")], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    try:
        for _ in range(60):
            if p.poll() is not None:
                return "PROBLEM", "the panel stopped right away: " + p.stderr.read().decode()[-300:]
            try:
                page = urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d/" % port, headers=door_headers()), timeout=5).read().decode()
                break
            except OSError:
                time.sleep(0.5)
        else:
            return "PROBLEM", "the panel did not answer in 30 s"
        for url in ("/review", "/manifest.webmanifest", "/sw.js"):
            page += urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d%s" % (port, url), headers=door_headers()), timeout=20).read().decode()
        urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:%d/api/job" % port, headers=door_headers()), timeout=30).read()
        if re.search(r"\{\{[A-Z_]+\}\}", page) or config.APP not in page:
            return "PROBLEM", "the screens do not show the product name correctly"
    finally:
        p.kill()
        p.wait()


def c_ai():
    exe = shutil.which("claude") or os.path.expanduser("~/.local/bin/claude")
    if not os.path.exists(exe):
        return "PROBLEM", "the AI chat program is not installed"
    r = run([exe, "auth", "status"], timeout=60, stdin=subprocess.DEVNULL)
    if r.returncode:
        return "PROBLEM", "the AI chat is installed but not logged in"
    try:
        urllib.request.urlopen("https://api.anthropic.com/", timeout=20)
    except urllib.error.HTTPError:
        pass                    # it answered
    except OSError as e:
        return "PROBLEM", "logged in, but the AI service can't be reached (internet?): %s" % e
    return "OK", "logged in and the service answers (no message was sent)"


def c_ffmpeg():
    with tempfile.TemporaryDirectory() as d:
        r = run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc=size=540x960:rate=30:duration=1", "-f", "lavfi", "-i",
                 "sine=duration=1", "-c:v", "libx264", "-preset", "ultrafast", "-threads", "2", "-c:a", "aac", "-shortest", d + "/t.mp4"])
        if r.returncode:
            return "PROBLEM", r.stderr[-300:]


def c_transcribe():
    import config
    if not os.path.exists(config.VPY):
        return "PROBLEM", "the video tools are not installed (%s)" % config.VPY
    code = ("import numpy, sys; sys.path.insert(0, sys.argv[1]); import kit, cuts\n"
            "from faster_whisper import WhisperModel\n"
            "s, _ = WhisperModel(kit.whisper_model(), device='cpu', compute_type='int8', cpu_threads=4, local_files_only=True)"
            ".transcribe(numpy.zeros(16000, numpy.float32)); list(s); kit.font_path()")
    r = run([config.VPY, "-I", "-c", code, K], timeout=400)
    if r.returncode:
        return "PROBLEM", (r.stderr.strip().splitlines() or ["unknown"])[-1][-300:]


def main():
    sys.path.insert(0, K)
    stamp = os.path.join(K, "logs", "health-version")
    try:
        import config
        version, name = config.VERSION, config.APP
    except BaseException as e:      # config.py stops the program on a damaged file
        print("PROBLEM  settings file: %s" % e)
        return 1
    if "--if-updated" in sys.argv:
        try:
            if open(stamp).read() == version:
                return 0
        except OSError:
            pass
    REPORT.append("%s %s health check, %s" % (name, version, time.strftime("%F %T")))
    print(REPORT[0])
    check("settings file", c_config)
    check("names and folders come from the settings file", c_hardcoded)
    check("all program files can be read", c_parse)
    check("style packs (only the Starter is shared)", c_packs)
    check("update key", c_update_key)
    check("names in screens and notes", c_placeholders)
    if "--kit" not in sys.argv:
        check("phone folders", c_folders)
        check("updates of this install", c_migrations)
        if "--no-panel" not in sys.argv:
            check("the app's screens (panel)", c_panel)
        for what, fn in (("AI chat", c_ai), ("video maker (ffmpeg)", c_ffmpeg), ("speech to text and font", c_transcribe)):
            if "--outside" in sys.argv or (fn is c_ai and "--no-ai" in sys.argv):
                say("SKIPPED", what, "not checked this time")
            else:
                check(what, fn)
    problems = RESULTS.count("PROBLEM")
    last = "Everything checked works." if not problems else "%d problem(s) found, listed above." % problems
    print(last)
    if "--kit" not in sys.argv:
        os.makedirs(os.path.join(K, "logs"), exist_ok=True)
        with open(os.path.join(K, "logs", "health.txt"), "w", encoding="utf-8") as f:
            f.write("\n".join(REPORT + [last]) + "\n")
        if not problems and "--outside" not in sys.argv:
            with open(stamp, "w") as f:
                f.write(version)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
