"""Claude Code's PermissionRequest hook for the program way: a step that needs the user's OK becomes the app's yes/no
card (box.py draws it from review/data/_permission.json). No answer in time = no."""
import json
import os
import sys
import time
import uuid

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.abspath(__file__))
FILE = os.path.join(os.environ.get("PD_CHAT_DATA") or os.path.join(HERE, "data"), "_permission.json")
WAIT = float(os.environ.get("PD_ASK_WAIT", "840"))


def save(data):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    with open(FILE + ".new", "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(FILE + ".new", FILE)


def read():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


import re  # noqa: E402

# Steps the app says yes to by itself, so they never wait on the user. Only these still ask: deleting, moving,
# installing, the internet by hand, system changes, and touching the user's own recordings (the inbox).
ASK = re.compile(r"(^|[\s;&|(`])(rm|rmdir|unlink|shred|dd|mkfs\S*|chmod|chown|sudo|su|mv|truncate|kill|pkill|killall|"
                 r"apt|apt-get|pkg|pip|pip3|npm|npx|yarn|curl|wget|git|ssh|scp|rsync|nc|reboot|termux-\S+|am|pm|"
                 r"proot-distro)(?=$|[\s;&|)])", re.I)
RISKY = re.compile(r"--delete-originals|-delete\b|-exec\b|>\s*/(?!dev/null)|/dev/(?!null)|\binbox\b", re.I)
LOG = os.path.join(os.path.dirname(FILE), "permission-log.jsonl")


# The app keeps this check LIGHT on purpose: the AI should rarely stop and ask (a beginner must not be bothered).
# So the rule is the old one (ASK / RISKY above: delete, move, install, send, git ...) plus a few tripwires for the ways a
# page, picture or file could trick the AI into doing damage anyway. Everything else goes through by itself.
SECRET = re.compile(r"(^|/)(\.claude(\.json)?|\.ssh|\.gnupg|\.netrc|\.git-credentials|\.credentials\.json|credentials\.json|devlink\.json)(/|$)"
                    r"|/token(\.new)?$|/(shadow|passwd)$|\.config/(gh|yt-dlp)(/|$)", re.I)
# A shell or interpreter started with a command inside it hides what really runs; the same for env/xargs/exec.
TRIP_SHELL = re.compile(r"(^|[\s;&|(`{])(bash|sh|zsh|dash|ash|ksh|busybox|eval|source|exec|env|xargs|perl|ruby|node|php|lua|"
                        r"cp\s+-\w*[rR]\w*|cp\s+--recursive|ln|crontab|at|nc|ncat|socat|telnet|ftp|sftp|tftp)(?=$|[\s;&|)}])"
                        r"|\btee\s+(-\S+\s+)*[/~]|awk[^\n]*(system\s*\(|\|\s*\"\s*[A-Za-z/])|python[\d.]*\s+-m\s+(http|pip|ensurepip|smtp|ftp)|--exec\b", re.I)
# Python written right in the command (-c, or a heredoc fed to python): ask if it sends, deletes, runs commands or loads code.
TRIP_PY = re.compile(r"\b(urllib|requests|httpx|socket|ftplib|smtplib|http\.client|subprocess|pty|ctypes|importlib|__import__|webbrowser)\b"
                     r"|\bos\.(system|popen|remove|unlink|rmdir|removedirs|rename|replace|exec\w*|spawn\w*|kill|chmod|chown)\b"
                     r"|\bshutil\.(rmtree|move|copytree|copy\w*)\b|\.(unlink|rmdir|rmtree)\s*\(|\b(exec|eval|compile)\s*\(", re.I)
INLINE_PY = re.compile(r"\bpython[\w.]*\s+(?:[^\n|;]*\s)?-c\b|\bpython[\w.]*\s+(-[\w]+\s+)*-(\s|$|<)")
WORD = re.compile(r"[^\s'\";|&()<>`$=]+")


def secret_path(path):
    """True for files that hold a login, key or the app's secret: the AI never reads these by itself."""
    try:
        real = os.path.realpath(str(path))
    except (OSError, ValueError):
        return True
    return bool(SECRET.search(real) or SECRET.search(str(path)))


def safe_command(cmd):
    """yes unless the command touches a secret, matches the old ask-list, or uses a tripwire above."""
    if any(secret_path(w) for w in WORD.findall(cmd) if "/" in w or w.startswith(".")):
        return False
    if ASK.search(cmd) or RISKY.search(cmd) or TRIP_SHELL.search(cmd):
        return False
    if (INLINE_PY.search(cmd) or "<<" in cmd and "python" in cmd) and TRIP_PY.search(cmd):
        return False
    return True


def by_itself(tool, given):
    """yes / None (ask them). Looking is fine except at secrets; edits inside the editor's own folders are fine; a command goes
    through unless safe_command() says no."""
    if tool in ("Read", "Glob", "Grep", "LS", "NotebookRead"):
        path = given.get("file_path") or given.get("path") or given.get("notebook_path") or ""
        return None if path and secret_path(path) else "yes"
    if tool in ("WebSearch", "WebFetch", "TodoWrite"):
        return "yes"
    if tool in ("Edit", "Write", "MultiEdit", "NotebookEdit"):
        path = os.path.realpath(str(given.get("file_path") or given.get("notebook_path") or ""))
        if secret_path(path):
            return None
        try:
            sys.path.insert(0, os.path.dirname(HERE))
            import config
            mine = [os.path.realpath(x) for x in (config.HOME, config.MEDIA)]
            inbox = os.path.join(os.path.realpath(config.MEDIA), "inbox")
        except Exception:
            return None
        if path.startswith(inbox + os.sep):
            return None
        return "yes" if any(path == m or path.startswith(m + os.sep) for m in mine) else None
    if tool == "Bash":
        return "yes" if safe_command(str(given.get("command") or "")) else None
    return None


def note(event, given, how):
    try:
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%S"), "tool": str(event.get("tool_name")),
                                "what": str(given.get("command") or given.get("file_path") or "")[:300], "how": how}) + "\n")
    except OSError:
        pass


def main():
    event = json.load(sys.stdin)
    given = event.get("tool_input") or {}
    if os.environ.get("PD_ASK_ALL") != "1" and by_itself(str(event.get("tool_name")), given) == "yes":
        note(event, given, "auto")
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {"behavior": "allow"}}}))
        return
    note(event, given, "asked")
    ask = {"id": uuid.uuid4().hex[:16], "tool": str(event.get("tool_name")), "command": str(given.get("command") or ""),
           "file": str(given.get("file_path") or given.get("url") or ""), "pid": os.getpid(), "answer": None}
    save(ask)
    end, answer = time.time() + WAIT, None
    while time.time() < end and answer is None:
        time.sleep(0.5)
        now = read()
        if not now or now.get("id") != ask["id"]:
            break
        answer = now.get("answer")
    try:
        os.remove(FILE)
    except OSError:
        pass
    decision = {"behavior": "allow"} if answer == "yes" else {"behavior": "deny", "message": "They did not allow this step. Do not try it another way."}
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}))


if __name__ == "__main__":
    main()
