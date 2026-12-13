#!/usr/bin/env python3
"""Change ONE thing on the timeline: the item the user selected before Ask AI. Nothing else is touched. The app shows
it at once, highlights it, and its Undo button takes it back. The item's id is in the user's message.

  item.py show   "<video>" "<id>"
  (add --reply "<short answer>" to a change: it is sent to the user by itself, and your turn is over)
  item.py remove "<video>" "<id>"
  item.py length "<video>" "<id>" <seconds>               its new length (for a part of the video: its end is cut)
  item.py move   "<video>" "<id>" earlier|later|first|last   a part of the video plays at another place
  item.py set    "<video>" "<id>" strength <times>        zoom or punch-in: 1.5 = stronger, 0.7 = softer
  item.py set    "<video>" "<id>" words "<new words>"     caption or text (" / " starts a new line)
  item.py set    "<video>" "<id>" size <times>            caption or text: 1.25 = bigger, 0.8 = smaller
  item.py set    "<video>" "<id>" color "#RRGGBB"         caption or text
  item.py set    "<video>" "<id>" volume <decibels>       sound: 4 = louder, -4 = quieter
  item.py set    "<video>" "<id>" speed <times>           part of the video: 1.25 = faster, 0.8 = slower
  item.py style  "<video>" "<id>" '<look JSON>'          position, size, font, bold, see-through... (see EFFECTS.md)
  item.py effect "<video>" "<clip id>" <effect folder>   a new effect: tested on a copy, then put on that clip
  item.py font   "<Google Fonts family>" <weight> ["<video>" "<sample words>"]   a free font into THEIR fonts (a sample picture to compare)
  item.py check  "<video>" "<clip id>" "<reference picture>" [--at <seconds>] [--crop x,y,w,h]    the side-by-side (ONE try)
  item.py verdict "<video>" font=same size=same layout=differs color=same animation=same --done "<what you made>" [--still "<what differs>"]
  item.py caption "<video>" "<clip id>" on|off           captions on only that part (it is transcribed by itself)
  item.py captions "<video>" color "#RRGGBB" [size <times>]   EVERY saved caption of this one video at once (Undo takes it back)
  item.py namecard "<video>" "<name>" <seconds as the app shows> [--seconds N] [--follow]   a name card (--follow: it follows the head)
"""
import json
import os
import re
import subprocess
import textwrap
import sys

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]

import edit
import clipcaps as CLIP  # noqa: E402
import captions  # noqa: E402
import customfx  # noqa: E402
import kit  # noqa: E402
from livejob import jobs  # noqa: E402

HAND = edit.HAND
NAMES = {"sharpzoom": "Zoom", "punch": "Punch-in", "redzoom": "Color zoom"}


class No(Exception):
    pass


def duration_of(work):
    return float((jobs.read(os.path.join(work, "cuts.json"), {}) or {}).get("duration") or 0)


def look(work, plan=None):
    style = jobs.read(os.path.join(jobs.KIT, "style.json"), {}) or {}
    return edit.view(work, duration_of(work), plan, bool(style.get("add_captions")))


def find(view, ref):
    """The timeline item with this id as the app shows it: {"ref", "layer", "type", "name", "start", "end"}, or None."""
    for b in view.get("blocks") or []:
        if b.get("ref") == ref:
            kind = "Sound" if b["layer"] == "sound" else "Text" if b["layer"] == "text" else b["label"]
            return dict(ref=ref, layer=b["layer"], type=kind, fx=b["fx"], name=b["label"], start=b["start"], end=b["end"])
    for c in view.get("captions") or []:
        if c.get("ref") == ref:
            return dict(ref=ref, layer="captions", type="Caption", fx="caption", name=" ".join(c["lines"]), start=c["start"], end=c["end"])
    for i, p in enumerate(view.get("pieces") or []):
        if p.get("ref") == ref:
            return dict(ref=ref, layer="cut", type="Clip", fx="clip", name="Part %d" % (i + 1), start=p["start"], end=p["end"])
    return None


def locate(work, ref):
    """(file key, list inside it or None, index, path of the file) for the id "<source>:<index>:<time>"."""
    m = re.match(r"^(gags|cues|captions|fx\.[a-z]+):(\d+):(-?\d+(?:\.\d+)?)$", ref)
    if not m:
        raise No("that is not an item id")
    source, index, at = m.group(1), int(m.group(2)), float(m.group(3))
    key, _, sub = source.partition(".")
    path = HAND.files(work).get(key)
    data = HAND.read(path) if path else None
    items = entries(data, key, sub)
    near = [i for i, x in enumerate(items) if abs(edit.start_of(x, source) - at) < 0.002]
    if not near:
        raise No("that item has changed since it was selected: ask the user to select it again")
    return key, sub, index if index in near else near[0], path


def entries(data, key, sub):
    if key == "captions":
        return HAND.captions_in(data) if data else []
    if key == "fx":
        value = (data or {}).get(sub) or []
        return [value] if sub in ("endshrink", "fadeout") and value else value
    return data or []


def save(path, data):
    HAND.write(path, data)


def also_sound(work, key, fn):
    """Freezes and speed changes are listed for the sound too: keep both lists the same."""
    path = HAND.files(work).get("sfx")
    data = HAND.read(path) if path else None
    if data is not None and key in data:
        fn(data)
        save(path, data)


