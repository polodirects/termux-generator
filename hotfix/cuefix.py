"""A sound that is not in sounds/lib must never stop an export. Before an export, every cue of work/<video>/cues.json
is checked: a sound that is not there is looked for by name in the user's own sound folder (MEDIA/library/sounds) and
copied into sounds/lib; one that cannot be found is dropped from the cue list (the old list is kept once as
cues.before-cuefix.json). Returns the dropped names."""
import json
import os
import re
import shutil

import config

EXTS = ("", ".wav", ".mp3", ".m4a", ".aac", ".ogg", ".flac", ".aif", ".aiff")
AUDIO = EXTS[1:]


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "-", str(text).lower()).strip("-")[:60]


def _in_lib(lib, name):
    return any(os.path.isfile(os.path.join(lib, str(name) + e)) for e in EXTS)


def _from_library(lib, name):
    """Copy the user's own file called <name> into sounds/lib. True when it is there now."""
    want = _slug(name)
    root = os.path.join(config.MEDIA, "library", "sounds")
    if not want or not os.path.isdir(root):
        return False
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if not d.startswith("_")]
        for f in sorted(files):
            stem, ext = os.path.splitext(f)
            if ext.lower() in AUDIO and _slug(stem) == want:
                try:
                    os.makedirs(lib, exist_ok=True)
                    shutil.copyfile(os.path.join(folder, f), os.path.join(lib, want + ext.lower()))
                    return True
                except OSError:
                    return False
    return False


def clean(work, kit):
    path = os.path.join(work, "cues.json")
    try:
        with open(path, encoding="utf-8") as f:
            cues = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(cues, list):
        return []
    lib = os.path.join(kit, "sounds", "lib")
    keep, dropped = [], []
    for c in cues:
        if not (isinstance(c, list) and len(c) > 1):
            keep.append(c)
            continue
        name = c[1]
        if _in_lib(lib, name) or _from_library(lib, name):
            keep.append(c)
        else:
            dropped.append(str(name))
    if dropped:
        try:
            backup = os.path.join(work, "cues.before-cuefix.json")
            if not os.path.exists(backup):
                shutil.copyfile(path, backup)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(keep, f)
        except OSError:
            return []
    return dropped
