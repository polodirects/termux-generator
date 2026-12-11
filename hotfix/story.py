#!/usr/bin/env python3
"""The story card: what the video is about, agreed with the user BEFORE the cuts are planned.

  story.py read "<video>"                       first: their request, what they changed before, the whole transcript
  story.py ask  "<video>" "<question>" "<choice>" "<choice>" ["<choice>"]     only if the intent is unclear (2 at most)
  story.py card "<video>" "<about, 1 line>" "<who it's for>" "<the one takeaway>" <hook> <point> <ending> [<extra>] [--max <seconds>]
                       <hook> <point> <ending>: line numbers from "read", like 3 or 5,6 or 8-10, from anywhere in the
                       recording. Pick WHOLE STRETCHES (8-14), not single lines: one line alone is half a thought.
                       The video plays the hook first, then everything else in the order it was said, then the ending
                       <extra>: other stretches that serve the story (like 20-26,40-44), MOST important first
                       The tool finishes sentences, drops repeats and adds linking lines by itself
                       --hooks 88,120-121: 2 more hook choices (line numbers), shown on the card so they can swap with one tap
                       --moments 1,4,7: moments WITHOUT words (a throw, a hit, a reaction) from the "Moments" list of "read", M-numbers
                       as listed, most important first: the cut keeps each one with a little before and after
  story.py cut  "<video>"                       after their yes: makes the cut from the card
  story.py why  "<video>" "<their reason>"      when they say why they changed a cut
"""
import glob
import json
import os
import re
import subprocess
import sys
import time

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.dirname(HERE)]
import askchat  # noqa: E402
import edit  # noqa: E402
import learn  # noqa: E402
import talk  # noqa: E402
from livejob import jobs  # noqa: E402

HAND = edit.HAND
DATA = os.path.join(HERE, "data")
PARTS = (("hook", "Hook", "Gancho"), ("point", "Main point", "Idea principal"), ("ending", "Ending", "Final"))
FILLERS = {"um", "umm", "uh", "uhh", "eh", "mm", "mmm"}


class No(Exception):
    pass


def path(video):
    return os.path.join(DATA, video, "story.json")


def load(video):
    return jobs.read(path(video), {}) or {}


def store(video, data):
    os.makedirs(os.path.dirname(path(video)), exist_ok=True)
    HAND.write(path(video), data)


def waiting():
    """The newest card still waiting for the user's yes: (video, data), or None."""
    found = []
    for p in glob.glob(os.path.join(DATA, "*", "story.json")):
        d = jobs.read(p, {}) or {}
        if d.get("state") == "waiting":
            found.append((d.get("at", 0), os.path.basename(os.path.dirname(p)), d))
    return max(found)[1:] if found else None


def sentences(words):
    """The transcript as lines: a new line after . ? ! or a pause; a long run-on line also ends at a comma."""
    out, now = [], []
    for i, w in enumerate(words):
        now.append(i)
        long = w["end"] - words[now[0]]["start"]
        end = (i + 1 == len(words) or re.search(r"[.?!]\s*$", str(w["word"])) or words[i + 1]["start"] - w["end"] > 0.55
               or (long > 4.5 and re.search(r"[,;:]\s*$", str(w["word"]))) or long > 9)
        if end:
            out.append({"words": now, "a": float(words[now[0]]["start"]), "b": float(words[now[-1]]["end"]),
                        "text": " ".join(str(words[j]["word"]).strip() for j in now)})
            now = []
    return out


def numbers(text, most):
    out = []
    for part in str(text).replace(" ", "").split(","):
        if not part or part in ("-", "none"):
            continue
        m = re.match(r"^(\d+)(?:-(\d+))?$", part)
        if not m:
            raise No("write line numbers like 3 or 5,6 or 8-10")
        out += range(int(m.group(1)), int(m.group(2) or m.group(1)) + 1)
    if any(not 1 <= n <= most for n in out):
        raise No("there are %d lines" % most)
    return out


