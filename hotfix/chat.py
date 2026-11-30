"""Hand a message to the app's running chat, the way the user would type it: into the tmux session "pd".

The chat runs in Termux's tmux (see setup/bootstrap.sh: socket <app folder>/tmux-<id>/<config internal.tmux_socket>, session "pd");
Termux's tmux can be called from inside Ubuntu. Nothing is typed unless the screen shows Claude's empty input box, so a
login screen, a question waiting for an answer, or text the user has not sent yet is never touched.
"""
import glob
import os
import re
import shutil
import subprocess
import threading
import time
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402

TERMUX = config.TERMUX + "/usr/bin/tmux"
APP = config.APPDIR
LAUNCHER = os.environ.get("PD_LAUNCHER", os.path.expanduser("~/.local/bin/" + config.LAUNCHER))
KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WAIT = float(os.environ.get("PD_CHAT_WAIT", "90"))
LOCK = threading.Lock()
SGR = re.compile(r"\x1b\[([0-9;:]*)m")
OTHER_ESCAPES = re.compile(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b\[[0-9;?]*[A-Za-ln-z]")


# Claude shows a long paste (over about 800 characters) as one placeholder instead of the text
PASTED = re.compile(r"\[Pastedtext#\d+(\+\d+lines?)?\]")
LONG = 600


class Problem(Exception):
    """why: no_tmux, not_installed, start_failed, waiting (not at the input box), typing (unsent text), not_sent"""
    def __init__(self, why):
        super().__init__(why)
        self.why = why


def tmux_program():
    p = os.environ.get("PD_TMUX") or (TERMUX if os.path.exists(TERMUX) else shutil.which("tmux"))
    if not p:
        raise Problem("no_tmux")
    return p


def socket_path():
    if os.environ.get("PD_TMUX_SOCKET"):
        return os.environ["PD_TMUX_SOCKET"]
    found = sorted(glob.glob(os.path.join(APP, "tmux-*", config.SOCKET)), key=os.path.getmtime)
    if found:
        return found[-1]
    folders = glob.glob(os.path.join(APP, "tmux-*"))         # the id Termux uses; Ubuntu's own id is not it
    return os.path.join(folders[0] if folders else os.path.join(APP, "tmux-%d" % os.getuid()), config.SOCKET)


def tm(*args):
    env = {k: v for k, v in os.environ.items() if k != "TMUX"}
    env.update(LANG="C.UTF-8", LC_ALL="C.UTF-8")
    try:
        return subprocess.run([tmux_program(), "-u", "-S", socket_path(), *args], capture_output=True, text=True,
                              timeout=15, env=env)
    except (OSError, subprocess.TimeoutExpired):
        raise Problem("no_tmux")


def running():
    r = tm("list-panes", "-t", "=pd:", "-F", "#{pane_dead}#{@pd_ended}")
    if r.returncode:
        return False
    if r.stdout.strip() != "0":                             # its chat had ended (same test as the pd command)
        keep_reason()
        tm("kill-session", "-t", "=pd")
        return False
    return True


def interrupt():
    """Esc twice to the running chat: Claude stops what it is doing and waits (nothing is typed, nothing is closed)."""
    if not running():
        return False
    for _ in range(2):
        tm("send-keys", "-t", "=pd:", "Escape")
        time.sleep(0.3)
    return True


def young(seconds=90):
    """True for a chat that started moments ago (warmed up, say): it may still be loading, which is not "busy"."""
    r = tm("display-message", "-p", "-t", "=pd:", "#{session_created}")
    return r.returncode == 0 and r.stdout.strip().isdigit() and time.time() - int(r.stdout) < seconds


def keep_reason():
    """What the ended chat last showed, kept so the reason can be read later."""
    try:
        shown = OTHER_ESCAPES.sub("", SGR.sub("", screen()))
        folder = os.path.join(KIT, "review", "data")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "chat-ended.log"), "a", encoding="utf-8") as f:
            f.write("=== %s\n%s\n" % (time.strftime("%F %T"), shown.strip()[-2000:]))
    except (Problem, OSError):
        pass


