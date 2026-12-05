#!/bin/sh
# <project>/scripts/keepdag-tests.sh — every tests.* key in board/config.json points here.
# devloop calls three commands: preflight, run and full, plus the optional quick. `full` is the
# regression and runs every layer; `quick` (optional tests.quick) is a fast subset the regression
# runs between preflight and full, and a red quick ends it before full; `run` accepts every id
# `full` or `quick` reports.
# Template of the minimal command adapter (D-071 §4, docs/design/project-runnable-entries.md):
# copy it into the project, replace the project knowledge (preflight probe, browser runner), keep the
# contract. A runs each command as `sh -c "$cmd \"\$@\"" keepdag-test <args…>`
# with cwd = KEEPDAG_CODE_ROOT and a fresh KEEPDAG_TEST_OUT; it reads only exit codes and
# $KEEPDAG_TEST_OUT/result.json (schema 1). Exit codes: 0 ok · 1 red · 86 environment suspect ·
# 2 could not run. Rehearse a command with `actl test <command> …`.
set -u
cmd=$1; shift
case "$cmd" in
  preflight)
    # lock screen / leftover Safari process / free disk: project knows, A never learns what these are
    if sh scripts/preflight-mac.sh >"$KEEPDAG_TEST_OUT/preflight.txt" 2>&1; then exit 0; fi
    python3 - "$KEEPDAG_TEST_OUT/preflight.txt" <<'PY'
import json, sys
why = open(sys.argv[1], encoding="utf-8").read().strip() or "preflight failed"
print(json.dumps([{"source": "declared", "engine": "host", "why": why, "count": 1,
                   "threshold": None, "log": None, "line": None}]))
PY
    exit 86 ;;
  quick)
    # optional: a fast subset (seconds, not the full suite's minutes) so a red regression shows early
    python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" run test_core_fast ;;
  run)
    # unittest ids → A's adapter (reuse, do not rewrite); browser ids → the project's engine runner
    unit=""; browser=""
    for id in "$@"; do case "$id" in browser:*) browser="$browser $id" ;; *) unit="$unit $id" ;; esac; done
    rc=0
    [ -z "$unit" ] || { python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" run $unit || rc=$?; }
    [ -z "$browser" ] || { python3 scripts/browser-tests.py --result "$KEEPDAG_TEST_OUT/result.json" $browser || rc=$?; }
    # A runner that stops itself before $KEEPDAG_TEST_TIMEOUT (its deadline: a layer it cannot finish
    # in time is not started) writes, for every id or layer it did not start or finish, an error row
    # with "finished": false (message "not started" / "stopped at the deadline"), exit 1. devloop
    # never counts such a row red; without the mark it may (testiface.py "A row's finished", #65).
    exit $rc ;;        # browser-tests.py merges its rows into result.json; both write schema 1
  full)
    # every layer: unittest adapter, then every browser engine; rows merged into result.json
    rc=0
    python3 "$KEEPDAG_HOME/scripts/adapter-unittest.py" full || rc=$?
    python3 scripts/browser-tests.py --result "$KEEPDAG_TEST_OUT/result.json" --all-engines || rc=$?
    exit $rc ;;        # browser-tests.py merges its rows into the unittest rows; ids: browser:<engine>:<test>
  *) echo "keepdag-tests: unknown $cmd" >&2; exit 2 ;;
esac