def hand_cut(line, cuts):
    return sum(y - x for x, y in HAND.overlap(cuts, line["a"], line["b"])) > 0.5 * (line["b"] - line["a"])


# How much quiet around each spoken line stays in (seconds before, seconds after). Quiet is where the throws and the
# reactions are: stopping at the last word cut them. The padding never reaches into a neighbouring word.
PADS = ((0.12, 0.25), (0.5, 2.0), (0.8, 3.5), (1.0, 5.0))


def ranges(words, rows, chosen, mine, fillers=True, pad=PADS[0]):
    """The kept stretches of the recording for these lines: pauses and sure fillers out, the user's own cuts out and the
    parts they brought back in."""
    spans = []
    runs = []                              # lines that follow each other in the recording stay one stretch
    for n in chosen:
        if runs and n == runs[-1][-1] + 1:
            runs[-1].append(n)
        else:
            runs.append([n])
    for run in runs:
        group = []
        for i in [i for n in run for i in rows[n - 1]["words"]] + [None]:
            w = None if i is None else words[i]
            skip = w is not None and fillers and re.sub(r"\W", "", str(w["word"]).lower()) in FILLERS and w.get("p", 1) >= 0.3
            if group and (w is None or skip or w["start"] - words[group[-1]]["end"] >= 0.45):
                first, last = group[0], group[-1]
                low = words[first - 1]["end"] if first else 0.0
                high = words[last + 1]["start"] if last + 1 < len(words) else words[last]["end"] + 0.25
                a, b = words[first]["start"], words[last]["end"]
                for part in HAND.minus([[round(max(a - pad[0], min(low, a)), 3), round(min(b + pad[1], max(high, b)), 3)]], spans):
                    spans.append(part)
                group = []
            if w is not None and not skip:
                group.append(i)
    for x, y in mine["restored"]:
        spans = HAND.add(spans, x, y)
    spans = HAND.minus(spans, mine["cuts"]) if mine["cuts"] else spans
    return HAND.arrange(spans, mine.get("order"))


def playing(lines, used):
    """The lines in the order they play: the hook first, then everything else in the order it was said (so the story
    makes sense), then the ending."""
    first, last = list(lines["hook"]), [n for n in lines["ending"] if n not in lines["hook"]]
    return first + sorted(set(n for n in used if n not in first and n not in last)) + last


def unfinished(row):
    """A line that stops in the middle of a thought: no . ? ! at its end."""
    return not re.search(r"[.?!…]\s*$", row["text"].strip())


def finish(rows, picked, most_more=2):
    """Each picked line, plus the next line(s) when it stops mid-sentence and the talk goes on right away (at most 2 more)."""
    out = []
    for n in picked:
        out.append(n)
        k = n
        while unfinished(rows[k - 1]) and k < len(rows) and k - n < most_more and rows[k]["a"] - rows[k - 1]["b"] < 1.2:
            k += 1
            out.append(k)
    seen = set()
    return [n for n in out if not (n in seen or seen.add(n))]


def same_words(x, y):
    """True when one line says the same thing as the other (one is inside the other, or they are nearly the same)."""
    import difflib
    a, b = (" ".join(re.sub(r"[^\w\s]", " ", t.lower()).split()) for t in (x, y))
    short, long_ = sorted((a, b), key=len)
    if len(short.split()) >= 3 and short in long_:
        return True
    return len(short.split()) >= 4 and difflib.SequenceMatcher(None, a, b).ratio() > 0.85