def typed_text(line):
    """What the user typed on a screen line: leaves out the cursor and the grey or dim hint text."""
    out, dim, inverse, colored, pos = [], False, False, False, 0
    line = OTHER_ESCAPES.sub("", line)
    for m in list(SGR.finditer(line)) + [None]:
        piece = line[pos:m.start() if m else len(line)]
        if not (dim or inverse or colored):
            out.append(piece)
        if not m:
            break
        pos = m.end()
        codes = [int(c) for c in re.split("[;:]", m.group(1)) if c] or [0]
        i = 0
        while i < len(codes):
            c = codes[i]
            if c == 0:
                dim = inverse = colored = False
            elif c in (2, 22):
                dim = c == 2
            elif c in (7, 27):
                inverse = c == 7
            elif c == 39:
                colored = False
            elif c == 38:                                    # 38;5;n or 38;2;r;g;b
                colored = True
                i += 2 if codes[i + 1:i + 2] == [5] else 4
            elif 30 <= c <= 37 or 90 <= c <= 97:
                colored = True
            i += 1
    return "".join(out).replace("\xa0", " ").strip()


def input_box(screen, every=False):
    """The text waiting in Claude's input box, or None when the screen is not showing the box. every: all the text
    shown there, whatever its color (to check that a pasted message arrived whole)."""
    lines = screen.split("\n")
    plain = [SGR.sub("", OTHER_ESCAPES.sub("", l)).replace("\xa0", " ").rstrip() for l in lines]
    rule = lambda s: s.strip().startswith("────")
    for i in range(len(plain) - 2, 0, -1):
        if plain[i].startswith("❯") and rule(plain[i - 1]):
            end = next((j for j in range(i + 1, len(plain)) if rule(plain[j])), None)
            if end is None or re.match(r"❯\s*\d+\.\s", plain[i]):      # a list of answers to choose from
                return None
            read = (lambda j: plain[j].strip()) if every else (lambda j: typed_text(lines[j]))
            return " ".join([read(i).lstrip("❯").strip()] + [read(j) for j in range(i + 1, end)]).strip()
    return None


def screen():
    return tm("capture-pane", "-p", "-e", "-t", "=pd:").stdout


def wait_for(test, seconds):
    until = time.time() + seconds
    while True:
        box = input_box(screen())
        if test(box) or time.time() > until:
            return box
        time.sleep(0.5)


def settle(seconds=5, limit=30):
    """A chat that just started shows its input box before it takes typing: wait until the screen stops changing."""
    until, last, since = time.time() + limit, None, time.time()
    while time.time() < until:
        now = screen()
        if now != last:
            last, since = now, time.time()
        elif time.time() - since >= seconds:
            return
        time.sleep(0.5)


def paste(message):
    """Pasted as one block, so "@" or "/" in a file name never opens a suggestion list. Returns what the box shows
    then; just after the start, and with file paths, Claude can take several seconds."""
    if tm("set-buffer", "-b", "pdpanel", "--", message).returncode or tm("paste-buffer", "-p", "-d", "-b", "pdpanel", "-t", "=pd:").returncode:
        raise Problem("not_sent")
    return wait_for(bool, 12)


def all_there(message, seconds=8):
    """True once the input box shows exactly this message, every part of it (line wrapping aside)."""
    squeeze = lambda s: "".join((s or "").split())
    until = time.time() + seconds
    while True:
        time.sleep(1)
        shown = squeeze(input_box(screen(), every=True))
        if shown == squeeze(message) or (len(message) > LONG and PASTED.fullmatch(shown)):
            return True
        if time.time() > until:
            return False


def clear_box():
    """Empty the input box. Only used for text the panel put there itself (or in the app, where nobody types here)."""
    for _ in range(4):
        box = input_box(screen())
        if box == "":
            return True
        if box is None:
            return False
        tm("send-keys", "-t", "=pd:", "C-e")
        tm("send-keys", "-t", "=pd:", "-N", str(len(box) + 20), "BSpace")
        time.sleep(1.2)
    return input_box(screen()) == ""