def change_item(work, ref, do, args):
    key, sub, i, path = locate(work, ref)
    data = HAND.read(path)
    items = entries(data, key, sub)
    x = items[i]
    gag = x.get("type", "text" if "text" in x and "file" not in x else "media") if key == "gags" else ""
    zoom = gag in NAMES
    words_ = gag in ("text", "slam", "box", "namecard") or key == "captions" or sub == "wordcaps"
    if do == "nudge":                                      # a little earlier or later, never outside the video
        source = key + ("." + sub if sub else "")
        at = edit.start_of(x, source)
        longest = sum(b - a for a, b in edit.kept(work, duration_of(work)))
        end = x.get("until", at + (x.get("dur") or 0.5)) if key == "gags" else x["end"] if key == "captions" else at + 0.5
        to = round(max(0.0, min(longest - min(end - at, longest), at + float(args[0]))), 3)
        if abs(to - at) < 0.01:
            raise No("it is already there")
        if sub in ("endshrink", "fadeout"):
            data[sub] = shifted(key, sub, x, to)
        else:
            items[i] = shifted(key, sub, x, to)
        if sub in ("freezes", "speeds"):
            also_sound(work, sub, lambda d: d[sub].__setitem__(i, list(items[i])) if i < len(d[sub]) else None)
        save(path, data)
        return to
    if do == "frame" and key == "gags" and x.get("type") == "broll":     # args: centre x, centre y (0-1), size (1 = full screen)
        s = min(1.0, max(0.2, float(args[2])))
        x["bx"], x["by"], x["bs"] = round(min(1.0, max(0.0, float(args[0]))), 3), round(min(1.0, max(0.0, float(args[1]))), 3), round(s, 3)
        if s >= 0.99 and abs(x["bx"] - 0.5) < 0.01 and abs(x["by"] - 0.5) < 0.01:
            for k_ in ("bx", "by", "bs"):
                x.pop(k_, None)
        save(path, data)
        return x["at"]
    if do in ("span", "split") and key == "gags" and x.get("type") == "broll":
        clip_len = None
        if x.get("src") is not None:
            import broll
            clip_len = (broll.look(x["file"]) or {}).get("length")
        if do == "span":                                   # args: start, end (as the timeline shows), seconds more into the clip
            a, b = base_time(work, float(args[0])), base_time(work, float(args[1]))
            if b - a < 0.3:
                raise No("a clip needs at least 0.3 seconds")
            if x.get("src") is not None:
                x["src"] = round(max(0.0, float(x["src"]) + float(args[2])), 3)
                if clip_len:
                    b = min(b, a + max(0.3, clip_len - x["src"]))
            x["at"], x["dur"] = round(a, 3), round(min(30.0, b - a), 3)
            save(path, data)
            return x["at"]
        cut = base_time(work, float(args[0])) - float(x["at"])     # split: at this time of the timeline
        if not 0.3 <= cut <= float(x.get("dur") or 3.0) - 0.3:
            raise No("move the line inside the clip, not at its ends")
        rest = dict(x, at=round(float(x["at"]) + cut, 3), dur=round(float(x.get("dur") or 3.0) - cut, 3))
        if x.get("src") is not None:
            rest["src"] = round(float(x["src"]) + cut, 3)
        x["dur"] = round(cut, 3)
        data.append(rest)
        save(path, data)
        return x["at"]
    if do == "remove":
        if key == "fx" and sub in ("endshrink", "fadeout"):
            del data[sub]
        else:
            del items[i]
        if sub in ("freezes", "speeds"):
            also_sound(work, sub, lambda d: d[sub].__delitem__(i) if i < len(d[sub]) else None)
    elif do == "length":
        long = float(args[0])
        if not 0.2 <= long <= 30:
            raise No("a length is between 0.2 and 30 seconds")
        if key == "cues":
            raise No("a sound's length can't be changed; it can be removed or made quieter")
        if key == "gags":
            if zoom and gag != "punch" and long < 0.6:
                raise No("a zoom needs at least 0.6 seconds")
            if "until" in x or gag in ("sharpzoom", "redzoom"):
                x["until"] = round(x["at"] + long, 3)
                x.pop("dur", None)
            else:
                x["dur"] = round(long, 3)
        elif key == "captions":
            x["end"] = round(x["start"] + long, 3)
        elif sub == "freezes":
            x[1] = max(1, round(long * edit.FPS))
            also_sound(work, sub, lambda d: d[sub].__setitem__(i, list(x)) if i < len(d[sub]) else None)
        elif sub == "wordcaps":
            x["dur"] = round(long, 3)
        elif sub == "runwords":
            x[1] = round(long, 3)
        elif sub == "stickers":
            x["b"] = round(x["a"] + long, 3)
        elif sub == "flashes":
            x[1] = max(1, round(long * edit.FPS))
        elif sub == "minis":
            x[2] = round(x[0] + long, 3)
            x[1] = min(x[1], x[2])
        else:
            x[1] = round(x[0] + long, 3)
            if sub == "speeds":
                also_sound(work, sub, lambda d: d[sub].__setitem__(i, list(x)) if i < len(d[sub]) else None)
    elif sub == "custom" and do in ("strength", "color", "size", "speed", "param"):
        meta = customfx.read(customfx.folder_of(work, x[2]), load=False)[0]
        now = customfx.settings(meta, x[3] if len(x) > 3 else None)
        name, value = (args[0], args[1]) if do == "param" else (do, args[0])
        if name not in now:
            raise No("this effect has the settings: " + ", ".join(now))
        if isinstance(now[name], str):
            if not re.match(r"^#[0-9A-Fa-f]{6}$", value):
                raise No("write the color like #FFD400")
            value = value.upper()
        else:                                              # strength, size and speed are "times"; param is the value
            value = round(float(value) if do == "param" else now[name] * float(value), 3)
        items[i] = [x[0], x[1], x[2], dict(x[3] if len(x) > 3 else {}, **{name: value})]
    elif do == "look" and words_ and sub != "wordcaps":
        x["look"] = dict(x.get("look") or {}, **captions.clean_look(json.loads(args[0])))
    elif do == "strength" and zoom:
        times = float(args[0])
        if not 0.2 <= times <= 3:
            raise No("strength is between 0.2 and 3 times")
        style = kit.STYLE["gags"]
        if gag == "punch":
            x["zoom"] = round(1 + (x.get("zoom", style["punch"]["scale"]) - 1) * times, 3)
        else:
            x["zoom"] = round(x.get("zoom", style["zoom"]["amount"]) * times, 3)
    elif do == "words" and words_:
        text = " ".join(args[0].split())[:200]
        if not text:
            raise No("write the new words")
        if key == "captions":
            x["lines"] = [p.strip() for p in text.split(" / ") if p.strip()]
        else:
            x["text"] = text
    elif do == "size" and words_ and sub != "wordcaps":
        times = float(args[0])
        if not 0.4 <= times <= 2.5:
            raise No("size is between 0.4 and 2.5 times")
        if key == "captions":
            x["scale"] = round(x.get("scale", 1) * times, 3)
        elif gag == "namecard":                           # its size is "times the usual", not pixels
            x["size"] = round(min(3.0, max(0.5, float(x.get("size", 1.0)) * times)), 3)
        else:
            style = kit.STYLE["gags"]
            usual = style["box"]["size"] if gag == "box" else style["slam"]["max_size"] if gag == "slam" else \
                style["pop"]["stacked_size"] if x.get("stack", style["pop"]["stacked"]) else style["pop"]["max_size"]
            x["size"] = int(round(x.get("size", usual) * times))
    elif do == "color" and (key == "captions" or gag in ("text", "slam", "namecard")):
        if not re.match(r"^#[0-9A-Fa-f]{6}$", args[0]):
            raise No("write the color like #FFD400")
        x["color"] = args[0].upper()
    elif do == "position" and gag == "namecard":          # args: dx dy (fractions of the frame), a moving card stays on its path
        if x.get("path"):
            raise No("this card follows a head: remove the following first")
        x["cx"] = round(min(0.92, max(0.08, float(x.get("cx", 0.3)) + float(args[0]))), 3)
        x["cy"] = round(min(0.95, max(0.05, float(x.get("cy", 0.25)) + float(args[1]))), 3)
    elif do == "place" and gag in ("namecard", "text"):   # moved and sized with fingers in the preview: centre x, centre y (0-1), size times
        cx, cy, times = float(args[0]), float(args[1]), float(args[2])
        if gag == "namecard":
            if x.get("path"):
                raise No("this card follows a head: remove the following first")
            x["cx"], x["cy"] = round(min(0.97, max(0.03, cx)), 3), round(min(0.97, max(0.03, cy)), 3)
            x["size"] = round(min(3.0, max(0.5, float(x.get("size", 1.0)) * times)), 3)
        else:
            style = kit.STYLE["gags"]
            usual = style["pop"]["stacked_size"] if x.get("stack", style["pop"]["stacked"]) else style["pop"]["max_size"]
            x["x"], x["y"] = round(min(0.97, max(0.03, cx)), 3), round(min(0.97, max(0.03, cy)), 3)
            if abs(times - 1) > 0.01:
                x["size"] = int(round(min(usual * 3, max(usual * 0.3, x.get("size", usual) * times))))
    elif do == "follow" and gag == "namecard":            # args: "on" | "off"
        if args[0] == "off":
            x.pop("path", None)
        else:
            x["path"] = follow_path(work, x)
    elif do == "volume" and key == "cues":
        x[2] = round(max(-40.0, min(0.0, float(x[2]) + float(args[0]))), 1)
    else:
        raise No("this command doesn't make that change: use `item.py style` or a new effect (EFFECTS.md)")
    save(path, data)