def no_repeats(rows, lines, used):
    """Drop a line that repeats another kept line: the longer one stays (it says more), in the shorter one's part."""
    first = {k: list(v) for k, v in lines.items()}
    lines = {k: list(v) for k, v in lines.items()}
    used = list(used)
    for n in sorted(used, key=lambda n: len(rows[n - 1]["text"])):
        for m in used:
            if m != n and m in used and n in used and len(rows[m - 1]["text"]) >= len(rows[n - 1]["text"]) \
                    and same_words(rows[n - 1]["text"], rows[m - 1]["text"]):
                used.remove(n)
                for k in lines:
                    if n in lines[k]:
                        lines[k] = [m if x == n else x for x in lines[k]]
                        if m in used and any(m in lines[j] for j in lines if j != k):
                            lines[k] = [x for x in lines[k] if x != m]
                    lines[k] = [x for i, x in enumerate(lines[k]) if x not in lines[k][:i]]
                break
    for k in lines:                                   # a part never ends up empty: then the repeat stays (hook said again at the end)
        if not lines[k]:
            lines[k] = first[k]
            used = sorted(set(used) | set(first[k]))
    return lines, used


HOOK_RULES = """HOW TO PICK THE HOOK (the first 2-5 seconds decide if people keep watching):
- It can come from ANYWHERE in the recording: often the best one is minutes in, said in the moment.
- Pick the line with the most feeling or surprise: a confession, a strong opinion, a reveal, a funny or shocking line,
  a question the video answers. Lines marked LOUD were said with more energy than usual: look at those first.
- It must make sense with NO context: no "y", "pero", "and", "so", "that", "he/she" pointing at something not said yet.
- Never a greeting, an intro ("hoy les voy a...", "so today"), filler, or a line that only sets the scene.
- Short: one sentence, 2-6 seconds. It may tease the ending but not give away the payoff.
- Give 2 MORE choices with --hooks (different kinds: one emotional, one surprising or funny), so they can swap with a tap.
- Their notes below win: if they changed a hook before, pick like they did."""

LEAD = re.compile(r"^\W*(y|e|pero|pues|entonces|and|but|so|then|because|porque|que|eso|that|this|he|she|they|él|ella|ellos)\b", re.I)


def energy(work, rows):
    """How strongly each line was said, from the voice's loudness (work/<video>/audio.wav): 0..1 by rank. None if no audio."""
    import wave
    try:
        import numpy as np
        with wave.open(os.path.join(work, "audio.wav")) as f:
            rate, n, wide, ch = f.getframerate(), f.getnframes(), f.getsampwidth(), f.getnchannels()
            if wide != 2:
                return None
            a = np.frombuffer(f.readframes(n), dtype=np.int16)[::ch].astype(np.float32)
    except Exception:
        return None
    out = []
    for r in rows:
        x = a[int(r["a"] * rate):int(r["b"] * rate)]
        out.append(float(np.sqrt(np.mean(x * x))) if len(x) else 0.0)
    order = sorted(range(len(out)), key=lambda i: out[i])
    rank = [0.0] * len(out)
    for k, i in enumerate(order):
        rank[i] = k / max(1, len(out) - 1)
    return rank


def pace():
    return (jobs.read(os.path.join(jobs.KIT, "style.json"), {}) or {}).get("pace") or "balanced"


def fill(rows, used, ok, cut_by_hand, gaps_only=False, hook=()):
    """Lines next to kept ones go back in, so the story has its links (who "them" is, how you got there), while it fits.
    The gaps of 1-3 lines between two kept lines first, then the line just before or after a kept one."""
    used = list(used)
    while True:
        have = set(used) - set(hook)                  # the hook plays first, away from its neighbours: they are not its links
        gaps = []
        s = sorted(have)
        for a, b in zip(s, s[1:]):
            if 1 < b - a <= 4:
                gaps.append((b - a, list(range(a + 1, b))))
        near = [] if gaps_only else [(9, [n]) for k in s for n in (k - 1, k + 1) if 1 <= n <= len(rows) and n not in have]
        added = False
        for _, group in sorted(gaps) + near:
            group = [n for n in group if n not in used and not cut_by_hand(n)]
            if group and ok(used + group):
                used += group
                added = True
                break
        if not added:
            return used


