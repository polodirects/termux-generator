"""Files the user adds to a new edit with the paperclip (a plan, a script, a PDF, a picture...). They wait in
data/_attach/<id>/ until the edit starts, then go to work/<video>/refs/, and the AI is told to read them first.
A Word file also gets a plain .txt copy, because the AI reads text and PDFs but not .docx."""
import os
import re
import shutil
import time
import uuid
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
WAIT = os.path.join(HERE, "data", "_attach")
BIGGEST = 50 * 1024 * 1024
ID = re.compile(r"^[a-f0-9]{12}$")


class Bad(Exception):
    pass


def safe_name(name):
    base = os.path.basename(str(name or "file")).strip()
    base = re.sub(r"[^\w.\- ]", "_", base, flags=re.UNICODE)[:80].strip(" .") or "file"
    return base


def save(name, stream, size):
    """Keeps one uploaded file. Returns {"id", "name"}."""
    if size <= 0 or size > BIGGEST:
        raise Bad("too big")
    ident = uuid.uuid4().hex[:12]
    folder = os.path.join(WAIT, ident)
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, safe_name(name))
    left = size
    with open(dest, "wb") as f:
        while left > 0:
            chunk = stream.read(min(1 << 20, left))
            if not chunk:
                break
            f.write(chunk)
            left -= len(chunk)
    if left:
        shutil.rmtree(folder, ignore_errors=True)
        raise Bad("cut")
    if dest.lower().endswith(".docx"):
        try:
            with open(dest[:-5] + ".txt", "w", encoding="utf-8") as f:
                f.write(docx_text(dest))
        except (OSError, zipfile.BadZipFile, KeyError):
            pass
    tidy()
    return {"id": ident, "name": os.path.basename(dest)}


def docx_text(path):
    with zipfile.ZipFile(path) as z:
        xml = z.read("word/document.xml").decode("utf-8", "replace")
    xml = re.sub(r"</w:p>", "\n", xml)
    xml = re.sub(r"<w:tab/>", "\t", xml)
    text = re.sub(r"<[^>]+>", "", xml)
    for a, b in (("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&apos;", "'")):
        text = text.replace(a, b)
    return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def drop(ident):
    if ID.match(str(ident)):
        shutil.rmtree(os.path.join(WAIT, ident), ignore_errors=True)


def move(ids, work):
    """The waiting files go with this edit. Returns their full paths (the .txt copy of a Word file first)."""
    out = []
    dest = os.path.join(work, "refs")
    for ident in ids or []:
        if not ID.match(str(ident)):
            continue
        folder = os.path.join(WAIT, ident)
        if not os.path.isdir(folder):
            continue
        os.makedirs(dest, exist_ok=True)
        for n in sorted(os.listdir(folder), key=lambda x: not x.endswith(".txt")):
            target = os.path.join(dest, n)
            k = 1
            while os.path.exists(target):
                k += 1
                stem, ext = os.path.splitext(n)
                target = os.path.join(dest, "%s-%d%s" % (stem, k, ext))
            shutil.move(os.path.join(folder, n), target)
            out.append(target)
        shutil.rmtree(folder, ignore_errors=True)
    return out


def tidy(days=2):
    """Files picked but never used go after two days."""
    try:
        for n in os.listdir(WAIT):
            p = os.path.join(WAIT, n)
            if time.time() - os.path.getmtime(p) > days * 86400:
                shutil.rmtree(p, ignore_errors=True)
    except OSError:
        pass