def base_time(work, t_final):
    """A time in the finished video (as the timeline shows it) -> the time on the cut that the effect files use."""
    keep = edit.kept(work, duration_of(work))
    paths = HAND.files(work)
    freezes, speeds = edit.timing(HAND.read(paths.get("fx")), HAND.read(paths.get("sfx")))
    lo, hi = 0.0, sum(b - a for a, b in keep)
    for _ in range(40):
        mid = (lo + hi) / 2
        if edit.final_time(mid, freezes, speeds) < t_final:
            lo = mid
        else:
            hi = mid
    return round((lo + hi) / 2, 3)


def add_namecard(work, text, t_final, dur=3.0, cx=0.3, cy=0.25):
    """A new name card at this time of the timeline, made by the app (no AI), with Undo. Returns what to highlight."""
    text = " ".join(str(text).split())[:40]
    if not text:
        raise No("write the name")
    before = look(work)
    if not before:
        raise No("no video yet")
    at = base_time(work, max(0.0, min(float(t_final), before["length"] - 0.5)))
    long = round(min(max(float(dur), 0.5), 30.0, max(0.5, before["length"] - float(t_final))), 3)
    path = HAND.files(work)["gags"]
    made = []

    def put():
        data = HAND.read(path) or []
        if not isinstance(data, list):
            raise No("this video's effects file is not a list")
        data.append({"type": "namecard", "text": text, "at": at, "dur": long, "cx": round(float(cx), 3), "cy": round(float(cy), 3)})
        made.append(len(data) - 1)
        save(path, data)

    HAND.record(work, put)
    ref = "gags:%d:%.3f" % (made[0], at)
    after = look(work)
    now = find(after or {}, ref)
    if not now:
        raise No("it could not be shown")
    return dict(now, removed=False, was=[now["start"], now["end"]])