def material(video):
    import server                                            # here: the panel imports this file too
    work = server.editor.workdir(video) if server.SAFE_NAME.match(video) else None
    words = jobs.read(os.path.join(work, "words.json")) if work else None
    if not words:
        raise No("there is no transcript yet: sync and transcribe first")
    return server, work, words, sentences(words)


def moment_source(video, words):
    """(recording, words, duration) for the moments scan."""
    import editor
    work = editor.workdir(video)
    info = jobs.read(os.path.join(work, "cuts.json"), {}) or {}
    return editor.source_of(video), words, float(info.get("duration") or words[-1]["end"] + 0.5)


def spanish():
    return ((jobs.read(os.path.join(jobs.KIT, "style.json"), {}) or {}).get("language")) in ("es", "Spanish", "Español", 2)


def make_card(video, args, most, moments=None, hooks=()):
    server, work, words, rows = material(video)
    if len(args) not in (6, 7):
        print(__doc__)
        raise No("a card needs: about, who it's for, takeaway, hook, point, ending (and extra lines)")
    about, who, take = (" ".join(a.split())[:160] for a in args[:3])
    picked = [numbers(a, len(rows)) for a in args[3:6]]
    extra = numbers(args[6], len(rows)) if len(args) == 7 else []
    if not (about and who and take and all(picked)):
        raise No("hook, point and ending each need at least one line")
    core = [n for p in picked for n in p]
    if len(set(core + extra)) != len(core + extra):
        raise No("a line is listed twice")
    mine = HAND.hand(work)
    gone = [n for n in core + extra if hand_cut(rows[n - 1], mine["cuts"])]
    if gone:
        raise No("the user cut line(s) %s by hand: leave them out" % ", ".join(map(str, gone)))
    others = []
    for h in hooks:                                          # other hook choices: each one line or a stretch like 120-121
        try:
            got = finish(rows, numbers(h, len(rows)))
        except No:
            continue
        if got and got != picked[0] and not any(hand_cut(rows[n - 1], mine["cuts"]) for n in got) and got not in others:
            others.append(got)
    warn = [n for n in [picked[0][0]] + [o[0] for o in others] if LEAD.match(rows[n - 1]["text"])]
    picked = [finish(rows, p) for p in picked]
    extra = [n for n in finish(rows, extra) if n not in {n for p in picked for n in p}]
    core = [n for p in picked for n in p]
    picked = [[n for i, n in enumerate(p) if n not in [x for q in picked[:j] for x in q]] or p for j, p in enumerate(picked)]
    hook, point, ending = picked
    need = HAND.length(ranges(words, rows, core, mine))
    if most and need > most:
        raise No("hook, point and ending alone take %.1f s, over %g s: use fewer lines" % (need, most))
    old = load(video)
    chosen = []
    if moments:
        import moments as MOM
        found = {m["n"]: m for m in MOM.get(work, *moment_source(video, words))}
        chosen = [found[n] for n in moments if n in found]
        if len(chosen) != len(moments):
            raise No("moments are numbered as listed by read (M1, M2 ...): there is no M%s" % ", M".join(str(n) for n in moments if n not in found))
    store(video, {"state": "waiting", "at": time.time(), "about": about, "for": who, "takeaway": take, "max": most,
                  "lines": {k: p for (k, _, _), p in zip(PARTS, picked)}, "extra": extra, "questions": old.get("questions", 0),
                  "moments": [{k: m[k] for k in ("n", "t", "a", "b", "kind")} for m in chosen],
                  "shape": {k: [rows[n - 1]["text"] for n in p] for (k, _, _), p in zip(PARTS, picked)},
                  "hooks": [{"lines": o, "text": " ".join(rows[n - 1]["text"] for n in o)} for o in others[:2]]})
    script_of(video, words, rows, mine, most)
    if warn:
        print("NOTE: hook line(s) %s start by pointing at something said before (and/but/so/he...): check they make sense alone."
              % ", ".join(map(str, warn)))
    es = spanish()
    answer = ("Tu tarjeta de historia está lista. Toca Sí, es eso, o Arreglarla." if es
              else "Your story card is ready. Tap Yes, that's it, or Fix it.")
    talk.main(["reply" if askchat.waiting(video) else "say", video, answer])     # the app shows the card at once
    print("ok: the card is in the app and they have been told. Core length %.1f s. END YOUR TURN now: no other command, "
          "no summary. Wait for \"Story card for %s: ...\"." % (need, video))


