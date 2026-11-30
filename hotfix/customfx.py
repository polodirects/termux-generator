"""Effects the editor makes for this user. Each one is a folder: effect.json {"name", "settings": {name: number or "#RRGGBB"}},
export.py (def draw(frame, t, dur, p, w, h) -> frame) and preview.glsl (vec4 effect(vec2 uv, float t, float dur)).
They live in the user's own effects folder (never in the kit); a video that uses one keeps its copy in <workdir>/effects/.

export.py runs in a closed box: numpy, a few cv2 drawing tools and math. No imports, files or network. An effect that
fails or takes too long is switched off for the rest of that export: the video is always made."""
import ast
import json
import math
import os
import re
import signal
import types

import config

NP = """abs add arange arctan2 array asarray ceil clip concatenate cos dot exp float32 floor full full_like hypot int32 linspace max maximum mean mgrid min minimum
mod multiply ogrid ones ones_like pi power round sign sin sqrt stack subtract sum uint8 where zeros zeros_like sort abs absolute interp roll meshgrid any all
newaxis fmod radians tan log logical_and logical_or repeat tile indices""".split()
CV = """GaussianBlur addWeighted arrowedLine blur circle cvtColor dilate ellipse erode fillConvexPoly fillPoly getRotationMatrix2D line polylines putText rectangle
resize warpAffine getTextSize Canny add bitwise_and bitwise_or LINE_AA FILLED FONT_HERSHEY_SIMPLEX FONT_HERSHEY_DUPLEX COLOR_RGB2GRAY COLOR_GRAY2RGB COLOR_RGB2HSV
COLOR_HSV2RGB INTER_LINEAR INTER_AREA BORDER_REFLECT filter2D""".split()
METHODS = "astype copy shape reshape clip sum mean min max T dtype size ndim fill round append get items keys values".split()
SAFE = {n: __builtins__[n] if isinstance(__builtins__, dict) else getattr(__builtins__, n) for n in
        "abs bool dict enumerate float int len list max min range reversed round sorted sum tuple zip".split()}
MATH = [n for n in dir(math) if not n.startswith("_")]
ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


class Bad(Exception):
    pass


def library():
    return os.path.join(os.environ.get("PD_MEDIA") or config.MEDIA, os.path.basename(config.C.get("folder.effects", "effects")))


def check_code(src):
    """Only drawing: anything that could reach files, the network or the program itself is refused."""
    if len(src) > 20000:
        raise Bad("export.py is too long")
    try:
        tree = ast.parse(src)
    except SyntaxError as e:
        raise Bad("export.py has a typo on line %s: %s" % (e.lineno, e.msg))
    allowed = set(NP) | set(CV) | set(METHODS) | set(MATH)
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom, ast.ClassDef, ast.Global, ast.Nonlocal, ast.While, ast.With, ast.Try, ast.Raise)):
            raise Bad("export.py may not use %s (np, cv2 and math are there already)" % type(n).__name__.lower())
        if isinstance(n, ast.Attribute) and (n.attr not in allowed or n.attr.startswith("_")):
            raise Bad("export.py may not use .%s" % n.attr)
        if isinstance(n, ast.Name) and n.id.startswith("__"):
            raise Bad("export.py may not use %s" % n.id)
    fn = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "draw"]
    if not fn or len(fn[0].args.args) not in (6, 7):
        raise Bad("export.py needs: def draw(frame, t, dur, p, w, h) or def draw(frame, t, dur, p, w, h, m)")
    return tree


def settings(meta, own=None):
    out = {}
    for k, v in (meta.get("settings") or {}).items():
        v = (own or {}).get(k, v)
        if isinstance(v, str) and re.match(r"^#[0-9A-Fa-f]{6}$", v):
            out[k] = v.upper()
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            out[k] = float(v)
        else:
            raise Bad("setting %s must be a number or a color like #33FF99" % k)
        if not re.match(r"^[a-z][a-z0-9_]{0,20}$", k):
            raise Bad("setting names are small letters")
    return out


