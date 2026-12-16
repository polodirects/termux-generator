#!/usr/bin/env python3
"""Makes a SECOND, side-by-side copy of the app (own name, own port, own folder) so a buyer-style test app and the developer
app can both sit on one phone. Run by the build right after the app patches are applied, only when the build input "variant" is set.

  python3 -I scripts/variant.py <termux-apps-main folder> "port=8081,media=PocketEditorBuyer,label=Pocket Editor Buyer"

What it changes (and nothing else):
  1. the panel's port (PanelActivity.java: the panel address, the address check, the bridge check) and the voice-recording folder
  2. the app's name on the home screen (res/values/strings.xml application_name)
  3. the kit baked into the app (pokedit-kit.b64): config.json gets the same port, and its folders /sdcard/PocketEditor... become
     /sdcard/<media>... (so the two apps never touch each other's files)
Stops with an error if a thing it expects is not there. Standard library only."""
import base64
import gzip
import io
import json
import os
import re
import sys
import tarfile


def die(msg):
    sys.exit("variant.py: " + msg)


def parse(spec):
    got = {}
    for part in spec.split(","):
        if "=" in part:
            k, v = part.split("=", 1)
            got[k.strip()] = v.strip()
    port, media, label = got.get("port", ""), got.get("media", ""), got.get("label", "")
    if not re.fullmatch(r"[1-9][0-9]{3,4}", port) or int(port) in (8080,) or int(port) > 65535:
        die("port must be a number from 1024 to 65535 and not 8080")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{2,30}", media) or media in ("PocketEditor", "PocketEditor-backups"):
        die("media must be a plain folder name (letters, digits, - _) and not PocketEditor")
    if not label or re.search(r"[<>&\"']", label):
        die("label must be a short plain name")
    return port, media, label


def swap(text, old, new, where, at_least=1):
    n = text.count(old)
    if n < at_least:
        die("did not find %r in %s" % (old, where))
    return text.replace(old, new)


def main():
    if len(sys.argv) != 3:
        die("usage: variant.py <termux-apps-main> <spec>")
    root, (port, media, label) = sys.argv[1], parse(sys.argv[2])
    app = os.path.join(root, "termux-app", "app", "src", "main")

    panel = os.path.join(app, "java", "com", "termux", "app", "activities", "PanelActivity.java")
    t = open(panel, encoding="utf-8").read()
    t = swap(t, "http://localhost:8080", "http://localhost:" + port, "PanelActivity.java (panel address)")
    t = swap(t, "http://127.0.0.1:8080", "http://127.0.0.1:" + port, "PanelActivity.java (127.0.0.1 address)")
    t = swap(t, "getPort() == 8080", "getPort() == " + port, "PanelActivity.java (port check)")
    t = swap(t, '"PocketEditor/.voicerec"', '"%s/.voicerec"' % media, "PanelActivity.java (voice folder)")
    if "8080" in re.sub(r"//.*|/\*.*?\*/", "", t, flags=re.S):
        die("a 8080 is still left in PanelActivity.java code")
    open(panel, "w", encoding="utf-8").write(t)

    strings = os.path.join(app, "res", "values", "strings.xml")
    s = open(strings, encoding="utf-8").read()
    s = swap(s, '<string name="application_name">Pocket Editor</string>', '<string name="application_name">%s</string>' % label, "strings.xml")
    open(strings, "w", encoding="utf-8").write(s)

    asset = os.path.join(app, "assets", "pokedit-kit.b64")
    raw = gzip.decompress(base64.b64decode(open(asset).read()))
    src = tarfile.open(fileobj=io.BytesIO(raw), mode="r:")
    out = io.BytesIO()
    done = False
    with tarfile.open(fileobj=out, mode="w:") as dst:
        for m in src.getmembers():
            f = src.extractfile(m) if m.isfile() else None
            if m.isfile() and os.path.basename(m.name) == "config.json" and m.name.count("/") <= 1:
                c = json.loads(f.read().decode("utf-8"))
                c["internal.port"] = port
                for k, v in list(c.items()):
                    if k.startswith("folder.") and isinstance(v, str) and "/sdcard/PocketEditor" in v:
                        c[k] = v.replace("/sdcard/PocketEditor", "/sdcard/" + media)
                data = (json.dumps(c, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
                m.size = len(data)
                dst.addfile(m, io.BytesIO(data))
                done = True
            else:
                dst.addfile(m, f)
    if not done:
        die("config.json not found inside pokedit-kit.b64")
    packed = io.BytesIO()
    with gzip.GzipFile(fileobj=packed, mode="wb", compresslevel=9, mtime=0) as g:
        g.write(out.getvalue())
    b64 = base64.b64encode(packed.getvalue()).decode("ascii")
    open(asset, "w").write("\n".join(b64[i:i + 76] for i in range(0, len(b64), 76)) + "\n")
    print("variant: port %s, folder /sdcard/%s, name %r" % (port, media, label))


main()