def script_of(video, words, rows, mine, most):
    """What they will hear, in order, saved on the card (lines said one after another read as one paragraph)."""
    try:                                                     # what they will hear, word for word, before they say yes
        lines, used = choose(words, rows, load(video), mine, most)
        script = []
        for i, n in enumerate(playing(lines, used)):             # lines said one after another read as one paragraph
            if script and playing(lines, used)[i - 1] == n - 1:
                script[-1] += " " + rows[n - 1]["text"]
            else:
                script.append(rows[n - 1]["text"])
        store(video, dict(load(video), script=script))
    except No:
        card = load(video)
        card.pop("script", None)                          # never show an old script
        store(video, card)


def hooks_of(video):
    """The hook in use and the other choices, with their words, for the Hooks sheet in the editor."""
    server, work, words, rows = material(video)
    card = load(video)
    if not card or not card.get("lines"):
        return None
    text = lambda ns: " ".join(rows[n - 1]["text"] for n in ns if 0 < n <= len(rows))
    return {"state": card.get("state"), "now": text(card["lines"]["hook"]),
            "others": [{"i": i, "text": text(h["lines"])} for i, h in enumerate(card.get("hooks") or [])]}


def rehook(video, i):
    """A/B test: after the cut, open on another hook. The card's hook and that choice trade places, and the cut is made
    again by the app (effects move with their clips, Undo takes it back). Returns the new hook's words."""
    server, work, words, rows = material(video)
    card = load(video)
    hooks = card.get("hooks") or []
    if card.get("state") not in ("yes", "done"):
        raise No("say yes to the story card first")
    if not 0 <= i < len(hooks):
        raise No("that hook is not on the card")
    new, old = hooks[i]["lines"], card["lines"]["hook"]
    lines = dict(card["lines"], hook=new)
    for k in ("point", "ending"):
        lines[k] = [n for n in lines[k] if n not in new] or card["lines"][k]
    hooks[i] = {"lines": old, "text": " ".join(rows[n - 1]["text"] for n in old)}
    store(video, dict(card, lines=lines, hooks=hooks, state="yes", extra=[n for n in card.get("extra", []) if n not in new] + [n for n in old if n not in card.get("extra", [])],
                      shape=dict(card.get("shape") or {}, hook=[rows[n - 1]["text"] for n in new])))
    make_cut(video, app=False)
    HAND.tag(work, "switched the hook to: %s" % " ".join(rows[n - 1]["text"] for n in new)[:120])
    return " ".join(rows[n - 1]["text"] for n in new)


def set_hooks(video, picks):
    """The AI adds hook choices to a card that has none (an older card): line numbers like 88 or 120-121."""
    server, work, words, rows = material(video)
    card = load(video)
    if not card.get("lines"):
        raise No("there is no story card for this video")
    others = []
    for h in picks:
        got = finish(rows, numbers(h, len(rows)))
        if got and got != card["lines"]["hook"] and got not in others:
            others.append(got)
    if not others:
        raise No("no usable hook lines")
    store(video, dict(card, hooks=[{"lines": o, "text": " ".join(rows[n - 1]["text"] for n in o)} for o in others[:4]]))
    return len(others[:4])


