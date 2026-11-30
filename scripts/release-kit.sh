#!/bin/bash
# Publishes a kit update: builds the update file from the bundled kit, signs the manifest, writes updates/ (the folder the app checks).
#   VERSION=1.39.0 ABOUT_EN="..." ABOUT_ES="..." UPDATE_SIGNING_KEY="<pem text>" bash scripts/release-kit.sh
# Tests can set OUT (folder to write), SNAPSHOT (kit .tar.gz) and UPDATE_KEY_FILE (a key file) instead.
set -euo pipefail
OUT=${OUT:-updates}
SNAPSHOT=${SNAPSHOT:-kit-snapshots/pokedit-kit-apk-4.tar.gz}
: "${VERSION:?VERSION is needed}" "${ABOUT_EN:?ABOUT_EN is needed}" "${ABOUT_ES:=$ABOUT_EN}"
[[ $VERSION =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "VERSION must look like 1.39.0"; exit 1; }
W=$(mktemp -d); trap 'rm -rf "$W"' EXIT
KEY=$W/key.pem
if [ -n "${UPDATE_KEY_FILE:-}" ]; then cp "$UPDATE_KEY_FILE" "$KEY"; elif [ -n "${UPDATE_SIGNING_KEY:-}" ]; then (umask 077; printf '%s\n' "$UPDATE_SIGNING_KEY" > "$KEY"); else echo "no signing key (secret UPDATE_SIGNING_KEY is missing)"; exit 1; fi
chmod 600 "$KEY"
mkdir "$W/kit"; tar xzf "$SNAPSHOT" -C "$W/kit"
# the user's own folders and leftovers never belong in an update (update.py refuses an update that writes there)
for x in work review/data logs jobs updates models fonts before-migration .data-version .setup-done; do rm -rf "$W/kit/$x"; done
find "$W/kit" \( -name __pycache__ -o -name '*.pyc' \) -prune -exec rm -rf {} +
# the key must match the public key that the apps trust, or no phone would accept this update
openssl pkey -in "$KEY" -pubout > "$W/pub.pem"
if ! diff -q <(grep -v '^-----' "$W/pub.pem") <(grep -v '^-----' "$W/kit/update_key.pub") >/dev/null; then
  echo "STOP: the signing key does not match update_key.pub in the kit. Phones would refuse this update."; exit 1
fi
python3 - "$W/kit/config.json" "$VERSION" <<'PY'
import re, sys
p, v = sys.argv[1:]
s = open(p, encoding="utf-8").read()
new, n = re.subn(r'("product\.version"\s*:\s*")[^"]*(")', r'\g<1>' + v + r'\g<2>', s, count=1)
assert n == 1, "product.version not found"
open(p, "w", encoding="utf-8").write(new)
PY
HOME_NAME=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['internal.home'])" "$W/kit/config.json")
mkdir -p "$OUT"
FILE=pocket-editor-kit-$VERSION.tar.gz
tar czf "$OUT/$FILE" --owner=0 --group=0 --sort=name -C "$W/kit" .
python3 - "$OUT" "$FILE" "$VERSION" "$HOME_NAME" "$ABOUT_EN" "$ABOUT_ES" <<'PY'
import hashlib, json, os, sys
out, file, version, app, en, es = sys.argv[1:]
data = open(os.path.join(out, file), "rb").read()
m = {"app": app, "version": version, "about": {"en": en[:200], "es": es[:200]}, "file": file,
     "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}
with open(os.path.join(out, "update.json"), "w", encoding="utf-8") as f:
    json.dump(m, f, ensure_ascii=False, indent=1)
PY
openssl pkeyutl -sign -inkey "$KEY" -rawin -in "$OUT/update.json" -out "$OUT/update.json.sig"
# check the way a phone checks
openssl pkeyutl -verify -pubin -inkey "$W/kit/update_key.pub" -rawin -in "$OUT/update.json" -sigfile "$OUT/update.json.sig" >/dev/null
# keep the newest 2 update files
ls -1t "$OUT"/pocket-editor-kit-*.tar.gz | tail -n +3 | xargs -r rm -f
echo "published $VERSION: $OUT/$FILE"
