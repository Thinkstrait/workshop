#!/usr/bin/env bash
# Runs the tests with throw-away data. Start ./run.sh once before, it installs the packages.
# Without arguments all of them, divided among as many processes as there are processors. Or name
# some, like: ./test.sh tests.test_rules
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
# In memory if possible: the tests write much, and none of it has to last.
memory=/dev/shm
[ -d "$memory" ] && [ -w "$memory" ] && [ "$(df --output=avail -k "$memory" | tail -1)" -gt 500000 ] || memory="${TMPDIR:-/tmp}"
work="$(mktemp -d -p "$memory")"
trap 'rm -rf "$work"' EXIT

run() {  # the name of a folder for its data, and which tests
    mkdir -p "$work/$1"
    DATA_DIR="$work/$1" .venv/bin/python manage.py test "${@:2}"
}

if [ $# -gt 0 ]; then
    run some "$@"
    exit
fi

mapfile -t classes < <(sed -nE 's/^class (\w+)\(.*/\1/; T; F; p' tests/test_*.py | paste -d. - - |
    sed -E 's|^tests/(\w+)\.py\.|tests.\1.|')
parts="$(nproc)"
jobs=()
for ((part = 0; part < parts; part++)); do
    mine=()
    for ((i = part; i < ${#classes[@]}; i += parts)); do mine+=("${classes[i]}"); done
    [ ${#mine[@]} -gt 0 ] || continue
    run "$part" "${mine[@]}" > "$work/$part.log" 2>&1 &
    jobs+=($!)
done
failed=0
for part in "${!jobs[@]}"; do
    wait "${jobs[part]}" || failed=1
    grep -v -e '^Creating test' -e '^Destroying test' "$work/$part.log"
done
[ "$failed" = 0 ] && echo "All tests passed." || echo "Some tests FAILED."
exit "$failed"