def swap_hook(video, i):
    """They tapped another hook on the card: it becomes the hook, the old one goes into its place in the list. No AI."""
    server, work, words, rows = material(video)
    card = load(video)
    hooks = card.get("hooks") or []
    if card.get("state") != "waiting" or not 0 <= i < len(hooks):
        raise No("that hook is not on the card")
    new, old = hooks[i]["lines"], card["lines"]["hook"]
    lines = dict(card["lines"], hook=new)
    for k in ("point", "ending"):
        lines[k] = [n for n in lines[k] if n not in new] or card["lines"][k]
    hooks[i] = {"lines": old, "text": " ".join(rows[n - 1]["text"] for n in old)}
    store(video, dict(card, lines=lines, hooks=hooks, at=time.time(), extra=[n for n in card.get("extra", []) if n not in new],
                      shape=dict(card.get("shape") or {}, hook=[rows[n - 1]["text"] for n in new])))
    script_of(video, words, rows, HAND.hand(work), card.get("max"))
    return hooks[i]["text"], " ".join(rows[n - 1]["text"] for n in new)


def choose(words, rows, card, mine, most, fillers=True, held=0.0):
    """Which lines the cut keeps: hook, point and ending, then the extra lines (most important first) while they fit,
    each finished to the end of its sentence, no line said twice, and (unless their pace is fast) the lines around them
    so the story holds together, up to about 85% of the limit."""
    cut_by_hand = lambda n: hand_cut(rows[n - 1], mine["cuts"])
    lines = {k: finish(rows, [n for n in card["lines"][k]]) for k, _, _ in PARTS}
    for k in ("point", "ending"):                            # a line belongs to one part only
        lines[k] = [n for n in lines[k] if n not in lines["hook"] and (k == "point" or n not in lines["point"])] or card["lines"][k]
    used = [n for k, _, _ in PARTS for n in lines[k]]
    length = lambda u: HAND.length(ranges(words, rows, playing(lines, u), mine, fillers)) + held
    fits = lambda u: not most or length(u) <= most
    for n in finish(rows, [n for n in card.get("extra", []) if not cut_by_hand(n)]):   # most important first
        if n not in used and fits(used + [n]):
            used.append(n)
    lines, used = no_repeats(rows, lines, sorted(set(used)))
    quick = pace() == "fast"
    if not quick:                                            # no limit: only the small holes between kept lines
        used = fill(rows, used, (lambda u: length(u) <= most * 0.85) if most else (lambda u: True), cut_by_hand, gaps_only=not most, hook=lines["hook"])
    lines, used = no_repeats(rows, lines, sorted(set(used)))
    return lines, used


