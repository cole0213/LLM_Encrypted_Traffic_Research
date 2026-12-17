#!/usr/bin/env bash
set -eu
here="$(cd -- "$(dirname -- "$0")" && pwd -P)"
[ "$(hostname -s)" = "nmlab99" ] || { echo "Run this only on the approved nmlab99 server."; exit 1; }
command -v python3 >/dev/null
command -v docker >/dev/null
log="$here/launcher_$(date -u +%Y%m%dT%H%M%S)_$$.log"
nohup python3 "$here/run_remote.py" >"$log" 2>&1 </dev/null &
worker=$!
sleep 1
if kill -0 "$worker" 2>/dev/null; then
    echo "Started remote controller PID=$worker"
    echo "Status: $here/latest.json"
    echo "Launcher log: $log"
    cat "$here/latest.json" 2>/dev/null || true
else
    cat "$log"
    wait "$worker"
fi
