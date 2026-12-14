#!/usr/bin/env bash
# Manual fallback for the deploy-time Unity fetch.
#
# The Unity WebGL client is AWS's and is not part of this repository. Normally
# `cdk deploy` downloads it into your own AWS account. Use this script to fetch
# the same files into .unity-build/wasm/ (git-ignored) for offline deploys:
#
#   ./download-unity-build.sh
#   npx cdk deploy -c unityBuildSource=local
#
# Fetches:
#   Build/asw-agentic-soccer-web.{loader.js,framework.js,wasm,data}
#   StreamingAssets/aa/{settings.json,catalog.bin}
#   StreamingAssets/aa/WebGL/*.bundle   (every bundle named in catalog.bin)
#   StreamingAssets/video/*
# ~150 MB, 27 files. Override the source with SRC=<url>. Exits non-zero if any
# file fails. For your own use; the files remain AWS's.
set -euo pipefail
SRC="${SRC:-https://agentic-football.aws.dev/wasm}"
SRC="${SRC%/}"
DEST="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/.unity-build/wasm"
NAME="asw-agentic-soccer-web"

fetch() { # fetch <relative path>
  local rel="$1" out="$DEST/$1"
  mkdir -p "$(dirname "$out")"
  echo "  $rel"
  curl -fsSL --retry 3 -o "$out.part" "$SRC/$rel" || { rm -f "$out.part"; echo "FAILED: $SRC/$rel" >&2; exit 1; }
  mv "$out.part" "$out"
}

echo "downloading the Unity build from $SRC into $DEST"
for f in "Build/$NAME.loader.js" "Build/$NAME.framework.js" "Build/$NAME.wasm" "Build/$NAME.data" \
         StreamingAssets/aa/settings.json StreamingAssets/aa/catalog.bin; do
  fetch "$f"
done

# Bundle names come from catalog.bin: "<name>_<32 hex>.bundle" strings. The
# bare "<32 hex>.bundle" strings are dependency keys, not files.
bundles="$(grep -aoE '[A-Za-z0-9_-]+_[0-9a-f]{32}\.bundle' "$DEST/StreamingAssets/aa/catalog.bin" | sort -u)"
if [ -z "$bundles" ]; then
  echo "FAILED: no bundles found in catalog.bin" >&2
  exit 1
fi
while read -r b; do
  # a one-byte length prefix can stick to the front of the match; the real names
  # start with a lowercase letter or digit (strip leading capitals).
  b="$(printf '%s' "$b" | sed -E 's/^[A-Z]+//')"
  fetch "StreamingAssets/aa/WebGL/$b"
done <<< "$bundles"

for v in coin_flip_left.webm coin_flip_right.webm goal_anim_4K.mp4 opening_anim.mp4 victory_anim.mp4; do
  fetch "StreamingAssets/video/$v"
done
echo "done: $(find "$DEST" -type f | wc -l) files in $DEST"
