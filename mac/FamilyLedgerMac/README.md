# FamilyLedgerMac

家庭账本 macOS 客户端 2.0（SwiftUI + Swift Package + 内嵌 WKWebView，macOS 14+）。

客户端保留原生登录 / 服务器设置 / 退出，登录后内嵌完整账本界面，功能与网页版一致：多行复式记一笔、改/删凭证、流水、账户、科目、科目余额表、报表、结账、设置、导出 Excel、备份与恢复。网页下载（Excel / JSON 备份）和恢复文件选择均走 macOS 原生保存/打开面板。

## 构建

```bash
cd FamilyLedgerMac
swift build
```

打包 .app / .zip / .dmg：

```bash
cd ..
./build-package.sh
```

## 运行

```bash
swift run
```

默认服务端：`http://192.168.1.100:8000`，可在登录页或主页右上角「设置」中修改。

登录使用 `POST /api/login`（`client_name=macOS`），Token 保存在本机偏好设置；后续请求使用 `Authorization: Bearer <token>`。凭证创建使用 `POST /api/vouchers`，并携带 `Idempotency-Key`。

## 目录

- `Sources/FamilyLedgerMac/App`：应用入口、会话状态、根视图
- `Sources/FamilyLedgerMac/Models`：API 数据模型
- `Sources/FamilyLedgerMac/Networking`：URLSession async/await 网络层
- `Sources/FamilyLedgerMac/Security`：钥匙串读写
- `Sources/FamilyLedgerMac/Support`：金额表达式、格式化、月份导航
- `Sources/FamilyLedgerMac/Views`：登录、首页、账户流水、记一笔、设置

## 第一版范围

已实现登录、首页汇总、账户流水、记一笔（支出/收入/转账）。未实现凭证修改/删除、报表、结账、账户与分类管理。
