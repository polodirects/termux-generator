#!/usr/bin/env python3
"""Keep track of the running video job, so a job that Android killed continues by itself the next time the app opens.
One job runs at a time. Standard library only.

  jobs.py run <steps.json>   run several steps in order: {"video": "my-video", "steps": [["build.py", ...], ["tt_pass.py", ...],
                             ["ffmpeg", ...]]}. A step is a kit video tool with its arguments, or one ffmpeg command.
  jobs.py status             is a job running, interrupted, or none
  jobs.py wait               wait until the running job ends, then say how it ended
  jobs.py resume             continue an interrupted job (--force: also one that was given up on)
  jobs.py cancel             stop the job and forget it (use this whenever the user wants it stopped)

The video tools (transcribe, checkcut, build, hook, gags, tt_pass, sfx_mix, split) register themselves when run directly,
so a single step needs nothing extra. Render chunks that are already done are kept (chunks.py).

How an interruption is noticed: the job is written to jobs/current.json and removed when it ends. While it runs, a file
lock is held; Android killing Termux frees the lock but leaves the file. A step that ends with a normal error is not
an interruption: it is removed, and the error is shown as usual.
"""
import contextlib
import fcntl
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import config  # noqa: E402

KIT = os.path.dirname(os.path.abspath(__file__))
DIR = os.path.join(KIT, "jobs")
CURRENT = os.path.join(DIR, "current.json")
LAST = os.path.join(DIR, "last.json")          # how the latest job ended
MADE = os.path.join(DIR, "made.json")          # ledger of the files the kit wrote (cleanup.py only ever deletes these)
LOCKFILE = os.path.join(DIR, "lock")
RESUME_LOG = os.path.join(DIR, "resume.log")
PROMPT = os.path.join(DIR, "resume-prompt.txt")
TMP = os.path.join(DIR, "tmp")
WORK = os.path.join(KIT, "work")

RENDERS = {"build.py", "hook.py", "gags.py", "tt_pass.py", "split.py", "sfx_mix.py", "ffmpeg"}
INTERRUPTED = 75        # exit code of a step whose ffmpeg (or other helper) was killed from outside
MAX_RESUMES = 3         # restarts in a row without any progress before giving up

# tool -> position of its output file among the arguments
TOOLS = {"outfmt.py": 0, "transcribe.py": 1, "checkcut.py": None, "build.py": 2, "hook.py": 1, "gags.py": 1,
         "tt_pass.py": 2, "sfx_mix.py": 3, "split.py": 1, "loudness.py": 0}

TEXT = {
    "resumed": {"en": "Your video was interrupted, I'm picking up where I left off.",
                "es": "Tu video se interrumpió; sigo donde me quedé."},
    "stuck": {"en": "Your video keeps getting interrupted at the same point, so I stopped retrying; let's check your phone's settings.",
              "es": "Tu video se interrumpe siempre en el mismo punto, así que dejé de reintentar; revisemos los ajustes de tu teléfono."},
    "busy": {"en": "Another video job is still running; wait for it to finish.",
             "es": "Todavía hay otro trabajo de video en marcha; espera a que termine."},
}


