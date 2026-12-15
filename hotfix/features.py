"""Feature switches: one on/off per big feature, so a feature can be built, shipped switched off, and turned on later.

  shipped list : features.json (in the kit; what every buyer gets)
  this phone   : review/data/features-local.json (never shipped, never overwritten by an update; it wins over the list)
A feature that is not in either file counts as ON. In the panel page: featureOn("name"). In Python: features.on("name").
To add a feature: add its name to features.json (false = hidden), tag its button in the page (feature:"name"), and in the
server, answer features.on("name") == False with {"ok": false, "why": "off"}. MAP.md has the steps."""
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SHIPPED = os.path.join(HERE, "features.json")


def local_path():
    return os.path.join(os.environ.get("PD_CHAT_DATA") or os.path.join(HERE, "review", "data"), "features-local.json")


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        return {}
    return {str(k): v for k, v in got.items() if isinstance(v, bool)} if isinstance(got, dict) else {}


def get():
    """name -> True/False for every feature either file names."""
    out = _read(SHIPPED)
    out.update(_read(local_path()))
    return out


def on(name):
    return get().get(name, True)


def set_local(name, value):
    """Write one switch into this phone's own file (used by the dev button; the list in the kit is never touched)."""
    mine = _read(local_path())
    mine[str(name)] = bool(value)
    path = local_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(mine, f)
    os.replace(tmp, path)
