#!/bin/bash
# Live loop: one pass every 5 minutes. It ends before GitHub's limit of 6 hours, or when its own code changed; the workflow then starts the next one.
# vivo.json is saved on every pass and everything else every third pass, so the repository grows slowly.
set -uo pipefail
cd "$(dirname "$0")/.."
. ops/guardar.sh
begin=$(date +%s); every=${EVERY:-300}; length=${LENGTH:-19800}; pass=0; failed=0
while [ $(( $(date +%s) - begin )) -lt "$length" ]; do
  t=$(date +%s)
  if [ $pass -gt 0 ] && git fetch --quiet --depth 1 origin main && ! git diff --quiet HEAD FETCH_HEAD -- . ../.github/workflows/aviones-en-vivo.yml; then
    echo "New code: the next run continues."; break
  fi
  if traer && python3 flights.py data; then failed=0; else failed=$((failed + 1)); fi
  if [ $failed -ge 6 ]; then echo "6 passes in a row failed."; exit 1; fi
  if [ $failed -eq 0 ]; then
    if [ $((pass % 3)) -eq 0 ]; then guardar todo; else guardar vivo.json; fi || echo "Not saved; next pass"
  fi
  pass=$((pass + 1))
  left=$(( every - ($(date +%s) - t) )); if [ $left -gt 0 ]; then sleep $left; fi
done
if traer; then guardar todo || true; fi
echo "$pass passes"
