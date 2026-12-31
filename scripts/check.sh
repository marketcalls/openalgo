#!/usr/bin/env bash
# The checks a change must pass before a pull request, in about two minutes.
# Slower checks (the full test suites, the gthread platforms, the frontend
# build and the evals) stay in CI. Runs every check, then lists what failed
# and exits non-zero when anything did.
#
#   bash scripts/check.sh              # compare with origin/main
#   bash scripts/check.sh --base HEAD~1

set -u
cd "$(dirname "$0")/.." || exit 2

base=origin/main
if [ "${1:-}" = "--base" ] && [ -n "${2:-}" ]; then
  base=$2
fi
merge_base=$(git merge-base "$base" HEAD 2>/dev/null || echo "$base")

failed=()
run() {
  local name=$1
  shift
  echo "== $name"
  if ! "$@"; then
    failed+=("$name")
  fi
}

changed() {
  git diff --name-only --diff-filter=ACMR "$merge_base" -- "$@"
  git ls-files --others --exclude-standard -- "$@"
}

run "undefined names" uv run ruff check . --select F821
run "every test file runs in CI or is listed" uv run python scripts/check_ci_test_files.py
run "lint of the changed Python files" uv run python scripts/lint_changed.py --base "$merge_base"

# macOS ships bash 3.2, which has no mapfile.
tests=()
while IFS= read -r file; do
  tests+=("$file")
done < <(changed 'test/test_*.py' | sort -u)
if [ "${#tests[@]}" -gt 0 ]; then
  run "changed test files" uv run pytest -q -p no:cacheprovider "${tests[@]}"
fi

if [ -n "$(changed 'frontend/src')" ]; then
  if [ -d frontend/node_modules ]; then
    run "frontend lint" npm --prefix frontend run lint
  else
    echo "== frontend lint: skipped, run npm ci in frontend first"
  fi
fi

if [ "${#failed[@]}" -gt 0 ]; then
  echo
  echo "Failed:"
  printf -- "- %s\n" "${failed[@]}"
  exit 1
fi
echo
echo "All checks passed."
