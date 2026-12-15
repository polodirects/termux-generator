"""Developer updates. Does nothing unless the file "dev-updates" exists in the kit folder (customers never have it).
On start: asks GitHub for the newest commit of the maker's repo, and if it is new, puts the files listed in hotfix/FILES.txt in place
("name" or "name target/path", the target is inside the kit folder). All files are fetched first; one failure changes nothing."""
import json
import os
import sys
import urllib.request

KIT = os.path.dirname(os.path.abspath(__file__))
REPO = os.environ.get("PD_DEV_REPO", "polodirects/termux-generator")
API = os.environ.get("PD_DEV_API", "https://api.github.com/repos/%s/commits/dev")      # the developer phone follows the dev branch; main is what buyers get
RAW = os.environ.get("PD_DEV_RAW", "https://raw.githubusercontent.com/%s/%s/hotfix/%s")
STATE = os.path.join(KIT, "updates", "dev-sha")
OK_EXT = (".py", ".html", ".md", ".js", ".sh", ".json", ".png")


def get(url, t=10):
    if url.startswith("https://api.github.com/"):          # a fresh answer: some networks hand back an old one for minutes
        import time
        url += ("&" if "?" in url else "?") + "fresh=%d" % int(time.time())
    req = urllib.request.Request(url, headers={"User-Agent": "pocket-editor-dev", "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=t) as r:
        return r.read()


def main():
    if not os.path.isfile(os.path.join(KIT, "dev-updates")):
        return
    sha = json.loads(get(API % REPO))["sha"]
    try:
        with open(STATE) as f:
            if f.read().strip() == sha:
                return
    except OSError:
        pass
    todo = {}
    for line in get(RAW % (REPO, sha, "FILES.txt")).decode("utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        name, _, target = line.partition(" ")
        target = os.path.normpath(target.strip() or name)
        if target.startswith("..") or os.path.isabs(target) or not target.endswith(OK_EXT):
            continue
        data = get(RAW % (REPO, sha, name), 30)
        if data and (target.endswith(".md") or target == "setup/permissions.json") and b"{{" in data:
            try:                                   # notes with {{BLANKS}} are filled in, like a real update does
                sys.path.insert(0, KIT)
                import config
                data = config.fill(data.decode("utf-8")).encode("utf-8")
            except Exception:
                data = None                        # never put a note with blanks on the phone
        if data:
            todo[target] = data
    changed = []
    for target, data in todo.items():
        dest = os.path.join(KIT, target)
        try:
            with open(dest, "rb") as f:
                if f.read() == data:
                    continue
        except OSError:
            pass
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        part = "%s.new%d" % (dest, os.getpid())                # its own name: two updates at once never trip on each other
        with open(part, "wb") as f:
            f.write(data)
        os.replace(part, dest)
        changed.append(target)
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    with open(STATE, "w") as f:
        f.write(sha)
    print("dev update %s: %s" % (sha[:7], ", ".join(changed) or "nothing new"), flush=True)
    if any(c.endswith(".py") and c.startswith("review") for c in changed):      # the panel keeps itself alive: stopping it starts the new one in 2 s
        import subprocess
        subprocess.run(["pkill", "-f", os.path.join(KIT, "review", "server.py")], timeout=10)


try:
    main()
except Exception as e:                      # never stops the editor from starting
    print("dev update skipped: %s: %s" % (type(e).__name__, e), file=sys.stderr, flush=True)
