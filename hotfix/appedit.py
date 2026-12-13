"""Instant edits: what the app does by itself, with no AI, when a button is tapped on the picked item. Each one is saved
like the AI's edits (same tools, same Undo) and noted, so the editor hears about it with the next message and never
undoes it. The notes live on the Undo steps themselves (handcuts.tag): what is undone is no longer reported as done."""
import os

import edit
import item
from livejob import jobs

HAND = edit.HAND
STEP = 0.2                                              # shorter / longer: this much of its length
NUDGE = 0.25                                            # earlier / later: this many seconds (a clip moves one place)
COLORS = ("#FFD400", "#7AD9B6", "#FF6B6B", "#FFFFFF")
SETS = {"stronger": ("strength", 1.25), "softer": ("strength", 0.8), "bigger": ("size", 1.25), "smaller": ("size", 0.8),
        "louder": ("volume", 4), "quieter": ("volume", -4)}
MOVES = {"up": (0, -0.06), "down": (0, 0.06), "left": (-0.08, 0), "right": (0.08, 0)}       # a name card: this much of the frame
DOES = ("remove", "shorter", "longer", "off", "on", "words", "color", "faster", "earlier", "later", "follow", "unfollow") + tuple(SETS) + tuple(MOVES) + ("span", "split", "frame", "place")


def clock(t):
    return "%d:%02d" % (t // 60, t % 60)


def run(work, ref, do, text=""):
    """One instant edit. Returns what to highlight; item.No(why) / ValueError when it can't be done."""
    if do not in DOES:
        raise item.No("unknown edit")
    view = item.look(work) or {}
    it = item.find(view, ref)
    if not it:
        raise item.No("gone")
    long = it["end"] - it["start"]
    clip = ref.startswith("clip:")
    said = ""
    if clip:
        a, b = (float(x) for x in ref.split(":")[1:3])
        long = b - a
        said = " " + item.said(work, a, b)
    if do in ("earlier", "later") and clip:
        mark = item.apply(work, ref, "move", [do])
    elif do in ("earlier", "later"):
        if ref.startswith("off:"):
            raise item.No("switch it on first")
        mark = item.apply(work, ref, "nudge", [str(-NUDGE if do == "earlier" else NUDGE)])
    elif do == "shorter":
        mark = item.apply(work, ref, "length", ["%.3f" % (long * (1 - STEP))])
    elif do == "longer" and clip:
        mark = item.extend(work, ref, long * STEP)
    elif do == "longer":
        mark = item.apply(work, ref, "length", ["%.3f" % min(30.0, long * (1 + STEP))])
    elif do == "faster":
        mark = item.apply(work, ref, "speed", ["1.25"])
    elif do == "words":
        mark = item.apply(work, ref, "words", [text])
    elif do == "color" and ref.startswith("fx.custom:"):
        n = int(ref.split(":")[1])
        data = jobs.read(edit.HAND.files(work)["fx"]) or {}
        old = str((data["custom"][n][3] or {}).get("color", "")).upper()
        mark = item.apply(work, ref, "color", [COLORS[(COLORS.index(old) + 1) % len(COLORS)] if old in COLORS else COLORS[0]])
    elif do == "color":
        now = next((str(c.get("color", "")).upper() for c in view.get("captions") or [] if c.get("ref") == ref), "")
        new = COLORS[(COLORS.index(now) + 1) % len(COLORS)] if now in COLORS else COLORS[0]
        mark = item.apply(work, ref, "color", [new])
    elif do in SETS:
        mark = item.apply(work, ref, SETS[do][0], [str(SETS[do][1])])
    elif do in MOVES:
        mark = item.apply(work, ref, "position", [str(v) for v in MOVES[do]])
    elif do == "span":                                     # a b-roll clip dragged or trimmed: "start,end,shift"
        mark = item.apply(work, ref, "span", [str(float(v)) for v in str(text).split(",")[:3]])
    elif do == "frame":                                    # moved or resized in the preview: "x,y,size"
        mark = item.apply(work, ref, "frame", [str(float(v)) for v in str(text).split(",")[:3]])
    elif do == "place":                                    # a name card or text moved and sized with fingers: "x,y,size times"
        mark = item.apply(work, ref, "place", [str(float(v)) for v in str(text).split(",")[:3]])
    elif do == "split":                                    # at this time of the timeline
        mark = item.apply(work, ref, "split", [str(float(text))])
    elif do in ("follow", "unfollow"):
        mark = item.apply(work, ref, "follow", ["on" if do == "follow" else "off"])
    else:
        mark = item.apply(work, ref, do, [])             # remove, off, on
    what = {"remove": "removed", "off": "turned off", "on": "turned back on", "words": "changed the words of"}.get(do) \
        or "made %s" % do if do not in ("earlier", "later") else "moved %s" % do
    name = '%s "%s"' % (it["type"], it["name"][:30]) if not clip else "the clip%s" % said
    note = "%s %s at %s" % (what, name, clock(it["start"]))
    if do == "words":
        note += ' to "%s"' % " ".join(text.split())[:60]
    HAND.tag(work, note)
    return mark


# ---------------------------------------------------------------- what the editor has not heard yet
def active(work):
    """The user's app edits that are in the video now: [{"id", "text"}], oldest first."""
    return [s["_note"] for s in HAND.history(work)["undo"] if s.get("_note")]


def news(work):
    """(words for the next message to the editor, what to remember once it arrived)."""
    now = active(work)
    path = os.path.join(work, "told.json")
    told = jobs.read(path, []) or []
    known = {n["id"] for n in told}
    new = [n["text"] for n in now if n["id"] not in known]
    here = {n["id"] for n in now}
    gone = [n["text"] for n in HAND.undone(work) if n["id"] in known and n["id"] not in here]
    parts = []
    if new:
        parts.append("did this in the app (done and saved: never undo or redo it): " + "; ".join(new[-8:]))
    if gone:
        parts.append("took back with Undo (do not bring back): " + "; ".join(gone[-5:]))
    words = " [Since your last turn the user %s]" % ". They also ".join(parts) if parts else ""
    return words, lambda: HAND.write(path, now)
