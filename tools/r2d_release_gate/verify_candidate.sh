#!/usr/bin/env bash
# Maintenance example. Preserve both the verify status and log failures.
set -uo pipefail
if [[ $# != 3 ]]; then
    echo "usage: bash verify_candidate.sh ROOT POLICY NEW_LOG" >&2
    exit 1
fi
[[ ! -e $3 && ! -L $3 ]] || exit 1
set -C
exec 3>"$3" || exit 1
python3 -IB "$(dirname -- "$0")/verify_candidate.py" "$1" "$2" | tee /dev/fd/3
status=("${PIPESTATUS[@]}")
if (( status[0] != 0 )); then exit "${status[0]}"; fi
exit "${status[1]}"
