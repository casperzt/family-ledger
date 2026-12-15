# 家庭账本 V1 · Linux 安装说明

适用：Debian 13 / Ubuntu + Docker + Docker Compose V2，局域网自托管。

## 1. 准备

- 一台常开的 Linux 主机，局域网固定 IP（例如 `192.168.1.100`）
- Docker Engine + `docker compose` 插件
- 建议数据目录和备份目录分开，备份目录最好在另一块盘上

## 2. 解压并安装

```bash
tar -xzf Family-Ledger-Server-V1.0.0-Linux-20261215.tar.gz
cd Family-Ledger-Server-V1.0.0
sudo ./install.sh
```

默认参数：

| 项目 | 默认值 |
|---|---|
| 程序目录 | `/opt/family-ledger-v1` |
| 数据库目录 | `/opt/family-ledger-v1/data` |
| 备份目录 | `/srv/timemachine/family-ledger-v1-backup` |
| 端口 | `8000` |

需要自定义时：

```bash
sudo PORT=8000 \
     DATA_DIR=/opt/family-ledger-v1/data \
     BACKUP_DIR=/srv/timemachine/family-ledger-v1-backup \
     ./install.sh
```

安装脚本会：复制程序、创建目录、构建 `family-ledger:v1.0.0` 镜像、启动容器并等待 `/health` 返回 200。

同时会在 root crontab 安装每日 03:15 自动备份任务，备份写入 `BACKUP_DIR`（默认 `/srv/timemachine/family-ledger-v1-backup`）。

## 3. 首次使用

1. 浏览器打开 `http://<服务器IP>:8000`
2. 点「创建独立账本」，填写用户名、显示名、账本名称、密码（至少 8 位）
3. 登录后可：记一笔（多行复式）、流水、账户、报表、科目余额表、科目、设置、结账、导出 Excel、备份/恢复

## 4. 日常维护

```bash
cd /opt/family-ledger-v1
docker compose ps
docker compose logs --tail 100
```

- 备份：设置 → 立即备份（浏览器下载 JSON）
- 恢复：设置 → 恢复备份（会覆盖当前账本，建议先备份）
- 升级：覆盖程序文件后执行

```bash
cd /opt/family-ledger-v1
docker compose build
docker compose up -d
```

升级前请先备份数据库文件：

```bash
cp /opt/family-ledger-v1/data/family-ledger.db \
   /opt/family-ledger-v1/data/family-ledger.db.bak-$(date +%Y%m%d-%H%M%S)
```

## 5. 文档

- `docs/安装说明.md`：图文安装与界面截图
- `docs/部署与安装文档.md`：更完整的部署、迁移、排障说明
- `docs/用户手册.md`：日常使用手册
- `API_V1.md`：客户端 API 字段说明

> 只建议在局域网使用，不开放公网、不配置 HTTPS 反向代理。
