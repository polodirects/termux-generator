# Pocket Editor: map of the repo

Written 2026-12-04. Read this first. If something here is wrong, fix it in the same change that made it wrong.
Anything marked (not checked) was not opened when this was written.

## 1. How a change travels

1. Edit a file in `hotfix/` (this is where the kit's files are kept while we work on them).
2. Make sure the file is listed in `hotfix/FILES.txt`. That file is the ONLY list. It decides what your own phone pulls and what the sold kit contains.
3. Push to `main`. Two things happen by themselves:
   - the **Check** workflow runs `scripts/check.py` (green = OK, red = something broke; open the run to see which line);
   - your own phone (if `dev-updates` exists in its kit folder) pulls the new files within about 3 minutes.
4. To sell or ship to testers: `KIT_VERSION=x.y.z python3 -I scripts/rebundle.py`, commit, push, then run the **Publish kit update** workflow, then copy the three new files from `updates/` (the kit file first, then `update.json.sig` and `update.json`) to the website folder `public_html/app-updates/`. Phones on kit 0.1.4 or newer look there and show "Update available". Never use the website's old `updates/` folder: it holds version 1.27.0, which a 0.1.x phone would take as newer.
5. Only when the Java app itself changes (a patch in `f-droid-patches/app-patches/`): run the **build-termux** workflow and install the APK by hand. Rare on purpose.

## 2. The repo, folder by folder

| Folder or file | What it is |
|---|---|
| `hotfix/` | The kit's files, as we edit them. The editor, the panel, the setup scripts. Section 3 maps it. |
| `hotfix/FILES.txt` | The one list: "name" or "name target/path". |
| `kit-snapshots/pokedit-kit-apk-4.tar.gz` | The kit as it ships. Only `scripts/rebundle.py` changes it. |
| `updates/` | What the Publish workflow makes, and what phones on kit 0.1.3 or older check (newer ones check pocketeditor.tech/app-updates): `update.json`, its signature, and the last two kit files. Written by the Publish workflow. Never edit by hand. |
| `f-droid-patches/app-patches/` | Changes to the Android app (Java), applied in name order. `pokedit-5-firstrun.patch` also holds a copy of the whole kit inside the app (`pokedit-kit.b64`), used by fresh installs. |
| `.github/workflows/` | `check.yml` (safety net), `release-kit.yml` (publish a kit update), `build-termux.yml` (build the APK). |
| `scripts/check.py` | The safety net. `check-known.txt` lists old problems it already knew. |
| `scripts/rebundle.py` | Puts the files in FILES.txt into the snapshot and sets the version. |
| `scripts/release-kit.sh` | Builds, signs and publishes the update file. Run by the Publish workflow. |
| `build-termux.sh`, `scripts/termux_generator_*.sh` | The app generator this project started from. |
| `plugins/`, `play-store-patches/` | (not checked) |

## 3. The kit (`hotfix/`), by job

In `hotfix/` every file sits flat in one folder. On the phone, files named `review/...` below live in the kit's `review` folder and `setup/...` in its `setup` folder (FILES.txt says where each goes).

The two biggest files are `server.py` (about 2,500 lines) and `home.html` (about 4,300 lines). Everything the panel does passes through them. New work should go in a new small file when it can.

**The panel (what you see)**
- `home.html`: the whole app screen (home, pick clips, editor, timeline, voice-over, settings, update card).
- `review.html`: the older review page.
- `server.py`: the panel's server. Every button in the app ends up here (`/api/...`).
- `engine_panel.sh`: starts the panel and keeps it alive; runs the developer updater and the after-update health check.

**Cutting and building a video**
- `build.py`: the main cut and export. `chunks.py`: the low-memory render in small pieces. `cuts.py`: where to cut. `handcuts.py`: cuts you make by hand.
- `timeline.py`: joins picked clips. `voiceover.py`: voice-over takes (record, trim, move, volume, mix into the export).
- `captions.py`, `clipcaps.py`: captions. `gags.py`, `tt_pass.py`, `hook.py`, `split.py`: effects, overlays, the opening hook.
- `sfx_mix.py`, `sfx_fetch.py`, `loudness.py`: sound.
- `moments.py`: finds moments without words (loud bumps, movement). About 20-30% accurate.
- `micmatch.py`, `sync.py`: match and line up a separate mic recording.

**The AI side**
- `review/runner.py`: each request is one fresh AI run. `chat.py`, `askchat.py`, `story.py`, `box.py`, `talk.py`, `learn.py`: talking with the AI and the story card.
- `CLAUDE.md` (in the kit): the rules the AI follows when it edits. Read on every AI request, so keep it short.
- App-only shortcuts that need no AI: `review/appedit.py`, `review/quick.py`, `review/item.py`.

**Setup, updates, safety**
- `update.py`: the updater (download, check signature, back up, apply, health check, roll back by itself).
- `migrate.py`, `migrations/`: bring an older install up to date, once, in numbered steps.
- `healthcheck.py`: the kit's own check, run after every update on the phone.
- `config.json`, `config.py`: every name, folder and path lives here and nowhere else.
- `setup/`: first-time install scripts and the install page.
- `packs.py`, `starter-pack/`: style packs. Only the free Starter ships.
- `jobs.py`, `memguard.py`, `crashlog.py`: keep long renders alive and the phone's memory under control.

## 3b. Feature switches: how to add a feature (and ship it switched off)

Every big feature can have one on/off switch. `hotfix/features.json` is what buyers get (`false` = hidden). A phone can override it with `review/data/features-local.json` (never shipped, never overwritten by an update). Your own phone has that file with everything on.

To add a feature:
1. Build it in a new small file when you can (not in `server.py` or `home.html`).
2. Add its name to `hotfix/features.json`: `false` while it is not ready for buyers, `true` when it is.
3. In `home.html`: give its toolbar or menu entry `feature:"name"` (the toolbar already hides entries that are off). For other buttons wrap them in `if(featureOn("name"))`.
4. In `server.py`: at the top of its routes, `if not features.on("name"): return self.send_json({"ok": False, "why": "off"}, 403)`.
5. Add the new files to `hotfix/FILES.txt`. Run `python3 -I scripts/check.py` (it fails when the page names a feature that `features.json` does not list).
6. To turn it on for everyone later: change its line to `true` and publish a kit update.

Wired today: `voiceover` (off for buyers). The other features have no switch yet; add one when you touch them.

## 4. Traps (each one has bitten before)

- **Two names for one folder.** Java says `/storage/emulated/0/...`, inside the editor the same folder is `/sdcard/...`. Match by file name or translate the start.
- **One list.** A file only counts as shipped if it is in `hotfix/FILES.txt`. (Before 2026-12-04 there was a second list in a script that was lost; clip volume never shipped because of it.)
- **Folder in FILES.txt.** A file listed at the wrong folder lands where nothing reads it. `check.py` and `rebundle.py` catch this.
- **Personal things stay out of the kit:** your style, scripts, credits, sounds, memes, project files, any private key.
- **Names in one place.** Do not type "PocketEditor" or a folder path in code; read it from `config.json`. (Known debt: see below.)
- **The silent updater does not change the version number.** The panel reloads itself when new files land, but only when no editor or pick screen is open.

## 5. The safety net: what it covers, and what it does not

`scripts/check.py` runs on every push and says OK or BROKE for:
- every Python and shell file can be read; the panel page's JavaScript can be read;
- every file in FILES.txt exists and is in the right folder;
- the kit as it would ship passes the kit's own health check (settings, names, packs, update key, nothing private).

It does **not** test whether features work: cutting, the timeline, voice-over mixing, clip volume, export. Those still need your phone. Next step for the net: small automatic tests for the riskiest of these, using tiny fake data.

**Known debt** (listed in `scripts/check-known.txt`): 14 places write the name or a folder directly instead of reading `config.json`, e.g. `packs.py` and `review/home.html`. Fix them before selling, then delete that line from the file.
