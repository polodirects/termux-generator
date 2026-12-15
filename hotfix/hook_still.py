"""Render one still frame with the hook title, for font and position tests.

usage: python -I hook_still.py <src video> <time s> <out.png> "line 1 / line 2" [--top PX] [--font TTF]
- Text is used exactly as typed (no capitalization changes); " / " separates lines.
- Gap between lines = half a line height (font ascent+descent).
- Color, font, width, position and shadow come from the "hook" part of style.json.
"""
import argparse, subprocess, sys, tempfile, os
from PIL import Image, ImageDraw, ImageFilter, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import kit
HK = kit.STYLE["hook"]
ST = HK["still"]

ap = argparse.ArgumentParser()
ap.add_argument("src"); ap.add_argument("time"); ap.add_argument("out"); ap.add_argument("text")
ap.add_argument("--top", type=int, default=ST["top"])
ap.add_argument("--font", default=None)
a = ap.parse_args()
a.font = a.font or kit.font_path()

W, H = 1080, 1920
FILL, COLOR = ST["width"], kit.color(HK["text_color"])
SHADOW_ALPHA, SHADOW_BLUR, SHADOW_OFF = ST["shadow_alpha"], ST["shadow_blur"], tuple(ST["shadow_offset"])
lines = [l.strip() for l in a.text.split(" / ")]

def ink_w(font, s):
    l, _, r, _ = font.getbbox(s); return r - l

# solve the font size so the widest line fills the target width
size = 400
for _ in range(4):
    f = ImageFont.truetype(a.font, size)
    size = round(size * W * FILL / max(ink_w(f, l) for l in lines))
font = ImageFont.truetype(a.font, size)
asc, desc = font.getmetrics()
cap_top = font.getbbox("H")[1]          # offset from draw origin to top of capitals
line_h = asc + desc
pitch = (font.getbbox("H")[3] - cap_top) + line_h // 2   # cap height + half-line gap

text = Image.new("RGBA", (W, H), (0, 0, 0, 0))
d = ImageDraw.Draw(text)
for i, l in enumerate(lines):
    bl, _, br, _ = font.getbbox(l)
    x = (W - (br - bl)) // 2 - bl
    y = a.top + i * pitch - cap_top
    d.text((x, y), l, font=font, fill=COLOR)

alpha = text.getchannel("A").point(lambda v: v * SHADOW_ALPHA // 255)
shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0)); shadow.putalpha(alpha)
shadow = shadow.filter(ImageFilter.GaussianBlur(SHADOW_BLUR))

import atexit, shutil
_dir = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _dir, True)      # the scratch folder is removed when this ends
tmp = os.path.join(_dir, "frame.png")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", a.time, "-i", a.src, "-frames:v", "1", "-vf",
                f"scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,setsar=1",
                tmp], check=True)
frame = Image.open(tmp).convert("RGBA")
frame.alpha_composite(shadow, SHADOW_OFF)
frame.alpha_composite(text)
frame.convert("RGB").save(a.out)
print(f"wrote {a.out}: size {size}px, lines {lines}, pitch {pitch}px, top {a.top}px, "
      f"widest ink {max(ink_w(font, l) for l in lines)}px of {W}")
