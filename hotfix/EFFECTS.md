# Making what isn't built in

Captions are big, bold, solid white with a thin dark outline, in the middle. Set `opacity` below 1 (see-through) ONLY when this same request asks for see-through text.

## Every editing request (with or without a reference picture)
a. Work out what the final result must look like (open any picture first and look closely: font, letter size against the frame, where each line sits, capitals, colors, outline, shadow, how it moves).
b. Compare that with what the app can already do (below).
c. Anything missing (a font, a layout, an animation, an effect, a setting): **BUILD it as part of the same request.** Never stop to say it is missing and never ask them to request it separately.

**A font the phone doesn't have:** pick the closest free font on Google Fonts (openly licensed, OFL) and get the weight you need into THEIR fonts folder:
`python3 review/item.py font "<family>" <weight> "<video>" "<a few of their words>"` — Read the sample it makes and compare letter shapes (the tail of y, the dots of i, how round and how heavy) before you use it; try another family if it is clearly off.

**Words one per line, staggered, very big, popping in with the speech** is a look for `item.py style` on a clip id:
`{"layout": "stack", "font": "<file>", "per": 3, "word_height": 0.2, "spots": [[0.35,0.37],[0.33,0.63],[0.6,0.88]], "case": "lower", "color": "#FFFFFF", "outline": 0, "shadow": 0, "tracking": -0.02, "anim": "pop"}`
· "per": words on screen at once (1 to 6) · "word_height": height of a tall letter (h) as part of the frame height (measure it on their picture)
· "spots": for each word [x of its middle, y of its bottom line (where letters without a tail stand)], 0 to 1 of the frame: measure them on their picture (ignore borders around the video in a screenshot)
· "colors": a list used word by word · "tracking": space between letters · "anim": "pop" | "fade" | "none". A word too wide for the frame is made smaller by itself.
Anything these settings cannot draw: make a new effect (below). Fonts and layouts you use are saved in their "My effects" by themselves (`--name "<short name>"` names it). Nothing you make ever goes into the app's own files.

**A reference picture = ONE try, then the check** (it replaces `--reply`):
1. Build what is missing, apply it to the clip (no clip picked: the one they mean, else the first; `python3 review/item.py show "<video>"` lists the clip ids).
2. `python3 review/item.py check "<video>" "<clip id>" "<the reference picture>"` (add `--crop x,y,w,h` to cut app borders off their screenshot). Read the side-by-side it makes.
3. `python3 review/item.py verdict "<video>" font=same|differs size=.. layout=.. color=.. animation=.. --done "<what you made>" --still "<what is still different, one plain sentence>"`, honestly: "same" only when someone comparing the two would not see a difference. Then END YOUR TURN.
Never change anything after the check, never retry by yourself (they get "Try again" and "Keep this" buttons), and never write "like your picture": only the check says that.

## Name cards are built in
A name card ("name tag", a label with a name, optionally following the head) is NOT a new effect: run `python3 review/item.py namecard "<video>" "<name>" <seconds> [--seconds N] [--follow] --reply "<short answer>"` and end your turn.

## What it can do now
The user asks for an effect, a text style or a look: **you make it.** Never answer that it isn't a feature, isn't supported or can't be done yet. Only a true limit stops you (the phone is out of space, a file is missing, 3 failed tests): then say that one thing in one plain sentence. Pictures attached to the request are the reference: Read them first.

## Text and captions (no new files)
`python3 review/item.py style "<video>" "<id>" '<look>' --reply "<short answer>"`
<id> = a clip id (captions on that whole clip, made first when there are none) or one caption or text id. <look> is JSON with any of:
"pos": "top" | "center" | "bottom" | [x, y] (0 to 1) · "size": times (1.5) · "font": a file name in fonts/ · "bold": true · "color": "#FFFFFF" ·
"opacity": 0.05 to 1 (see-through = 0.5) · "outline": 0 to 20 · "outline_color": "#000000" · "shadow": 0 to 20 · "anim": "fade" | "pop" | "slide" | "none" · and the stacked-word settings above

