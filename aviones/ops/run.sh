#!/bin/bash
# Adds a full day to the saved data (archive.py). The live loop (vivo.sh) also saves there: if it saved first, start again.
set -euo pipefail
cd "$(dirname "$0")/.."
. ops/guardar.sh
file=$(mktemp); printf %s "$DIA" > "$file"
for try in 1 2 3 4 5 6; do
  traer
  python3 archive.py merge data "$file"
  if guardar todo; then exit 0; fi
  echo "The data changed meanwhile; try $try"
done
exit 1
