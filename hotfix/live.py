"""What the editor screen draws live over the preview (live.js, on the phone's graphics chip): the same numbers the
render uses, on the edited timeline. Blocks it can't draw like the export are marked "approx" ("preview approx.")."""
import os

from livejob import jobs

import captions as CAP
import customfx
import kit
import packs

SAME = ("gray", "tint", "purple", "punch", "sharpzoom", "freeze", "steps", "endshrink", "mini", "fadeout", "word", "bulge", "speed", "custom", "styled")
LAYERS = ("fx", "photo", "text")             # sounds are not pictures: never marked


def style_of(work):
    return packs.overlay(kit.STYLE, packs.style_for(["", work]))


def font_file(work, role):
    """The font file the render draws this kind of text with, or None."""
    style = style_of(work)
    own, base = style.get("fonts", {}).get(role), packs.dir_for(["", work])
    if own and base:
        real = os.path.realpath(os.path.join(base, own))
        if real.startswith(os.path.realpath(base) + os.sep) and os.path.isfile(real):
            return real
    path = style["font"]["file"]
    path = path if os.path.isabs(path) else os.path.join(kit.KIT, path)
    return path if os.path.isfile(path) and path.lower().endswith((".ttf", ".otf")) else None


def describe(work, data, at, shown_blocks):
    """at(t): a time on the cut -> the time in the finished video. Marks shown_blocks and returns what to draw."""
    style = style_of(work)
    fx, sig, g_ = style["effects"], style["signature"], style["gags"]
    steps = (jobs.read(os.path.join(work, "render.json")) or {}).get("steps") or []
    land = any("landscape" in map(str, s) for s in steps) or bool((jobs.read(os.path.join(work, "manual.json")) or {}).get("landscape"))
    W, H = (1920, 1080) if land else (1080, 1920)
    face = jobs.read(os.path.join(work, "face.json")) or {}
    cfg, items, rough = data.get("fx") or {}, [], set()

    def add(k, a, b, **more):
        items.append(dict(more, k=k, a=round(at(float(a)), 3), b=round(at(float(b)), 3)))

    zoom = g_["zoom"]
    for g in data.get("gags") or []:
        kind, a = g.get("type"), g.get("at")
        if a is None or kind not in ("punch", "sharpzoom", "redzoom", "reaction"):
            continue
        if kind == "reaction":
            look = sig["reaction"]
            w = (g.get("maxw") or look["width"] * W) / W
            h = w * look["height"] / look["width"]
            corner = g.get("corner") or look["corner"]
            cx = g.get("cx", 0.5 if corner == "top-center" else 1 - look["margin"] - w / 2 if corner == "top-right" else look["margin"] + w / 2)
            cy = g.get("cy", look["top"] + h / 2)
            add("reaction", a, a + g.get("dur", look["seconds"]), x=cx - w / 2, y=cy - h / 2, w=w, h=h)
            continue
        ax = g.get("ax", face["cx"] / W if face else 0.5)
        ay = g.get("ay", face["cy"] / H if face else (g_["punch"]["aim_y"] if kind == "punch" else zoom["aim_y"]))
        if kind == "punch":
            add("punch", a, a + g.get("dur", g_["punch"]["seconds"]), z=g.get("zoom", g_["punch"]["scale"]), ax=ax, ay=ay)
        else:
            ramp, out = g.get("ramp", zoom["ramp"]), g.get("out", zoom["out"])
            hold = max(0.0, g["until"] - a - ramp) if "until" in g else g.get("hold", zoom["hold"])
            add("zoom", a, a + ramp + hold + out, amp=g.get("zoom", zoom["amount"]), ramp=ramp, out=out,
                smooth=bool(g.get("smooth", zoom["smooth"] if kind == "sharpzoom" else False)), ax=ax, ay=ay)
    cut = set()                                                # effects that need the person cut-out: drawn by the real few seconds, not live
    for x in cfg.get("custom") or []:
        try:
            if customfx.wants_cutout(customfx.folder_of(work, x[2])):
                cut.add(x[2])
                continue
            meta, _, glsl = customfx.read(customfx.folder_of(work, x[2]), load=False)
            p = customfx.settings(meta, x[3] if len(x) > 3 else None)
            p = {k: [int(v[i:i + 2], 16) / 255 for i in (1, 3, 5)] if isinstance(v, str) else v for k, v in p.items()}
            add("custom", x[0], x[1], id=x[2], glsl=glsl, p=p)
        except Exception as e:                                 # a broken effect: the preview goes on without it
            print("effect not shown:", type(e).__name__, e)
    for g in data.get("gags") or []:
        if g.get("look") and g.get("at") is not None and g.get("type", "text") in ("text", "slam"):
            c = CAP.styled_text([g])[0]
            add("text", c["start"], c["end"], lines=c["lines"], em=CAP.em(c, W, H), look=c["look"])
            for b in shown_blocks or []:
                if b.get("ref", "") and b["ref"].startswith("gags:") and abs(b["start"] - at(float(g["at"]))) < 0.01:
                    b["fx"] = "styled"
    for g in data.get("gags") or []:                          # a name card: drawn by live.js
        if g.get("type") == "namecard" and g.get("at") is not None:
            try:
                add("namecard", g["at"], float(g["at"]) + float(g.get("dur") or 3.0), text=str(g.get("text") or "")[:40], cx=float(g.get("cx", 0.3)),
                    cy=float(g.get("cy", 0.25)), size=float(g.get("size", 1.0)), color=g.get("color") if isinstance(g.get("color"), str) else None,
                    path=[[float(a), float(b), float(c)] for a, b, c in sorted(g.get("path") or [])] or None)
            except (TypeError, ValueError):
                pass                                            # a broken card never breaks the preview
    for x in cfg.get("gray") or []:
        add("gray", x[0], x[1])
    for x in cfg.get("tint") or []:
        m = fx["tints"].get(x[2] if len(x) > 2 else "")
        if m:
            add("tint", x[0], x[1], m=[v for row in m for v in row])
    for x in cfg.get("bulges") or []:
        auto = len(x) > 2 and x[2] == "auto"
        if auto:
            rough.add(round(at(float(x[0])), 3))
            cx, cy, R, M0 = face.get("cx", W / 2), face.get("cy", H * 0.35), (x[6] + x[7]) / 2, x[5]
        elif len(x) >= 6:
            cx, cy, R, M0 = x[2:6]
        else:
            (cx, cy), R, M0 = cfg.get("face", [W / 2, H * 0.4]), cfg.get("R", fx["bulge"]["radius"] * W), cfg.get("M0", fx["bulge"]["strength"])
        add("bulge", x[0], x[1], cx=cx, cy=cy, R=R, M=M0)
    for x in cfg.get("minis") or []:
        add("mini", x[0], x[2], s=round(at(float(x[1])), 3), start=fx["mini"]["start_scale"], bright=fx["mini"]["start_brightness"],
            rate=fx["mini"]["brighten_per_second"])
    if cfg.get("endshrink"):
        x = cfg["endshrink"]
        add("shrink", x[0], x[1], steps=sig["step_shrink"]["scales"] if x[2:] == ["steps"] else None,
            scale=fx["end_shrink"]["scale"], darken=fx["end_shrink"]["darken"])
    if cfg.get("fadeout"):
        add("fade", *cfg["fadeout"][:2])
    one = sig["one_word"]
    for x in cfg.get("wordcaps") or []:
        if x.get("style") == "one":
            add("word", x["t"], x["t"] + x["dur"], text=x["text"])
    for b in shown_blocks or []:
        if b["layer"] in LAYERS and not b.get("off") and (b["fx"] not in SAME or (b["fx"] == "bulge" and round(b["start"], 3) in rough)
                                                       or (b["fx"] == "custom" and b.get("effect") in cut)):
            b["approx"] = True
    look, weights = fx["captions"], style.get("fonts", {})
    return {"w": W, "h": H, "items": items,
            "captions": {"real": CAP.real(font_file(work, "captions")), "size": CAP.plain()[0] * min(W, H), "y": CAP.plain()[1], "stroke": CAP.outline(), "color": fx["text_color"],
                         "edge": fx["stroke_color"], "weight": weights.get("captions_weight") or ""},
            "word": {"size": one["size"] * H, "y": one["y"], "stroke": one["stroke"], "color": one["text_color"],
                     "edge": fx["stroke_color"], "weight": weights.get("one_word_weight") or ""},
            "fonts": {r: "%s-%d" % (r, abs(hash(font_file(work, r))) % 100000) for r in ("captions", "one_word") if font_file(work, r)}}
