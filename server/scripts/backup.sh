#!/bin/sh
set -eu
export TZ=Asia/Shanghai
ROOT="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PREFIX="$(CDPATH= cd -- "$ROOT/.." && pwd)"

# 安装脚本会生成 .env（DATA_DIR / BACKUP_DIR 等）；手动救急也可以用环境变量覆盖。
if [ -f "$PREFIX/.env" ]; then
  set -a
  . "$PREFIX/.env"
  set +a
fi

if [ -n "${LEDGER_DB:-}" ]; then
  DB="$LEDGER_DB"
elif [ -f "$PREFIX/data-8000/family-ledger.db" ]; then
  DB="$PREFIX/data-8000/family-ledger.db"
elif [ -n "${DATA_DIR:-}" ] && [ -f "$DATA_DIR/family-ledger.db" ]; then
  DB="$DATA_DIR/family-ledger.db"
elif [ -f "$PREFIX/data/family-ledger.db" ]; then
  DB="$PREFIX/data/family-ledger.db"
else
  echo "ERROR: 找不到 V1 数据库（data-8000、DATA_DIR 或 data）" >&2
  exit 1
fi

BACKUP_ROOT="${LEDGER_BACKUP_ROOT:-${BACKUP_DIR:-/srv/timemachine/family-ledger-v1-backup}}"
mountpoint -q /srv/timemachine || { echo 'ERROR: /srv/timemachine is not mounted; refusing backup' >&2; exit 1; }

run_tier() {
  python3 "$ROOT/backup.py" \
    --db "$DB" \
    --backup-root "$BACKUP_ROOT" \
    --tier "$1"
}

run_tier daily
[ "$(date +%d)" = "01" ] && run_tier monthly
[ "$(date +%m-%d)" = "01-01" ] && run_tier yearly

# 备份目录会挂载给容器内 UID 10001 使用；root 执行后统一改回该用户，保证 Web 端能列出/恢复。
find "$BACKUP_ROOT" -maxdepth 1 -type f -name 'family-ledger-ledger*.json' \
  -exec chown 10001:10001 {} + -exec chmod 600 {} +