def add_text(work, text, t_final, dur=2.0):
    """A text pop on the video at this time of the timeline, made by the app (no AI), with Undo."""
    text = " ".join(str(text).split())[:80]
    if not text:
        raise No("write the text")
    before = look(work)
    if not before:
        raise No("no video yet")
    t_final = max(0.0, min(float(t_final), before["length"] - 0.5))
    long = round(min(max(float(dur), 0.5), 30.0, max(0.5, before["length"] - t_final)), 3)
    at = base_time(work, t_final)
    path = HAND.files(work)["gags"]
    made = []

    def put():
        data = HAND.read(path) or []
        if not isinstance(data, list):
            raise No("this video's effects file is not a list")
        data.append({"type": "text", "text": text, "at": at, "dur": long, "by": "app"})
        made.append(len(data) - 1)
        save(path, data)

    HAND.record(work, put)
    ref = "gags:%d:%.3f" % (made[0], at)
    now = find(look(work) or {}, ref)
    if not now:
        raise No("it could not be shown")
    return dict(now, removed=False, was=[now["start"], now["end"]])


ZOOM_SHAPES = {          # ramp in, hold, ease out (seconds); the hold is what is left of the length
    "in": lambda d: (0.5, max(0.0, d - 0.55), 0.05),        # push in, stays in, quick cut back
    "out": lambda d: (0.05, 0.1, max(0.3, d - 0.15)),       # starts close, slowly pulls back
    "inout": lambda d: (0.5, max(0.0, d - 1.0), 0.5),       # in, hold, back out
}


def add_zoom(work, t_final, shape="inout", amount=0.2, dur=2.0):
    """A zoom on the face at this time of the timeline, made by the app (no AI), with Undo. Returns what to highlight."""
    if shape not in ZOOM_SHAPES:
        raise No("unknown zoom")
    before = look(work)
    if not before:
        raise No("no video yet")
    t_final = max(0.0, min(float(t_final), before["length"] - 0.5))
    dur = round(min(max(float(dur), 0.6), 10.0, max(0.6, before["length"] - t_final)), 3)
    ramp, hold, out = ZOOM_SHAPES[shape](dur)
    at = base_time(work, t_final)
    path = HAND.files(work)["gags"]
    made = []

    def put():
        data = HAND.read(path) or []
        if not isinstance(data, list):
            raise No("this video's effects file is not a list")
        data.append({"type": "sharpzoom", "at": at, "zoom": round(min(max(float(amount), 0.03), 0.6), 3), "ramp": ramp, "hold": round(hold, 3), "out": round(out, 3), "smooth": True, "by": "app"})
        made.append(len(data) - 1)
        save(path, data)

    HAND.record(work, put)
    ref = "gags:%d:%.3f" % (made[0], at)
    now = find(look(work) or {}, ref)
    if not now:
        raise No("it could not be shown")
    return dict(now, removed=False, was=[now["start"], now["end"]])


def follow_path(work, x):
    """Where the person's head is during this card: [[seconds from its start, cx, cy], ...] (see follow.py)."""
    import follow
    return follow.path(work, x)


def change_clip(work, ref, do, args):
    m = re.match(r"^clip:(\d+(?:\.\d+)?):(\d+(?:\.\d+)?)$", ref)
    a, b = float(m.group(1)), float(m.group(2))
    keep = edit.kept(work, duration_of(work))
    if not any(x - 0.002 <= a and b <= y + 0.002 for x, y in keep):
        raise No("that part has changed since it was selected: ask the user to select it again")
    if do == "remove":
        edit.change(work, "cut", a, b)
    elif do == "length":
        long = float(args[0])
        if not 0.2 <= long < b - a - 0.02:
            raise No("a part can only be made shorter (now %.2f seconds)" % (b - a))
        edit.change(work, "cut", a + long, b)
    elif do == "move":
        parts = HAND.clips(keep, HAND.hand(work)["splits"])
        at = next((i for i, p in enumerate(parts) if abs(p[0] - a) < 0.01), 0)
        to = {"earlier": at - 1, "later": at + 1, "first": 0, "last": len(parts) - 1}.get(args[0])
        if to is None:
            raise No("move it earlier, later, first or last")
        edit.change(work, "move", parts[at], to)
    elif do == "speed":
        times = float(args[0])
        if not 0.5 <= times <= 2:
            raise No("speed is between 0.5 and 2 times")
        paths = HAND.files(work)
        fx, sfx = (HAND.read(paths.get(k)) for k in ("fx", "sfx"))
        if fx is None or sfx is None:
            raise No("this video can't change speed yet: it has no effects pass")
        base = [round(HAND.to_base(keep, a), 3), round(HAND.to_base(keep, b, True), 3)]
        for key, data in (("fx", fx), ("sfx", sfx)):
            rest = [s for s in data.get("speeds") or [] if s[1] <= base[0] + 0.002 or s[0] >= base[1] - 0.002]
            data["speeds"] = sorted(rest + ([[base[0], base[1], times, "keep"]] if times != 1 else []))
            save(paths[key], data)
    else:
        raise No("that change can't be made to a part of the video")


