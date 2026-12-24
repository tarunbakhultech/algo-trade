#!/usr/bin/env bash
# Runs forever under systemd (see setup.sh). Every hour, and after every session, it
# takes the newest code from main. State and journal live on the `data` branch, so
# GitHub Actions can take over at any time if this machine goes away.
set -u
cd "$(dirname "$0")/.."
export ALGO_SERVER=1 DATA_DIR="$PWD/data" PYTHONUNBUFFERED=1
main() {
  while true; do
    if git fetch -q origin main data; then
      git reset -q --hard origin/main
      # keep anything the last loop could not push
      git -C data rebase --abort >/dev/null 2>&1
      git -C data pull -q --rebase -X theirs origin data || git -C data rebase --abort
    fi
    python3 scripts/run.py loop india --minutes 60 --every 0 --commit-every 5
    sleep 60
  done
}
main "$@"   # a function, so that updating this file while it runs is safe
exit
