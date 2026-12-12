"""The video AS EDITED, for the app's timeline and preview, read from the same work files the render uses (render.json
names them): the kept ranges (keep.json, else cuts.json, plus the pause choices and hand cuts), gags.json, fx.json,
cues.json and captions. "Base" time = the cut; "final" time = base after freeze frames and speed changes, as in the
finished video. Edits (cut, restore, split, undo, redo) are in handcuts.py, which build.py uses too."""
import os
import re

from livejob import jobs

import captions as CAP
import choices as CHOICES
import clipcaps as CLIP
import handcuts as HAND
import live
import kit
import packs
import signature
from handcuts import captions_in, files, to_base

FPS = 30


def kept(work, duration):
    """The ranges of the recording the render keeps: [[a, b], ...]."""
    keep = jobs.read(files(work)["keep"])
    if not keep:
        keep = (jobs.read(os.path.join(work, "cuts.json"), {}) or {}).get("keep")
    if not keep:
        return []
    keep = [(float(a), float(b)) for a, b in keep]
    keep = [[a, b] for a, b in CHOICES.apply(work, keep, duration, quiet=True)]
    cuts = HAND.hand(work)["cuts"]
    keep = HAND.minus(keep, cuts) if cuts else keep
    return HAND.arrange(keep, HAND.hand(work)["order"])      # their order wins


def pieces(keep, freezes, speeds, splits, length):
    """The timeline's tappable pieces: each kept range, divided at the user's splits."""
    out, done, at = [], 0.0, 0.0
    for a, b in keep:
        marks = [a] + [t for t in splits if a + 0.03 < t < b - 0.03] + [b]
        for x, y in zip(marks, marks[1:]):
            base = done + y - a
            end = final_time(base, freezes, speeds) + sum(n / FPS for t, n in freezes if abs(t - base) <= 1e-3)
            out.append({"start": round(at, 3), "end": round(end, 3), "src": [round(x, 3), round(y, 3)]})
            at = end
        done += b - a
    if out:
        out[-1]["end"] = round(length, 3)
    return out


def timing(fx, sfx):
    freezes = (fx or {}).get("freezes") or (sfx or {}).get("freezes") or []
    speeds = (fx or {}).get("speeds") or (sfx or {}).get("speeds") or []
    return [(float(t), int(n)) for t, n, *_ in freezes], [(float(s[0]), float(s[1]), float(s[2])) for s in speeds]


def final_time(t, freezes, speeds):
    out = t + sum(n / FPS for ft, n in freezes if ft < t - 1e-6)
    for a, b, f in speeds:
        out += (min(max(t, a), b) - a) * (1 / f - 1)
    return out


def segments(keep, freezes, speeds):
    """[[final start, final end, recording start, recording end]] in playing order. A freeze has start == end."""
    out, done = [], 0.0
    for a, b in keep:
        d = b - a
        marks = {0.0, d}
        for t in [f[0] for f in freezes] + [x for s in speeds for x in s[:2]]:
            if done + 1e-3 < t < done + d - 1e-3:
                marks.add(t - done)
        marks = sorted(marks)
        for x, y in zip(marks, marks[1:]):
            f0 = final_time(done + x, freezes, speeds)
            f0 += sum(n / FPS for ft, n in freezes if abs(ft - (done + x)) <= 1e-3)
            f1 = final_time(done + y, freezes, speeds)
            out.append([round(f0, 4), round(f1, 4), round(a + x, 4), round(a + y, 4)])
            for ft, n in freezes:
                if done + x + 1e-3 < ft <= done + y + 1e-3:
                    out.append([round(f1, 4), round(f1 + n / FPS, 4), round(a + y, 4), round(a + y, 4)])
        done += d
    return out


def word(name):
    name = re.sub(r"\.\w{2,4}$", "", os.path.basename(str(name)))
    name = re.sub(r"[-_ ]*\d+$", "", name).replace("-", " ").replace("_", " ").strip() or "Sound"
    return name[:1].upper() + name[1:]


def start_of(x, source):
    """The start time of one entry of a work file; with its place in the list it names the entry (its id)."""
    if source == "gags":
        return float(x.get("at") or 0)
    if source == "captions" or source == "fx.stickers":
        return float(x["start" if source == "captions" else "a"])
    if source == "cues":
        return float(x[0])
    if source in ("fx.wordcaps",):
        return float(x["t"])
    return float(x[0])


def effect_name(ident):
    return str(ident).replace("-", " ").capitalize()


