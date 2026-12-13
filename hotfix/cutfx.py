"""The engine export's helper for effects that cut out the person (export.py with the person mask m): they are Python,
so the panel sends those frames here and gets them back drawn, by customfx.py's own Runner, like tt_pass.py.

Runs as one long process (started by server.py, stopped when idle). Asks, one after another, on stdin:
  a JSON line {"work": <workdir>, "i": <place in fx.json custom>, "t": <base second>, "w": W, "h": H}, then W*H*4 bytes (RGBA)
Answers on stdout: a JSON line {"ok": true} and W*H*3 bytes (RGB), or {"ok": false, "why": "..."}."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
OUT = sys.stdout.buffer
sys.stdout = sys.stderr                     # the effects' own prints never mix into the answers

import numpy as np  # noqa: E402

import customfx  # noqa: E402

RUN = {}


def runner(work, i):
    cfgf = os.path.join(work, "fx.json")
    key = (work, i, os.path.getmtime(cfgf))
    if key not in RUN:
        entry = json.load(open(cfgf, encoding="utf-8"))["custom"][i]
        RUN[key] = customfx.Runner([entry], work)
    return RUN[key]


def main():
    inp = sys.stdin.buffer
    while True:
        line = inp.readline()
        if not line:
            return
        try:
            q = json.loads(line)
            w, h = int(q["w"]), int(q["h"])
            raw = inp.read(w * h * 4)
            if len(raw) < w * h * 4:
                return
            f = np.frombuffer(raw, np.uint8).reshape(h, w, 4)[:, :, :3].copy()
            r = runner(q["work"], int(q["i"]))
            if not r.live:
                raise ValueError("the effect could not run")
            out = r.apply(f, float(q["t"]))
            OUT.write(b'{"ok": true}\n')
            OUT.write(np.ascontiguousarray(out, np.uint8).tobytes())
        except Exception as e:
            OUT.write((json.dumps({"ok": False, "why": "%s: %s" % (type(e).__name__, e)}) + "\n").encode())
        OUT.flush()


if __name__ == "__main__":
    main()
