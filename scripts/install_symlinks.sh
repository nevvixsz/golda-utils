#!/bin/sh
set -eu

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    echo "Usage: $0 <path-to-golda-utils> [install-dir]" >&2
    exit 1
fi

BIN="$1"
DIR="${2:-/usr/local/bin}"

if [ ! -x "$BIN" ]; then
    echo "error: binary not executable: $BIN" >&2
    exit 1
fi

mkdir -p "$DIR"
ABS_BIN="$(cd "$(dirname "$BIN")" && pwd)/$(basename "$BIN")"

install -m 0755 "$ABS_BIN" "$DIR/golda-utils"
for app in $("$DIR/golda-utils" --list); do
    ln -sf "$DIR/golda-utils" "$DIR/$app"
done

echo "Installed golda-utils and symlinks into $DIR"
