#!/bin/sh
set -eu
export TZ=Asia/Shanghai
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
mountpoint -q /srv/timemachine || { echo 'ERROR: /srv/timemachine is not mounted; refusing backup' >&2; exit 1; }
python3 "$ROOT/backup.py" --tier daily
[ "$(date +%d)" = "01" ] && python3 "$ROOT/backup.py" --tier monthly
[ "$(date +%m-%d)" = "01-01" ] && python3 "$ROOT/backup.py" --tier yearly
