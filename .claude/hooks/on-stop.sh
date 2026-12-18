#!/usr/bin/env bash
# Claude Code Stop hook: runs scripts/check.sh before Claude ends its turn.
# Exit 2 sends Claude back with the failures on stderr; exit 0 lets it stop.
# Claude Code treats any other exit code as a broken hook and stops anyway.
#
# Runs in cloud sessions (CLAUDE_CODE_REMOTE=true), where the machine holds
# no secrets. On your own machine hooks run outside any sandbox, so it runs
# only when you set OPENALGO_CHECK_ON_STOP=1.

if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ] && [ "${OPENALGO_CHECK_ON_STOP:-}" != "1" ]; then
  exit 0
fi
cd "${CLAUDE_PROJECT_DIR:-.}" || exit 2

# Claude Code passes the hook a JSON object on stdin that names the session.
session=$(cat | grep -o '"session_id" *: *"[^"]*"' | sed 's/.*"\([^"]*\)"$/\1/')
project=$(pwd | cksum | cut -d' ' -f1)
key="${project}-${session:-nosession}"
state="${TMPDIR:-/tmp}/openalgo-check-${key}.tries"
log="${TMPDIR:-/tmp}/openalgo-check-${key}.log"
tries=$(cat "$state" 2>/dev/null || echo 0)

if bash scripts/check.sh >"$log" 2>&1; then
  rm -f "$state"
  echo "scripts/check.sh passed."
  exit 0
fi

tries=$((tries + 1))
echo "$tries" >"$state"
if [ "$tries" -gt 3 ]; then
  rm -f "$state"
  echo '{"systemMessage": "scripts/check.sh still fails after 3 tries; run it again before you merge."}'
  exit 0
fi

{
  tail -n 80 "$log" | tail -c 8000
  echo
  echo "scripts/check.sh failed (try $tries of 3). Fix the cause; do not skip, weaken or delete a check to get past it. If a failure is outside this change, say so and stop."
} >&2
echo "Checks failed."
exit 2