def blocks(data, freezes, speeds):
    """One short block for every effect and sound in the work files, in final time."""
    out = []

    def add(layer, kind, label, a, b=None, length=2.0, ref=None):
        a = float(a)
        b = float(b) if b is not None else a + float(length)
        out.append({"layer": layer, "fx": kind, "label": str(label)[:40], "start": round(final_time(a, freezes, speeds), 3),
                    "end": round(final_time(b, freezes, speeds), 3), "ref": ref and "%s:%d:%.3f" % ref})

    for n, g in enumerate(data.get("gags") or []):
        kind = g.get("type") or "media"
        at, dur = g.get("at"), g.get("dur")
        if at is None:
            continue
        end = g.get("until") or (at + dur if dur else None)
        ref = ("gags", n, float(at))
        if kind in ("text", "slam", "box", "quote", "namecard"):
            add("text", kind, g.get("text") or "Text", at, end, ref=ref)
            if kind == "namecard":
                out[-1]["follow"] = bool(g.get("path"))
        elif kind in ("punch", "sharpzoom", "redzoom"):
            add("fx", kind, {"punch": "Punch-in", "sharpzoom": "Zoom", "redzoom": "Color zoom"}[kind], at, end, ref=ref)
            if g.get("zoom"):                          # how strong next to the usual, for the preview
                out[-1]["strength"] = round((g["zoom"] - 1) / 0.1 if kind == "punch" else g["zoom"] / 0.15, 2)
        elif kind == "reaction":
            add("photo", kind, "Reaction", at, end or at + 3.0, ref=ref)
        elif kind == "media" and g.get("file"):               # a picture or clip the editor laid on: shown in the preview too
            add("photo", kind, "Photo", at, end, ref=ref)
            try:
                import broll
                ar = broll.aspect(str(g["file"]))
            except Exception:
                ar = 0.5625
            FW, FH, GW, GH = media_frame()
            photo = str(g["file"]).lower().endswith((".jpg", ".jpeg", ".png", ".webp"))
            if g.get("full"):                                  # the export fills the screen and crops the rest
                out[-1].update(file=str(g["file"]), ar=ar, photo=photo, cover=True, place=[0.5, 0.5, 1.0, 1.0])
            else:                                              # the export's own size caps, its own centre
                mw, mh = float(g.get("maxw") or GW), float(g.get("maxh") or GH)
                w = min(mw, mh * ar, FW)
                out[-1].update(file=str(g["file"]), ar=ar, photo=photo, slide=bool(g.get("slide")),
                               place=[float(g.get("cx", 0.5)), float(g.get("cy", 0.5)), w / FW, (w / ar) / FH])
        elif kind == "broll":
            add("photo", kind, "B-roll", at, end, ref=ref)
            try:
                import broll
                ar = broll.aspect(str(g.get("file", "")))
            except Exception:
                ar = 0.5625
            out[-1].update(ar=ar, file=str(g.get("file", "")), clip=g.get("clip"), src=float(g.get("src") or 0.0), box=[float(g.get("bx", 0.5)), float(g.get("by", 0.5)), float(g.get("bs", 1.0))],
                           photo=str(g.get("file", "")).lower().endswith((".jpg", ".jpeg", ".png", ".webp")))
        else:
            add("photo", kind, {"broll": "B-roll", "namepop": "Name pop", "sourcecard": "Source", "tier": "Tier board"}.get(kind)
                or ("Clip" if str(g.get("file", "")).lower().endswith((".mp4", ".mov", ".webm", ".gif")) else "Photo"), at, end, ref=ref)
    fx = data.get("fx") or {}
    for key, kind, label in (("gray", "gray", "B&W"), ("tint", "tint", "Tint"), ("bulges", "bulge", "Bulge"),
                             ("shakes", "shake", "Shake"), ("speeds", "speed", "Slow-mo")):
        for n, x in enumerate(fx.get(key) or []):
            purple = key == "tint" and x[2:3] == ["purple"]
            add("fx", "purple" if purple else kind, "Purple tint" if purple else label, x[0], x[1], ref=("fx." + key, n, x[0]))
    for n, x in enumerate(fx.get("custom") or []):
        try:
            add("fx", "custom", effect_name(x[2]), x[0], x[1], ref=("fx.custom", n, x[0]))
            out[-1]["effect"] = x[2]
        except (TypeError, ValueError, IndexError, KeyError):
            pass                                               # a broken entry never breaks the timeline
    for n, x in enumerate(fx.get("minis") or []):
        add("fx", "mini", "Mini frame", x[0], x[2], ref=("fx.minis", n, x[0]))
    for key, label in (("endshrink", "Shrink"), ("fadeout", "Fade out")):
        if fx.get(key):
            steps = key == "endshrink" and fx[key][2:] == ["steps"]
            add("fx", "steps" if steps else key, "3-step shrink" if steps else label, *fx[key][:2], ref=("fx." + key, 0, fx[key][0]))
    for n, x in enumerate(fx.get("flashes") or []):
        add("photo", "flash", "Flash", x[0], length=x[1] / FPS, ref=("fx.flashes", n, x[0]))
    for n, x in enumerate(fx.get("stickers") or []):
        add("photo", "sticker", "Sticker", x["a"], x["b"], ref=("fx.stickers", n, x["a"]))
    for n, x in enumerate(fx.get("wordcaps") or []):
        add("text", "word" if x.get("style") == "one" else "wordcap", x["text"], x["t"], length=x["dur"], ref=("fx.wordcaps", n, x["t"]))
    for n, x in enumerate(fx.get("runwords") or []):
        add("text", "runword", x[2], x[0], length=x[1], ref=("fx.runwords", n, x[0]))
    own = bool(fx.get("freezes"))                       # a freeze listed only for the sound can't be picked
    for n, (t, frames) in enumerate(freezes):
        a = final_time(t, freezes, speeds)
        out.append({"layer": "fx", "fx": "freeze", "label": "Freeze", "start": round(a, 3), "end": round(a + frames / FPS, 3),
                    "ref": "fx.freezes:%d:%.3f" % (n, t) if own else None})
    for n, c in enumerate(data.get("cues") or []):
        add("sound", "sound", word(c[1]), c[0], length=1.0, ref=("cues", n, c[0]))
    return sorted(out, key=lambda b: b["start"])


