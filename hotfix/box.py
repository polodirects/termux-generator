"""Whatever the hidden chat is waiting on, in plain words, so the app can always show it (box.js draws the card).

look()    the question waiting right now, or None: a yes/no box or any other list in the chat, a screen that is not
          the chat's input box (after a few seconds), or a question asked with talk.py ask
answer()  press the key for the user's choice, only while the very same question is still on screen
"""
import hashlib
import os
import re
import threading
import time

import chat
import runner
import story
import talk

KIT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOXES = (("delete", r"(rm|rmdir|shred|unlink|truncate)\s|\s-delete\b|--delete-originals|cleanup\.py"),
         ("move", r"(mv|cp|rsync)\s"),
         ("install", r"(apt|apt-get|dpkg|pip|pip3|pipx|npm|npx|pkg|curl|wget|git clone)\s|setup\.sh|-m pip\s"))
OPTION = re.compile(r"^[\s│]*(❯)?\s*(\d{1,2})\.\s+(\S.*?)[\s│]*$")
NAME = r"[\"']?([\w][\w\-. ]{0,79}?)[\"']?"
RUN = r"^(?:\S*python[\d.]*\s+(?:-I\s+)?)?(?:[\w./\-]*/)?cleanup\.py\s+" + NAME
SAFE = r"[^;&|`$<>\"']"
# only ONE plain cleanup command may be described as a cleanup: anything added to it gets the general wording
CLEANUP = re.compile(RUN + r"\s+--final\s+(?:\"%s+\.(?:mp4|mov|m4v)\"|'%s+\.(?:mp4|mov|m4v)'|(?:(?!\s-)%s)+\.(?:mp4|mov|m4v))$" % (SAFE, SAFE, SAFE), re.I)
ORIGINALS = re.compile(RUN + r"\s+--delete-originals$")
# a progress note only: its quoted words may name cleanup.py (which is why the box opens) but nothing there is run
NOTE = re.compile(r"^(?:\S*python[\d.]*\s+(?:-I\s+)?)?(?:[\w./\-]*/)?note\.py\s+status(?:\s+\"[^\"`$\\]*\")+$")
PATIENCE = 8                    # seconds an unreadable screen must stay before it counts as a question
_lock = threading.Lock()
_odd = [None, 0]


def kind_of(text):
    return next((kind for kind, words in BOXES if re.search(r"(^|[\s/])(%s)" % words, text)), "other")


def parse(shown):
    """The list the chat is showing instead of its input box: {"id", "region", "command", "options", "at"}, or None."""
    lines = [l.rstrip() for l in shown.split("\n")]
    cursor = next((i for i in range(len(lines) - 1, -1, -1) if (m := OPTION.match(lines[i])) and m.group(1)), None)
    if cursor is None:
        return None
    first = next((i for i in range(cursor, max(-1, cursor - 30), -1) if (m := OPTION.match(lines[i])) and m.group(2) == "1"), None)
    if first is None:
        return None
    options, at = [], 1
    for line in lines[first:]:
        m = OPTION.match(line)
        if m and int(m.group(2)) == len(options) + 1:
            options.append(m.group(3))
            if m.group(1):
                at = len(options)
        elif re.search(r"Esc to|^\s*──", line):
            break
    top = next((i + 1 for i in range(first - 1, -1, -1) if lines[i].lstrip().startswith("────")), max(0, first - 20))
    region = [l.strip() for l in lines[top:first] if l.strip(" │─╌╭╮╰╯")]
    command = " ".join(l.lstrip("│").strip() for l in region if l.startswith("│"))
    ident = hashlib.sha1("\n".join(region + options).encode()).hexdigest()[:16]
    return {"id": ident, "region": "\n".join(region), "command": command, "options": options, "at": at}


def title(name):
    words = " ".join(re.sub(r"[-_]+", " ", name).split())
    return words[:1].upper() + words[1:]


def why():
    """The editor's last plain sentence, when it is fresh: it says why it is asking."""
    said = next((m for m in reversed(talk.read()["messages"]) if m["kind"] == "say" and time.time() - m["at"] < 600), None)
    return said["text"] if said else ""


def button(value, en, es, main=False):
    return {"value": value, "en": en, "es": es, "main": main}