def said(work, a, b):
    words = jobs.read(os.path.join(work, "words.json")) or []
    text = " ".join(str(w["word"]).strip() for w in words if a <= (w["start"] + w["end"]) / 2 < b)
    return '"%s"' % (text[:40] + ("…" if len(text) > 40 else "")) if text else "at recording %.1f s" % a


def extend(work, ref, more):
    """A part of the video made longer: the recording that follows it comes back."""
    a, b = (float(x) for x in ref.split(":")[1:3])
    keep, duration = edit.kept(work, duration_of(work)), duration_of(work)
    was = find(look(work) or {}, ref)
    if not was:
        raise No("gone")
    limit = min([x for x, y in keep if x >= b - 0.002] + [duration])
    if limit - b < 0.05:
        raise No("no room")
    edit.change(work, "restore", b, min(limit, b + more))
    after = look(work)
    now = next((find(after, p["ref"]) for p in after["pieces"] if p["src"][0] - 0.01 <= a < p["src"][1]), None)
    return dict(now or was, removed=False, was=[was["start"], was["end"]])


# effects switched off wait in off.json, timed on the recording, so cuts and moves in between don't matter
def shifted(key, sub, x, to):
    """The entry x starting at cut time `to`."""
    if key == "gags":
        d = to - x["at"]
        return dict(x, at=round(to, 3), **({"until": round(x["until"] + d, 3)} if "until" in x else {}))
    if key == "captions":
        return dict(x, start=round(to, 3), end=round(to + x["end"] - x["start"], 3))
    if sub == "stickers":
        return dict(x, a=round(to, 3), b=round(to + x["b"] - x["a"], 3))
    if sub == "wordcaps":
        return dict(x, t=round(to, 3))
    d = to - x[0]
    moved = [round(to, 3)] + list(x[1:])
    if sub not in ("freezes", "flashes", "runwords") and key != "cues":
        moved[1] = round(x[1] + d, 3)
        if sub == "minis":
            moved[2] = round(x[2] + d, 3)
    return moved


def switch(work, ref, do):
    path = os.path.join(work, "off.json")
    off = HAND.read(path) or []
    keep = edit.kept(work, duration_of(work))
    if do == "off":
        was = find(look(work) or {}, ref)
        if not was or ref.startswith(("clip:", "captions:", "off:")):
            raise No("only an effect, sound or text can be switched off")
        key, sub, i, file = locate(work, ref)
        data = HAND.read(file)
        x = entries(data, key, sub)[i]
        at = edit.start_of(x, key + ("." + sub if sub else ""))
        off.append({"key": key, "sub": sub, "item": x, "src": round(HAND.to_source(keep, at), 3), "layer": was["layer"],
                    "fx": was["fx"], "label": was["name"], "long": round(was["end"] - was["start"], 3)})
        change_item(work, ref, "remove", [])
    else:
        m = re.match(r"^off:(\d+):", ref)
        n = int(m.group(1)) if m else -1
        if not 0 <= n < len(off):
            raise No("gone")
        r = off.pop(n)
        if do == "on":
            if not any(a - 0.002 <= r["src"] < b for a, b in keep):
                raise No("that part of the video is cut now")
            key, sub = r["key"], r["sub"]
            x = shifted(key, sub, r["item"], HAND.to_base(keep, r["src"]))
            for k in [key] + (["sfx"] if sub in ("freezes", "speeds") else []):
                file = HAND.files(work).get(k)
                data = HAND.read(file) if file else None
                if data is None:
                    continue
                if sub in ("endshrink", "fadeout"):
                    data[sub] = x
                else:
                    items = data.setdefault(sub, []) if sub else HAND.captions_in(data) if k == "captions" else data
                    items = items["gags"] if isinstance(items, dict) else items
                    items.append(x)
                    if k != "gags":
                        items.sort(key=lambda y: y["start"] if isinstance(y, dict) and "start" in y else
                                   y.get("a", y.get("t", 0)) if isinstance(y, dict) else y[0])
                save(file, data)
    HAND.write(path, off)


def own_caption(work, ref, do, args, was):
    """Words, color, size, timing of one caption made on a single clip, or taking it away."""
    ident = ref.split(":")[1]

    def change():
        data = CLIP.read(work)
        c = next((c for c in data["captions"] if c["id"] == ident), None)
        if not c:
            raise No("that caption has changed: ask the user to select it again")
        if do == "remove":
            data["captions"].remove(c)
        elif do == "words":
            text = " ".join(" ".join(args).split())[:200]
            if not text:
                raise No("write the new words")
            c["lines"] = textwrap.wrap(text, 26) or [text]
        elif do == "look":
            c["look"] = dict(c.get("look") or {}, **captions.clean_look(json.loads(args[0])))
        elif do == "color" and re.match(r"^#[0-9A-Fa-f]{6}$", args[0] if args else ""):
            c["color"] = args[0].upper()
        elif do == "size":
            c["scale"] = round(min(2.5, max(0.4, c.get("scale", 1) * float(args[0]))), 3)
        elif do == "nudge":
            by = max(-c["a"], float(args[0]))
            c.update(a=round(c["a"] + by, 3), b=round(c["b"] + by, 3), words=[])
        elif do == "length":
            c.update(b=round(c["a"] + min(30.0, max(0.2, float(args[0]))), 3), words=[])
        else:
            raise No("a caption can get new words, a color, a size, another time, or be removed")
        if do in ("nudge", "length") and CLIP.covered(data, c["a"], c["b"], True) < c["b"] - c["a"] - 0.01:
            x, y = c["a"], c["b"]                             # it reaches past its clip: those seconds show it too
            CLIP.set_range(data, x, y, True)
        CLIP.write(work, data)

    HAND.record(work, change)
    after = look(work)
    now = next((find(after, c["ref"]) for c in after.get("captions") or [] if c.get("ref") == ref), None)
    mark = now or dict(was, ref=None)
    return dict(mark, removed=do == "remove", was=[was["start"], was["end"]])


