#!/usr/bin/env python3
"""One command that says OK or BROKE for everything that would ship. Runs by itself on every push (.github/workflows/check.yml).

  python3 -I scripts/check.py        (from the repository folder)

It checks, in order (it never stops at the first problem; exit code 1 if anything is BROKE):
  1. every Python file in hotfix/ can be read, every shell script passes bash -n, the panel page's JavaScript passes node --check
  2. hotfix/FILES.txt: every listed file exists and every target is in the right folder (same rules the release script uses)
  3. the kit as it WOULD ship (snapshot + hotfix files, built in a temporary folder, nothing in the repo changes):
     the kit's own health check (healthcheck.py --kit) on it
  4. nothing private is in what ships: no private key, no personal style packs (the health check also looks)
Known old problems live in scripts/check-known.txt (one line each). A known problem does not fail the check, a NEW or CHANGED one does.
Standard library only."""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOTFIX = os.path.join(REPO, "hotfix")
KNOWN = os.path.join(REPO, "scripts", "check-known.txt")
RESULTS = []


def say(state, what, why=""):
    RESULTS.append(state)
    print("%-6s %s%s" % (state, what, (": " + why) if why else ""), flush=True)


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def readable():
    bad = []
    for f in sorted(glob.glob(os.path.join(HOTFIX, "*.py"))):
        try:
            compile(open(f, "rb").read(), f, "exec")
        except (SyntaxError, ValueError) as e:
            bad.append("%s (%s)" % (os.path.basename(f), e))
    for f in sorted(glob.glob(os.path.join(HOTFIX, "*.sh"))):
        if run(["bash", "-n", f]).returncode:
            bad.append(os.path.basename(f) + " (bash cannot read it)")
    if bad:
        say("BROKE", "program files can be read", "; ".join(bad))
    else:
        say("OK", "program files can be read (Python and shell)")


def page_script():
    if not shutil.which("node"):
        say("SKIP", "panel page JavaScript", "node is not installed here")
        return
    bad = []
    for page in sorted(glob.glob(os.path.join(HOTFIX, "*.html"))):
        html = open(page, encoding="utf-8").read()
        for inside in re.findall(r"<script[^>]*\bsrc=[^>]*>(.*?)</script>", html, re.S):
            if inside.strip():                             # code inside a <script src=...> tag never runs
                bad.append("%s: code inside a <script src> tag never runs (%s...)" % (os.path.basename(page), inside.strip()[:50]))
        code = "\n;\n".join(re.findall(r"<script(?![^>]*\bsrc=)[^>]*>(.*?)</script>", html, re.S))
        if not code.strip():
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False, encoding="utf-8") as t:
            t.write(code)
        r = run(["node", "--check", t.name])
        os.unlink(t.name)
        if r.returncode:
            lines = r.stderr.strip().splitlines()
            why = next((l for l in lines if "Error" in l), lines[0] if lines else "?")
            where = next((l for l in lines if l.strip().startswith("/") or ".js:" in l), "")
            bad.append("%s: %s %s" % (os.path.basename(page), why[:140], where[-60:]))
    say("BROKE", "panel page JavaScript", "; ".join(bad)) if bad else say("OK", "panel page JavaScript can be read")


def build_kit(into):
    """The kit as it would ship: the repo's rebundle script run on a temporary copy of the repo (the real files stay as they are)."""
    work = os.path.join(into, "repo")
    os.makedirs(work)
    for part in ("scripts", "hotfix", "kit-snapshots"):
        shutil.copytree(os.path.join(REPO, part), os.path.join(work, part))
    for f in glob.glob(os.path.join(work, "kit-snapshots", "*.sha256")):
        os.remove(f)                                   # the copy is rebuilt from scratch, the sum is not the point here
    r = run([sys.executable, "-I", os.path.join(work, "scripts", "rebundle.py")], env=dict(os.environ, KIT_VERSION="999.0.0"))
    if r.returncode:
        say("BROKE", "FILES.txt and the bundled kit", (r.stderr.strip() or r.stdout.strip())[-400:])
        return None
    say("OK", "FILES.txt: every file is there and in the right folder")
    kit = os.path.join(into, "kit")
    os.makedirs(kit)
    with tarfile.open(os.path.join(work, "kit-snapshots", "pokedit-kit-apk-4.tar.gz")) as t:
        t.extractall(kit, filter="data") if sys.version_info >= (3, 12) else t.extractall(kit)
    return kit


def known():
    try:
        return {l.strip() for l in open(KNOWN, encoding="utf-8") if l.strip() and not l.startswith("#")}
    except OSError:
        return set()


def short(line):
    return re.sub(r",? e\.g\..*$", "", line).strip()      # the example place changes with the order, the count does not


def kit_health(kit):
    r = run([sys.executable, "-B", os.path.join(kit, "healthcheck.py"), "--kit"], cwd=kit, timeout=600)
    old, seen = known(), set()
    for line in r.stdout.splitlines():
        if line.startswith("OK"):
            say("OK", line[8:].strip())
        elif line.startswith("PROBLEM"):
            text = line[8:].strip()
            seen.add(short(text))
            if short(text) in old:
                say("KNOWN", text[:240])
            else:
                say("BROKE", text[:400])
    for gone in sorted(old - seen):
        say("BROKE", "a known problem changed or went away", gone + "  (if it is fixed, delete its line from scripts/check-known.txt)")
    if r.returncode not in (0, 1) and not r.stdout.strip():
        say("BROKE", "the kit's health check could not run", r.stderr[-300:])


def private(kit):
    found = []
    for root, _, files in os.walk(kit):
        for name in files:
            path = os.path.join(root, name)
            if os.path.getsize(path) > 200_000:
                continue
            with open(path, "rb") as f:
                if name.endswith(".pem") or b"PRIVATE KEY-----" in f.read():
                    found.append(os.path.relpath(path, kit))
    if found:
        say("BROKE", "nothing private ships", "private key found: " + ", ".join(found))
    else:
        say("OK", "nothing private ships (no private key)")


def feature_switches():
    """features.json is valid, and every feature the panel page names (feature:"x") has a line in it."""
    try:
        with open(os.path.join(REPO, "hotfix", "features.json"), encoding="utf-8") as f:
            shipped = json.load(f)
    except (OSError, ValueError) as e:
        return say("BROKE", "feature switches", "features.json cannot be read: %s" % e)
    if not isinstance(shipped, dict) or not all(isinstance(v, bool) for v in shipped.values()):
        return say("BROKE", "feature switches", "features.json must be names with true or false")
    with open(os.path.join(REPO, "hotfix", "home.html"), encoding="utf-8", errors="replace") as f:
        named = set(re.findall(r'feature:"([\w-]+)"', f.read()))
    missing = sorted(named - set(shipped))
    if missing:
        return say("BROKE", "feature switches", "the page uses a feature that features.json does not list: " + ", ".join(missing))
    say("OK", "feature switches (%d listed, %d off)" % (len(shipped), sum(1 for v in shipped.values() if not v)))


def main():
    readable()
    page_script()
    feature_switches()
    with tempfile.TemporaryDirectory() as tmp:
        kit = build_kit(tmp)
        if kit:
            kit_health(kit)
            private(kit)
    broke = RESULTS.count("BROKE")
    print("\n%s" % ("ALL OK" if not broke else "%d thing(s) BROKE, listed above." % broke))
    return 1 if broke else 0


if __name__ == "__main__":
    sys.exit(main())
