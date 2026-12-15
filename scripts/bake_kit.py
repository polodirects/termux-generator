#!/usr/bin/env python3
"""Puts the current kit snapshot inside the app (for fresh installs): rewrites pokedit-kit.b64 in
f-droid-patches/app-patches/pokedit-5-firstrun.patch from kit-snapshots/pokedit-kit-apk-4.tar.gz.

  python3 -I scripts/bake_kit.py            (run from the repository folder, AFTER scripts/rebundle.py)
  python3 -I scripts/bake_kit.py --check    (only says whether the copy in the app matches the snapshot)

Run it every time before a full app build. Standard library only."""
import base64
import gzip
import io
import os
import sys
import tarfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAP = os.path.join(REPO, "kit-snapshots", "pokedit-kit-apk-4.tar.gz")
PATCH = os.path.join(REPO, "f-droid-patches", "app-patches", "pokedit-5-firstrun.patch")


def packed():
    """The snapshot's tar again, gzipped small, with no timestamp (same input gives the same bytes)."""
    raw = gzip.decompress(open(SNAP, "rb").read())
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=9, mtime=0) as g:
        g.write(raw)
    return out.getvalue(), raw


def main():
    data, raw = packed()
    b64 = base64.b64encode(data).decode("ascii")
    lines = ["+" + b64[i:i + 76] for i in range(0, len(b64), 76)]
    text = open(PATCH, encoding="utf-8").read().split("\n")
    end = next(i for i in range(5, len(text)) if text[i].startswith("diff --git"))
    if not text[4].startswith("+++ b/termux-app/app/src/main/assets/pokedit-kit.b64"):
        sys.exit("The first part of the patch is not pokedit-kit.b64: stopping.")
    old = base64.b64decode("".join(l[1:] for l in text[6:end] if l.startswith("+")))
    same = gzip.decompress(old) == raw
    if "--check" in sys.argv:
        print("the kit inside the app matches the snapshot" if same else "the kit inside the app is OLD")
        sys.exit(0 if same else 1)
    names = tarfile.open(fileobj=io.BytesIO(raw), mode="r:").getnames()
    for bad in ("devlink.py", "devupdate.py"):
        if any(n.endswith(bad) for n in names):
            sys.exit("The snapshot still has " + bad + ": stopping.")
    new = text[:5] + ["@@ -0,0 +1,%d @@" % len(lines)] + lines + text[end:]
    open(PATCH, "w", encoding="utf-8").write("\n".join(new))
    print("baked: %d files, %d lines of text, %d bytes packed" % (len(names), len(lines), len(data)))


main()
