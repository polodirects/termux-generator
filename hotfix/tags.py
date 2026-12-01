"""Effect placement comes from the script tags. Lists every [tag] in the script with the words it sits on and
its time on the cut timeline (from cutwords.json, which checkcut.py writes).
usage: tags.py <script.txt> <cutwords.json>
  "[sharp zoom] today"  -> the time of the word after the tag.   "[name pop off]" (a tag ending in "off") -> the end
  of the word before the tag.  Matching is fuzzy (the spoken words may differ a little from the script) and (weak match) marks a weak match.
  Prints a table and writes tags.json next to cutwords.json."""
import difflib, json, re, sys

script, cw = sys.argv[1:3]
W = json.load(open(cw))
norm = lambda x: re.sub(r"[^\w]", "", x.lower())
words = [norm(x["w"]) for x in W]
txt = open(script, encoding="utf-8-sig").read()
parts = re.split(r"(\[[^\]]*\])", txt)
toks = []                                  # ("w", word) or ("t", tag)
for p in parts:
    if p.startswith("["):
        toks.append(("t", p[1:-1].strip()))
    else:
        toks += [("w", t) for t in p.split()]


def find(anchor):
    """Index where the anchor words match best. If the full anchor does not match well (a dropped line after the tag), fewer
    words are tried: 3, 2, then 1."""
    for L in range(len(anchor), 0, -1):
        sc, i = find_n(anchor[:L])
        if sc >= 0.85 or L == 1:
            return sc, i


def find_n(anchor):
    best = (0.0, None)
    for i in range(len(words)):
        sc = sum(difflib.SequenceMatcher(None, a, words[i + j]).ratio() for j, a in enumerate(anchor) if i + j < len(words)) / len(anchor)
        if sc > best[0]:
            best = (sc, i)
    return best


out = []
for k, (kind, v) in enumerate(toks):
    if kind != "t":
        continue
    off = v.lower().endswith("off")
    if off:
        prev = [norm(t) for kd, t in toks[:k] if kd == "w"][-2:]
        sc, i = find(prev) if prev else (0, None)
        t = W[i + len(prev) - 1]["e"] if i is not None else None
        anchor = " ".join(prev)
    else:
        nxt = [norm(t) for kd, t in toks[k + 1:] if kd == "w"][:3]
        # a tag may be followed by the same words as its own text; the next words are used as the anchor
        sc, i = find(nxt) if nxt else (0, None)
        t = W[i]["s"] if i is not None else None
        anchor = " ".join(nxt)
    out.append({"tag": v, "anchor": anchor, "time": t, "match": round(sc, 2)})
for o in out:
    flag = " (weak match)" if o["match"] < 0.7 else ""
    print(f"{('%.2f s' % o['time']) if o['time'] is not None else '   ?  ':>8}  [{o['tag']}]  on '{o['anchor']}'{flag}")
import os
json.dump(out, open(os.path.join(os.path.dirname(os.path.abspath(cw)), "tags.json"), "w"), ensure_ascii=False, indent=1)
