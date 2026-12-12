"""usage: textpop.py <gag json> <out.png> [landscape]   one text pop or slam, drawn by the export's own code, for the
app's preview. Prints {"y": centre height 0-1, "w": width 0-1, "h": height 0-1} of the frame."""
import json
import os
import sys

if len(sys.argv) > 3 and sys.argv[3] == "landscape":
    os.environ["PD_SIZE"] = "1920x1080"
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
args, sys.argv = sys.argv[1:], [os.path.join(here, "gags.py")]
import gags  # noqa: E402


def main():
    g = json.loads(args[0])
    g.setdefault("type", "text")
    g["text"] = " ".join(str(g.get("text") or "").split())[:200] or " "
    word, y = gags.text_pop_word(g)
    word.save(args[1])
    print(json.dumps({"y": round(y, 4), "w": round(word.width / gags.W, 4), "h": round(word.height / gags.H, 4)}))


if __name__ == "__main__":
    main()
