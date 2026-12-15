# Family Ledger API V1（冻结字段清单）

Base URL：`http://<LAN-HOST>:8001/api/v1`。金额统一为整数分（CNY fen）。所有业务接口绑定当前登录用户的唯一账本，客户端不得传入 `ledger_id` 选择其他账本。

## 通用约定

- 浏览器：登录后使用 HttpOnly `ledger_session` Cookie；所有写请求带 `X-CSRF-Token`。
- Mac 客户端：`client_name="macOS"` 登录，响应返回 Bearer `token`；后续使用 `Authorization: Bearer <token>`。退出登录会撤销 Token。
- JSON UTF-8；日期 `YYYY-MM-DD`；账期 `YYYY-MM`；时间 ISO-8601。
- 所有凭证保存后立即入账。API 不提供草稿状态、`status` 字段、解除记账或单独 post 流程。
- 用户凭证类型仅 `expense | income | transfer`。负数收入/支出用于冲减；转账必须正数。
- 凭证行只对外提供 `amount_fen` 有符号金额；一张凭证所有行的 `amount_fen` 总和必须为 0。正数代表借方，负数代表贷方（均按统一借贷符号约定）。
- 凭证创建必须带 `Idempotency-Key` 请求头。重复 Key 且内容相同返回原结果；内容不同返回 409。

## 1. 登录 / 会话

### `POST /login`

Request：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---:|---|
| `username` | string | 是 | 登录用户名 |
| `password` | string | 是 | 登录口令 |
| `client_name` | string | 否 | `browser`（默认）或 `macOS` |

Browser response：`{ok, expires_at, csrf_token}`；Mac response：`{ok, token, expires_at, token_type:"Bearer"}`。

### `POST /logout`

无 JSON 字段。撤销当前 Cookie / Bearer 会话。Response：`{ok:true}`。

## 2. Bootstrap / 全局账期

### `GET /bootstrap`

Response：

- `user: string`
- `ledger_id: integer`（只读标识）
- `accounts: Account[]`
- `categories: Category[]`
- `memos: Memo[]`
- `closings: {month, closed_at, needs_recalc}[]`

全局账期由客户端维护；创建/修改凭证必须同时传 `period_month`，且 `txn_date` 必须属于该账期。

## 3. 账户 / 分类

### `GET /accounts`、`GET /categories`

返回数组。账户字段：`id, code, parent_id, name, kind, is_system, active, archived_at, deleted_at, created_at`。分类字段相同，`kind` 为 `income | expense`。

### `POST /accounts`、`POST /categories`

Request：`{name:string, parent_id:integer, kind:string}`。账户 kind：`asset | liability`；分类 kind：`income | expense`。Response：`{id, code, name, existing?}`。

### `PATCH /accounts/{id}`、`PATCH /categories/{id}`

Request 可选字段：`{name?:string, active?:boolean}`。`active:false` 为归档；`active:true` 为恢复（逻辑删除的节点不能恢复）。

### `DELETE /accounts/{id}`、`DELETE /categories/{id}`

对已归档、余额清零、满足历史封存条件的末级节点执行逻辑删除。历史快照与凭证行不删除。

## 4. 凭证

### `POST /vouchers`

Header：`Idempotency-Key: <unique-string>`。

Request：

| 字段 | 类型 | 必填 | 说明 |
|---|---|---:|---|
| `txn_date` | string | 是 | `YYYY-MM-DD` |
| `period_month` | string | 是 | `YYYY-MM`，必须与 txn_date 同月 |
| `kind` | enum | 是 | `expense / income / transfer` |
| `amount_fen` | integer | 是 | 支出/收入可正负；转账必须正数；不能为 0 |
| `account_id` | integer | 是 | 资金账户 |
| `category_id` | integer/null | 收入/支出必填 | 对应收入/费用末级分类 |
| `to_account_id` | integer/null | 转账必填 | 转入账户 |
| `memo` | string/null | 否 | 摘要 |

Response：`{id, message}`。

### `GET /vouchers?month=YYYY-MM`