def read(folder, load=True):
    """(meta, draw, glsl). Bad(why) when the effect isn't whole or isn't safe. load=False: checked but not loaded (the
    app's own Python has no numpy; only the video tools draw)."""
    try:
        with open(os.path.join(folder, "effect.json"), encoding="utf-8") as f:
            meta = json.load(f)
        with open(os.path.join(folder, "export.py"), encoding="utf-8") as f:
            src = f.read()
        with open(os.path.join(folder, "preview.glsl"), encoding="utf-8") as f:
            glsl = f.read()
        meta["name"] = " ".join(str(meta["name"]).split())[:40]
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise Bad("the effect needs effect.json (with a name), export.py and preview.glsl: %s" % e)
    settings(meta)
    if not re.search(r"vec4\s+effect\s*\(\s*vec2\s+\w+\s*,\s*float\s+\w+\s*,\s*float\s+\w+\s*\)", glsl) or glsl.count("{") != glsl.count("}") \
            or re.search(r"\bwhile\b|#\w|\bvoid\s+main\b|\buniform\b|\bprecision\b", glsl) or len(glsl) > 8000:
        raise Bad("preview.glsl needs only: vec4 effect(vec2 uv, float t, float dur), with no uniform, precision, main, # or while lines")
    check_code(src)
    if not load:
        return meta, None, glsl
    import cv2
    import numpy as np
    space = {"__builtins__": SAFE, "np": types.SimpleNamespace(**{n: getattr(np, n) for n in NP if hasattr(np, n)}),
             "cv2": types.SimpleNamespace(**{n: getattr(cv2, n) for n in CV if hasattr(cv2, n)}), "math": math}
    try:
        exec(compile(src, "export.py", "exec"), space)
    except Exception as e:
        raise Bad("export.py stopped while loading: %s: %s" % (type(e).__name__, e))
    return meta, space["draw"], glsl


def folder_of(work, ident):
    if not ID.match(str(ident)):
        raise Bad("that effect name is not valid")
    own = os.path.join(work, "effects", ident)
    return own if os.path.isdir(own) else os.path.join(library(), ident)


def wants_cutout(folder):
    """True when the effect's draw() takes the person cut-out (a 7th argument m). The live preview can't draw those like the export:
    the editor makes the real few seconds instead (partrender)."""
    try:
        with open(os.path.join(folder, "export.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
    except (OSError, SyntaxError, ValueError):
        return False
    return any(isinstance(n, ast.FunctionDef) and n.name == "draw" and len(n.args.args) == 7 for n in tree.body)


class Late(BaseException):
    pass


def _late(*_):
    raise Late()


class Runner:
    """The export side: draws every custom effect of one video, and drops any that breaks."""

    def __init__(self, entries, work, strict=False):
        self.live, self.strict = [], strict
        for x in entries or []:
            try:
                a, b, ident = float(x[0]), float(x[1]), x[2]
                meta, draw, _ = read(folder_of(work, ident))
                p = settings(meta, x[3] if len(x) > 3 else None)
                p = {k: [int(v[i:i + 2], 16) for i in (1, 3, 5)] if isinstance(v, str) else v for k, v in p.items()}
                self.live.append({"a": a, "b": b, "id": ident, "draw": draw, "p": p})
            except Exception as e:
                self.fail(x[2] if len(x) > 2 else "?", e)
        if self.live:
            signal.signal(signal.SIGALRM, _late)

    def fail(self, ident, e):
        why = "it took too long" if isinstance(e, Late) else "%s: %s" % (type(e).__name__, e)
        if self.strict:
            raise e if isinstance(e, Bad) else Bad(why)
        print("WARNING: the effect '%s' was left out of this video (%s)" % (ident, why), flush=True)

    def apply(self, f, t):
        import numpy as np
        for e in list(self.live):
            if not e["a"] <= t < e["b"]:
                continue
            h, w = f.shape[:2]
            try:
                extra = ()
                if e["draw"].__code__.co_argcount == 7:     # this effect wants the person cut-out (m: h x w, 1.0 = person, 0.0 = background)
                    import personmask
                    extra = (personmask.person(f),)
                signal.setitimer(signal.ITIMER_REAL, 6.0)
                try:
                    out = e["draw"](f.copy(), t - e["a"], e["b"] - e["a"], dict(e["p"]), w, h, *extra)
                finally:
                    signal.setitimer(signal.ITIMER_REAL, 0)
                if not isinstance(out, np.ndarray) or out.shape != f.shape:
                    raise Bad("draw() must give back a picture of the same size")
                f = np.ascontiguousarray(out if out.dtype == np.uint8 else np.clip(out, 0, 255).astype(np.uint8))
            except (Exception, Late) as err:
                self.live.remove(e)
                self.fail(e["id"], err)
        return f
