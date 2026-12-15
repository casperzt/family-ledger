#!/usr/bin/env bash
# 家庭账本 V1 · Linux 一键安装脚本（Debian/Ubuntu + Docker Compose）
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PREFIX="${PREFIX:-/opt/family-ledger-v1}"
DATA_DIR="${DATA_DIR:-$PREFIX/data}"
BACKUP_DIR="${BACKUP_DIR:-/srv/timemachine/family-ledger-v1-backup}"
LAN_BIND_IP="${LAN_BIND_IP:-0.0.0.0}"
PORT="${PORT:-8000}"
CONTAINER_NAME="${CONTAINER_NAME:-family-ledger}"

if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
  echo "请使用 sudo 运行：sudo ./install.sh" >&2
  exit 1
fi

if ! command -v docker >/dev/null 2>&1; then
  echo "未找到 Docker。请先安装 Docker Engine 与 Docker Compose 插件。" >&2
  exit 1
fi
if ! docker compose version >/dev/null 2>&1; then
  echo "未找到 docker compose 插件。请安装 Docker Compose V2。" >&2
  exit 1
fi

echo "==> 目录：程序 $PREFIX / 数据 $DATA_DIR / 备份 $BACKUP_DIR"
mkdir -p "$PREFIX" "$DATA_DIR" "$BACKUP_DIR"

echo "==> 复制程序文件"
if command -v rsync >/dev/null 2>&1; then
  rsync -a --exclude '.env' "$SRC_DIR"/ "$PREFIX"/
else
  cp -a "$SRC_DIR"/. "$PREFIX"/
fi

cat > "$PREFIX/.env" <<EOF
CONTAINER_NAME=$CONTAINER_NAME
LAN_BIND_IP=$LAN_BIND_IP
PORT=$PORT
DATA_DIR=$DATA_DIR
BACKUP_DIR=$BACKUP_DIR
EOF

touch "$BACKUP_DIR/.family-ledger-backup-volume"
chown -R 10001:10001 "$DATA_DIR" "$BACKUP_DIR"
chmod 700 "$DATA_DIR" "$BACKUP_DIR"

echo "==> 构建镜像并启动（首次构建需要几分钟）"
cd "$PREFIX"
docker compose build
docker compose up -d

echo "==> 等待健康检查"
ok=0
for _ in $(seq 1 60); do
  if curl -fsS "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; then
    ok=1
    break
  fi
  sleep 1
done
if [[ "$ok" != "1" ]]; then
  echo "服务暂未通过健康检查，请查看：docker compose -f $PREFIX/docker-compose.yml logs --tail 100" >&2
  exit 1
fi

echo "==> 安装每日自动备份任务"
sh "$PREFIX/scripts/install_backup_cron.sh"

HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
echo
echo "安装完成。"
echo "  访问地址：http://${HOST_IP:-<服务器IP>}:$PORT"
echo "  程序目录：$PREFIX"
echo "  数据文件：$DATA_DIR/family-ledger.db"
echo "  备份目录：$BACKUP_DIR"
echo "  首次使用：打开页面后点「创建独立账本」，填写用户名和密码。"
echo "  升级：替换程序文件后执行  cd $PREFIX && docker compose build && docker compose up -d"
