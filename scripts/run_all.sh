#!/usr/bin/env bash
# Run ScoreBench unattended until every item has a reply.
#
#   scripts/run_all.sh                                   # every enabled free model
#   scripts/run_all.sh --models fable-5.2 --allow-paid   # any scorebench.run arguments
#
# On macOS the whole run is wrapped in `caffeinate -dimsu` so the Mac stays awake
# (display, idle, disk and system sleep are all blocked). It runs
# `python -m scorebench.run "$@"` again and again: every pass reruns the items that
# got no reply (network errors, a closed lid, a server error), and the loop ends when
# a pass makes no new requests. It also ends when the daily free limit is reached
# (run the script again after it resets) or after SCOREBENCH_MAX_PASSES passes
# (default 30). --redo-unfinished is applied on the first pass only, so cut-off
# replies are retried once rather than forever.
# Everything printed is also written to results/logs/run_<timestamp>.log.
set -u
cd "$(dirname "$0")/.."

if [ "$(uname)" = "Darwin" ] && [ -z "${SCOREBENCH_CAFFEINATED:-}" ] && command -v caffeinate >/dev/null; then
    export SCOREBENCH_CAFFEINATED=1
    exec caffeinate -dimsu "$0" "$@"
fi

PY="${PYTHON:-python}"
command -v "$PY" >/dev/null || PY=python3
MAX_PASSES="${SCOREBENCH_MAX_PASSES:-30}"
PAUSE="${SCOREBENCH_PASS_PAUSE:-30}"
mkdir -p results/logs
LOG="results/logs/run_$(date +%Y%m%d_%H%M%S).log"
STATUS="$(mktemp)"
trap 'rm -f "$STATUS"' EXIT
exec > >(tee -a "$LOG") 2>&1

echo "ScoreBench unattended run, started $(date)"
echo "arguments: $*"
echo "log: $LOG"

later=()
for arg in "$@"; do
    case "$arg" in --redo-unfinished|--redo-cut-off) ;; *) later+=("$arg") ;; esac
done

pass=1
while :; do
    echo
    echo "=== pass $pass ($(date +%H:%M:%S)) ==="
    if [ "$pass" -eq 1 ]; then args=("$@"); else args=("${later[@]+"${later[@]}"}"); fi
    rm -f "$STATUS"
    "$PY" -m scorebench.run "${args[@]+"${args[@]}"}" --status-file "$STATUS"
    code=$?
    if [ "$code" -ne 0 ] || [ ! -s "$STATUS" ]; then
        echo "scorebench.run stopped with exit code $code; see the messages above."
        exit "$code"
    fi
    read -r requests daily credits < <("$PY" -c 'import json,sys; s=json.load(open(sys.argv[1])); print(s.get("requests",0), int(bool(s.get("daily_limit"))), ",".join(s.get("credits_out",[])) or "-")' "$STATUS")
    echo "pass $pass: $requests new request(s)"
    if [ "$credits" != "-" ]; then
        echo "Out of Anthropic credits for: $credits (add credits, then run this script again)."
    fi
    if [ "$daily" = "1" ]; then
        echo "Daily free limit reached. Run this script again after it resets."
        break
    fi
    if [ "$requests" = "0" ]; then
        echo "No new requests: every item has a reply."
        break
    fi
    if [ "$pass" -ge "$MAX_PASSES" ]; then
        echo "Stopped after $MAX_PASSES passes; some items still have no reply. Run this script again."
        break
    fi
    pass=$((pass + 1))
    sleep "$PAUSE"
done
echo "finished $(date)"