返回该账期的凭证数组；每条包含凭证字段及 `lines[]`。不返回状态字段。

### `GET /vouchers/{id}`

Response：`{voucher, lines, audit}`。`voucher` 包含 `id, txn_date, kind, amount_fen, memo, account_id, category_id, to_account_id, revision, created_at, updated_at, posted_at, is_system` 等字段；不含 status。

`lines[]` 字段：`id, voucher_id, account_id, category_id, account_name_snapshot, category_name_snapshot, account_code_snapshot, category_code_snapshot, line_order, memo, amount_fen`。不对外暴露 debit / credit 两列。

### `PUT /vouchers/{id}`

Request 与创建相同，另加 `revision:integer`（必填）及 `reason:string|null`（可选）。服务端在同一事务内自动解除旧分录、重建新分录并重新入账，凭证 ID 保持不变。Response：`{id, revision}`。

### `DELETE /vouchers/{id}`

删除用户凭证；服务端内部自动冲减账务影响并记录审计。系统结转凭证不可删除。Response：`{ok:true}`。

不再使用的兼容端点 `POST /vouchers/{id}/unpost` 和 `POST /vouchers/{id}/post` 返回 HTTP 410。

## 5. 结转 / 结账 / 反结账

### `POST /closings`

Request：`{month:"YYYY-MM"}`。首月必须从最早有业务凭证的月份开始；之后严格按日历月份顺延。历史/当前空月份可结平以保持连续，未来空月份不可结账。重复结账如无差额返回 `message:"已结平"`。重新结账仅补当前余额差额，不冲回旧结转凭证。

Response：`{month, voucher_id, yearly_voucher_id, closed, already_closed, message, balance_check}`。12 月结账时自动把本年利润转入 `3001 期初净资产` 并生成年度快照；不需要独立年结接口。

### `GET /closings`

返回已结账月份及 `needs_recalc`。

### `DELETE /closings/{month}`

仅允许反结最新已结月份；反结时删除该月所有原始/补差额结转凭证。反结 12 月时同时撤销该年所有自动利润结转凭证及年度快照。

## 6. 报表

- `GET /home?month=YYYY-MM`：账期首页汇总。
- `GET /home?month=YYYY-MM`：当前账期首页摘要。
- `GET /accounts/{account_id}/transactions?month=YYYY-MM`：当前账期账户流水，分录为带符号金额。
- `GET /reports/balance-sheet?as_of=YYYY-MM-DD`：资产、负债、净资产科目余额及校验。
- `GET /reports/balance-check`：资产负债恒等式校验。
- `GET /reports/monthly?year=YYYY`：指定年度的月度收支及资产负债净资产变动表。
- `GET /reports/monthly/{month}`：月度明细。
- `GET /reports/trend?year=YYYY`：12 个月资产、负债、净资产趋势序列。
- `GET /reports/expenses?month=YYYY-MM`：层级费用科目，字段 `month_fen, year_fen, share`；父级含子级汇总。

## 7. 备份 / 还原

- `POST /backups`：创建当前账本 JSON 备份。Response `{file, size_bytes, sha256, counts}`。
- `GET /backups`：备份列表。
- `POST /backups/{filename}/preview`：校验备份并生成 10 分钟有效的 `preview_id`。
- `POST /backups/restore`：Request `{preview_id}`。恢复前自动生成 safety backup；审计日志与登录会话不回滚。

## 8. 摘要

- `GET /memos`：摘要数组 `{id, memo, use_count, last_used}`。
- `POST /memos`：Request `{memo:string}`，自动新增或更新使用频次。
- `DELETE /memos/{id}`：仅删除摘要候选，不影响历史凭证摘要。

## 9. 其他

- `GET /health` 在 API 根路径外：`/health`。
- 交互式 OpenAPI：`/docs`；OpenAPI JSON：`/openapi.json`。
- 账户编号固定根组：`10/20/30/40/50/60`；固定账户 `1001/1002/1003/2001/2002/3001/3002`；同级“其他”编号 `99`。
