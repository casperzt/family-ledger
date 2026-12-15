# Family Ledger Server V1.0.0

> 最新部署方式见 `INSTALL.md`（Linux 一键安装，默认端口 8000，数据目录 `/opt/family-ledger-v1/data`）。本文件后半部分出现的 8001 / family-ledger-v03 路径是早期升级记录，实际部署以 `INSTALL.md` 和 `docs/安装说明.md` 为准。

家庭自托管复式记账服务端。基于 `Family-Ledger-V0.3.0` 原代码升级，保留 FastAPI、SQLite、响应式网页、单用户口令会话、审计、账本级备份/恢复与 V0.2 只读迁移能力。部署目标 Debian 13 + Docker Compose；网页和 Mac 客户端均访问同一 API V1。

## V1.0.0 定稿

- 只有支出、收入、转账三种用户凭证。保存即入账；不再提供已确认/待定/草稿状态。
- 修改已入账凭证在一个数据库事务内自动 unpost → 重建分录 → post；凭证 ID 保持不变。删除凭证也自动冲减账务影响。
- 用户 API 的分录只提供带符号 `amount_fen`；每张凭证分录合计必须为 0。内部 `journal_lines.signed_fen` 为权威金额，历史 `debit_fen-credit_fen` 在升级/迁移时折算；借贷兼容列仅供旧数据迁移与核对，不对客户端输出。
- 期初余额用平衡的系统期初凭证；固定科目：`1001 现金`、`1002 银行存款`、`1003 应收账款`、`2001 信用卡`、`2002 应付账款`、`3001 期初净资产`、`3002 本年利润`。根编号 `10/20/30/40/50/60`，特殊“其他”固定 `99`。
- 月结按日历月份严格顺延；历史/当前空月份可结平，未来空月份不能结账。再次结账只补当前差额，不冲回旧结转。反结账只允许最新月份。
- 12 月结账自动完成本年利润转入 `3001` 和年度快照；无单独年结/反年结入口。
- 全局账期统一驱动首页、记账日期、账户流水、报表和结账。凭证日期必须属于全局账期。
- 报表含资产/负债/净资产三线年度趋势（可单独显示）、月度变动表、层级费用统计（本月/本年累计/占比）。不提供排行横条。
- 摘要支持输入联想、新摘要自动保存、下拉删除；删除摘要候选不影响历史凭证。
- 单账本会话登录：浏览器 HttpOnly Cookie + CSRF；Mac 使用 Bearer Token。容器端口只发布在局域网宿主机，不配置 Tailscale 或公网代理。

## 文件结构

```text
app/main.py                       FastAPI 服务与 API V1
app/static/index.html             响应式网页 UI
scripts/migrate_v02_to_v1.py     V0.2 SQLite 只读快照迁移
scripts/import_moneywiz.py        MoneyWiz Report.csv 导入与对账
scripts/backup.py                 宿主机自动备份
scripts/hash_password.py          PBKDF2 口令哈希
scripts/install_backup_cron.sh    安装每日备份任务
API_V1.md                         Mac 客户端 API 字段冻结清单
tests/                             自动化测试
```

## 部署（Debian 13）

服务端口 `8001`，容器内 `8000`，容器 UID/GID `10001:10001`。保留原 V0.3 数据目录以便自动升级：

- 程序：`/opt/family-ledger-v03`
- 数据库：`/opt/family-ledger-v03/data/family-ledger.db`
- 备份：`/srv/timemachine/family-ledger-v03-backup`

先确认备份盘真实挂载：

```bash
mountpoint -q /srv/timemachine || { echo '备份盘未挂载，停止'; exit 1; }
sudo mkdir -p /opt/family-ledger-v03/data
sudo mkdir -p /srv/timemachine/family-ledger-v03-backup
sudo touch /srv/timemachine/family-ledger-v03-backup/.family-ledger-backup-volume
sudo chown -R 10001:10001 /opt/family-ledger-v03/data /srv/timemachine/family-ledger-v03-backup
sudo chmod 700 /opt/family-ledger-v03/data /srv/timemachine/family-ledger-v03-backup
```

解压本包到原程序目录（不要删除 data 目录）：

```bash
sudo mkdir -p /opt/family-ledger-v03
sudo unzip -o Family-Ledger-Server-V1.0.0.zip -d /opt/family-ledger-v03
cd /opt/family-ledger-v03
```

首次部署设置网页监听的私有 LAN IPv4 地址：

```bash
[ -f .env ] || cp .env.example .env
nano .env   # 将 LAN_BIND_IP 改成 Debian 服务器的局域网 IPv4，例如 192.168.1.10
chmod 600 .env
```

必须填写服务器的私有 LAN 地址；Compose 会将 8001 端口只绑定到这个地址，不绑定公网地址或所有网卡。首次访问网页时创建账本口令；之后使用单用户口令登录。

升级 V0.3 数据库时，服务启动会自动：

