#!/usr/bin/env bash
# preflight.sh — thin wrapper (Linux/macOS convenience). The REAL, cross-platform host
# preflight now lives in router.py; this just forwards to `router.py --check [--fix]`.
# On Windows, call router.py directly:  python tools\router.py COMx --check [--fix]
#
# Usage:
#   tools/preflight.sh                 # check only
#   tools/preflight.sh --fix           # check and fix with sudo
#   tools/preflight.sh --dev /dev/ttyUSB0 --http-port 8080 --host-ip 192.168.1.50 [--fix]
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
DEV=""; ARGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --dev) DEV="$2"; shift 2;;
    --http-port) ARGS+=(--http-port "$2"); shift 2;;
    --host-ip) ARGS+=(--host-ip "$2"); shift 2;;
    --fix) ARGS+=(--fix); shift;;
    -h|--help) echo "usage: preflight.sh [--dev DEV] [--http-port N] [--host-ip IP] [--fix]"; exit 0;;
    *) echo "unknown arg: $1"; exit 2;;
  esac
done
exec python3 "$HERE/router.py" ${DEV:+"$DEV"} --check "${ARGS[@]}"