def words(found):
    """The card for a list on screen: what the editor wants to do and why, never a command."""
    region, command, options = found["region"], found["command"], found["options"]
    yes_no = options[0].lower().startswith("yes") and any(o.lower().startswith("no") for o in options)
    card = {"id": found["id"], "why": ""}
    if not yes_no:
        asked = [l.strip("│ ") for l in region.split("\n")][-3:]
        card.update(kind="menu", en="Your editor is asking: " + " ".join(asked), es="Tu editor pregunta: " + " ".join(asked),
                    buttons=[button("n:%d" % (i + 1), o, o) for i, o in enumerate(options[:6])] + [button("esc", "Close this question", "Cerrar la pregunta")])
        return card
    is_command = "Bash command" in region
    clean = is_command and CLEANUP.match(command)
    originals = is_command and ORIGINALS.match(command)
    if clean:
        t = title(clean.group(1))
        card.update(kind="cleanup", en="Clean up the working files from '%s'? Your finished video stays." % t,
                    es="¿Borro los archivos de trabajo de '%s'? Tu video terminado se queda." % t,
                    buttons=[button("yes", "Yes, clean up", "Sí, limpiar", True), button("no", "No, keep them", "No, dejarlos")])
        return card
    if originals:
        t = title(originals.group(1))
        card.update(kind="originals", en="Delete your original recordings of '%s'? Your finished video stays, but the recordings are gone for good." % t,
                    es="¿Borro tus grabaciones originales de '%s'? El video terminado se queda, pero las grabaciones se pierden para siempre." % t,
                    buttons=[button("yes", "Yes, delete the recordings", "Sí, borrar las grabaciones"), button("no", "No, keep them", "No, dejarlas", True)])
        return card
    if is_command and NOTE.match(command):
        card.update(kind="note", en="Save a note about where this video stands? Nothing gets deleted.",
                    es="¿Guardo una nota de cómo va este video? No se borra nada.",
                    buttons=[button("yes", "Yes, save it", "Sí, guardarla", True), button("no", "Don't save it", "No guardarla")])
        return card
    if is_command:
        kind = kind_of(command or region)
    elif re.search(r"make this edit|want to (create|overwrite)|Edit file|Create file|Overwrite file", region):
        kind = "edit"
    elif re.search(r"Fetch|Web ?Search", region):
        kind = "web"
    else:
        kind = "other"
    en, es = {"delete": ("delete some files", "borrar unos archivos"), "move": ("move or copy some files", "mover o copiar unos archivos"),
              "install": ("download or install something", "descargar o instalar algo"), "edit": ("change a file", "cambiar un archivo"),
              "web": ("look something up on the internet", "buscar algo en internet"), "other": ("do a step that needs your OK", "hacer un paso que necesita tu permiso")}[kind]
    video = re.search(r"/?work/([\w\-. ]+?)(?=/|\s|$)", command)
    files = [] if video else [os.path.basename(p.strip("\"'").rstrip("/")) for p in command.split()[1:] if kind in ("delete", "move") and "/" in p and not p.startswith("-")]
    more_en = " for '%s'" % title(video.group(1)) if video else (": " + ", ".join(files[:3]) + (" and more" if len(files) > 3 else "") if files else "")
    more_es = " de '%s'" % title(video.group(1)) if video else (": " + ", ".join(files[:3]) + (" y más" if len(files) > 3 else "") if files else "")
    card.update(kind=kind, en="Your editor wants to %s%s. Is that OK?" % (en, more_en), es="Tu editor quiere %s%s. ¿Está bien?" % (es, more_es), why=why(),
                buttons=[button("yes", "Allow it", "Permitir", True), button("no", "Don't allow", "No permitir")])
    return card


def screen():
    try:
        return chat.screen()
    except chat.Problem:
        return ""


def permission():
    """The program way: a step waiting for their yes or no (aihook.py), shaped like a box on the old screen."""
    p = runner.load(runner.PERMISSION, None)
    if not p or p.get("answer") or not runner.alive(p.get("pid"), "aihook.py"):
        return None
    head = "Bash command" if p.get("tool") == "Bash" else "Fetch" if p.get("tool", "").startswith("Web") else "Edit file"
    return {"id": p["id"], "region": head + "\n\u2502 " + (p.get("command") or p.get("file") or ""),
            "command": p.get("command") or p.get("file") or "", "options": ["Yes", "No"], "at": 1}


def sign_in():
    """The program way: the last request failed because the AI is logged out. One card with its fix button."""
    st = runner.load(runner.STATUS, {})
    if st.get("why") != "login" or time.time() - st.get("at", 0) > 86400:
        return None
    return {"id": "login-%s" % st.get("id"), "kind": "login", "why": "", "en": runner.SAY["login"][0], "es": runner.SAY["login"][1],
            "buttons": [button("signin", "Sign in", "Entrar", True), button("later", "Close", "Cerrar")]}


def on_screen():
    """True while the chat shows a list to choose from: it waits for the user, it is not stuck."""
    if runner.enabled():
        return permission() is not None
    raw = screen()
    return bool(raw) and chat.input_box(raw) is None and parse(chat.SGR.sub("", chat.OTHER_ESCAPES.sub("", raw)).replace("\xa0", " ")) is not None


