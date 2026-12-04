"""The app's new picture: the home screen button (Termux:Widget) gets it too (shortcuts/icons/<name>.png).
Only the button this kit made, only when the new picture is in the kit; a copy of the old picture is saved first.
Never stops an update: if anything goes wrong it only writes a line in the log."""
import os
import shutil


def run(ctx):
    try:
        c = ctx.config
        picture = os.path.join(ctx.home, "setup", "shortcut-icon.png")
        if not os.path.isfile(picture):
            ctx.log("no new picture in this kit: nothing to do")
            return
        folder = os.environ.get("PD_SHORTCUTS") or os.path.join(c.TERMUX, "home", ".shortcuts")
        folders = [folder] if os.environ.get("PD_SHORTCUTS") else [folder, os.path.join(c.APPDIR, "shortcuts")]
        mark = ("# %s shortcut" % c.C["internal.home"]).encode()
        with open(picture, "rb") as f:
            new = f.read()
        for where in folders:
            button = os.path.join(where, c.APP)
            if not os.path.isfile(button) or os.path.islink(button):
                continue
            with open(button, "rb") as f:
                if mark not in f.read(4000):
                    continue                          # not a button of ours
            icon = os.path.join(where, "icons", c.APP + ".png")
            if os.path.isfile(icon):
                with open(icon, "rb") as f:
                    if f.read() == new:
                        continue
                ctx.keep(icon)
            os.makedirs(os.path.dirname(icon), mode=0o700, exist_ok=True)
            with open(icon + ".pd-part", "wb") as f:
                f.write(new)
            os.replace(icon + ".pd-part", icon)
            ctx.log("the button's picture is now the new one: %s" % icon)
    except Exception as e:                            # the picture is not worth a failed update
        ctx.log("the button's picture was not changed: %s: %s" % (type(e).__name__, e))
