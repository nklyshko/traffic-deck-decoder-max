#!/usr/bin/env bash
# Delegate environment ownership to TrafficDeck; never install into its frozen prefix.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd -P)"
TD="${TRAFFICDECK_BIN:-trafficdeck}"
PYTHON="${PYTHON:-python3}"
activate=0
for arg in "$@"; do
  case "$arg" in
    --activate) activate=1 ;;
    --no-activate) activate=0 ;;
    -h|--help)
      printf '%s\n' 'Usage: scripts/install.sh [--activate|--no-activate]' \
        'Install MAX noneditable into an existing TrafficDeck decoder environment.' \
        'Default: prepare for the next gateway launch; leave running sessions alone.' \
        'TRAFFICDECK_BIN selects the installed executable; PYTHON selects Python 3.'
      exit 0 ;;
    *) printf 'MAX install: unknown argument: %s\n' "$arg" >&2; exit 2 ;;
  esac
done
if ! command -v "$TD" >/dev/null 2>&1; then
  printf 'MAX install: TrafficDeck is not installed/on PATH; set TRAFFICDECK_BIN to its executable.\n' >&2
  exit 1
fi
command -v "$PYTHON" >/dev/null 2>&1 || { printf 'MAX install: Python 3 is required to encode the package file URI.\n' >&2; exit 1; }
SPEC="$("$PYTHON" -I -c 'from pathlib import Path; import sys; print("trafficdeck-max-decoder @ "+Path(sys.argv[1]).as_uri())' "$ROOT")"

# Add also performs sync. Defer its activation so --activate switches only after the
# explicit update has rebuilt same-version local sources instead of reusing a cached wheel.
(
  export GATEWAY_ADDR=127.0.0.1:0
  "$TD" decoders add "$SPEC"
)
if [[ "$activate" = 1 ]]; then
  UV_NO_CACHE=1 "$TD" decoders update
else
  UV_NO_CACHE=1 "$TD" decoders update --no-activate
fi
printf '\nMAX installed as an external, noneditable decoder from %s\n' "$ROOT"
if [[ "$activate" = 0 ]]; then
  printf '%s\n' 'Restart TrafficDeck to use the prepared decoder environment.'
fi