def make_cut(video, app=False):
    server, work, words, rows = material(video)
    card = load(video)
    if card.get("state") not in ("yes", "done"):
        raise No("the user has not said yes to the story card yet")
    if server.livejob.live_job():
        raise No("the video is being made right now")
    mine = HAND.hand(work)
    cuts_file = os.path.join(work, "cuts.json")
    info = jobs.read(cuts_file, {}) or {}
    duration = float(info.get("duration") or words[-1]["end"] + 0.5)
    old = edit.kept(work, duration)
    style = jobs.read(os.path.join(jobs.KIT, "style.json"), {}) or {}
    fillers = (style.get("cut") or {}).get("cut_fillers", True)
    most = card.get("max")
    fx = HAND.read(HAND.files(work).get("fx")) or {}
    held = sum(x[1] for x in fx.get("freezes") or []) / edit.FPS       # freeze frames add time in the finished video
    lines, used = choose(words, rows, card, mine, most, fillers, held)
    card = dict(card, lines=lines)
    extra = [n for n in card.get("extra", []) if not hand_cut(rows[n - 1], mine["cuts"])]
    order = playing(card["lines"], used)
    new = ranges(words, rows, order, mine, fillers)
    keep_quiet = (style.get("cut") or {}).get("cut_pauses") is False      # pauses are cut unless their setting says keep them
    if not keep_quiet:
        pass                                                # tight: throws and reactions come in as moments, not as padding
    elif most:                                              # pauses kept: the quiet around each line stays while it fits
        for pad in reversed(PADS[1:]):
            wide = ranges(words, rows, order, mine, fillers, pad)
            if HAND.length(wide) + held <= most * 0.97:
                new = wide
                break
    else:
        new = ranges(words, rows, order, mine, fillers, PADS[1])
    if not new:
        raise No("nothing would be left")
    if most and HAND.length(new) > most + 0.05:
        raise No("the cut is %.1f s, over %g s (parts they brought back count too)" % (HAND.length(new), most))
    kept_moments = []
    for m in card.get("moments") or []:                     # throws, hits, reactions: no words, so no line to ride on
        try_ = new
        for x, y in HAND.minus([[m["a"], m["b"]]], mine["cuts"]):
            try_ = HAND.add(try_, x, y)
        if not most or HAND.length(try_) + held <= most + 0.05:
            new = try_
            kept_moments.append(m)

    def apply():
        if old:
            HAND.retime_files(work, old, new, HAND.files(work))
        HAND.write(HAND.files(work)["keep"], new)
        HAND.write(cuts_file, dict(info, duration=duration, keep=new, new_duration=round(HAND.length(new), 3),
                                   cuts=HAND.gaps(new)))
    count = lambda: len((edit.view(work, duration, {"waiting": False}, False) or {}).get("blocks") or []) if old else 0
    before = count()
    HAND.record(work, apply)
    view = edit.view(work, duration, {"waiting": False}, False)
    clock = lambda t: "%d:%02d" % (t // 60, t % 60)
    part = {n: name for k, name, _ in PARTS for n in card["lines"][k]}
    steps = [{"time": "%s-%s" % (clock(rows[n - 1]["a"]), clock(rows[n - 1]["b"] + 0.99)), "layer": "cut",
              "text": "%s: %s" % (part.get(n, "Also kept"), rows[n - 1]["text"])} for n in order]
    plan = server.read_json(server.PLAN, {})
    if plan.get("video") == video or not plan.get("waiting"):
        server.write_json(server.PLAN, {"video": video, "title": card["about"], "summary": "Cut to your story: %s" % card["takeaway"],
                                        "steps": steps, "waiting": True, "app_cuts": True, "hand_cuts": mine["cuts"],
                                        "user_edits": time.strftime("%Y-%m-%dT%H:%M:%S")})
    store(video, dict(card, state="done", used=sorted(used)))
    if app:                                                 # the user's tap made it: they hear it at once, the editor later
        HAND.tag(work, "tapped Yes on the story card, and the app made that cut (%.1f s)" % view["length"])
        left = len([n for n in card.get("extra", []) if n not in used])
        es = spanish()
        how = ("mantiene tu orden de las partes" if es else "keeps your clip order") if mine["order"] else \
              ("empieza con tu gancho" if es else "opens on your hook")
        talk.main(["reply", video, ("Listo: el corte dura %d s y %s. Los efectos se movieron con sus partes."
                                    if es else "Done: the cut is %d seconds and %s. Your effects moved with their clips.")
                   % (round(view["length"]), how) + (" " + ("%d líneas no cupieron." if spanish() else "%d extra lines did not fit.") % left if left else "")])
    over = [n for n in extra if n not in used]
    for m in kept_moments:
        print("  kept  moment M%d at %s (%s, no words)" % (m["n"], "%d:%02d" % (m["t"] // 60, m["t"] % 60), m["kind"]))
    print("DONE: %.1f s (%s). The app shows it; Undo there takes it back." % (view["length"], "limit %g s" % most if most else "no limit"))
    if mine["order"]:
        print("  THEIR HAND ORDER was kept (it wins over the story order): say so, do not try to change it")
    else:
        print("  plays in this order (opens on the hook):")
    for n in sorted(used, key=lambda n: edit.HAND.to_base(new, rows[n - 1]["a"] + 0.05)):
        print("  kept  %2d %s: %s" % (n, part.get(n, "extra"), rows[n - 1]["text"]))
    print("  left out to fit: %s" % (", ".join(map(str, over)) or "none"))
    print("  left out as off the story: %s" % (", ".join(str(n) for n in range(1, len(rows) + 1) if n not in used and n not in over) or "none"))
    if old:
        print("  effects and sounds: %d before, %d on the new cut (those on removed parts are gone)" % (before, len(view.get("blocks") or [])))


def main(argv):
    most = None
    if "--max" in argv:
        i = argv.index("--max")
        try:
            most, argv = float(argv[i + 1]), argv[:i] + argv[i + 2:]
        except (ValueError, IndexError):
            print(__doc__)
            return 2
    hooks = []
    if "--hooks" in argv:
        i = argv.index("--hooks")
        try:
            hooks, argv = [h for h in argv[i + 1].split(",") if h.strip()], argv[:i] + argv[i + 2:]
        except IndexError:
            print(__doc__)
            return 2
    if argv[:1] == ["hooks"] and len(argv) == 3:            # more hook choices for an A/B test, shown in the editor's Hooks sheet
        try:
            n = set_hooks(argv[1], [h for h in argv[2].split(",") if h.strip()])
        except No as e:
            print("NOT DONE: %s" % e)
            return 1
        print("ok: %d hook choices are in the app (Hooks in the editor's menu). Tell them with talk.py reply, then END YOUR TURN." % n)
        return 0
    moments = None
    if "--moments" in argv:
        i = argv.index("--moments")
        try:
            moments, argv = numbers(argv[i + 1], 999), argv[:i] + argv[i + 2:]
        except (No, IndexError):
            print(__doc__)
            return 2
    if len(argv) < 2 or argv[0] not in ("read", "ask", "card", "cut", "why"):
        print(__doc__)
        return 2
    do, video, args = argv[0], argv[1], argv[2:]
    app = "--app" in args
    args = [a for a in args if a != "--app"]
    try:
        if do == "read":
            server, work, words, rows = material(video)
            mine = HAND.hand(work)
            asked = ((learn.packs.choices().get("videos") or {}).get(video) or {}).get("ask")
            print("Asked when the video was started: %s" % (asked or "nothing"))
            if mine["order"]:
                print("They arranged the clips by hand: their order stays.")
            print("What they changed before (their style pack's notes; follow them):")
            print("\n".join(learn.for_video(video)) or "- nothing yet")
            print(HOOK_RULES)
            loud = energy(work, rows)
            print("Transcript, %d lines (number, start, seconds, words; LOUD = said with more energy than 85%% of the video):" % len(rows))
            for n, r in enumerate(rows, 1):
                print("%3d %6.1f %4.1fs %s%s%s" % (n, r["a"], r["b"] - r["a"], "LOUD " if loud and loud[n - 1] >= 0.85 and r["b"] - r["a"] > 0.8 else "",
                                                   "[THEY CUT THIS, do not use] " if hand_cut(r, mine["cuts"]) else "", r["text"]))
            try:
                import moments as MOM
                print()
                print("\n".join(MOM.lines(MOM.get(work, *moment_source(video, words)))))
            except Exception as e:                           # the transcript alone still works
                print("(moments without words could not be found: %s)" % type(e).__name__)
        elif do == "ask":
            if len(args) < 3:
                raise No("a question needs at least two choices")
            card = load(video)
            asked = 0 if card.get("state") in ("done",) else card.get("questions", 0)
            if asked >= 2:
                raise No("2 questions already: make your best guess and write the card")
            if talk.main(["ask", video, args[0]] + ["%s=%s" % (c, c) for c in args[1:4]]):
                raise No("the question did not go through")
            store(video, dict(card, state="asking", questions=asked + 1, at=time.time()))
            print("STOP and wait for the answer.")
        elif do == "card":
            make_card(video, args, most, moments, hooks)
        elif do == "cut":
            make_cut(video, app)
        else:
            if not args or not learn.why(video, args[0]):
                raise No("there is no change of theirs to add a reason to")
            print("ok")
    except (No, ValueError, OSError, KeyError, IndexError, TypeError) as e:
        print("NOT DONE: %s" % e)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