1. 给旧分录增加 `signed_fen=debit_fen-credit_fen`；
2. 将旧 `adjust_balance` 历史类型归入系统 `opening`；
3. 将有平衡分录的旧草稿转换为已入账，清理无效草稿；
4. 规范固定账户名称、补齐 `40 保留` 根科目并更新数据库版本。

建议升级前先备份旧库：

```bash
sqlite3 /opt/family-ledger-v03/data/family-ledger.db ".backup '/srv/timemachine/family-ledger-v03-backup/pre-v1-upgrade.db'"
```

启动：

```bash
sudo docker compose build --no-cache
sudo docker compose up -d
sudo docker compose ps
sudo docker compose logs --tail=100 family-ledger-v03
curl -fsS http://127.0.0.1:8001/health
```

浏览器访问 `http://<Debian局域网IP>:8001`。不要在路由器做公网端口映射；不配置 Tailscale。Mac 客户端访问同一局域网地址。

## 从 V0.2 迁移

`migrate_v02_to_v1.py` 以 SQLite Backup API 创建只读快照，源数据库不修改，输出新数据库。先 dry-run：

```bash
python3 scripts/migrate_v02_to_v1.py \
  --source /旧路径/family-ledger.db \
  --output /opt/family-ledger-v03/data/family-ledger.db \
  --username ledger --display-name 家庭用户 --ledger-name 家庭账本 \
  --password-hash 'pbkdf2_sha256$...' --dry-run
```

检查 `DRY_RUN_OK`、凭证数量、`balance_check.diff_fen=0`；确认后去掉 `--dry-run` 执行正式迁移。目标文件必须不存在。旧 `debit_fen-credit_fen` 在导入时转换为 `signed_fen`。旧待定凭证若分录平衡则转为已入账；旧调整余额记录归入期初凭证历史类型。

## MoneyWiz Report.csv 导入

1. 先在网页创建 CSV 中各账户对应的同名账户；账户标题行作为账户分段标识。
2. 把 MoneyWiz 导出的 `Report.csv` 放在迁移机。
3. 先 dry-run：

```bash
python3 scripts/import_moneywiz.py \
  --csv /path/Report.csv \
  --db /opt/family-ledger-v03/data/family-ledger.db \
  --ledger-id 1 --dry-run
```

4. 检查自动生成的 `/path/Report.csv.reconciliation.json`。逐账户核对 `opening_balance_fen`、`running_balance_checks` 和 `mismatches`。日期优先按 `YYYY/DD/MM`（年/日/月）解析，同时兼容 ISO `YYYY-MM-DD`。
5. 所有账户 running balance 校验无差异后，去掉 `--dry-run` 导入。脚本将所有账户期初余额合并为一张平衡期初凭证，再导入流水；失败/对账不通过时事务整体回滚，不留下部分导入数据。
6. 若 CSV 包含转账，需提供 `Transfer Account` / `转入账户` 列且目标账户名称与账本账户匹配。

命令执行后会输出对账 JSON 报告，包含源文件 SHA-256、逐账户记录数、期初余额、running balance 差异、导入笔数与最终状态。默认不允许带差异导入；只有明确需要时才使用 `--allow-balance-mismatch`。

## 自动备份与还原

自动备份依赖独立备份盘挂载标记。安装每天 03:15 的 Cron：

```bash
cd /opt/family-ledger-v03
sudo scripts/install_backup_cron.sh
```

每日保留 30 份、每月保留 12 份、年度备份长期保留。网页设置页也可立即备份、预览并恢复。恢复前自动创建 safety backup；恢复会验证版本、SHA-256、账本归属、清单数量、外键、凭证 signed_fen 合计与资产负债恒等式。审计日志和登录会话不随备份回滚。

## API V1

Mac 客户端接口字段已冻结，见 [API_V1.md](API_V1.md)。主要接口：

- 登录：`POST /api/v1/login`、退出：`POST /api/v1/logout`
- 初始化：`GET /api/v1/bootstrap`
- 账户/分类：`GET/POST/PATCH/DELETE /api/v1/accounts`、`/api/v1/categories`
- 凭证：`GET/POST /api/v1/vouchers`、`GET/PUT/DELETE /api/v1/vouchers/{id}`
- 结账：`GET/POST /api/v1/closings`、`DELETE /api/v1/closings/{month}`
- 报表：`/api/v1/reports/*`
- 备份：`GET/POST /api/v1/backups`、预览、恢复
- 摘要：`GET/POST/DELETE /api/v1/memos`

`/docs` 和 `/openapi.json` 提供服务端 OpenAPI 描述。

## 测试

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements-test.txt
python -m unittest discover -s tests -v
python -m py_compile app/main.py scripts/migrate_v02_to_v1.py scripts/import_moneywiz.py scripts/backup.py
```

测试结果记录在 `TEST_RESULTS.txt`。
