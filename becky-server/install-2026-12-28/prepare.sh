#!/usr/bin/env bash
# prepare.sh (no sudo): copies the tested PolyStrata to ~/polystrata and writes Becky's config there.
# Starts nothing, does not use the graphics card, does not touch Becky. DEST=/other/folder for a dry test.
set -euo pipefail
SRC=/home/bottos/src/qwen4-compare/poly
DEST=${DEST:-/home/bottos/polystrata}
MODEL=/home/bottos/gguf/gemma4-qat-google/gemma-4-26B_q4_0-it.gguf
COMMIT=5ae4c1382271687e6daa5f7850ba64f86ce6cb29
stop() { echo "STOP: $*"; exit 1; }

[ ! -e "$DEST" ] || stop "$DEST exists already. Nothing changed."
[ "$(git -C "$SRC/src" rev-parse HEAD)" = "$COMMIT" ] || stop "the test copy is not the tested version. Nothing changed."
[ -r "$MODEL" ] || stop "model file not found: $MODEL. Nothing changed."

mkdir -p "$DEST/src" "$DEST/data/packs" "$DEST/home"
# left out: Git history (so it cannot update itself), build leftovers, docs, my test configs and logs
tar -C "$SRC/src" --exclude=./.git --exclude=./docs --exclude=./terminal/build-poly \
    --exclude='./terminal/poly_*.json' --exclude='./terminal/strata-*' --exclude='./terminal/run-*.sh' -cf - . \
  | tar -C "$DEST/src" -xf -
cp -a "$SRC/data/packs/gemma4-qat-ud-q4_k_xl" "$DEST/data/packs/"

# the tested settings, with the new folder, Becky's port and a log name of its own
jq --arg s "$SRC" --arg d "$DEST" \
   'walk(if type=="string" and startswith($s) then $d + ltrimstr($s) else . end)
    | .port=8082 | .log=($d+"/engine.log")' \
   "$SRC/src/terminal/poly_tD.json" > "$DEST/becky.json"

cmp "$SRC/src/terminal/engine-poly/strata-poly" "$DEST/src/terminal/engine-poly/strata-poly"
if ldd "$DEST/src/terminal/engine-poly/strata-poly" | grep "not found"; then stop "a library is missing (above)"; fi
printf 'PolyStrata commit %s\ncopied %s UTC\nPinned for Becky: do not update.\n' "$COMMIT" "$(date -u '+%F %T')" > "$DEST/VERSION"
echo "OK: PolyStrata is in $DEST ($(du -sh "$DEST" | cut -f1)). Nothing was started; Becky is unchanged."
