#!/bin/bash
# One pass on GitHub: take the saved data, look for planes (or add a full day: run.sh archive), save again.
# The "aviones-datos" branch gets one commit per day (UTC); later runs of the same day replace it.
set -euo pipefail
cd "$(dirname "$0")/.."
url=$(git remote get-url origin)
git clone --quiet --depth 2 --branch aviones-datos "$url" data
result=0
if [ "${1:-}" = archive ]; then
  file=$(mktemp); printf %s "$DIA" > "$file"
  python3 archive.py merge data "$file" || result=$?
else
  python3 flights.py data || result=$?
fi
cd data
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A
if git diff --cached --quiet; then exit "$result"; fi
today=$(date -u +%F)
if [ "$(git log -1 --format=%s)" = "Datos $today" ]; then
  git commit --quiet --amend --reset-author -m "Datos $today"
else
  git commit --quiet -m "Datos $today"
fi
git push --quiet --force-with-lease origin aviones-datos
exit "$result"
