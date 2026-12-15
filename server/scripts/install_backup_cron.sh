#!/bin/sh
set -eu
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
LINE="15 3 * * * $ROOT/backup.sh >> /var/log/family-ledger-v1-backup.log 2>&1"
( crontab -l 2>/dev/null | grep -Fv "$ROOT/backup.sh" | grep -Fv 'CRON_TZ=Asia/Shanghai' || true; printf 'CRON_TZ=Asia/Shanghai\n%s\n' "$LINE" ) | crontab -
echo "已安装每日 03:15 自动备份：$LINE"