def engine_there():
    """The engine in plain Termux touches this file every second while it can start the chat."""
    try:
        return time.time() - os.path.getmtime(os.path.join(APP, "chat-engine")) < 15
    except OSError:
        return False


def ask_engine():
    """Ask the engine to start the chat: from plain Termux, the way the pd command does, so it does not live inside
    the panel. False when there is no such engine."""
    if os.environ.get("PD_CHAT_COMMAND") or not engine_there():
        return False
    with open(os.path.join(APP, "chat-start"), "w") as f:
        f.write(config.SOCKET + "\n")
    return True


def warm():
    """Start the chat ahead of time (no message), so it is ready when the user taps Start."""
    import runner
    if runner.enabled():                                    # the program way: there is no chat to keep open
        return
    try:
        if not running():
            ask_engine()
    except (Problem, OSError):
        pass


def start():
    """The same launcher the pd command runs, in the same tmux session, so opening the app brings it up."""
    if ask_engine():
        until = time.time() + 6
        while time.time() < until:
            time.sleep(0.5)
            if running():
                return
        raise Problem("start_failed")
    command = os.environ.get("PD_CHAT_COMMAND")
    if not command:
        if not os.path.isfile(LAUNCHER) or not os.path.exists(os.path.join(KIT, ".setup-done")):
            raise Problem("not_installed")
        command = "exec bash -lic 'exec %s'" % LAUNCHER
    os.makedirs(os.path.dirname(socket_path()), mode=0o700, exist_ok=True)
    conf = os.path.join(APP, "tmux.conf")
    r = tm("-f", conf if os.path.exists(conf) else "/dev/null", "new-session", "-d", "-s", "pd", "-x", "80", "-y", "40", command)
    if r.returncode:
        raise Problem("start_failed")


def waiting_text():
    """input_box(), but a paste placeholder counts as text still waiting, whatever its color."""
    shown = screen()
    box, full = input_box(shown), input_box(shown, every=True)
    if box == "" and full and "[Pastedtext#" in "".join(full.split()):
        return full
    return box


def send(message, until=None):
    """Type the message and press Enter. Returns True when the chat had to be started first.
    until: after this time nothing is typed any more (Problem "starting"), so a late message never surprises anyone."""
    if any(ord(c) < 32 or ord(c) == 127 for c in message):
        raise Problem("not_sent")
    with LOCK:
        started = not running()
        if started:
            start()
        loading = started or young()
        left_ = (lambda most: most) if until is None else (lambda most: max(0, min(most, until - time.time())))
        if until is not None and time.time() > until:
            raise Problem("starting")
        end = time.time() + left_(WAIT if loading else 5)
        box = wait_for(lambda b: b is not None, 0)
        while box is None and time.time() < end and running():          # a chat that ended is not waited for
            time.sleep(0.5)
            box = input_box(screen())
        if loading and box is not None:
            settle(3, left_(30))
            box = input_box(screen())
            if until is not None and time.time() > until:
                raise Problem("starting")
        if box is None:
            if not running():
                raise Problem("start_failed")
            raise Problem("starting" if loading else "waiting")
        if box and not (os.environ.get("PD_APP") == "1" and clear_box()):     # in the app nobody types in this chat
            raise Problem("typing")
        if not paste(message):
            time.sleep(2)
            if input_box(screen()) == "":                    # again only into a box that is still empty
                paste(message)
        if not all_there(message):
            # the box was empty before, so what is in it is ours (arrived twice, or in part): clear it and paste once more
            if not clear_box() or not paste(message) or not all_there(message):
                clear_box()
                raise Problem("not_sent")  # part of it missing (a mic file, say), or more than our message: no Enter
        ours = waiting_text()
        for _ in range(4):
            tm("send-keys", "-t", "=pd:", "Enter")
            end = time.time() + 4
            left = waiting_text()
            while left != "" and time.time() < end:
                time.sleep(0.5)
                left = waiting_text()
            if left == "":
                return started
            if not ours or left != ours:                # something else is on screen now: press nothing more
                break
        # Claude sometimes takes the first Enter as part of the paste (a long file path), hence the tries above
        raise Problem("not_sent")
