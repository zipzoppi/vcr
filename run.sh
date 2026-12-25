#!/usr/bin/env bash
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -f "$DIR/engine/audio_engine.so" ]; then
    gcc -O3 -Wall -Wextra -shared -fPIC "$DIR/engine/audio_engine.c" -o "$DIR/engine/audio_engine.so" -lm -lpthread -ldl
fi
exec python3 "$DIR/main.py" "$@"