# ---------------------------------------------------------------- small files
def read(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write(path, data):
    """All or nothing: a kill in the middle never leaves half a file."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def remove(path):
    with contextlib.suppress(FileNotFoundError):
        os.remove(path)


def lock():
    """The job lock, or None while a job is running. The caller closes it to let go."""
    os.makedirs(DIR, exist_ok=True)
    f = open(LOCKFILE, "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def language():
    try:
        with open(os.path.expanduser("~/.pd-lang"), encoding="utf-8") as f:
            return "es" if f.read().startswith("es") else "en"
    except OSError:
        return "en"


# ---------------------------------------------------------------- what a job is
def video_of(steps, cwd):
    """The video's name: its work folder work/<name>, else the output file's name without _vN."""
    root = os.path.realpath(WORK) + os.sep
    for step in steps:
        for arg in step[1:]:
            p = os.path.realpath(os.path.join(cwd, arg))
            if p.startswith(root):
                name = p[len(root):].split(os.sep)[0]
                if name != "cutcache":
                    return name
    for step in reversed(steps):
        out = output_of(step)
        if out:
            return re.sub(r"_v\d+$", "", os.path.splitext(os.path.basename(out))[0])
    return ""


def output_of(step):
    tool = os.path.basename(step[0])
    if tool == "ffmpeg":
        return step[-1] if len(step) > 1 else None
    i = TOOLS.get(tool)
    if i is None or len(step) <= i + 1:
        return None
    if tool == "build.py" and "--plan" in step:
        return None
    return step[i + 1]


def with_loudness(steps, cwd):
    """A render that ends in a finished video gets one more step: even out its volume (loudness.py)."""
    if any(os.path.basename(s[0]) == "loudness.py" for s in steps):
        return steps
    folders = [os.path.realpath(config.MOVIES), os.path.realpath(os.path.join(config.MEDIA, "finals"))]
    for step in reversed(steps):
        out = output_of(step)
        if out:
            path = os.path.realpath(os.path.join(cwd, out))
            final = path.lower().endswith((".mp4", ".mov", ".m4v")) and any(path.startswith(f + os.sep) for f in folders)
            return steps + [["loudness.py", out]] if final else steps
    return steps


OUT_CHOICES = os.path.join(KIT, "review", "data", "_export_out.json")   # the export screen's choices, per video


def with_outfmt(steps, video):
    """The person picked a size, speed or bitrate on the export screen: one step re-saves the finished video with it.
    It goes right before loudness.py (which keeps the picture as it is)."""
    try:
        with open(OUT_CHOICES) as f:
            c = (json.load(f) or {}).get(video or "")
    except (OSError, ValueError):
        return steps
    if not c or any(os.path.basename(s[0]) == "outfmt.py" for s in steps):
        return steps
    for k, s in enumerate(steps):
        if os.path.basename(s[0]) == "loudness.py" and len(s) > 1:
            return steps[:k] + [["outfmt.py", s[1], str(c.get("res", 1080)), str(c.get("fps", 30)), str(c.get("mbps", "auto"))]] + steps[k:]
    return steps


def new_job(steps, video=None, log=None):
    cwd = os.getcwd()
    steps = with_loudness(steps, cwd)
    steps = with_outfmt(steps, video or video_of(steps, cwd))
    return {"video": video or video_of(steps, cwd), "steps": steps, "done": 0, "cwd": cwd, "python": sys.executable,
            "env": {k: v for k, v in os.environ.items() if k.startswith("PD_") and k != "PD_JOB_CHILD"},
            "log": log, "state": "running", "resumes": 0, "progress": 0, "created": time.strftime("%Y-%m-%d %H:%M:%S")}


def progress(job):
    """A number that grows as the job gets further: finished steps, finished render chunks, finished title frames."""
    n = job["done"] * 1_000_000
    seen = set()
    for step in job["steps"]:
        for arg in step[1:]:
            d = os.path.join(job["cwd"], arg)
            if d in seen or not os.path.isdir(d):
                continue
            seen.add(d)
            with contextlib.suppress(OSError):
                n += sum(1 for f in os.listdir(os.path.join(d, "chunks")) if f.endswith(".sig"))
            with contextlib.suppress(OSError):
                n += sum(1 for f in os.listdir(d) if f.startswith("mask_"))
    return n


def stamp_of(path):
    s = os.stat(path)
    return {"size": s.st_size, "mtime_ns": s.st_mtime_ns}


def unchanged(path, entry):
    return "size" in entry and all(entry[k] == v for k, v in stamp_of(path).items())


def claim_output(job, step):
    """Before a step runs: note the file it is about to write. A file already there that the kit did not leave like that
    is the user's, and is never noted (so cleanup.py can never delete it)."""
    out = output_of(step)
    if not out:
        return
    path = os.path.realpath(os.path.join(job["cwd"], out))
    made = read(MADE, {})
    if os.path.exists(path):
        entry = made.get(path)
        # No stamp yet = the kit was killed while writing it.
        if entry is None or ("size" in entry and not unchanged(path, entry)):
            if made.pop(path, None) is not None:
                write(MADE, made)
            return
    made[path] = {"video": job["video"], "done": False}
    write(MADE, made)


def seal_output(job, step, done):
    """After a step ends (well or not): remember exactly how the kit left the file."""
    out = output_of(step)
    if not out:
        return
    path = os.path.realpath(os.path.join(job["cwd"], out))
    made = read(MADE, {})
    if path not in made or (not done and "size" in made[path]):
        return
    if os.path.isfile(path):
        made[path] = dict(stamp_of(path), video=job["video"], done=done)
    else:
        made.pop(path)
    write(MADE, made)


def seal_unfinished(job):
    """A job that is being dropped: close the note on the half-written file it left."""
    if job and job.get("done", 0) < len(job.get("steps", [])):
        seal_output(job, job["steps"][job["done"]], False)


def remember_sources(job, step):
    """The recordings a build uses, so cleanup.py knows the originals even after the work folder is gone."""
    if os.path.basename(step[0]) != "build.py" or len(step) < 3:
        return
    found = [step[2]] + [step[i + 1] for i, a in enumerate(step[:-1]) if a == "--mic"]
    names = set(job.get("sources", []))
    names.update(os.path.realpath(os.path.join(job["cwd"], p)) for p in found)
    job["sources"] = sorted(names)
    all_ = read(os.path.join(DIR, "sources.json"), {})
    all_[job["video"]] = sorted(set(all_.get(job["video"], [])) | names)
    write(os.path.join(DIR, "sources.json"), all_)


def measure(job, step, seconds):
    """Remember how fast this phone renders (seconds of work per second of video), for the app's estimate."""
    cuts = read(os.path.join(job["cwd"], step[1], "cuts.json")) if len(step) > 1 else None
    length = cuts.get("new_duration") if isinstance(cuts, dict) else None
    if length and length > 20 and seconds > 20:          # a resumed render with chunks already done is not a measure
        if not job.get("resumes"):
            with contextlib.suppress(OSError):
                write(os.path.join(DIR, "speed.json"), {"factor": round(seconds / length, 2)})


# ---------------------------------------------------------------- running
def command(job, step):
    if step[0] == "ffmpeg":
        return ["ffmpeg", "-nostdin"] + step[1:]
    return [job["python"], "-I", os.path.join(KIT, os.path.basename(step[0]))] + step[1:]


def run(job, held):
    """Run the job's remaining steps while holding the lock. Returns the exit code."""
    job.update(state="running", pid=os.getpid(), step_pid=None)
    old = read(CURRENT)
    if old and old.get("created") != job["created"]:
        seal_unfinished(old)                    # an interrupted job that this one replaces
    # A finished step whose file is gone has to be made again.
    for i in range(job["done"]):
        out = output_of(job["steps"][i])
        if out and not os.path.exists(os.path.join(job["cwd"], out)):
            job["done"] = i
            break
    write(CURRENT, job)
    remove(LAST)
    shutil.rmtree(TMP, ignore_errors=True)      # leftovers of a job that was killed
    os.makedirs(TMP, exist_ok=True)
    env = dict(os.environ, **job["env"], PD_JOB_CHILD="1", TMPDIR=TMP)
    rc = 0
    import memguard
    if any(os.path.basename(s[0]) in RENDERS for s in job["steps"][job["done"]:]):
        memguard.check("render")
    for i in range(job["done"], len(job["steps"])):
        step = job["steps"][i]
        if len(job["steps"]) > 1:
            print(f"=== step {i + 1} of {len(job['steps'])}: {step[0]}", flush=True)
        remember_sources(job, step)
        claim_output(job, step)
        sys.stdout.flush()
        began = time.time()
        try:
            # The step also holds the lock, so a job is never counted as dead while a step is still alive.
            p = subprocess.Popen(command(job, step), cwd=job["cwd"], env=env, pass_fds=[held.fileno()])
            job["step_pid"] = p.pid
            write(CURRENT, job)
            rc = p.wait()
        except OSError as e:
            print(f"ERROR: {e}", file=sys.stderr)
            rc = 1
        if rc < 0 or rc == INTERRUPTED:
            seal_output(job, step, False)
            job["state"] = "interrupted"
            write(CURRENT, job)
            print("This job was interrupted; it continues with: jobs.py resume", file=sys.stderr)
            return INTERRUPTED
        if rc:
            seal_output(job, step, False)
            # a normal error gets one more try on its own (speech that already had its two tries does not)
            if job.get("retried") != i and rc != memguard.GAVE_UP:
                job["retried"] = i
                print(f"=== step {i + 1} failed (exit {rc}); trying it once more", flush=True)
                try:
                    claim_output(job, step)
                    p = subprocess.Popen(command(job, step), cwd=job["cwd"], env=env, pass_fds=[held.fileno()])
                    job["step_pid"] = p.pid
                    write(CURRENT, job)
                    rc = p.wait()
                except OSError:
                    rc = 1
                if rc < 0 or rc == INTERRUPTED:
                    seal_output(job, step, False)
                    job["state"] = "interrupted"
                    write(CURRENT, job)
                    return INTERRUPTED
            if rc:
                seal_output(job, step, False)
                break
        if os.path.basename(step[0]) == "build.py":
            measure(job, step, time.time() - began)
        seal_output(job, step, True)
        job["done"] = i + 1
        write(CURRENT, job)
    write(LAST, {"video": job["video"], "ok": rc == 0, "exit": rc, "failed_step": None if rc == 0 else job["steps"][job["done"]],
                 "outputs": [o for o in map(output_of, job["steps"][:job["done"]]) if o], "log": job["log"],
                 "ended": time.strftime("%Y-%m-%d %H:%M:%S")})
    remove(CURRENT)
    shutil.rmtree(TMP, ignore_errors=True)
    memguard.clear()
    return rc


def track():
    """Called first thing by each video tool. Run directly, the tool becomes a one-step job."""
    if os.environ.get("PD_JOB_CHILD"):
        return
    args = sys.argv[1:]
    # Looking only (a plan, one preview frame, help) is not a job.
    if not args or any(a in ("-h", "--help", "--plan", "--preview") for a in args):
        return
    held = lock()
    if held is None:
        sys.exit(TEXT["busy"]["en"] + "\n" + TEXT["busy"]["es"])
    step = [os.path.basename(sys.argv[0])] + args
    sys.exit(run(new_job([step]), held))


def call(cmd, **kw):
    """subprocess.run for a tool's helper (usually ffmpeg): if it was killed from outside, the job counts as interrupted."""
    r = subprocess.run(cmd, **kw)
    check(r.returncode)
    if r.returncode:
        raise subprocess.CalledProcessError(r.returncode, cmd, r.stdout, r.stderr)
    return r


def check(rc):
    if rc is not None and (rc < 0 or rc == INTERRUPTED):
        print("A part of this render was stopped from outside (usually Android freeing memory).", file=sys.stderr)
        sys.exit(INTERRUPTED)


# ---------------------------------------------------------------- commands
def spawn_resume(job, held):
    """Continue the job in the background; the new process inherits the lock, so there is no gap."""
    job["log"] = RESUME_LOG
    write(CURRENT, job)
    with open(RESUME_LOG, "a", encoding="utf-8") as log:
        log.write(f"\n=== resumed {time.strftime('%Y-%m-%d %H:%M:%S')}\n")
        log.flush()
        subprocess.Popen([job["python"], "-I", os.path.abspath(__file__), "continue", str(held.fileno())],
                         stdin=subprocess.DEVNULL, stdout=log, stderr=log, pass_fds=[held.fileno()],
                         start_new_session=True, cwd=KIT)


def resume(launch=False, force=False, lang=None):
    lang = lang or language()
    remove(PROMPT)
    held = lock()
    if held is None:
        if not launch:
            print("A job is already running.")
        return 0
    job = read(CURRENT)
    if not job:
        if not launch:
            print("There is no interrupted job.")
        return 0
    py = sys.executable
    if job["state"] == "stuck" and not force:
        if not launch:
            print("This job was given up on after repeated interruptions. To try again: jobs.py resume --force")
        return 0
    now = progress(job)
    if now > job["progress"] or force:
        job["resumes"] = 0
    if job["resumes"] >= MAX_RESUMES:
        job["state"] = "stuck"
        write(CURRENT, job)
        print(TEXT["stuck"][lang], flush=True)
        if launch:
            prompt(f"A video job ({job['video']}) was interrupted {MAX_RESUMES} times in a row without getting further, so it was "
                   f"NOT restarted. Start your reply with exactly this sentence: \"{TEXT['stuck'][lang]}\" Then show the phone "
                   f"settings (setup/PHONE_SETUP.md, steps A to C, only the part in their language) and check free space. When the user wants to try "
                   f"again, run `{py} -I jobs.py resume --force`.")
        return 0
    job.update(resumes=job["resumes"] + 1, progress=now, state="running")
    print(TEXT["resumed"][lang], flush=True)
    spawn_resume(job, held)
    if launch:
        prompt(f"A video job ({job['video']}) was interrupted and {config.APP} has already restarted it in the background; do "
               f"not start it again. Start your reply with exactly this sentence: \"{TEXT['resumed'][lang]}\" Then run "
               f"`{py} -I jobs.py wait` with run_in_background: true. When it ends, read {RESUME_LOG}, STATUS.md and "
               f"review/plan.json, finish whatever was still left to do for this video, and tell the user.")
    return 0


def prompt(text):
    with open(PROMPT, "w", encoding="utf-8") as f:
        f.write(text)


def describe(job):
    n = len(job["steps"])
    return f"{job['video'] or 'video'}: step {min(job['done'] + 1, n)} of {n} ({job['steps'][min(job['done'], n - 1)][0]})"


def status():
    held = lock()
    job = read(CURRENT)
    if held is None:
        print("running: " + (describe(job) if job else "a video job"))
    elif job:
        print(("given up: " if job["state"] == "stuck" else "interrupted: ") + describe(job))
    else:
        last = read(LAST)
        print("no job" + (f" (last: {last['video']}, {'finished' if last['ok'] else 'failed'} {last['ended']})" if last else ""))
    if held:
        held.close()
    return 0


def wait():
    while True:
        held = lock()
        if held:
            break
        time.sleep(3)
    job, last = read(CURRENT), read(LAST)
    held.close()
    if job:
        print(f"interrupted again: {describe(job)}. To continue: jobs.py resume. Log: {job.get('log')}")
        return INTERRUPTED
    if not last:
        print("no job")
        return 0
    if last["ok"]:
        print(f"finished: {last['video']}. Files: {', '.join(last['outputs']) or '(none)'}. Log: {last['log']}")
        return 0
    print(f"failed: {last['video']}, step {last['failed_step'][0]} (exit {last['exit']}). Log: {last['log']}")
    return 1


def descendants(pid):
    kids = {}
    for d in os.listdir("/proc"):
        if d.isdigit():
            with contextlib.suppress(OSError, ValueError, IndexError):
                with open(f"/proc/{d}/stat") as f:
                    kids.setdefault(int(f.read().rsplit(")", 1)[1].split()[1]), []).append(int(d))
    found, todo = [], [pid]
    while todo:
        found.append(todo.pop())
        todo += kids.get(found[-1], [])
    return found


def cancel():
    job = read(CURRENT)
    held = lock()
    if held is None and job and job.get("pid"):
        roots = [job["pid"], job.get("step_pid")]        # the runner first, so it starts nothing new; then its step
        for p in [p for r in roots if r for p in descendants(r)]:
            if p != os.getpid():
                with contextlib.suppress(OSError):
                    os.kill(p, signal.SIGKILL)
        for _ in range(50):
            held = lock()
            if held:
                break
            time.sleep(0.1)
    if held is None:
        print("ERROR: the job did not stop.")
        return 1
    seal_unfinished(job)
    remove(CURRENT)
    remove(PROMPT)
    shutil.rmtree(TMP, ignore_errors=True)
    held.close()
    if job:
        subprocess.run(["python3", os.path.join(KIT, "review", "status.py"), "idle"], capture_output=True)
        print(f"stopped and forgotten: {describe(job)}")
    else:
        print("there was no job")
    return 0


def run_file(path):
    spec = read(path)
    steps = spec.get("steps") if isinstance(spec, dict) else None
    if not steps or not all(isinstance(s, list) and s and all(isinstance(a, str) for a in s) for s in steps):
        print(f'ERROR: {path} must look like {{"video": "name", "steps": [["build.py", "..."], ...]}}')
        return 2
    for s in steps:
        if s[0] != "ffmpeg" and s[0] not in TOOLS:
            print(f"ERROR: '{s[0]}' cannot be a step; allowed: ffmpeg, {', '.join(TOOLS)}")
            return 2
    held = lock()
    if held is None:
        print(TEXT["busy"]["en"] + "\n" + TEXT["busy"]["es"])
        return 1
    return run(new_job(steps, spec.get("video"), os.path.join(os.path.dirname(os.path.abspath(path)), "render.log")), held)


def main(argv):
    cmd = argv[0] if argv else ""
    if cmd == "run" and len(argv) == 2:
        return run_file(argv[1])
    if cmd == "continue" and len(argv) == 2:     # started by resume, which hands over the lock
        held = os.fdopen(int(argv[1]), "a")
        job = read(CURRENT)
        return run(job, held) if job else 0
    if cmd == "resume":
        lang = argv[argv.index("--lang") + 1] if "--lang" in argv else None
        return resume("--launch" in argv, "--force" in argv, "es" if (lang or "").startswith("es") else lang and "en")
    if cmd in ("status", "wait", "cancel"):
        return {"status": status, "wait": wait, "cancel": cancel}[cmd]()
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
