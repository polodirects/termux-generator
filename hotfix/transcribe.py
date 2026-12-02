"""usage: transcribe.py <audio.wav> <words.json> [lang]   lang: auto, es, or en. Without it: "language" in style.json (auto if unset).
Forcing the wrong language makes Whisper TRANSLATE the speech, so use "es" or "en" only when the video is in that language.
Fast mode for long audio (over 90 s, like many clips joined): Whisper only listens to the parts where someone talks (a
voice detector skips wind, music and silence), and decodes greedily. Short audio (one clip, a voice-over) is done exactly
as before. The same audio, model and language is never transcribed twice (a small cache of finished transcripts).
Sandbox-tested with a stand-in model only; the real speed-up is UNTESTED on the phone."""
import hashlib
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import jobs
if __name__ == "__main__":
    jobs.track()      # an interrupted job continues the next time the app opens
    import memguard
    memguard.speech(memguard.wav_seconds(*sys.argv[1:2]) if sys.argv[2:] else None)      # memory check and time limit
import cuts
import kit
MY_WORDS = kit.STYLE.get("my_words", [])   # the user's names and slang, as hints
import json, sys
import wave, numpy as np

LONG = 90.0                 # seconds: longer audio uses the fast mode
KEEP_CACHED = 24            # finished transcripts kept
# the detector is kept generous so a short "um" next to speech, or a quiet word, is not lost
VAD = {"threshold": 0.3, "min_silence_duration_ms": 1500, "speech_pad_ms": 500, "min_speech_duration_ms": 100}


def cache_path(raw, model, lang, hints, fast):
    key = hashlib.sha1(raw + ("|%s|%s|%s|%s|v2" % (model, lang, hints, fast)).encode()).hexdigest()
    try:
        import config
        base = os.path.join(config.HOME, "cache", "words")
    except Exception:
        base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cache", "words")
    return base, os.path.join(base, key + ".json")


def trim_cache(base):
    try:
        files = sorted((os.path.join(base, f) for f in os.listdir(base)), key=os.path.getmtime)
        for f in files[:-KEEP_CACHED]:
            os.remove(f)
    except OSError:
        pass


def settings_for(seconds):
    """What Whisper is asked to do for audio of this length."""
    if seconds > LONG:
        return {"beam_size": 1, "vad_filter": True, "vad_parameters": VAD}
    return {"beam_size": 5, "vad_filter": False}


def main(argv, make_model=None):
    wf = wave.open(argv[1]); frames = wf.readframes(wf.getnframes()); rate = wf.getframerate()
    audio = np.frombuffer(frames, np.int16).astype(np.float32)/32768
    seconds = len(audio) / float(rate or 16000)
    LANG = (argv[3] if argv[3:] else kit.STYLE.get("language")) or "auto"
    MODEL = kit.whisper_model()
    opts = settings_for(seconds)
    hints = cuts.hints(MY_WORDS)
    base, cached = cache_path(frames, MODEL, LANG, repr(hints), bool(opts["vad_filter"]))
    words = None
    if os.path.exists(cached):
        try:
            with open(cached) as f:
                words = json.load(f)
            os.utime(cached)
            print("Same audio as before: using the transcript already made.")
        except (OSError, ValueError):
            words = None
    if words is None:
        if make_model is None:
            from faster_whisper import WhisperModel as make_model
        m = make_model(MODEL, device="cpu", compute_type="int8", cpu_threads=4)   # 4 threads: over twice as fast as 8 on a phone with 2 fast cores, same output
        segs, info = m.transcribe(audio, language=(None if LANG == "auto" else LANG), word_timestamps=True,
                                  condition_on_previous_text=False, hotwords=hints, **opts)
        words = []
        for s in segs:
            print(f"[{s.start:6.2f}-{s.end:6.2f}] {s.text}")
            for w in s.words:
                words.append({"start": w.start, "end": w.end, "word": w.word, "p": w.probability})
        kept = getattr(info, "duration_after_vad", None)
        if opts["vad_filter"] and kept:
            print("Listened to %.0f of %.0f seconds (the rest has no talking)." % (kept, seconds))
        try:
            os.makedirs(base, exist_ok=True)
            jobs.write(cached, words)
            trim_cache(base)
        except OSError:
            pass
    jobs.write(os.path.abspath(argv[2]), words)   # all or nothing
    if os.path.basename(argv[2]) == "words.json":      # the app offers to redo words made with the quick model
        jobs.write(os.path.join(os.path.dirname(os.path.abspath(argv[2])), "words_model.json"), {"model": MODEL})


if __name__ == "__main__":
    main(sys.argv)