## A new effect
1. Write three files in `work/<video>/effect-draft/<effect-id>/` (small letters and dashes):
   - `effect.json`: `{"name": "Scanner", "settings": {"color": "#33FF99", "strength": 0.8, "speed": 1.0, "x": 0.5, "y": 0.45, "size": 0.6}}` (numbers or #RRGGBB; keep "strength" and "color" when they make sense: the app has buttons for them)
   - `export.py`: only `def draw(frame, t, dur, p, w, h):` (plus helper functions). frame = h x w x 3 uint8 RGB; return the same shape. t = seconds since the effect starts. p = the settings (a color is [r, g, b]). `np`, `cv2` (drawing tools) and `math` are there: no imports, no files, no while/try/class. Work at any size (use fractions of w and h) and keep it fast. **Only the person** (a white silhouette flash, a glow around her, a colour change on her, blur the background): write `def draw(frame, t, dur, p, w, h, m):` with the extra `m` = h x w array, 1.0 where the person is and 0.0 for the background (soften its edge with `cv2.GaussianBlur(m, (0, 0), 6)`). The first time it runs the phone fetches a small cut-out file (about 16 MB, needs internet once), so tell the user to wait a little. For an effect with the cut-out, preview.glsl is only this stub (the editor shows the real few seconds, made with export.py, so there is nothing to match): `vec4 effect(vec2 uv, float t, float dur) { return vec4(0.0); }`. Tell the user the preview may take a moment to make.

**Recipe, white silhouette flash with a glowing edge** (all the maths on a quarter-size picture: 5 times faster; settings: "strength" 1.0, "glow" 1.0):
```
def draw(frame, t, dur, p, w, h, m):
    a = math.sin(math.pi * t / dur) * p["strength"]
    s = max(8, w // 4)
    sm = cv2.resize(m, (s, max(8, h * s // w)), interpolation=cv2.INTER_AREA)
    body = cv2.GaussianBlur(sm, (0, 0), max(1.0, s * 0.01))
    halo = cv2.GaussianBlur(sm, (0, 0), max(3.0, s * 0.05))
    k = np.clip(body * 0.95 + np.clip(halo * 1.8 - body, 0, 1) * p["glow"], 0, 1) * a
    k = cv2.resize(k, (w, h), interpolation=cv2.INTER_LINEAR)[:, :, np.newaxis]
    return frame + (255 - frame) * k
```
A white wall hides a white fill: keep the bright glowing edge so the shape still reads.
   - `preview.glsl`: only `vec4 effect(vec2 uv, float t, float dur)` (plus helper functions). uv 0..1 from the TOP left. It returns the color drawn OVER the video with its alpha (vec4(0.0) = unchanged). Each setting is a uniform `p_<name>` (float, or vec3 0..1 for a color), `size` is the picture in pixels (vec2), `video` the frame (sampler2D). Declare none of these. WebGL 1: constant loop bounds, floats written 1.0.
   The two versions must look the same. preview.glsl is what the preview AND the new export draw (export.py is for the old export and for cut-out effects), so make preview.glsl the finished look, not a sketch.
2. `python3 review/item.py effect "<video>" "<clip id>" "work/<video>/effect-draft/<effect-id>" --reply "<short answer>"`
   It tests 2 seconds on a copy, then saves it to the user's effects and puts it on the clip (they can change it, turn it off or Undo). FAILED: fix the files and run the same command again; after the 3rd failure stop and tell them in one sentence.
3. Change one already on the timeline: `item.py set "<video>" "<effect block id>" strength 1.5` / `color "#FF0000"` / `param speed 2`.
For a saved effect on another clip, give its folder in the user's effects folder as the draft folder.
These files are the one exception to "never write Python". Never put them in the kit.
