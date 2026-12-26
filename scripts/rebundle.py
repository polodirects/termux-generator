#!/usr/bin/env python3
"""Puts the files listed in hotfix/FILES.txt into the bundled kit snapshot, so the next kit release contains them.

  KIT_VERSION=1.63.24 python3 -I scripts/rebundle.py            (run from the repository folder)
  KIT_VERSION=1.63.24 python3 -I scripts/rebundle.py --dry-run  (shows what would change, writes nothing)

hotfix/REMOVE.txt lists files that must NOT be in the kit (one kit path per line). They are taken out of the snapshot,
so a file removed from hotfix/ also disappears from the next release (before, only adding was possible).

FILES.txt is the ONLY list: "name" or "name target/path" (the target is inside the kit folder). The developer phone pulls the
same list, so a file can no longer be on the phone but missing from the sold kit.

What it does, in order (any problem stops it before anything is written):
  1. Checks the snapshot is the one this script wrote last time (kit-snapshots/<name>.sha256), so a hand-edited or swapped
     snapshot is noticed instead of overwritten.
  2. Refuses a listed file whose target is not in the snapshot while the same file name sits somewhere else in it
     (a wrong folder in FILES.txt would put the file where nothing reads it).
  3. Copies each listed file in, keeps permissions of files already there, compiles every .py and syntax-checks every .sh.
  4. Sets "product.version" in config.json to KIT_VERSION (must be bigger than the current one), and "update.address"
     (where phones look for updates) to UPDATE_ADDRESS below.
  5. Writes the snapshot again (same order, no timestamps, so the same input gives the same bytes) and its .sha256.

It does NOT build or publish anything. After it: commit, push, then run the release-kit workflow (it signs and publishes
the update that phones check). Fresh installs get the new kit only after a full app build; the kit baked into the app
(pokedit-kit.b64 in pokedit-5-firstrun.patch) is a separate copy and is not touched here.
Standard library only."""
import gzip
import hashlib
import io
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAPSHOT = os.path.join(REPO, "kit-snapshots", "pokedit-kit-apk-4.tar.gz")
SUM = SNAPSHOT + ".sha256"
FILES = os.path.join(REPO, "hotfix", "FILES.txt")
HOTFIX = os.path.join(REPO, "hotfix")
# Where phones look for updates. A phone keeps asking the address in the kit it has, so after changing this, publish one
# last update at the OLD address too, and keep the old address alive until phones have moved.
UPDATE_ADDRESS = "https://pocketeditor.tech/app-updates"
OK_EXT = (".py", ".sh", ".json", ".html", ".js", ".md", ".txt", ".webmanifest", ".png", ".pub")
# where the app keeps the user's own things: an update may never write there (update.py refuses such an update)
OFF_LIMITS = ("work", "review/data", "logs", "jobs", "updates", "models", "fonts", "before-migration", ".data-version", ".setup-done")


def stop(text):
    print("STOP: " + text, file=sys.stderr)
    sys.exit(1)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def number(version):
    if not re.fullmatch(r"\d{1,4}(\.\d{1,4}){1,3}", version):
        stop("KIT_VERSION must look like 1.63.24")
    return tuple(int(x) for x in version.split("."))