def apply(work, ref, do, args):
    """One change to one item, with Undo. Returns what to highlight on the timeline (final times)."""
    before = look(work)
    was = find(before or {}, ref)
    if not was:
        raise No("that item has changed since it was selected: ask the user to select it again")
    if ref.startswith("clipcap:"):
        return own_caption(work, ref, do, args, was)
    if do in ("off", "on") or ref.startswith("off:"):
        if do not in ("off", "on", "remove") or (do == "off") == ref.startswith("off:"):
            raise No("switch it on first" if ref.startswith("off:") else "it is already on")
        HAND.record(work, lambda: switch(work, ref, do))
        after = look(work)
        hit = next((b for b in after.get("blocks") or [] if abs(b["start"] - was["start"]) < 0.05 and b["fx"] == was.get("fx")
                    and bool(b.get("off")) == (do == "off") and b.get("ref")), None)
        mark = find(after, hit["ref"]) if hit and do != "remove" else None
        return dict(mark or dict(was, ref=None), removed=do == "remove", was=[was["start"], was["end"]])
    if ref.startswith("clip:"):
        if do == "speed":
            HAND.record(work, lambda: change_clip(work, ref, do, args))
        else:
            change_clip(work, ref, do, args)            # a cut keeps its own Undo step
    else:
        moved = []
        HAND.record(work, lambda: moved.append(change_item(work, ref, do, args)))
        if do in ("nudge", "span", "split", "frame"):               # its id carries the time, which changed
            source, index, _ = ref.split(":")
            ref = "%s:%s:%.3f" % (source, index, moved[0])
    after = look(work)
    now = None
    if do != "remove" and ref.startswith("clip:"):
        a = float(ref.split(":")[1])
        now = next((find(after, p["ref"]) for p in after["pieces"] if abs(p["src"][0] - a) < 0.01), None)
    elif do != "remove":
        source, index, at = ref.split(":")
        same = [r for r in [b.get("ref") for b in (after.get("blocks") or []) + (after.get("captions") or [])]
                if r and r.split(":")[0] == source and r.split(":")[2] == at]
        now = find(after, ref if ref in same else same[0]) if same else None
    mark = now or dict(was, ref=None, end=min(was["end"], after["length"]), start=min(was["start"], after["length"]))
    return dict(mark, removed=do == "remove", was=[was["start"], was["end"]])


def all_captions(work, args):
    """One look for every saved caption of this video: color and/or size."""
    changes = dict(zip(args[::2], args[1::2]))
    if not changes or len(args) % 2 or set(changes) - {"color", "size"}:
        raise No("write: color #RRGGBB and/or size <times>")
    if "color" in changes and not re.match(r"^#[0-9A-Fa-f]{6}$", changes["color"]):
        raise No("write the color like #FFD400")
    times = float(changes.get("size", 1))
    if not 0.4 <= times <= 2.5:
        raise No("size is between 0.4 and 2.5 times")
    path = HAND.files(work).get("captions")
    data = HAND.read(path) if path else None
    own = CLIP.read(work)
    data = data or []
    if not HAND.captions_in(data) and not own["captions"]:
        raise No("this video has no saved captions yet")

    def paint():
        for c in HAND.captions_in(data) + own["captions"]:
            if "color" in changes:
                c["color"] = changes["color"].upper()
            if "size" in changes:
                c["scale"] = round(c.get("scale", 1) * times, 3)
        if HAND.captions_in(data):
            save(path, data)
        if own["captions"]:
            CLIP.write(work, own)

    HAND.record(work, paint)
    return len(HAND.captions_in(data)) + len(own["captions"])


def reference(argv, reply):
    """The font, check and verdict commands."""
    import server
    import check
    import userfonts
    do, args = argv[0], argv[1:]
    opts = {}
    for flag in ("--at", "--crop", "--done", "--still"):
        if flag in args:
            n = args.index(flag)
            opts[flag[2:]], args = " ".join(args[n + 1:n + 2]), args[:n] + args[n + 2:]

    def folder(video):
        work = server.editor.workdir(video) if server.SAFE_NAME.match(video) else None
        if not work or not os.path.isdir(work):
            raise No("there is no video with that name")
        return work

    try:
        if do == "font" and len(args) in (2, 4):
            got = userfonts.get(args[0], args[1])
            print('DONE: the font file is %s (in their fonts). Use it as "font": "%s" in item.py style.' % (got, got))
            if len(args) == 4:
                import captions
                import subprocess
                work = folder(args[2])
                os.makedirs(os.path.join(work, "refs"), exist_ok=True)
                words = " ".join(args[3].split())[:40]
                ass, out = os.path.join(work, "refs", "sample.ass"), os.path.join(work, "refs", "sample-%s.png" % got.rsplit(".", 1)[0])
                cap = {"start": 0, "end": 5, "lines": [words], "look": {"font": got, "pos": "center", "size": 6.0, "outline": 0}}
                captions.write_ass(ass, [cap], 0, 5, 1280, 480)
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=0x802060:s=1280x480:d=1", "-vf",
                                captions.ass_filter(ass), "-frames:v", "1", out], check=True, timeout=60)
                print("Sample (Read it and compare with their picture): %s" % out)
            return 0
        if do == "check" and len(args) == 3:
            work = folder(args[0])
            out = check.draw(work, args[0], args[1], args[2], float(opts["at"]) if opts.get("at") else None, opts.get("crop"))
            print("SIDE BY SIDE (reference left, result right, moments of the animation underneath): %s\n"
                  "Read it now. Judge honestly: font, size, layout, color, animation. Then ONE command and end your turn:\n"
                  '  python3 review/item.py verdict "%s" font=same|differs size=.. layout=.. color=.. animation=.. --done "<what you made>" '
                  '--still "<what is still different, one plain sentence>"\nDo not change anything else, whatever you see.' % (out, args[0]))
            return 0
        if do == "verdict" and len(args) == 6:
            work = folder(args[0])
            marks = dict(a.split("=", 1) for a in args[1:] if "=" in a)
            print("ANSWERED in the app with the side-by-side: %s\nEND YOUR TURN now: no other command, no summary."
                  % check.verdict(work, args[0], marks, opts.get("done", ""), opts.get("still", "")))
            return 0
        print(__doc__)
        return 2
    except (No, check.No, userfonts.Bad, ValueError, OSError, KeyError) as e:
        print("NOT DONE: %s" % e)
        return 1