def media_frame():
    """The export's frame size and its picture size caps (style.json "media"), for placing pictures in the preview."""
    land = os.environ.get("PD_SIZE", "").lower() in ("1920x1080", "landscape")
    try:
        import kit
        st = kit.STYLE.get("gags") or {}
        med = dict(st.get("media") or {}, **(((st.get("landscape") or {}).get("media") or {}) if land else {}))
    except Exception:
        med = {}
    FW, FH = (1920, 1080) if land else (1080, 1920)
    return FW, FH, float(med.get("max_width") or FW), float(med.get("max_height") or FH)


def placed(caps, drawn):
    """Stacked captions and texts with each word's place, worked out the way the export does it."""
    if not drawn:
        return caps
    for x in caps + [i for i in drawn.get("items") or [] if i.get("k") == "text"]:
        if CAP.stacked(x):
            try:
                span = dict(x, start=x.get("start", x.get("a")), end=x.get("end", x.get("b")))
                x["parts"] = CAP.parts(span, drawn["w"], drawn["h"])
            except Exception as err:                       # a font that is gone: the plain text is shown
                print("stacked text not placed:", type(err).__name__, err)
    drawn["userfonts"] = CAP.userfonts.listing()
    return caps


def view(work, duration, plan, add_captions):
    """Everything the edited timeline needs, or None when there is no cut yet."""
    if not work or not duration:
        return None
    keep = kept(work, duration)
    if not keep:
        return None
    paths = files(work)
    data = {k: jobs.read(p) for k, p in paths.items() if k != "keep"}
    plan = plan or {}
    # a plan still waiting for its OK may be newer than the effect files: then the plan's own steps are shown
    use_files = (not plan.get("waiting") or bool(plan.get("app_cuts"))) and any(data.get(k) for k in ("gags", "fx", "cues"))
    freezes, speeds = timing(data.get("fx"), data.get("sfx")) if use_files else ([], [])
    base = sum(b - a for a, b in keep)
    frames = round(base * FPS) + sum(n for _, n in freezes)
    length = (frames + sum((y - x) * (1 / f - 1) * FPS for x, y, f in speeds)) / FPS
    caps = captions_in(data.get("captions")) if use_files else []
    if not add_captions:                                   # the app's Captions switch wins, saved captions too
        caps = []
    if not caps and add_captions:
        words = jobs.read(os.path.join(work, "words.json"))
        caps = CAP.from_words(words, keep) if words else []
    from_file = bool(caps) and use_files and bool(captions_in(data.get("captions")))   # only saved captions can be picked
    caps = [dict(c, ref="captions:%d:%.3f" % (n, float(c["start"])) if from_file else None) for n, c in enumerate(caps)]
    caps = CLIP.apply(work, keep, caps, add_captions)
    caps = [dict(c, ref="clipcap:%s:0" % c["own"]) if c.get("own") else c for c in caps]
    shown_blocks = blocks(data, freezes, speeds) if use_files else None
    if use_files:                                       # switched off: shown dimmed where they would be
        for n, r in enumerate(HAND.read(os.path.join(work, "off.json")) or []):
            if any(a - 0.002 <= r["src"] < b for a, b in keep):
                at = final_time(to_base(keep, r["src"]), freezes, speeds)
                shown_blocks.append({"layer": r["layer"], "fx": r["fx"], "label": r["label"], "off": True, "start": round(at, 3),
                                     "end": round(at + r["long"], 3), "ref": "off:%d:%.3f" % (n, r["src"])})
        shown_blocks.sort(key=lambda b: b["start"])
    hook = signature.hook_blocks((jobs.read(os.path.join(work, "render.json")) or {}).get("steps"),
                                 packs.overlay(kit.STYLE, packs.style_for(["", work])))
    if use_files and hook:
        shown_blocks.insert(0, {"layer": "text", "fx": "hook", "label": "Hook", "start": hook[0], "end": min(hook[1], round(length, 3)), "ref": None})
    caps = [dict({k: c[k] for k in ("color", "scale", "look") if k in c}, start=round(final_time(float(c["start"]), freezes, speeds), 3),
                 end=round(final_time(float(c["end"]), freezes, speeds), 3), lines=c["lines"],
                 ref=c.get("ref")) for c in caps]
    drawn = None
    try:
        drawn = live.describe(work, data if use_files else {}, lambda t: final_time(t, freezes, speeds), shown_blocks)
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, OSError) as e:
        print("live preview not drawn:", type(e).__name__, e)          # the simple preview is shown instead
    try:                                    # each caption's letter size, worked out the way the export does
        W, H = (drawn["w"], drawn["h"]) if drawn else (1080, 1920)
        caps = [dict(c, em=CAP.em(c, W, H)) for c in caps]
    except Exception as e:
        print("caption sizes:", type(e).__name__, e)
    removed, t = [], 0.0
    for a, b in sorted(keep):
        if a - t > 0.05:
            removed.append([round(t, 3), round(a, 3)])
        t = b
    if duration - t > 0.05:
        removed.append([round(t, 3), round(duration, 3)])
    mine, h = HAND.hand(work), HAND.history(work)
    parts = []                                  # cut parts, divided where a hand cut starts, so each comes back by itself
    for a, b in removed:
        marks = sorted({a, b} | {t for r in mine["took"] for t in r if a + 0.05 < t < b - 0.05})
        parts += [[x, y] for x, y in zip(marks, marks[1:])]
    by_hand = [bool(sum(y - x for x, y in HAND.overlap(mine["took"], a, b)) > (b - a) / 2) for a, b in parts]
    shown = pieces(keep, freezes, speeds, mine["splits"], length)
    for p in shown:
        p["ref"] = "clip:%.3f:%.3f" % tuple(p["src"])
        own, (x, y) = CLIP.read(work), p["src"]
        p["captions"] = CLIP.covered(own, x, y, True) > (y - x) / 2 or (not CLIP.covered(own, x, y, False) > (y - x) / 2
                        and any(c["start"] < p["end"] - 0.05 and c["end"] > p["start"] + 0.05 for c in caps))
    return {"reordered": not HAND.ascending(keep), "length": round(length, 3), "source_length": duration, "segments": segments(keep, freezes, speeds), "removed": parts,
            "by_hand": by_hand, "restored": mine["restored"], "pieces": shown,
            "undo": len(h["undo"]), "redo": len(h["redo"]), "blocks": shown_blocks,
            "captions": placed(caps, drawn), "live": drawn}


def plan_times(work, duration, plan, spans):
    """Each plan step's [start, end] moved onto the edited timeline. Plans are timed on the recording; one whose times
    says "timebase": "final", or whose times all fit inside the result while some fall in the trimmed start (or all do),
    is already timed on the result."""
    keep = kept(work, duration)
    ends = [t for s in spans for t in s]
    final = (plan or {}).get("timebase") == "final"
    if ends and keep and max(ends) <= sum(b - a for a, b in keep) + 1.5:
        first = min(a for a, _ in keep)
        final = final or max(ends) < first or min(ends) < first - 0.5
    out = []
    for s in spans:
        if not s or final or not keep:
            out.append(s)
            continue
        a = to_base(keep, s[0])
        out.append([round(a, 3)] + ([round(max(a, to_base(keep, s[1], True)), 3)] if len(s) > 1 else []))
    return out


def change(work, do, a=None, b=None):
    """One edit from the app. False when this video has no cut yet; ValueError when it can't be done."""
    duration = (jobs.read(os.path.join(work, "cuts.json"), {}) or {}).get("duration")
    keep = kept(work, duration) if duration else []
    if not keep:
        return False
    HAND.change(work, keep, float(duration), do, a, b)
    return True
