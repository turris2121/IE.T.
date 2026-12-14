#!/bin/bash
# One pass on GitHub: take the saved data, update each source, save again: run.sh PYTHON
# The "barcos-datos" branch gets one commit per day (UTC); later runs of the same day replace it.
set -euo pipefail
python=$1
cd "$(dirname "$0")/.."
out=$RUNNER_TEMP/datos
auth="http.extraHeader=Authorization: Basic $(printf 'x-access-token:%s' "$GH_TOKEN" | base64 -w0)"
unset GH_TOKEN
url=https://github.com/$GITHUB_REPOSITORY.git
if [[ -n "$(git -c "$auth" ls-remote --heads "$url" barcos-datos)" ]]; then
  git -c "$auth" clone --quiet --depth 2 --branch barcos-datos "$url" "$out"
else
  git init --quiet --initial-branch barcos-datos "$out"
  git -C "$out" remote add origin "$url"
fi
status=0
for source in oficial portwatch boats; do
  "$python" "$source.py" "$out" || status=1   # a source that fails keeps its old data
done
cd "$out"
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
git add -A
if git diff --cached --quiet; then exit $status; fi
today="Datos $(date -u +%F)"
if [[ "$(git log -1 --format=%s 2>/dev/null)" == "$today" ]]; then
  git commit --quiet --amend --reset-author -m "$today"
else
  git commit --quiet -m "$today"
fi
git -c "$auth" push --quiet --force-with-lease origin barcos-datos
exit $status   # the run is marked as failed if any source failed