def main(argv):
    reply = None
    if "--reply" in argv:                                  # the answer to the user goes out with the change
        i = argv.index("--reply")
        reply, argv = " ".join(argv[i + 1:i + 2]), argv[:i] + argv[i + 2:]
    if argv[:1] in (["font"], ["check"], ["verdict"]):
        return reference(argv, reply)
    if argv[:1] in (["captions"], ["caption"], ["style"], ["effect"]) and len(argv) > 1:
        import server
        import check
        work = server.editor.workdir(argv[1]) if server.SAFE_NAME.match(argv[1]) else None
        if work and os.path.isdir(work):
            try:
                check.locked(work, argv[1])
            except check.No as e:
                print("NOT DONE: %s" % e)
                return 1
        if reply and check.has_reference(argv[1]):         # "done" is only said by the check
            reply = None
            argv_note = 'NOT ANSWERED YET: this request has a reference picture. Now run item.py check "%s" "<clip id>" "<picture>", look at it, then item.py verdict.' % argv[1]
            print(argv_note)
    if argv[:1] == ["captions"] and len(argv) >= 4:
        import server
        import askchat
        video = argv[1]
        work = server.editor.workdir(video) if server.SAFE_NAME.match(video) else None
        try:
            if not work or not os.path.isdir(work):
                raise No("there is no video with that name")
            if server.livejob.live_job():
                raise No("the video is being made right now")
            count = all_captions(work, argv[2:])
        except (No, ValueError, OSError, KeyError, TypeError) as e:
            print("NOT DONE: %s" % e)
            return 1
        server.plan_hand_cuts(video, work)
        first = next((c for c in look(work).get("captions") or [] if c.get("ref")), None)
        if first:
            askchat.set_mark(video, dict(find(look(work), first["ref"]), removed=False, was=[first["start"], first["end"]]))
        print("DONE: all %d captions of this video changed. The app shows it." % count)
        if reply:
            import talk
            if not talk.main(["reply", video, reply]):
                print("Your answer is in the app. END YOUR TURN now: no other command, no summary.")
        return 0
    if argv[:1] == ["caption"] and len(argv) == 4 and argv[3] in ("on", "off"):
        import server
        import clipjob
        video, ref, on = argv[1], argv[2], argv[3] == "on"
        work = server.editor.workdir(video) if server.SAFE_NAME.match(video) else None
        try:
            if not work or not os.path.isdir(work) or not ref.startswith("clip:"):
                raise No("there is no video with that name, or that is not a clip id")
            if server.livejob.live_job():
                raise No("the video is being made right now")
            ranges, label = clipjob.target(work, ref, False)
            made, lang = clipjob.run(work, ranges, label, False, {"rid": "ai%d" % os.getpid()}) if on else ([], "")
            answer, mark = clipjob.apply(work, ref, ranges, on, made, lang, label, False)
        except (No, clipjob.No, ValueError, OSError, KeyError, TypeError) as e:
            print("NOT DONE: %s" % e)
            return 1
        server.plan_hand_cuts(video, work)
        import askchat
        askchat.set_mark(video, mark)
        print(answer)
        if reply:
            import talk
            if not talk.main(["reply", video, answer]):
                print("Your answer is in the app. END YOUR TURN now: no other command, no summary.")
        return 0
    name = ""
    if "--name" in argv:                                   # what a saved look is called in My effects
        n = argv.index("--name")
        name, argv = " ".join(argv[n + 1:n + 2]), argv[:n] + argv[n + 2:]
    if argv[:1] in (["style"], ["effect"]) and len(argv) == 4:
        import server
        import askchat
        import captions
        import clipjob
        import effects
        do, video, ref, what = argv
        work = server.editor.workdir(video) if server.SAFE_NAME.match(video) else None
        try:
            if not work or not os.path.isdir(work):
                raise No("there is no video with that name")
            if server.livejob.live_job():
                raise No("the video is being made right now")
            if do == "effect":
                folder = os.path.realpath(os.path.expanduser(what))
                answer, mark = effects.add(work, ref, folder, os.path.basename(folder))
            else:
                look_ = captions.clean_look(json.loads(what))
                if ref.startswith("clip:"):
                    answer, mark = clipjob.style_clip(work, ref, look_, {"rid": "ai%d" % os.getpid()})
                else:
                    mark, answer = apply(work, ref, "look", [json.dumps(look_)]), "Done: new look."
                if look_.get("font") or look_.get("layout") == "stack":
                    answer += ' Saved in My effects as "%s".' % effects.save_look(look_, name)
        except (No, effects.No, clipjob.No, ValueError, OSError, KeyError, TypeError, IndexError) as e:
            print("NOT DONE: %s" % e)
            return 1
        server.plan_hand_cuts(video, work)
        askchat.set_mark(video, mark)
        print(answer)
        if reply:
            import talk
            if not talk.main(["reply", video, answer + " " + reply if not reply.lower().startswith("done") else reply]):
                print("Your answer is in the app. END YOUR TURN now: no other command, no summary.")
        return 0
    if argv[:1] == ["namecard"] and len(argv) >= 4:         # built in: no effect code, no AI work
        import server
        import askchat
        follow = "--follow" in argv
        argv = [a for a in argv if a != "--follow"]
        secs = 3.0
        if "--seconds" in argv:
            n = argv.index("--seconds")
            secs, argv = float(argv[n + 1]), argv[:n] + argv[n + 2:]
        video, text = argv[1], argv[2]
        work = server.editor.workdir(video) if server.SAFE_NAME.match(video) else None
        extra = ""
        try:
            if not work or not os.path.isdir(work):
                raise No("there is no video with that name")
            if server.livejob.live_job():
                raise No("the video is being made right now")
            mark = add_namecard(work, text, float(argv[3]), secs)
            HAND.tag(work, 'added the name card "%s" at %d:%02d' % (" ".join(text.split())[:30], mark["start"] // 60, mark["start"] % 60))
            if follow:
                try:
                    mark = apply(work, mark["ref"], "follow", ["on"])
                except (No, OSError, subprocess.SubprocessError) as e:
                    extra = " I could not make it follow his head: %s." % e
        except (No, ValueError, OSError, KeyError, TypeError, IndexError) as e:
            print("NOT DONE: %s" % e)
            return 1
        server.plan_hand_cuts(video, work)
        askchat.set_mark(video, mark)
        answer = 'Done: the name card "%s" is on the video at %d:%02d.%s' % (" ".join(text.split())[:30], mark["start"] // 60, mark["start"] % 60, extra)
        print(answer)
        if reply:
            import talk
            if not talk.main(["reply", video, answer]):
                print("Your answer is in the app. END YOUR TURN now: no other command, no summary.")
        return 0
    if argv[:1] == ["show"] and len(argv) == 2:            # the clips and their ids
        import server
        work = server.editor.workdir(argv[1]) if server.SAFE_NAME.match(argv[1]) else None
        view = work and os.path.isdir(work) and look(work)
        if not view:
            print("NOT DONE: there is no video with that name")
            return 1
        for i, p in enumerate(view.get("pieces") or []):
            said_ = " ".join(" ".join(c["lines"]) for c in view.get("captions") or [] if p["start"] <= c["start"] < p["end"])
            print('clip %d  id %s  %.2f-%.2f s  %s' % (i + 1, p.get("ref"), p["start"], p["end"], said_[:60]))
        return 0
    need = {"show": 0, "remove": 0, "length": 1, "set": 2, "move": 1}
    if argv[:1] == ["set"] and argv[3:4] == ["param"] and len(argv) == 6:
        need["set"] = 3
    if len(argv) < 3 or argv[0] not in need or len(argv) != 3 + need[argv[0]]:
        print(__doc__)
        return 2
    do, video, ref, args = argv[0], argv[1], argv[2], argv[3:]
    import server                                          # here: the panel imports this file too
    import askchat
    work = server.editor.workdir(video) if server.SAFE_NAME.match(video) else None
    try:
        if not work or not os.path.isdir(work):
            raise No("there is no video with that name")
        if do == "show":
            it = find(look(work) or {}, ref)
            if not it:
                raise No("that item is not on the timeline any more")
            extra = ""
            if not ref.startswith("clip:"):
                key, sub, i, path = locate(work, ref)
                extra = json.dumps(entries(HAND.read(path), key, sub)[i], ensure_ascii=False)
            print("%s \"%s\" %.2f-%.2f s as shown (%.2f s long) %s" % (it["type"], it["name"], it["start"], it["end"], it["end"] - it["start"], extra))
            return 0
        if server.livejob.live_job():
            raise No("the video is being made right now")
        if do == "set":
            do, args = args[0], args[1:]
            if do not in ("strength", "words", "size", "color", "volume", "speed", "param"):
                raise No("that can't be set")
        if do == "move" and not ref.startswith("clip:"):
            raise No("only a part of the video can be moved")
        mark = apply(work, ref, do, args)
    except (No, ValueError, OSError, KeyError, IndexError, TypeError) as e:
        print("NOT DONE: %s" % e)
        return 1
    server.plan_hand_cuts(video, work)
    askchat.set_mark(video, mark)
    print("DONE: only this item changed (%s %.2f-%.2f s before; %s). The app shows it and highlights it."
          % (mark["type"], mark["was"][0], mark["was"][1],
             "now removed" if mark["removed"] else "now %.2f-%.2f s" % (mark["start"], mark["end"])))
    if reply:
        import talk
        if not talk.main(["reply", video, reply]):
            print("Your answer is in the app. END YOUR TURN now: no other command, no summary.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
