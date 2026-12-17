#!/bin/sh
# TweenTrace one-command launcher (macOS).
#
#   1. builds a fresh test place under out/ with Lune (kit/build_place.luau);
#   2. prints the place's full path;
#   3. opens it with the app macOS associates with .rbxl files (Roblox
#      Studio) through `open`; nothing else in Studio is automated;
#   4. waits for the runner to finish (TTRACE-DONE in the Studio log), then
#      writes the report, a short summary and an evidence-record draft under
#      out/results/.
#
# The one manual step on desktop: press Play (F5; on a Mac check the key in
# Studio's Test tab) once Studio has opened the place.
#
# Usage: sh launch.sh [--pass desktop|emulator|physical] [--dry-run]
#                     [--log FILE] [--out DIR] [--timeout SECONDS]
# Tools: TIG_LUNE / TIG_PYTHON name lune and python, else they are taken
# from PATH (lune, python3, python).
set -eu

PASS=desktop
DRY_RUN=0
LOG=""
OUT=""
TIMEOUT=1800

while [ $# -gt 0 ]; do
	case "$1" in
	--pass) PASS="${2:-}"; shift 2 ;;
	--dry-run) DRY_RUN=1; shift ;;
	--log) LOG="${2:-}"; shift 2 ;;
	--out) OUT="${2:-}"; shift 2 ;;
	--timeout) TIMEOUT="${2:-}"; shift 2 ;;
	-h|--help) sed -n '2,19p' "$0"; exit 0 ;;
	*) echo "launch.sh: unknown argument: $1" >&2; exit 2 ;;
	esac
done
case "$PASS" in
desktop|emulator|physical) ;;
*) echo "launch.sh: --pass must be desktop, emulator or physical" >&2; exit 2 ;;
esac
case "$TIMEOUT" in
''|*[!0-9]*) echo "launch.sh: --timeout must be a whole number of seconds" >&2; exit 2 ;;
esac

# DX fix: a relative --log/--out (or TIG_LUNE/TIG_PYTHON path) names a file from
# the folder the launcher was started in; make it absolute before moving.
START=$(pwd)
abspath() { # absolute paths (/x, C:/x, C:\x) stay; relative ones are taken from START
	case "$1" in
	'') echo "" ;;
	/*|[A-Za-z]:/*|[A-Za-z]:\\*) echo "$1" ;;
	*) echo "$START/$1" ;;
	esac
}
LOG=$(abspath "$LOG")
OUT=$(abspath "$OUT")
case "${TIG_LUNE:-}" in */*|*\\*) TIG_LUNE=$(abspath "$TIG_LUNE") ;; esac
case "${TIG_PYTHON:-}" in */*|*\\*) TIG_PYTHON=$(abspath "$TIG_PYTHON") ;; esac

KIT=$(cd "$(dirname "$0")" && pwd)
cd "$KIT"

find_tool() { # env value, then names on PATH
	if [ -n "$1" ]; then echo "$1"; return 0; fi
	shift
	for n in "$@"; do
		if command -v "$n" >/dev/null 2>&1; then command -v "$n"; return 0; fi
	done
	return 1
}
# a missing tool is DEPENDENCY_MISSING (exit 4), as in docs/contracts/CONTRACTS.md section 3
LUNE=$(find_tool "${TIG_LUNE:-}" lune) || { echo "launch.sh: cannot find lune; set TIG_LUNE" >&2; exit 4; }
PYTHON=$(find_tool "${TIG_PYTHON:-}" python3 python) || { echo "launch.sh: cannot find python; set TIG_PYTHON" >&2; exit 4; }
[ -n "$OUT" ] || OUT="$KIT/out/results"

# 0. preflight (DX fix): the chosen Python must import numpy and the analyzer
#    BEFORE anything is built or Studio is opened (exit 4 otherwise).
if ! PRE=$(cd "$KIT/analyzer" && "$PYTHON" -c "import numpy, tweentrace_analyzer.analyze, tweentrace_analyzer.collect" 2>&1); then
	WHY=$(printf '%s\n' "$PRE" | sed '/^[[:space:]]*$/d' | tail -n 1)
	echo "launch.sh: the Python at $PYTHON cannot run the TweenTrace analyzer (it needs numpy): $WHY" >&2
	echo "launch.sh: install numpy into that Python (\"$PYTHON\" -m pip install numpy), or set TIG_PYTHON to a Python that has it. Nothing was built and Studio was not opened." >&2
	exit 4
fi

# 1. build
REL="out/tweentrace-$PASS.rbxl"
echo "TweenTrace launcher: building the $PASS place ..."
"$LUNE" run kit/build_place.luau "$REL" --pass "$PASS" --overwrite

# 2. the exact path
PLACE="$KIT/$REL"
echo "PLACE: $PLACE"

# log files changed after this moment belong to this session
SINCE=$(( $(date +%s) - 5 ))

# 3. open in Studio through the .rbxl file association
if [ "$PASS" = physical ]; then
	echo "Physical pass: the place is built but not opened. A phone run needs it published to a private test experience (the owner's decision), then the phone's log saved and collected with --log. See RUNBOOK.md."
	[ -n "$LOG" ] || exit 0
elif [ "$DRY_RUN" = 1 ]; then
	echo "DRY RUN: not opening Studio (would run: open \"$PLACE\")."
else
	open "$PLACE"
	echo "Studio is opening the place. NOW: press Play in Studio. Nothing else is needed; leave Studio in front until the Output says the session finished."
	if [ "$PASS" = emulator ]; then
		echo "Emulator pass: before Play, switch Studio's device emulator on and pick a phone (see RUNBOOK.md)."
	fi
fi

# 4. wait for the run and write the reports
if [ -n "$LOG" ]; then
	set -- --log "$LOG"
else
	set -- --since "$SINCE"
fi
if [ "$DRY_RUN" = 1 ] && [ -z "$LOG" ]; then
	echo "DRY RUN: would run: python -m tweentrace_analyzer collect --out $OUT --timeout $TIMEOUT $*"
	exit 0
fi
cd "$KIT/analyzer"
code=0
"$PYTHON" -m tweentrace_analyzer collect --out "$OUT" --timeout "$TIMEOUT" "$@" || code=$?
case "$code" in
0) echo "DONE: all scenarios collected. Open the summary file printed above." ;;
3) echo "PARTIAL: some scenarios are missing or damaged; the summary lists them." ;;
*) echo "COLLECT FAILED (exit $code): see the message above." ;;
esac
exit "$code"
