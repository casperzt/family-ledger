# 家庭账本 · Family Ledger

局域网自托管的家庭复式记账系统：FastAPI + SQLite 服务端，浏览器单页界面，以及 macOS 客户端。

> 本文档和截图中的金额、账户名均来自「演示账套」的假数据，不含真实账目。

![首页](docs/screenshots/02-home.jpg)

## 功能

- **复式记账**：多行分录、多借多贷、同行借贷、每行摘要；整张凭证借贷平衡才能保存。
- **凭证管理**：保存即入账；修改/删除凭证保留审计快照；月度凭证编号自动前补，可整理固定。
- **流水与账户**：全账套流水、按科目查看账册、期初/期末余额、导出 Excel。
- **科目**：资产 / 负债 / 净资产 / 收入 / 费用，树形层级，归档与恢复。
- **报表**：资产与负债构成、净资产与净现金趋势、收支趋势、月度资产负债、月度收支。
- **科目余额表**：期初、本期发生额、期末余额，收入/费用按累计损益口径展示。
- **结账**：月结、年结、反年结、反月结；已结账期间禁止改账。
- **设置**：账套管理、常用摘要、凭证编号、Excel 导出、JSON 备份与恢复。
- **Mac 客户端**：原生登录/服务器设置 + 内嵌完整账本界面，支持 macOS 原生保存/打开面板。
- **PWA / 移动端**：提供 manifest、图标和 Apple Touch 图标，iPhone/iPad 可添加到主屏幕；网页已适配 iPad/iPhone 宽度。
- **深色模式**：设置 →「外观」可切换「跟随系统 / 浅色模式 / 深色模式」，网页、报表和科目余额表同步。

## 技术栈

- 服务端：Python 3.13、FastAPI、SQLite、单容器 Docker
- 前端：自包含 HTML/CSS/JS 单页应用（无外部 CDN）
- macOS：SwiftUI + WebKit（Apple Silicon，macOS 14+）
- 部署：Debian/Ubuntu + Docker Compose，默认端口 `8000`

## 目录

```text
server/    服务端源码、Dockerfile、Compose、导入/备份脚本、测试
mac/       macOS 客户端源码、图标、打包脚本
docs/      安装说明、用户手册、部署文档、设计规范、演示截图
deploy/    Linux 一键安装脚本
```

## 下载

- Linux 服务端与 macOS 客户端安装包：[GitHub Releases](https://github.com/casperzt/family-ledger/releases/latest)

## 快速开始

### Linux 服务端

```bash
cd server
sudo ./install.sh
```

或者参考 [`server/INSTALL.md`](server/INSTALL.md) 手动部署。默认：

- 程序：`/opt/family-ledger-v1`
- 数据：`/opt/family-ledger-v1/data`
- 备份：`/srv/timemachine/family-ledger-v1-backup`
- 访问：`http://<服务器IP>:8000`

也可以直接使用 `deploy/install-linux.sh`（与 `server/install.sh` 内容一致）。

安装脚本会同时安装每日 03:15 的自动备份任务。

### macOS 客户端

```bash
cd mac
./build-package.sh
```

生成 `FamilyLedgerMac.app`、`.zip` 和 `.dmg`。默认服务器地址是占位地址 `http://192.168.1.100:8000`，首次登录时改成你的服务器地址即可。

## 文档

- [安装说明（含截图）](docs/安装说明.md)
- [用户手册](docs/用户手册.md)
- [部署与安装文档](docs/部署与安装文档.md)
- [服务端 API V1](server/API_V1.md)

## 安全与隐私

- 本项目面向家庭局域网自托管，默认不启用 HTTPS，**不要直接暴露到公网**。
- 数据库是单文件 SQLite，备份文件包含账本明文，请自行妥善保管。
- 仓库不包含任何真实账本数据库、登录令牌、`.env` 或个人凭证；运行后请勿把这些文件提交到 Git。
- 默认账号需在首次打开页面时自行创建。

## License

[MIT](LICENSE)
