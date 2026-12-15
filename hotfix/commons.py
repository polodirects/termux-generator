#!/usr/bin/env python3
"""commons.py "<query>" [-n 6] [--get K --out FILE]   Free picture search (python3 commons.py ...; no PIL needed).
It looks in Openverse first (free pictures that may be used and edited commercially, it understands descriptions), then
Wikimedia Commons, then shorter versions of the words. It never comes back empty for an ordinary subject like "man concentrating".
Prints: index | title | size | license | thumbnail url (the first line says which words found them when they are not exactly yours).
--look N --out FOLDER saves small copies of the first N results to look at (look-1.jpg...).
--get K downloads result K (large) to --out and appends a credit line to <out dir>/SOURCES.md."""
import urllib.request, urllib.parse, json, time, sys, os, argparse
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402
UA = {"User-Agent": config.USER_AGENT}


def get_json(url, tries=3):
    for k in range(tries):
        try:
            return json.loads(urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30).read())
        except Exception:
            time.sleep(2 + 2 * k)
    return None


def wikimedia(q, n):
    p = {"action": "query", "format": "json", "generator": "search", "gsrsearch": q + " filetype:bitmap", "gsrnamespace": 6, "gsrlimit": n,
         "prop": "imageinfo", "iiprop": "url|size|extmetadata", "iiurlwidth": 1600}
    d = get_json("https://commons.wikimedia.org/w/api.php?" + urllib.parse.urlencode(p), tries=3)
    pages = sorted(((d or {}).get("query") or {}).get("pages", {}).values(), key=lambda pg: pg.get("index", 0))
    out = []
    for pg in pages:
        try:
            ii = pg["imageinfo"][0]; m = ii["extmetadata"]
            out.append({"title": pg["title"][5:70], "w": ii["width"], "h": ii["height"], "license": m.get("LicenseShortName", {}).get("value"),
                        "thumb": ii["thumburl"], "url": ii["thumburl"], "credit": m.get("Artist", {}).get("value", "")[:60], "from": "Wikimedia Commons"})
        except (KeyError, IndexError):
            pass
    return out


def openverse(q, n):
    d = get_json("https://api.openverse.org/v1/images/?" + urllib.parse.urlencode({"q": q, "page_size": n, "license_type": "commercial,modification", "mature": "false"}), tries=2)
    out = []
    for r in (d or {}).get("results", []):
        if not r.get("url"):
            continue
        lic = ("CC " + str(r.get("license", "")).upper() + " " + str(r.get("license_version") or "")).strip()
        out.append({"title": str(r.get("title") or "picture")[:70], "w": r.get("width") or 0, "h": r.get("height") or 0, "license": lic,
                    "thumb": r.get("thumbnail") or r["url"], "url": r["url"], "credit": str(r.get("creator") or "")[:60], "from": "Openverse"})
    return out


def ladder(q):
    """The words as given, then the same words with one dropped, then each word alone (longest first)."""
    words = [w for w in q.split() if w]
    seen, out = set(), []
    def add(x):
        if x and x.lower() not in seen:
            seen.add(x.lower()); out.append(x)
    add(" ".join(words))
    if len(words) > 2:
        for i in range(len(words)):
            add(" ".join(words[:i] + words[i + 1:]))
    for w in sorted(words, key=len, reverse=True):
        if len(w) > 3:
            add(w)
    return out


def search(q, n):
    """Openverse first (it knows what a picture shows, so "man concentrating" works), then Wikimedia (exact names like
    "Eiffel Tower"), then the shorter versions of the words. Only pictures free for any use, edited too."""
    tries = ladder(q)
    for t in tries[:2]:
        r = openverse(t, n) or wikimedia(t, n)
        if r:
            return r, t
    for t in tries[2:]:
        r = openverse(t, n) or wikimedia(t, n)
        if r:
            return r, t
    return [], q


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("q"); ap.add_argument("-n", type=int, default=6); ap.add_argument("--get", type=int); ap.add_argument("--out"); ap.add_argument("--look", type=int, help="save small copies of the first N results into --out (a folder) so you can LOOK at them")
    a = ap.parse_args()
    res, used = search(a.q, a.n)
    if not res:
        print("nothing found for these words or for any shorter version of them; try a different subject")
    elif used != a.q:
        print("(no exact match for '%s'; these are for '%s')" % (a.q, used))
    for i, r in enumerate(res, 1):
        print(i, "|", r["title"], "|", r["w"], "x", r["h"], "|", r["license"], "|", r["from"], "|", r["thumb"][:120])
    if a.look and res:
        os.makedirs(a.out, exist_ok=True)
        for i, r in enumerate(res[:a.look], 1):
            try:
                data = urllib.request.urlopen(urllib.request.Request(r["thumb"], headers=UA), timeout=40).read(5_000_000)
            except Exception:
                continue
            ext = ".png" if data[:4] == b"\x89PNG" else ".webp" if data[8:12] == b"WEBP" else ".jpg"
            f = os.path.join(a.out, "look-%d%s" % (i, ext)); open(f, "wb").write(data); print("look", i, f)
    if a.get and res:
        r = res[a.get - 1]; os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        try:
            data = urllib.request.urlopen(urllib.request.Request(r["url"], headers=UA), timeout=60).read(30_000_000)
        except Exception:
            data = urllib.request.urlopen(urllib.request.Request(r["thumb"], headers=UA), timeout=60).read(30_000_000)
        open(a.out, "wb").write(data)
        open(os.path.join(os.path.dirname(a.out) or ".", "SOURCES.md"), "a").write(f"- {os.path.basename(a.out)}: {r['title']} | {r['license']} | {r['credit']} | {r['from']}\n")
        print("saved", a.out)
