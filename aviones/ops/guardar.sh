# Saved data: the branch aviones-datos, copied in data/. One commit per day (UTC); later saves of the same day replace it.

traer() {  # bring the saved data if it is not here, or if somebody else saved since
  if [ ! -d data/.git ]; then
    git clone --quiet --depth 2 --branch aviones-datos "$(git remote get-url origin)" data
    git -C data config user.name "github-actions[bot]"
    git -C data config user.email "41898282+github-actions[bot]@users.noreply.github.com"
  else
    git -C data fetch --quiet --depth 2 origin aviones-datos || return 1
    if [ "$(git -C data rev-parse FETCH_HEAD)" != "$(cat data/.git/tip)" ]; then git -C data reset --quiet --hard FETCH_HEAD; fi
  fi
  git -C data rev-parse "$([ -f data/.git/FETCH_HEAD ] && echo FETCH_HEAD || echo HEAD)" > data/.git/tip
}

guardar() {  # guardar todo | guardar vivo.json. Fails if somebody else saved meanwhile
  local today; today=$(date -u +%F)
  if [ "$1" = todo ]; then git -C data add -A; else git -C data add "$1"; fi
  if git -C data diff --cached --quiet; then return 0; fi
  if [ "$(git -C data log -1 --format=%s)" = "Datos $today" ]; then
    git -C data commit --quiet --amend --reset-author -m "Datos $today"
  else
    git -C data commit --quiet -m "Datos $today"
  fi
  git -C data push --quiet --force-with-lease="aviones-datos:$(cat data/.git/tip)" origin HEAD:aviones-datos || return 1
  git -C data rev-parse HEAD > data/.git/tip
}
