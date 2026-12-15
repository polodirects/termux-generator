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


# Commands that only look and never change or send anything. Anything else is asked, unless it is one of the kit's own scripts.
LOOK = {"ls", "cat", "head", "tail", "wc", "grep", "egrep", "fgrep", "ffprobe", "df", "du", "md5sum", "sha256sum", "echo", "pwd", "date",
        "sort", "uniq", "stat", "file", "which", "true", "test", "basename", "dirname", "realpath", "nproc", "free", "uptime"}
SECRET = re.compile(r"(^|/)(\.claude(\.json)?|\.ssh|\.gnupg|\.config/(gh|yt-dlp)|\.netrc|\.git-credentials|\.credentials\.json|credentials\.json|"
                    r"token|token\.new|devlink\.json|shadow|passwd)(/|$)", re.I)
BAD_CHARS = re.compile(r"[`\n\r]|\$\(|\$\{|<\(|>\(")


def secret_path(path):
    """True for files that hold a login, key or the app's secret: the AI never reads these by itself."""
    try:
        real = os.path.realpath(str(path))
    except (OSError, ValueError):
        return True
    return bool(SECRET.search(real) or SECRET.search(str(path)))


def kit_script(word, cwd_hint=None):
    """True for a python file that is part of the kit (review/*.py or kit/*.py), named plainly."""
    if not word.endswith(".py") or word.startswith("-"):
        return False
    try:
        sys.path.insert(0, os.path.dirname(HERE))
        import config
        kit = os.path.realpath(config.HOME)
    except Exception:
        return False
    for base in (kit, os.path.join(kit, "review")):
        full = os.path.realpath(word if os.path.isabs(word) else os.path.join(base, word))
        if os.path.isfile(full) and (full == os.path.join(kit, os.path.basename(full)) or full == os.path.join(kit, "review", os.path.basename(full))):
            return True
    return False


def safe_command(cmd):
    """yes only for plain look-only commands or the kit's own scripts; no shell tricks, no redirections to files, no secrets."""
    import shlex
    if not cmd.strip() or BAD_CHARS.search(cmd):
        return False
    cmd = re.sub(r"\s2>&1\b", " ", cmd)
    cmd = re.sub(r"\s>\s*/dev/null\b", " ", cmd)
    try:
        lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
        lex.whitespace_split, lex.commenters = True, ""
        words = list(lex)
    except ValueError:
        return False
    segments, now = [], []
    for w in words:
        if w and set(w) <= set("();<>|&"):
            if w in ("|", "&&", ";", "||"):
                segments.append(now)
                now = []
                continue
            return False                      # a background job, a redirection, a sub-shell
        now.append(w)
    segments.append(now)
    for seg in segments:
        if not seg:
            return False
        if seg[0] == "nohup":
            seg = seg[1:]
        if not seg:
            return False
        if any(secret_path(w) for w in seg[1:] if not w.startswith("-")):
            return False
        prog = os.path.basename(seg[0])
        if prog in LOOK:
            continue
        if seg[0] == "cd" and len(seg) == 2:
            continue
        if prog.startswith("python3") or seg[0].endswith("/bin/python") or seg[0].endswith("/bin/python3"):
            rest = [w for w in seg[1:] if w not in ("-I", "-B", "-u", "-E", "-s")]
            if rest and kit_script(rest[0]) and "-c" not in rest[:1]:
                continue
        return False
    return True


def by_itself(tool, given):
    """yes / None (ask them). Looking is fine except at secrets; edits inside the editor's own folders are fine; a command only
    when safe_command() says it is a plain look or one of the kit's own scripts (everything else asks)."""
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
        except Exception:
            return None
        inbox = os.path.join(os.path.realpath(config.MEDIA), "inbox")
        if path.startswith(inbox + os.sep):
            return None
        return "yes" if any(path == m or path.startswith(m + os.sep) for m in mine) else None
    if tool == "Bash":
        cmd = str(given.get("command") or "")
        if ASK.search(cmd) or RISKY.search(cmd):
            return None
        return "yes" if safe_command(cmd) else None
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