def look(force=False):
    """force: a message just could not be delivered, so an unreadable screen counts at once."""
    with _lock:
        program = runner.enabled()
        if program:
            asked = permission()
            if asked:
                return words(asked)
            card = sign_in()
            if card:
                return card
        raw = "" if program else screen()
        plain = chat.SGR.sub("", chat.OTHER_ESCAPES.sub("", raw)).replace("\xa0", " ")
        if plain.strip() and chat.input_box(raw) is None:
            found = parse(plain)
            if found:
                _odd[0] = None
                ready = force or os.path.exists(os.path.join(KIT, ".setup-done"))   # first-time screens have their own
                return words(found) if ready else None
            ident = "odd-" + hashlib.sha1(re.sub(r"[\d\W]+", "", plain)[-300:].encode()).hexdigest()[:12]
            if _odd[0] != ident:
                _odd[:] = [ident, time.time()]
            try:
                settled = time.time() - _odd[1] >= PATIENCE and not chat.young() and os.path.exists(os.path.join(KIT, ".setup-done"))
            except chat.Problem:
                settled = False
            if force or settled:
                return {"id": ident, "kind": "stuck", "why": "",
                        "en": "Your editor stopped on a screen I can't read. Should it go on?",
                        "es": "Tu editor se detuvo en una pantalla que no puedo leer. ¿Sigue adelante?",
                        "buttons": [button("enter", "Go on", "Seguir", True), button("esc", "Close it", "Cerrarla")]}
        else:
            _odd[0] = None
    found = story.waiting()
    if found:
        video, c = found
        rows = [["About", "De qué trata", c["about"]], ["For", "Para quién", c["for"]], ["Takeaway", "Lo que se llevan", c["takeaway"]]]
        rows += [[en, es, " / ".join(c["shape"][k])] for k, en, es in story.PARTS]
        if c.get("moments"):
            clock = lambda t: "%d:%02d" % (t // 60, t % 60)
            rows.append(["Moments", "Momentos", ", ".join("%s %s" % (clock(m["t"]), m["kind"]) for m in c["moments"])])
        if c.get("max"):
            rows.append(["Length", "Duración", "%g s max" % c["max"]])
        hooks = c.get("hooks") or []
        for j, h in enumerate(hooks):
            rows.append(["Other hook %d" % (j + 2), "Otro gancho %d" % (j + 2), h["text"]])
        if c.get("script"):                                  # the words they will hear, in order: a bad cut shows here
            rows.append(["What you'll hear", "Lo que vas a oír", "\n".join("· " + t for t in c["script"])])
        return {"id": "story-%s-%d" % (video, c.get("at", 0)), "story": video, "rows": rows, "kind": "story", "why": "",
                "en": "Is this your story?", "es": "¿Es esta tu historia?",
                "buttons": [button("yes", "Yes, that's it", "Sí, es eso", True)]
                + [button("hook%d" % j, "Use other hook %d" % (j + 2), "Usar otro gancho %d" % (j + 2)) for j in range(len(hooks))]
                + [button("fix", "Fix it", "Arreglarla")]}
    ask = next((a for a in talk.read()["asks"] if a["answer"] is None), None)
    if ask:
        return {"id": "ask-" + ask["id"], "ask": ask["id"], "kind": "ask", "why": "", "en": ask["q"], "es": ask["q"],
                "buttons": [dict(button(c.get("value") or c["label"], c["label"], c["label"]), does=c.get("does", "")) for c in ask["choices"]]}
    return None


def press(*keys):
    return chat.tm("send-keys", "-t", "=pd:", *keys).returncode == 0


def answer(ident, choice):
    """choice: yes, no, n:<number>, enter or esc. False when that question is not on screen any more."""
    card = look(force=True)
    if not card or card["id"] != ident or choice not in [b["value"] for b in card["buttons"]] or card["kind"] in ("ask", "story"):
        return False
    if runner.enabled():
        if card["kind"] == "login":
            runner.save(runner.STATUS, {})
            return True
        p = runner.load(runner.PERMISSION, None)
        if not p or p.get("id") != ident:
            return False
        runner.save(runner.PERMISSION, dict(p, answer="yes" if choice == "yes" else "no"))
        return True
    try:
        if choice in ("no", "esc"):
            return press("Escape")
        if choice == "enter":
            return press("Enter")
        want = 1 if choice == "yes" else int(choice[2:])
        found = parse(chat.SGR.sub("", screen()))
        if found and found["at"] != want:                    # move the pointer there, and check before confirming
            press("-N", str(abs(want - found["at"])), "Down" if want > found["at"] else "Up")
            time.sleep(0.8)
            found = parse(chat.SGR.sub("", screen()))
        return bool(found and found["id"] == ident and found["at"] == want and press("Enter"))
    except chat.Problem:
        return False