def listed():
    out = []
    with open(FILES, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            name, _, target = line.partition(" ")
            target = os.path.normpath(target.strip() or name)
            if target.startswith("..") or os.path.isabs(target) or not target.endswith(OK_EXT):
                stop("FILES.txt: not a good target: %s" % target)
            if any(target == o or target.startswith(o + "/") for o in OFF_LIMITS):
                stop("FILES.txt: %s is where the user's own things live" % target)
            if not os.path.isfile(os.path.join(HOTFIX, name)):
                stop("FILES.txt lists %s but hotfix/%s does not exist" % (name, name))
            out.append((name, target))
    targets = [t for _, t in out]
    dup = {t for t in targets if targets.count(t) > 1}
    if dup:
        stop("FILES.txt lists the same target twice: %s" % ", ".join(sorted(dup)))
    return out


def removed():
    """Kit paths from hotfix/REMOVE.txt (one per line, # for notes). A path inside the user's own folders is refused."""
    path = os.path.join(HOTFIX, "REMOVE.txt")
    out = []
    if not os.path.isfile(path):
        return out
    for line in open(path, encoding="utf-8").read().splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        target = os.path.normpath(line)
        if target.startswith("..") or os.path.isabs(target) or target.split(os.sep)[0] in OFF_LIMITS or target == "config.json":
            stop("REMOVE.txt: %s is not allowed" % line)
        out.append(target)
    return out


def main():
    dry = "--dry-run" in sys.argv
    version = os.environ.get("KIT_VERSION", "")
    if not version:
        stop("KIT_VERSION is needed, for example: KIT_VERSION=1.63.24 python3 -I scripts/rebundle.py")
    want = number(version)

    raw = open(SNAPSHOT, "rb").read()
    if os.path.isfile(SUM):
        known = open(SUM, encoding="utf-8").read().split()[0]
        if known != sha(raw):
            stop("the snapshot is not the one this script wrote last time (sha256 differs from %s). "
                 "If you changed it on purpose, delete that .sha256 file and run again." % os.path.basename(SUM))
    else:
        print("note: no %s yet; it is written at the end." % os.path.basename(SUM))

    members, data = [], {}          # members keep the snapshot's order
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as t:
        for m in t:
            members.append(m)
            if m.isfile():
                data[m.name] = t.extractfile(m).read()
    by_name = {os.path.normpath(m.name): m for m in members}
    base = {}
    for n in by_name:
        base.setdefault(os.path.basename(n), []).append(n)

    cfg_name = os.path.normpath("config.json")
    cfg = data["./config.json"].decode("utf-8")
    have = re.search(r'"product\.version"\s*:\s*"([^"]*)"', cfg)
    if not have:
        stop("product.version not found in the snapshot's config.json")
    if want <= number(have.group(1)) and os.environ.get("KIT_VERSION_RESET") != "1":
        stop("KIT_VERSION %s must be bigger than the snapshot's %s (a deliberate fresh start: set KIT_VERSION_RESET=1; "
             "phones already on a bigger number then never see it as an update)" % (version, have.group(1)))

    changes = []
    for name, target in listed():
        new = open(os.path.join(HOTFIX, name), "rb").read()
        key = "./" + target
        if target not in by_name:
            elsewhere = [n for n in base.get(os.path.basename(target), []) if n != target]
            if elsewhere:
                stop("%s goes to %s in FILES.txt, but the snapshot has it at %s. Fix the line in FILES.txt "
                     "(for example: %s %s)." % (name, target, ", ".join(elsewhere), name, elsewhere[0]))
        if target.endswith(".py"):
            try:
                compile(new, name, "exec")
            except (SyntaxError, ValueError) as e:
                stop("%s cannot be read: %s" % (name, e))
        elif target.endswith(".sh"):
            with tempfile.NamedTemporaryFile(suffix=".sh") as tmp:
                tmp.write(new)
                tmp.flush()
                if subprocess.run(["bash", "-n", tmp.name], capture_output=True).returncode:
                    stop("%s cannot be read by bash" % name)
        if key in data and data[key] == new:
            continue
        changes.append(("changed" if key in data else "added") + "  " + target)
        if key not in data:
            m = tarfile.TarInfo(key)
            m.mode, m.uid, m.gid, m.uname, m.gname = 0o755 if target.endswith(".sh") else 0o644, 0, 0, "root", "root"
            m.mtime = int(time.time())
            parent = os.path.dirname(key)
            while parent not in ("", ".") and os.path.normpath(parent) not in by_name:
                d = tarfile.TarInfo(parent)
                d.type, d.mode, d.uid, d.gid, d.uname, d.gname, d.mtime = tarfile.DIRTYPE, 0o755, 0, 0, "root", "root", m.mtime
                members.append(d)
                by_name[os.path.normpath(parent)] = d
                parent = os.path.dirname(parent)
            members.append(m)
            by_name[os.path.normpath(key)] = m
        data[key] = new

    for target in removed():
        key = "./" + target
        if key in data:
            del data[key]
            members[:] = [m for m in members if m.name != key]
            by_name.pop(os.path.normpath(key), None)
            changes.append("removed  " + target)

    cfg = re.sub(r'("product\.version"\s*:\s*")[^"]*(")', r"\g<1>" + version + r"\g<2>", cfg, count=1)
    now = re.search(r'"update\.address"\s*:\s*"([^"]*)"', cfg)
    if not now:
        stop("update.address not found in the snapshot's config.json")
    if now.group(1) != UPDATE_ADDRESS:
        cfg = cfg[:now.start(1)] + UPDATE_ADDRESS + cfg[now.end(1):]
        changes.append("update address  %s -> %s" % (now.group(1), UPDATE_ADDRESS))
    data["./config.json"] = cfg.encode("utf-8")
    changes.append("version  %s -> %s" % (have.group(1), version))

    print("\n".join(changes))
    if dry:
        print("(dry run: nothing written)")
        return

    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", mtime=0, compresslevel=9) as gz:
        with tarfile.open(fileobj=gz, mode="w", format=tarfile.GNU_FORMAT) as t:
            for m in sorted(members, key=lambda m: m.name):
                if m.isfile():
                    m.size = len(data[m.name])
                    t.addfile(m, io.BytesIO(data[m.name]))
                else:
                    t.addfile(m)
    blob = out.getvalue()
    # check what was written before it replaces the snapshot
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as t:
        back = {m.name: t.extractfile(m).read() for m in t if m.isfile()}
    if back != data:
        stop("the new snapshot does not read back the same; nothing was written")
    with open(SNAPSHOT + ".part", "wb") as f:
        f.write(blob)
    os.replace(SNAPSHOT + ".part", SNAPSHOT)
    with open(SUM, "w", encoding="utf-8") as f:
        f.write("%s  %s\n" % (sha(blob), os.path.basename(SNAPSHOT)))
    print("written: %s (%d files, version %s)" % (os.path.relpath(SNAPSHOT, REPO), len(back), version))
    print("next: git add -A && git commit, git pull --rebase, git push, then run the release-kit workflow.")


if __name__ == "__main__":
    main()
