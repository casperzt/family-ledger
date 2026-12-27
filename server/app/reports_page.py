"""家庭账本报表页（服务端渲染，无外部依赖）。

生成一张自包含的 HTML 页面：构成环形图、净资产折线、收支趋势、月度资产负债、
月度收支。展开明细由内联 JS 切换行，数据全部服务端渲染，避免前端取数不一致。
"""
from __future__ import annotations

import json
import sqlite3
from html import escape

MONTHS = [f"{i:02d}" for i in range(1, 13)]
YEAR = "2026"


def _fen_to_yuan(fen: int) -> str:
    v = (fen or 0) / 100
    return ("-" if v < 0 else "") + f"¥{abs(v):,.2f}"


def _cell(fen: int) -> str:
    v = (fen or 0) / 100
    return f'<td class="num{" neg" if v < 0 else ""}">{"-" if v < 0 else ""}{abs(v):,.2f}</td>'


def _donut(items, title, total_label, year='', base='?'):
    rows = [dict(x) for x in items if x["b"]]
    pos = [x for x in rows if x["b"] > 0]
    neg = [x for x in rows if x["b"] < 0]
    gross = sum(x["b"] for x in pos) or 1
    net = sum(x["b"] for x in rows)
    colors = ["#3269B2", "#5B8FD9", "#26966A", "#4FA3A5", "#D99A32", "#7FA7D9", "#8C9EB5", "#5E8C7F"]
    r, sw = 80, 34
    circ = 2 * 3.1415926 * r
    segs, legend, off = [], [], 0.0
    for i, x in enumerate(pos):
        frac = x["b"] / gross
        segs.append(
            f'<circle r="{r}" cx="120" cy="120" fill="none" stroke="{colors[i % len(colors)]}" stroke-width="{sw}" '
            f'stroke-dasharray="{circ*frac:.2f} {circ:.2f}" stroke-dashoffset="{-circ*off:.2f}" '
            f'transform="rotate(-90 120 120)" class="seg" style="cursor:pointer" data-m="{escape(x["name"])}" '
            f'data-v="{frac*100:.1f}% · {_fen_to_yuan(x["b"])}" onclick="location=\'{base}year={year}&account={escape(x["code"])}\'"><title>{escape(x["name"])} {frac*100:.1f}% {_fen_to_yuan(x["b"])}</title></circle>'
        )
        off += frac
        legend.append(
            f'<a class="lg" href="{base}year={year}&account={escape(x["code"])}"><i style="background:{colors[i % len(colors)]}"></i>'
            f'<span>{escape(x["name"])}</span><b>{frac*100:.1f}%</b><em>{_fen_to_yuan(x["b"])}</em></a>'
        )
    for x in neg:
        legend.append(
            f'<div class="lg" style="opacity:.65"><i style="background:#cbd5e1"></i>'
            f'<span>{escape(x["name"])}</span><b></b><em>{_fen_to_yuan(x["b"])}</em></div>'
        )
    return (
        f'<div class="card"><div class="hd"><h3>{title}</h3>'
        f'<span class="muted">{total_label}总额 {_fen_to_yuan(net)}</span></div>'
        f'<div class="donut"><svg viewBox="0 0 240 240" width="240" height="240">'
        f'<circle r="{r}" cx="120" cy="120" fill="none" stroke="#f1f3f5" stroke-width="{sw}"/>'
        f'{"".join(segs)}</svg>'
        f'<div class="center"><small>总额</small><b>{_fen_to_yuan(net)}</b></div></div>'
        f'<div class="legend">{"".join(legend)}</div><div class="tip hidden"></div></div>'
    )


def _fmt_axis(yuan_value: float) -> str:
    if abs(yuan_value) >= 10000:
        v = yuan_value / 10000
        return f"{v:g}万"
    return f"{yuan_value:g}"


def _line_chart(series, title, color):
    values = [v for _, v in series]
    vmax = max(values + [1])
    W, H, padl, padr = 1100, 210, 78, 40
    half = (W - padl - padr) / 11

    def X(i):
        return padl + i * half

    def Y(v):
        return H - 30 - (v / vmax) * (H - 60)

    pts = [(X(i), Y(v)) for i, v in enumerate(values)]
    poly = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    dots = "".join(
        f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="4" fill="#fff" stroke="{color}" stroke-width="2" data-m="{MONTHS[i]}月" data-v="{_fen_to_yuan(values[i])}"></circle>'
        for i, (x, y) in enumerate(pts)
    )
    labels = "".join(
        f'<text x="{pts[i][0]:.1f}" y="{H-8}" font-size="12" fill="#9aa3af" text-anchor="middle">{MONTHS[i]}月</text>'
        for i in range(12)
    )
    top = vmax / 100
    step = max(1000, int(top / 4 / 1000 + 0.999) * 1000)
    ticks = []
    t = 0
    while t <= top + step:
        vy = Y(t * 100)
        if 0 <= vy <= H - 20:
            ticks.append(f'<text x="{padl-10}" y="{vy+4:.1f}" font-size="11" fill="#9aa3af" text-anchor="end">{_fmt_axis(t)}</text>')
            ticks.append(f'<line x1="{padl}" y1="{vy:.1f}" x2="{W-padr}" y2="{vy:.1f}" stroke="#f0f2f4"/>')
        t += step
    ticks.append(f'<line x1="{padl}" y1="10" x2="{padl}" y2="{H-20}" stroke="#e5e7eb"/>')
    total = sum(values)
    return (
        f'<div class="card"><div class="hd"><h3>{title}</h3>'
        f'<span class="muted">本年合计 {_fen_to_yuan(total)}</span></div>'
        f'<svg viewBox="0 0 {W} {H}" width="100%" height="{H}">{"".join(ticks)}'
        f'<polyline points="{poly}" fill="none" stroke="{color}" stroke-width="2.5"/>{dots}{labels}</svg><div class="tip hidden"></div></div>'
    )


def _net_worth_chart(months_data, key='net', title='净资产', color='#3269B2'):
    vals = [m[key] for m in months_data]
    vmin, vmax = min(vals + [0]), max(vals + [1])
    span = (vmax - vmin) or 1
    W, H, padl, padr = 1100, 240, 78, 40

    def X(i):
        return padl + i * (W - padl - padr) / 11

    def Y(v):
        return H - 30 - ((v - vmin) / span) * (H - 64)

    pts = [(X(i), Y(v)) for i, v in enumerate(vals)]
    path = f"M {pts[0][0]:.1f},{pts[0][1]:.1f}"
    for i in range(1, len(pts)):
        x0, y0 = pts[i - 1]
        x1, y1 = pts[i]
        cx = (x0 + x1) / 2
        path += f" C {cx:.1f},{y0:.1f} {cx:.1f},{y1:.1f} {x1:.1f},{y1:.1f}"
    zero = Y(0)
    area = path + f" L {pts[-1][0]:.1f},{zero:.1f} L {pts[0][0]:.1f},{zero:.1f} Z"
    dots = "".join(
        f'<circle class="dot" cx="{x:.1f}" cy="{y:.1f}" r="4" fill="#fff" stroke="{color}" stroke-width="2" data-m="{MONTHS[i]}月" data-v="{_fen_to_yuan(vals[i])}"></circle>'
        for i, (x, y) in enumerate(pts)
    )
    labels = "".join(
        f'<text x="{pts[i][0]:.1f}" y="{H-8}" font-size="12" fill="#9aa3af" text-anchor="middle">{MONTHS[i]}月</text>'
        for i in range(12)
    )
    lo, hi = vmin / 100, vmax / 100
    step = max(5000, int(abs(hi - lo) / 4 / 5000 + 0.999) * 5000)
    t = int(lo // step) * step
    ticks = []
    while t <= hi + step:
        vy = Y(t * 100)
        if 0 <= vy <= H - 20:
            ticks.append(f'<text x="{padl-10}" y="{vy+4:.1f}" font-size="11" fill="#9aa3af" text-anchor="end">{_fmt_axis(t)}</text>')
            ticks.append(f'<line x1="{padl}" y1="{vy:.1f}" x2="{W-padr}" y2="{vy:.1f}" stroke="#f0f2f4"/>')
        t += step
    ticks.append(f'<line x1="{padl}" y1="10" x2="{padl}" y2="{H-20}" stroke="#e5e7eb"/>')
    ticks.append(f'<line x1="{padl}" y1="{zero:.1f}" x2="{W-padr}" y2="{zero:.1f}" stroke="#c7cdd4" stroke-width="1.2"/>')
    last, change = vals[-1], vals[-1] - vals[0]
    return (
        f'<div class="card"><div class="hd"><div><h3>{title}</h3>'
        f'<div class="muted">{YEAR} 年 · 12 个月 · 单位：元</div></div>'
        f'<div class="right"><b style="font-size:18px">{_fen_to_yuan(last)}</b>'
        f'<div class="muted {"neg" if change<0 else "pos"}">{change/100:+,.2f}</div></div></div>'
        f'<svg viewBox="0 0 {W} {H}" width="100%" height="{H}">'
        f'<defs><linearGradient id="g-{key}" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0" stop-color="{color}" stop-opacity="0.18"/>'
        f'<stop offset="1" stop-color="{color}" stop-opacity="0.02"/></linearGradient></defs>'
        f'{"".join(ticks)}<path d="{area}" fill="url(#g-{key})"/>'
        f'<path d="{path}" fill="none" stroke="{color}" stroke-width="2.5"/>{dots}{labels}</svg><div class="tip hidden"></div></div>'
    )


def _rows_with_detail(rows, kind_of, children, show_total=True):
    """rows: [(label, key)]；children(kind) -> [(depth, code, name, months_dict)]"""
    out = []
    for label, key in rows:
        kind = kind_of.get(key)
        cells = "".join(_cell(m[key]) for m in _MONTHS_DATA)
        total = sum(m[key] for m in _MONTHS_DATA)
        total_cell = _cell(total) if (show_total and key in ("income", "expense", "surplus")) else ('<td class="num"></td>' if show_total else '')
        if kind:
            out.append(
                f'<tr class="mainrow" onclick="toggle(this)"><th class="rowh"><span class="tw">▸</span> {label}</th>'
                f'{cells}{total_cell}</tr>'
            )
            ch_list = children(kind)
            for ci, (depth, code, name, mm) in enumerate(ch_list):
                is_card = str(code).startswith("2001")
                def _cc(v):
                    if not is_card:
                        return _cell(v)
                    if v < 0:
                        return f'<td class="num neg">-{abs(v)/100:,.2f}</td>'
                    if v > 0:
                        return f'<td class="num blue">{v/100:,.2f}</td>'
                    return _cell(0)
                tds = "".join(_cc(mm.get(f"{YEAR}-{m}", 0)) for m in MONTHS)
                st = sum(mm.get(f"{YEAR}-{m}", 0) for m in MONTHS)
                st_cell = _cell(st) if show_total else ''
                has_kids = ci + 1 < len(ch_list) and ch_list[ci + 1][0] > depth
                extra = f' data-depth="{depth}"' + (' class="sub hidden haskids" onclick="toggleSub(this)"' if has_kids else ' class="sub hidden"')
                twist = '<span class="tw2">▸</span> ' if has_kids else ''
                out.append(
                    f'<tr{extra}><th class="rowh" style="padding-left:{20+depth*18}px">{twist}{escape(code)} {escape(name)}</th>'
                    f'{tds}{st_cell}</tr>'
                )
        else:
            out.append(f'<tr><th class="rowh">{label}</th>{cells}{total_cell}</tr>')
    return "".join(out)


def _table(title, rows_html, show_total=True):
    head = "".join(f"<th>{m}月</th>" for m in MONTHS) + ("<th>合计</th>" if show_total else "")
    return (
        f'<div class="card"><h3>{title}</h3><div class="tw"><table class="mt"><thead><tr>'
        f'<th class="rowh"></th>{head}</tr></thead><tbody>{rows_html}</tbody></table></div></div>'
    )


_MONTHS_DATA = []


def build_page(db_path: str, ledger_id: int, year: int | None = None, account: str | None = None, embed: bool = False) -> str:
    global YEAR, _MONTHS_DATA
    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    if year is None:
        r = c.execute("SELECT MAX(substr(txn_date,1,4)) y FROM vouchers WHERE ledger_id=?", (ledger_id,)).fetchone()
        year = int(r["y"]) if r and r["y"] else 2026
    YEAR = str(year)

    def month_pnl(month):
        rows = c.execute(
            """SELECT cat.kind k, COALESCE(SUM(j.signed_fen),0) v
               FROM journal_lines j JOIN categories cat ON cat.id=j.category_id
               JOIN vouchers v ON v.id=j.voucher_id
               WHERE j.ledger_id=? AND v.status='posted' AND v.is_system=0 AND substr(v.txn_date,1,7)=?
               GROUP BY cat.kind""",
            (ledger_id, month),
        ).fetchall()
        vals = {r["k"]: r["v"] for r in rows}
        return -vals.get("income", 0), vals.get("expense", 0)

    def bal_asof(month):
        rows = c.execute(
            """SELECT a.kind kind, COALESCE(SUM(j.signed_fen),0) b
               FROM journal_lines j JOIN accounts a ON a.id=j.account_id
               JOIN vouchers v ON v.id=j.voucher_id
               WHERE a.ledger_id=? AND v.status='posted' AND v.txn_date<=? AND a.kind IN ('asset','liability')
               GROUP BY a.kind""",
            (ledger_id, month + "-31"),
        ).fetchall()
        m = {r["kind"]: r["b"] for r in rows}
        return m.get("asset", 0), m.get("liability", 0)

    months = [f"{YEAR}-{m}" for m in MONTHS]
    data = []
    for month in months:
        a, l = bal_asof(month)
        inc, exp = month_pnl(month)
        data.append({"month": month, "assets": a, "liabilities_abs": -l, "net": a + l,
                     "income": inc, "expense": exp, "surplus": inc - exp})

    global _MONTHS_DATA
    _MONTHS_DATA = data

    assets_detail = [dict(r) for r in c.execute(
        """SELECT a.code, a.name, COALESCE(SUM(j.signed_fen),0) b
           FROM accounts a LEFT JOIN journal_lines j ON j.account_id=a.id
           WHERE a.ledger_id=? AND (a.active=1 OR a.deleted_at IS NOT NULL) AND a.kind='asset' AND a.code<>'10'
           GROUP BY a.id HAVING b<>0 ORDER BY a.code""", (ledger_id,))]
    liabs_detail = [dict(r) for r in c.execute(
        """SELECT a.code, a.name, -COALESCE(SUM(j.signed_fen),0) b
           FROM accounts a LEFT JOIN journal_lines j ON j.account_id=a.id
           WHERE a.ledger_id=? AND (a.active=1 OR a.deleted_at IS NOT NULL) AND a.kind='liability' AND a.code<>'20'
           GROUP BY a.id HAVING b<>0 ORDER BY a.code""", (ledger_id,))]

    # 账户树与每月余额
    accts = c.execute(
        "SELECT id,code,name,kind,parent_id FROM accounts WHERE ledger_id=? AND (active=1 OR deleted_at IS NOT NULL) AND kind IN ('asset','liability','equity') AND code NOT IN ('10','20','30') ORDER BY code",
        (ledger_id,),
    ).fetchall()
    acct_months = {}
    for a in accts:
        mm = {}
        for month in months:
            mm[month] = c.execute(
                """SELECT COALESCE(SUM(j.signed_fen),0) FROM journal_lines j
                   JOIN vouchers v ON v.id=j.voucher_id
                   WHERE j.account_id=? AND v.status='posted' AND v.txn_date<=?""",
                (a["id"], month + "-31"),
            ).fetchone()[0]
        acct_months[a["id"]] = mm

    # 科目树月度余额向上汇总：上级科目显示整棵子树合计
    accts_by_parent = {}
    for a in accts:
        accts_by_parent.setdefault(a["parent_id"], []).append(a)
    acct_roll = {}
    def _roll_acct(a):
        if a["id"] in acct_roll:
            return acct_roll[a["id"]]
        mm = dict(acct_months[a["id"]])
        for ch in accts_by_parent.get(a["id"], []):
            for k, v in _roll_acct(ch).items():
                mm[k] = mm.get(k, 0) + v
        acct_roll[a["id"]] = mm
        return mm
    for a in accts:
        _roll_acct(a)

    # 净现金 = 现金 + 银行存款 − 信用卡
    for m in data:
        key = m["month"]
        cash = 0
        for a in accts:
            if a["code"][:4] in ("1001", "1002"):
                cash += acct_months[a["id"]].get(key, 0)
            elif a["code"][:4] == "2001":
                cash += acct_months[a["id"]].get(key, 0)
        m["netcash"] = cash

    def acct_children(kind):
        nodes = [a for a in accts if a["kind"] == kind]
        ids = {n["id"] for n in nodes}
        roots = []
        for n in nodes:
            if n["parent_id"] not in ids and n["parent_id"] not in roots:
                roots.append(n["parent_id"])
        out = []

        def kids(pid):
            return sorted([n for n in nodes if n["parent_id"] == pid], key=lambda n: n["code"])

        def walk(pid, depth):
            for n in kids(pid):
                ch = kids(n["id"])
                mm = acct_roll[n["id"]]
                if ch:
                    out.append((depth, n["code"], n["name"], mm))
                    walk(n["id"], depth + 1)
                elif any(mm.values()):
                    out.append((depth, n["code"], n["name"], mm))

        for p in roots:
            walk(p, 0)
        return out

    # 分类树与每月金额
    cats = c.execute(
        "SELECT id,code,name,kind,parent_id FROM categories WHERE ledger_id=? AND (active=1 OR deleted_at IS NOT NULL) ORDER BY code",
        (ledger_id,),
    ).fetchall()
    cat_sums = {}
    for r in c.execute(
        """SELECT j.category_id cid, substr(v.txn_date,1,7) m, SUM(j.signed_fen) v
           FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
           WHERE j.ledger_id=? AND v.status='posted' AND v.is_system=0 AND j.category_id IS NOT NULL
           GROUP BY j.category_id, m""",
        (ledger_id,),
    ):
        cat_sums.setdefault(r["cid"], {})[r["m"]] = r["v"]

    cats_by_parent = {}
    for n in cats:
        cats_by_parent.setdefault(n["parent_id"], []).append(n)
    cat_roll = {}
    def _roll_cat(n):
        if n["id"] in cat_roll:
            return cat_roll[n["id"]]
        mm = dict(cat_sums.get(n["id"], {}))
        for ch in cats_by_parent.get(n["id"], []):
            for k, v in _roll_cat(ch).items():
                mm[k] = mm.get(k, 0) + v
        cat_roll[n["id"]] = mm
        return mm
    for n in cats:
        _roll_cat(n)

    def cat_children(kind):
        nodes = [x for x in cats if x["kind"] == kind]
        by_parent = {}
        for n in nodes:
            by_parent.setdefault(n["parent_id"], []).append(n)
        out = []

        def walk(pid, depth):
            for n in sorted(by_parent.get(pid, []), key=lambda x: x["code"]):
                mm_all = cat_roll[n["id"]]
                kids = by_parent.get(n["id"], [])
                if kids:
                    out.append((depth, n["code"], n["name"], mm_all))
                    walk(n["id"], depth + 1)
                elif any(mm_all.values()):
                    out.append((depth, n["code"], n["name"], mm_all))

        for n in nodes:
            if n["code"] in ("50", "60"):
                for ch in sorted(by_parent.get(n["id"], []), key=lambda x: x["code"]):
                    pass
                walk(n["id"], 0)
        return out

    def cat_sign(kind):
        return -1 if kind == "income" else 1

    # 累计未结转损益（本年利润）
    cum = 0
    profit_by_month = {}
    for m in data:
        cum += m["income"] - m["expense"]
        profit_by_month[m["month"]] = cum

    def group_months(prefix):
        mm = {}
        for a in accts:
            if a["code"].startswith(prefix):
                for k, v in acct_months[a["id"]].items():
                    mm[k] = mm.get(k, 0) + v
        return mm

    def kids_for(kind):
        if kind == "netcash":
            rows = [(0, "1001", "现金", group_months("1001")),
                    (0, "1002", "银行存款", group_months("1002"))]
            rows += [(1, a["code"], a["name"], acct_roll[a["id"]])
                     for a in accts if a["code"].startswith("1002") and a["code"] != "1002"]
            rows.append((0, "2001", "信用卡", group_months("2001")))
            rows += [(1, a["code"], a["name"], acct_roll[a["id"]])
                     for a in accts if a["code"].startswith("2001") and a["code"] != "2001"]
            return rows
        if kind in ("asset", "liability", "equity"):
            sign = -1 if kind in ("liability", "equity") else 1
            rows = [(d, c, n, {k: sign * v for k, v in mm.items()})
                    for d, c, n, mm in acct_children(kind)]
            if kind == "equity":
                rows = [r for r in rows if r[1] != "3002"]
                if any(profit_by_month.values()):
                    rows.append((0, "3002", "本年利润（未结转）", profit_by_month))
            return rows
        sign = cat_sign(kind)
        return [(d, code, name, {k: sign * v for k, v in mm.items()}) for d, code, name, mm in cat_children(kind)]

    kind_of = {"assets": "asset", "liabilities_abs": "liability", "net": "equity", "netcash": "netcash",
               "income": "income", "expense": "expense"}
    bs_rows = _rows_with_detail([("资产", "assets"), ("负债", "liabilities_abs"), ("净资产", "net"), ("净现金", "netcash")], kind_of, kids_for, show_total=False)
    pnl_rows = _rows_with_detail([("收入", "income"), ("支出", "expense"), ("结余", "surplus")], kind_of, kids_for)

    # 收支趋势：月度收入/支出折线
    income_series = [(m["month"], m["income"]) for m in data]
    expense_series = [(m["month"], m["expense"]) for m in data]

    detail_html = ""
    if account:
        row = c.execute("SELECT id,code,name FROM accounts WHERE ledger_id=? AND (active=1 OR deleted_at IS NOT NULL) AND code=?", (ledger_id, account)).fetchone()
        if row:
            vals = acct_months.get(row["id"], {})
            sign = -1 if row["code"][:2] == "20" else 1
            cells_html = "".join(_cell(sign * vals.get(m, 0)) for m in months)
            detail_html = ('<div class="card"><div class="hd"><h3>' + escape(row["code"]) + " " + escape(row["name"])
                           + '</h3><a class="muted" href="?year=' + YEAR + '">返回构成</a></div>'
                           + '<div class="tw"><table class="mt"><thead><tr><th class="rowh"></th>'
                           + "".join(f"<th>{m}月</th>" for m in MONTHS)
                           + '</tr></thead><tbody><tr><th class="rowh">余额</th>' + cells_html + '</tr></tbody></table></div></div>')

    body = (
        detail_html + 
        '<div class="tabs">'
        '<button class="on" onclick="tab(0,this)">构成</button>'
        '<button onclick="tab(1,this)">净资产</button>'
        '<button onclick="tab(2,this)">收支趋势</button>'
        '<button onclick="tab(3,this)">月度资产负债</button>'
        '<button onclick="tab(4,this)">月度收支</button>'
        '</div>'
        f'<div class="panel"><div class="donuts">{_donut(assets_detail, "资产构成", "资产", YEAR)}{_donut(liabs_detail, "负债构成", "负债", YEAR)}</div></div>'
        f'<div class="panel hidden">{_net_worth_chart(data)}{_net_worth_chart(data, key="netcash", title="净现金", color="#4FA3A5")}</div>'
        f'<div class="panel hidden">{_line_chart(income_series, "月度收入", "#26966A")}{_line_chart(expense_series, "月度支出", "#D94B4B")}</div>'
        f'<div class="panel hidden">{_table("月度资产负债", bs_rows, show_total=False)}</div>'
        f'<div class="panel hidden">{_table("月度收支", pnl_rows)}</div>'
    )

    css = """
:root{--bg:#f5f6f8;--card:#fff;--line:#e6e8eb;--ink:#1d2129;--muted:#6b7280}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif}
main{max-width:1240px;margin:0 auto;padding:18px}
h1{font-size:20px;margin:4px 0 14px}h3{font-size:15px;margin:0}
.tabs{display:flex;gap:8px;margin-bottom:14px;flex-wrap:wrap}
.tabs button{border:0;background:#e9ebef;border-radius:9px;padding:9px 16px;font:inherit;cursor:pointer}
.tabs button.on{background:#202124;color:#fff}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:14px}
.hd{display:flex;justify-content:space-between;align-items:center;margin-bottom:8px}
.muted{color:var(--muted);font-size:12.5px}
.blue{color:#2563eb}
.tw2{display:inline-block;width:12px;color:#9aa3af}
tr.haskids{cursor:pointer}
.tip{position:absolute;background:#1f2937;color:#fff;border-radius:8px;padding:6px 10px;font-size:12.5px;display:flex;gap:8px;pointer-events:none;z-index:5}
.tip.hidden{display:none}.card{position:relative}.right{text-align:right}.pos{color:#0f7a4d}.neg{color:#d93025}
.donuts .card{position:relative}
.donuts{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.donut{position:relative;display:flex;justify-content:center}
.center{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;pointer-events:none}
.center b{font-size:16px}
.legend{display:grid;grid-template-columns:1fr;gap:4px;margin-top:10px}
.lg{display:flex;text-decoration:none;color:inherit;align-items:center;gap:8px;font-size:12.5px}
.lg i{width:9px;height:9px;border-radius:3px;flex:0 0 9px}
.lg b{margin-left:auto;font-variant-numeric:tabular-nums}
.lg em{color:var(--muted);font-style:normal;min-width:76px;text-align:right}
.tw{overflow-x:auto}
table.mt{width:100%;border-collapse:collapse;font-size:12.5px;min-width:1040px}
table.mt th,table.mt td{padding:7px 6px;border-bottom:1px solid #f0f2f4;white-space:nowrap}
table.mt th.rowh{position:sticky;left:0;background:#fff;text-align:left;font-weight:600;z-index:1}
table.mt thead th{background:#fafbfc;color:var(--muted);font-weight:600;text-align:right}
table.mt thead th.rowh{text-align:left}
td.num{text-align:right;font-variant-numeric:tabular-nums}
td.num.neg{color:#d93025}
body.embed main{padding:4px 2px 18px}
body.embed table.mt{font-size:11.5px;min-width:0}
body.embed table.mt th,body.embed table.mt td{padding:6px 4px}
body.embed h1{font-size:18px;margin:0 0 8px}
tr.mainrow{cursor:pointer}tr.mainrow:hover th,tr.mainrow:hover td{background:#fafbfc}
tr.sub th,tr.sub td{background:#fbfcfd}tr.sub th{font-weight:400}
.tw{overflow-x:auto}.hidden{display:none}
@media(max-width:900px){.donuts{grid-template-columns:1fr}}

/* 美工规范 v2：与主站统一 */
body{background:radial-gradient(1200px 400px at 50% -120px,#e9f0fb 0%,#f5f6f8 60%) fixed,#f5f6f8!important}
h1{font-size:24px!important;font-weight:750;letter-spacing:.3px}
h3{font-size:17px!important}
.card{border-radius:16px!important;border:1px solid #e8ebf0!important;box-shadow:0 1px 2px rgba(15,23,42,.04),0 8px 24px -18px rgba(15,23,42,.18)}
.tabs button{background:transparent!important;color:#3c4557;border-radius:11px!important;padding:9px 16px!important;font-weight:500}
.tabs button:hover{background:#e7ecf4}
.tabs button.on,.tabs button.active{background:linear-gradient(135deg,#244d8f,#3269B2)!important;color:#fff!important;box-shadow:0 4px 12px rgba(50,105,178,.28)}
.neg{color:#D94B4B!important}.pos{color:#26966A!important}
table.mt thead th{background:#f8fafc!important;color:#5b6577}
tr.mainrow:hover th,tr.mainrow:hover td{background:#f5f9ff!important}
.seg{transition:opacity .15s}.seg:hover{opacity:.85}

/* 美工规范 v3：按各页细化统一 */
body{color:#303A49}
main{max-width:1240px;padding:20px 24px}
h1{font-size:22px!important;font-weight:700;color:#303A49}
h3{font-size:16px!important;font-weight:600;color:#303A49}
.card{padding:20px 24px!important;border-radius:16px!important;border:1px solid #E8EBF0!important;box-shadow:0 1px 2px rgba(15,23,42,.04),0 8px 24px -18px rgba(15,23,42,.16)!important;margin-bottom:16px}
.tabs{gap:8px;margin-bottom:16px}
.tabs button{border-radius:8px!important;font-size:14px;min-height:38px;padding:8px 16px!important}
table.mt{font-size:13px}
table.mt thead th{background:#F0F3F7!important;color:#5b6577;font-size:13px;font-weight:600}
table.mt th,table.mt td{padding:8px 6px;border-bottom:1px solid #EDF0F3}
tr.mainrow:hover th,tr.mainrow:hover td{background:#F3F7FC!important}
tr.sub th,tr.sub td{background:#FAFBFD}
.legend{display:grid;grid-template-columns:1fr;gap:2px;margin-top:10px}
.lg{padding:5px 6px;border-radius:6px;transition:background .12s}
.lg:hover{background:#F3F7FC}
.muted{color:#7B8796;font-size:12.5px}
.blue{color:#3269B2}
body.embed main{padding:4px 2px 18px}
body.embed .card{padding:16px 18px!important}
body.embed h1{font-size:20px!important}
@media(max-width:700px){main{padding:14px 12px}.card{padding:16px!important}}
"""
    js = """
document.addEventListener('mousemove', function(e){
  var dot = e.target.closest ? (e.target.closest('.dot') || e.target.closest('.seg')) : null;
  document.querySelectorAll('.tip').forEach(function(t){
    if(!dot || t.parentElement !== dot.closest('.card')) t.classList.add('hidden');
  });
  if(!dot) return;
  var card = dot.closest('.card'); var tip = card.querySelector('.tip'); if(!tip) return;
  var box = card.getBoundingClientRect();
  tip.innerHTML = '<b>' + dot.dataset.m + '</b><span>' + dot.dataset.v + '</span>';
  tip.style.left = (e.clientX - box.left + 12) + 'px';
  tip.style.top = (e.clientY - box.top - 12) + 'px';
  tip.classList.remove('hidden');
});
function tab(i,b){document.querySelectorAll('.panel').forEach(function(x){x.classList.add('hidden')});
document.querySelectorAll('.panel')[i].classList.remove('hidden');
document.querySelectorAll('.tabs button').forEach(function(x){x.classList.remove('on')});b.classList.add('on')}
function toggleSub(tr){
  var d = parseInt(tr.dataset.depth || '0', 10);
  var open = tr.querySelector('.tw2') && tr.querySelector('.tw2').textContent === '▾';
  var el = tr.nextElementSibling;
  while(el && el.classList.contains('sub') && parseInt(el.dataset.depth||'0',10) > d){
    el.classList.toggle('hidden', open); el = el.nextElementSibling;
  }
  var tw = tr.querySelector('.tw2'); if(tw) tw.textContent = open ? '▸' : '▾';
}
function toggle(tr){
  var open = tr.querySelector('.tw').textContent === '▾';
  var el = tr.nextElementSibling;
  while(el && el.classList.contains('sub')){
    if (open) { el.classList.add('hidden'); }
    else if ((el.dataset.depth || '0') === '0') { el.classList.remove('hidden'); }
    el = el.nextElementSibling;
  }
  tr.querySelector('.tw').textContent = open ? '▸' : '▾';
}
"""
    years = [r["y"] for r in c.execute("SELECT DISTINCT substr(txn_date,1,4) y FROM vouchers WHERE ledger_id=? ORDER BY y", (ledger_id,))]
    if YEAR not in years:
        years.append(YEAR)
    opts = "".join('<option value="%s"%s>%s</option>' % (y, " selected" if str(y) == YEAR else "", y) for y in years)
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>家庭账本 · 报表</title><style>' + css + '</style>' + _dark_style() + '</head><body' + (' class="embed"' if embed else '') + '><main>'
        + ('' if embed else _backbar()) +
        '<h1>报表 · ' + YEAR + ' 年</h1>'
        '<form method=get style="margin-bottom:14px;display:flex;align-items:center;gap:8px">' + ('<input type=hidden name=embed value=1>' if embed else '') + '<label style="font-size:13px;color:#7B8796;margin:0">年份 </label>'
        '<select name=year onchange="this.form.submit()" style="height:38px;padding:6px 10px;border:1px solid #E2E6EC;border-radius:8px;font-size:14px;color:#303A49;background:#fff">'
        + opts + '</select></form>' + body +
        '<script>' + js + '</script></main></body></html>'
    )


DARK_CSS = """
/* 深色模式与移动端适配 */
@media (prefers-color-scheme: dark){
  :root{color-scheme:dark;--bg:#0d1117;--card:#161b22;--line:#2a3038;--ink:#e6edf3;--muted:#8b949e}
  html,body{background:#0d1117!important;color:#e6edf3!important}
  body{background:radial-gradient(1200px 400px at 50% -120px,#16243a 0%,#0d1117 62%) fixed,#0d1117!important}
  main{color:#d6dee8}
  h1,h3{color:#e6edf3!important}
  .card{background:#161b22!important;border-color:#2a3038!important;box-shadow:0 1px 2px rgba(0,0,0,.25),0 8px 24px -18px rgba(0,0,0,.6)!important}
  .muted{color:#8b949e!important}
  .tabs button{background:#222b36!important;color:#aab6c6!important}
  .tabs button:hover{background:#2b3644!important}
  .tabs button.on,.tabs button.active{background:linear-gradient(135deg,#244d8f,#3269B2)!important;color:#fff!important}
  table.mt thead th,table thead th{background:#1b2431!important;color:#9aa7b8!important;border-bottom-color:#2a3038!important}
  table.mt th,table.mt td,th,td{border-bottom-color:#2a3038!important}
  td,th{color:#d6dee8}
  table.mt th.rowh,table.mt thead th.rowh{background:#161b22!important}
  tr.sub th,tr.sub td{background:#171e27!important}
  tr.mainrow:hover th,tr.mainrow:hover td{background:#1b2431!important}
  tr.grp td{background:#1b2431!important}
  tr.sum td{background:#1a2b40!important;color:#e6edf3!important}
  td.neg{color:#f07373!important}
  .blue{color:#8db7ee!important}
  form label,.muted{color:#8b949e!important}
  select,input{background:#121820!important;color:#e6edf3!important;border-color:#2a3038!important}
  button{background:linear-gradient(135deg,#244d8f,#3269B2)!important;color:#fff!important}
  .donut .center small{color:#8b949e!important}
  .legend .lg em,.donuts .lg em{color:#8b949e!important}
  .legend .lg b,.donuts .lg b{color:#e6edf3!important}
  .card svg text{fill:#8b949e!important}
  .card svg line{stroke:#2a3038!important}
  .card svg circle[stroke="#f1f3f5"]{stroke:#2a3038!important}
  .tip{background:#0d1117!important;border:1px solid #2a3038}
  .lg:hover{background:#1b2431!important}
}
@media (max-width:800px){
  main{padding:14px 12px!important}
  .card{padding:16px!important;overflow-x:auto}
  h1{font-size:20px!important}
  .tabs{gap:4px}
  .tabs button{padding:8px 12px!important;font-size:13px!important}
  .donuts{grid-template-columns:1fr!important}
  table.mt{min-width:900px}
  body.embed main{padding:8px 2px 18px}
}
"""

TB_CSS = """
:root{--bg:#f5f6f8;--card:#fff;--line:#e6e8eb;--ink:#1d2129;--muted:#6b7280}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.7 -apple-system,BlinkMacSystemFont,"PingFang SC","Segoe UI",sans-serif}
main{max-width:1240px;margin:0 auto;padding:18px}
h1{font-size:20px;margin:4px 0 12px}h3{font-size:15px;margin:0 0 10px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:16px;margin-bottom:14px}
form{display:flex;gap:10px;align-items:end;flex-wrap:wrap;margin-bottom:12px}
label{font-size:12.5px;color:var(--muted);display:block;margin-bottom:4px}
input{border:1px solid #d5d9df;border-radius:9px;padding:8px 10px;font:inherit}
button{border:0;background:#202124;color:#fff;border-radius:9px;padding:9px 16px;font:inherit;cursor:pointer}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:7px 8px;border-bottom:1px solid #f0f2f4;white-space:nowrap}
th{color:var(--muted);font-weight:600;text-align:left;background:#fafbfc}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums}
td.code{color:#8a9099;font-family:ui-monospace,Menlo,monospace;font-size:12px}
tr.grp td{font-weight:700;background:#fbfcfd}tr.sum td{font-weight:700;background:#fafbfc}
tr.subj-row{cursor:pointer}tr.subj-row td{user-select:none;-webkit-user-select:none}
td.neg{color:#d93025}.muted{color:var(--muted);font-size:12.5px}
.blue{color:#2563eb}
.tw2{display:inline-block;width:12px;color:#9aa3af}
tr.haskids{cursor:pointer}
.tip{position:absolute;background:#1f2937;color:#fff;border-radius:8px;padding:6px 10px;font-size:12.5px;display:flex;gap:8px;pointer-events:none;z-index:5}
.tip.hidden{display:none}.card{position:relative}

/* 美工规范 v2 */
body{background:radial-gradient(1200px 400px at 50% -120px,#e9f0fb 0%,#f5f6f8 60%) fixed,#f5f6f8!important}
h1{font-size:24px!important;font-weight:750}
.card{border-radius:16px!important;border:1px solid #e8ebf0!important;box-shadow:0 1px 2px rgba(15,23,42,.04),0 8px 24px -18px rgba(15,23,42,.18)}
input{border-radius:10px;transition:border-color .15s,box-shadow .15s}
input:focus{outline:none;border-color:#3269B2;box-shadow:0 0 0 3px rgba(50,105,178,.15)}
button{border-radius:10px;font-weight:600;background:linear-gradient(135deg,#2a5aa0,#3269B2);box-shadow:0 3px 10px rgba(50,105,178,.25);padding:9px 18px}
button:hover{filter:brightness(1.06)}
th{background:#f8fafc!important;color:#5b6577;padding:10px 8px}
td{padding:9px 8px}
tr.grp td{background:#f4f7fb}tr.sum td{background:#eef4fc;color:#1d2129}
td.neg{color:#D94B4B!important}

/* 美工规范 v3：科目余额表与账册 */
body{color:#303A49}
main{max-width:1240px;padding:20px 24px}
h1{font-size:22px!important;font-weight:700;color:#303A49;margin:4px 0 14px}
h3{font-size:16px!important;font-weight:600;color:#303A49;margin:0 0 12px}
.card{padding:20px 24px!important;border-radius:16px!important;border:1px solid #E8EBF0!important;box-shadow:0 1px 2px rgba(15,23,42,.04),0 8px 24px -18px rgba(15,23,42,.16)!important;margin-bottom:16px}
form{gap:8px;align-items:flex-end;margin-bottom:14px}
label{font-size:13px;color:#7B8796}
input{height:38px;min-height:38px;border:1px solid #E2E6EC;border-radius:8px;padding:6px 10px;font-size:14px;color:#303A49;background:#fff}
button{height:38px;padding:0 18px;border-radius:8px}
table{font-size:13.5px}
th{background:#F0F3F7!important;color:#5b6577;font-size:13px;font-weight:600;padding:10px 8px;border-bottom:1px solid #E1E7EF}
td{padding:9px 8px;border-bottom:1px solid #EDF0F3}
tbody tr:hover td{background:#F3F7FC}
td.num,th.num{font-variant-numeric:tabular-nums}
td.code{color:#8993A1;font-family:inherit;font-size:12px}
tr.grp td{background:#F0F3F7!important;font-weight:600}
tr.sum td{background:#EAF1FB!important;color:#303A49!important;font-weight:600}
td.neg{color:#D94B4B!important}
.muted{color:#7B8796;font-size:12.5px}
body.embed main{padding:4px 2px 18px}
body.embed .card{padding:16px 18px!important}
body.embed h1{font-size:20px!important}
@media(max-width:700px){main{padding:14px 12px}.card{padding:16px!important}}
"""

def _dark_style():
    return '<style id="report-theme-dark" media="(prefers-color-scheme: dark)">' + DARK_CSS + '</style>'


def build_trial_balance(db_path: str, ledger_id: int, start: str, end: str, embed: bool = False) -> str:
    import datetime as _dt

    def money_like(fen):
        v = (fen or 0) / 100
        return f'<td class="num{" neg" if v < 0 else ""}">{"-" if v < 0 else ""}{abs(v):,.2f}</td>'

    c = sqlite3.connect(db_path)
    c.row_factory = sqlite3.Row
    c.row_factory = sqlite3.Row

    def build(table):
        col = "account_id" if table == "accounts" else "category_id"
        # 收入/费用科目：期初要包含已结账月份的月结/年结结转凭证（结转后余额归零）；
        # 本期发生额仍排除系统结转凭证，只显示业务发生额。
        vf = " AND v.is_system=0" if table == "categories" else ""
        nodes = {}
        for x in c.execute(f"SELECT id,code,name,parent_id,deleted_at FROM {table} WHERE ledger_id=? AND (active=1 OR deleted_at IS NOT NULL) ORDER BY code", (ledger_id,)):
            op = c.execute(
                f"""SELECT COALESCE(SUM(j.signed_fen),0) FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
                    WHERE j.{col}=? AND v.status='posted' AND v.txn_date<?""",
                (x["id"], start),
            ).fetchone()[0]
            a = c.execute(
                f"""SELECT COALESCE(SUM(j.debit_fen),0) d, COALESCE(SUM(j.credit_fen),0) cr, COALESCE(SUM(j.signed_fen),0) s
                    FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
                    WHERE j.{col}=? AND v.status='posted' AND v.txn_date>=? AND v.txn_date<=?{vf}""",
                (x["id"], start, end),
            ).fetchone()
            nodes[x["id"]] = {"id": x["id"], "code": x["code"], "name": x["name"], "parent": x["parent_id"],
                              "opening": op, "debit": a["d"], "credit": a["cr"], "own": op + a["s"],
                              "deleted": x["deleted_at"] is not None}

        def kids(pid):
            return [n for n in nodes.values() if n["parent"] == pid]

        def roll(n):
            o, d, cr, b = n["opening"], n["debit"], n["credit"], n["own"]
            for k in kids(n["id"]):
                ko, kd, kc, kb = roll(k)
                o += ko; d += kd; cr += kc; b += kb
            return o, d, cr, b

        def depth(n):
            d = 0; p = n["parent"]
            while p and p in nodes:
                d += 1; p = nodes[p]["parent"]
            return d

        kids_count = {}
        for n in nodes.values():
            if n["parent"]:
                kids_count[n["parent"]] = kids_count.get(n["parent"], 0) + 1
        out = []
        for n in sorted(nodes.values(), key=lambda x: x["code"]):
            o, d, cr, b = roll(n)
            out.append({"id": n["id"], "code": n["code"], "name": n["name"], "depth": depth(n),
                        "opening": o, "debit": d, "credit": cr, "bal": b,
                        "deleted": n["deleted"], "leaf": kids_count.get(n["id"], 0) == 0})
        return out

    def amt(fen):
        return f"{abs(fen or 0)/100:,.2f}"

    def norm_sign(code):
        # 正常余额方向：资产/费用在借方，负债/净资产/收入在贷方
        return 1 if code[:2] in ("10", "60") else -1

    def signed_cell(code, fen):
        v = (fen or 0) * norm_sign(code)
        return f'<td class="num{" neg" if v < 0 else ""}">{"-" if v < 0 else ""}{amt(v)}</td>'

    def render(items, typ):
        rows = ""
        groups = []
        for x in items:
            if x.get("deleted") and not (x["opening"] or x["debit"] or x["credit"] or x["bal"]):
                continue
            g = x["depth"] == 0
            if g:
                groups.append(x)
            pad = 8 + x["depth"] * 18
            if g:
                attrs = ' class="grp"'
            elif x.get("deleted") or not x.get("leaf"):
                attrs = ''
            else:
                attrs = (f' class="subj-row" data-subject="{typ}:{x["id"]}"'
                         f' data-code="{escape(x["code"])}" title="双击查看科目流水"')
            rows += (f'<tr{attrs}><td class=code>{escape(x["code"])}</td>'
                     f'<td style="padding-left:{pad}px">{escape(x["name"])}</td>'
                     + signed_cell(x["code"], x["opening"])
                     + f'<td class=num>{amt(x["debit"])}</td><td class=num>{amt(x["credit"])}</td>'
                     + signed_cell(x["code"], x["bal"]) + "</tr>")
        # 合计按"正常方向"相加，借方科目正、贷方科目正，合计应等于 0
        tot_open = sum(x["opening"] * norm_sign(x["code"]) for x in groups)
        tot_bal = sum(x["bal"] * norm_sign(x["code"]) for x in groups)
        tot_d = sum(x["debit"] for x in groups)
        tot_c = sum(x["credit"] for x in groups)
        return rows

    accounts = build("accounts")
    cats = build("categories")
    head = "<th>编码</th><th>科目</th><th class=num>期初余额</th><th class=num>借方发生</th><th class=num>贷方发生</th><th class=num>期末余额</th>"

    def _cat_total_row():
        gs = [x for x in cats if x["depth"] == 0]
        o = sum(x["opening"] * norm_sign(x["code"]) for x in gs)
        d = sum(x["debit"] for x in gs)
        cr = sum(x["credit"] for x in gs)
        b = sum(x["bal"] * norm_sign(x["code"]) for x in gs)
        def c(v):
            return f'<td class="num{" neg" if v < 0 else ""}">{"-" if v < 0 else ""}{amt(v)}</td>'
        return f'<tr class="sum"><td></td><td>合计</td>{c(o)}{c(d)}{c(cr)}{c(b)}</tr>'

    def grp_bal(code):
        return next((x["bal"] for x in accounts if x["code"] == code), 0)

    def cat_bal(code):
        return next((x["bal"] for x in cats if x["code"] == code), 0)

    _assets = grp_bal("10")
    _liabs = -grp_bal("20")
    _equity = -grp_bal("30")
    _g50 = next((x for x in cats if x["code"] == "50"), {"debit": 0, "credit": 0, "bal": 0})
    _g60 = next((x for x in cats if x["code"] == "60"), {"debit": 0, "credit": 0, "bal": 0})
    _credit50 = _g50["credit"]
    _debit60 = _g60["debit"]
    _total_income = _credit50 - _g50["debit"]
    _total_expense = _g60["debit"] - _g60["credit"]
    _open_income = -_g50["opening"]
    _open_expense = _g60["opening"]
    _open_net = _open_income - _open_expense
    _sum_debit = _g50["debit"] + _g60["debit"]
    _sum_credit = _g50["credit"] + _g60["credit"]
    _net = _sum_credit - _sum_debit
    # 校验用的未结转损益：包含所有凭证（含月结/年结把损益转入 3002 的部分）
    _profit_fen = -c.execute(
        """SELECT COALESCE(SUM(j.signed_fen),0) FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
           JOIN categories cc ON cc.id=j.category_id
           WHERE cc.ledger_id=? AND cc.kind IN ('income','expense') AND v.status='posted' AND v.txn_date<=?""",
        (ledger_id, end),
    ).fetchone()[0]
    _profit = _profit_fen
    _check = _assets - _liabs - (_equity + _profit)
    _check_html = (
        f'<p class="muted">资产 {_assets/100:,.2f} − 负债 {_liabs/100:,.2f} = '
        f'净资产 {(_assets-_liabs)/100:,.2f}；账面净资产 {_equity/100:,.2f} '
        + (f'+ 未结转损益 {_profit/100:,.2f} ' if _profit else '')
        + f'→ 差额 {_check/100:,.2f}</p>'
    )
    form = (
        f'<form method=get>' + ('<input type=hidden name=embed value=1>' if embed else '') + f'<div><label>开始日期</label><input type=date name=start value="{escape(start)}"></div>'
        f'<div><label>结束日期</label><input type=date name=end value="{escape(end)}"></div>'
        f'<button type=submit>查询</button></form>'
    )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>科目余额表</title><style>{TB_CSS}</style>{_dark_style()}</head><body' + (' class="embed"' if embed else '') + '><main>'
        + ('' if embed else _backbar()) +
        f'<h1>科目余额表</h1><div class="card">{form}'
        f'<p class="muted">期间 {escape(start)} 至 {escape(end)}；资产取借方余额、负债与净资产取贷方余额（出现反方向显示为负数）；双击科目行可查看该科目流水</p>'
        f'{_check_html}</div>'
        f'<div class="card"><h3>账户科目</h3><table><thead><tr>{head}</tr></thead><tbody>{render(accounts, "account")}</tbody></table></div>'
        f'<div class="card"><h3>收入 / 费用科目</h3><table><thead><tr>{head}</tr></thead><tbody>{render(cats, "category")}'
        f'<tr class="sum"><td></td><td>合计（总收入 − 总费用）</td><td class="num{" neg" if _open_net < 0 else ""}">{"-" if _open_net < 0 else ""}{amt(_open_net)}</td>'
        f'<td class="num{"" if _sum_debit >= 0 else " neg"}">{"-" if _sum_debit < 0 else ""}{amt(_sum_debit)}</td>'
        f'<td class="num{"" if _sum_credit >= 0 else " neg"}">{"-" if _sum_credit < 0 else ""}{amt(_sum_credit)}</td>'
        f'<td class="num{" neg" if (_open_net + _sum_credit - _sum_debit) < 0 else ""}">{"-" if (_open_net + _sum_credit - _sum_debit) < 0 else ""}{amt(_open_net + _sum_credit - _sum_debit)}</td></tr>'
        f'</tbody></table></div>'
        '<script>document.addEventListener("dblclick",function(e){'
        'var tr=e.target&&e.target.closest?e.target.closest("tr[data-subject]"):null;if(!tr)return;'
        'var subject=tr.getAttribute("data-subject");'
        'var st=document.querySelector("input[name=start]").value,en=document.querySelector("input[name=end]").value;'
        'if(window.parent&&window.parent!==window){window.parent.postMessage({type:"open-subject-ledger",subject:subject,start:st,end:en},window.location.origin);return;}'
        'window.location.href="/?openSubject="+encodeURIComponent(subject)+"&accStart="+encodeURIComponent(st)+"&accEnd="+encodeURIComponent(en);'
        '});</script></main></body></html>'
    )


def build_ledger(db_path: str, ledger_id: int, account_code: str, year: str) -> str:
    """干干净净的账册：时间、借方发生额、贷方发生额、余额。"""
    import sqlite3 as _sql
    c = _sql.connect(db_path)
    c.row_factory = _sql.Row
    acct = c.execute("SELECT id,code,name FROM accounts WHERE ledger_id=? AND (active=1 OR deleted_at IS NOT NULL) AND code=?", (ledger_id, account_code)).fetchone()
    if not acct:
        return '<!doctype html><meta charset="utf-8"><p>账户不存在</p>'
    rows = c.execute(
        """SELECT v.txn_date, COALESCE(NULLIF(TRIM(j.memo),''), (SELECT GROUP_CONCAT(m, ' / ') FROM (SELECT DISTINCT TRIM(j2.memo) m FROM journal_lines j2 WHERE j2.voucher_id=v.id AND TRIM(COALESCE(j2.memo,''))<>'')), NULLIF(TRIM(v.memo),''), '') memo, j.debit_fen d, j.credit_fen cr, v.id vid
           FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
           WHERE j.account_id=? AND v.status='posted' AND substr(v.txn_date,1,4)=?
           ORDER BY v.txn_date, v.id, j.line_order""",
        (acct["id"], year),
    ).fetchall()

    def money(v):
        v = v or 0
        return f'<td class="num{" neg" if v < 0 else ""}">{"-" if v < 0 else ""}{abs(v)/100:,.2f}</td>'

    body = ""
    bal = 0
    for r in rows:
        bal += (r["d"] or 0) - (r["cr"] or 0)
        body += (f'<tr style="cursor:pointer" ondblclick="openV({r["vid"]})" title="双击修改凭证"><td>' + escape(r["txn_date"]) + '</td><td>' + escape(r["memo"]) + '</td>'
                 + money(r["d"]) + money(r["cr"]) + money(bal) + '</tr>')
    head = "<th>时间</th><th>摘要</th><th class=num>借方发生额</th><th class=num>贷方发生额</th><th class=num>余额</th>"
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>账册 · {escape(acct["name"])}</title><style>{TB_CSS}</style>{_dark_style()}</head><body><main>'
        + _backbar() +
        f'<h1>账册 · {escape(acct["code"])} {escape(acct["name"])}（{escape(year)} 年）</h1>'
        f'<div class="card"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'
        '<div id="mask" style="display:none;position:fixed;inset:0;background:rgba(17,24,39,.38);z-index:50;align-items:center;justify-content:center;padding:16px">'
        '<div style="background:#fff;border-radius:14px;padding:20px;width:430px;max-width:100%;max-height:92vh;overflow:auto">'
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:12px">'
        '<h3 id="mt" style="margin:0;font-size:16px">修改凭证</h3>'
        '<button onclick="hide()" style="border:0;background:#f1f3f5;border-radius:8px;padding:7px 12px;cursor:pointer">关闭</button></div>'
        '<div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">'
        '<label style="font-size:12.5px;color:#6b7280">日期<input id="ed" type="date" style="width:100%;margin-top:4px;padding:8px;border:1px solid #d5d9df;border-radius:8px"></label>'
        '<label style="font-size:12.5px;color:#6b7280">金额（元）<input id="ea" inputmode="decimal" style="width:100%;margin-top:4px;padding:8px;border:1px solid #d5d9df;border-radius:8px"></label>'
        '</div>'
        '<label style="font-size:12.5px;color:#6b7280;display:block;margin-top:10px">摘要<input id="em" style="width:100%;margin-top:4px;padding:8px;border:1px solid #d5d9df;border-radius:8px"></label>'
        '<div id="ml" style="margin-top:10px;font-size:13px;color:#6b7280;line-height:1.6"></div>'
        '<div id="me" style="margin-top:8px;font-size:12.5px;color:#d93025"></div>'
        '<div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px">'
        '<button onclick="hide()" style="border:0;background:#f1f3f5;border-radius:9px;padding:10px 16px;cursor:pointer">取消</button>'
        '<button id="ms" onclick="saveV()" style="border:0;background:#202124;color:#fff;border-radius:9px;padding:10px 18px;cursor:pointer">保存</button>'
        '</div></div></div>'
        '<script>'
        'var CUR=null;'
        'function csrf(){var m=document.cookie.match(/(?:^|; )ledger_csrf=([^;]+)/);return m?decodeURIComponent(m[1]):""}'
        'function hide(){document.getElementById("mask").style.display="none";CUR=null}'
        'function fmt(f){f=Number(f||0);return (f<0?"-":"")+(Math.abs(f)/100).toLocaleString("zh-CN",{minimumFractionDigits:2,maximumFractionDigits:2})}'
        'async function openV(id){'
        'var r=await fetch("/api/vouchers/"+id,{credentials:"same-origin"});var d=await r.json();'
        'if(!r.ok){alert(d.detail||"读取失败");return}'
        'var v=d.voucher;CUR=v;'
        'var ro=!!v.is_system||v.kind==="opening"||v.kind==="monthly_close"||v.kind==="yearly_close";'
        'document.getElementById("mt").textContent=(ro?"查看凭证 #":"修改凭证 #")+id;'
        'document.getElementById("ed").value=(v.txn_date||"").slice(0,10);'
        'document.getElementById("ea").value=((v.amount_fen||0)/100).toFixed(2);'
        'document.getElementById("em").value=v.memo||"";'
        'document.getElementById("ml").innerHTML=(d.lines||[]).map(function(l){return (l.account_code_snapshot||l.category_code_snapshot||"")+" "+(l.account_name_snapshot||l.category_name_snapshot||"")+"　"+fmt(l.amount_fen)}).join("<br>");'
        'document.getElementById("me").textContent=ro?"系统凭证（期初/结转），不可修改。":"";'
        '["ed","ea","em"].forEach(function(k){document.getElementById(k).disabled=ro});'
        'document.getElementById("ms").style.display=ro?"none":"";'
        'document.getElementById("mask").style.display="flex";'
        '}'
        'async function saveV(){'
        'var v=CUR;if(!v)return;'
        'var date=document.getElementById("ed").value;'
        'var amt=Math.round(Number(String(document.getElementById("ea").value).replace(/,/g,""))*100);'
        'if(!date||!amt){document.getElementById("me").textContent="请填写日期和金额";return}'
        'var body={txn_date:date,period_month:date.slice(0,7),kind:v.kind,amount_fen:amt,account_id:v.account_id,category_id:v.category_id,to_account_id:v.to_account_id,memo:document.getElementById("em").value,revision:v.revision};'
        'var r=await fetch("/api/vouchers/"+v.id,{method:"PUT",credentials:"same-origin",headers:{"Content-Type":"application/json","X-CSRF-Token":csrf()},body:JSON.stringify(body)});'
        'var d=await r.json().catch(function(){return {}});'
        'if(!r.ok){document.getElementById("me").textContent=d.detail||"保存失败";return}'
        'location.reload();'
        '}'
        '</script>'
        '</main></body></html>'
    )


COMP_CSS = """
.donuts .card{position:relative}
.donuts{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:16px;align-items:start}
.donuts .hd{display:flex;justify-content:space-between;align-items:center;margin-bottom:4px}
.donuts h3{margin:0;font-size:15px}
.donut{position:relative;display:flex;justify-content:center;padding:2px 0 10px}
.donut .center{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center;pointer-events:none}
.donut .center small{color:#6b7280;font-size:11px}
.donut .center b{font-size:15px}
.donuts .legend{display:flex;flex-direction:column;gap:0}
.donuts .lg{display:grid!important;grid-template-columns:9px minmax(0,1fr) 46px 92px;align-items:center;column-gap:10px;
  border:0!important;background:transparent!important;border-radius:0!important;padding:4px 0!important;
  min-height:0!important;height:auto;box-shadow:none!important;text-decoration:none;color:inherit;font-size:12.5px;line-height:1.45}
.donuts .lg i{width:9px;height:9px;border-radius:50%;display:inline-block}
.donuts .lg span{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.donuts .lg b{font-weight:600;text-align:right;font-variant-numeric:tabular-nums}
.donuts .lg em{font-style:normal;color:#6b7280;text-align:right;font-variant-numeric:tabular-nums}
.donuts .tip{position:absolute;background:#1f2937;color:#fff;border-radius:8px;padding:6px 10px;font-size:12.5px;pointer-events:none;z-index:5}
.donuts .tip.hidden{display:none}
"""


def build_composition(db_path: str, ledger_id: int, year: str | None = None) -> str:
    """报表「构成」的两个环形图，供首页复用。"""
    import sqlite3 as _sql
    year = year or str(__import__("datetime").date.today().year)
    c = _sql.connect(db_path)
    c.row_factory = _sql.Row
    assets = [dict(r) for r in c.execute(
        """SELECT a.code, a.name, COALESCE(SUM(j.signed_fen),0) b
           FROM accounts a LEFT JOIN journal_lines j ON j.account_id=a.id
           WHERE a.ledger_id=? AND (a.active=1 OR a.deleted_at IS NOT NULL) AND a.kind='asset' AND a.code<>'10'
           GROUP BY a.id HAVING b<>0 ORDER BY a.code""", (ledger_id,))]
    liabs = [dict(r) for r in c.execute(
        """SELECT a.code, a.name, -COALESCE(SUM(j.signed_fen),0) b
           FROM accounts a LEFT JOIN journal_lines j ON j.account_id=a.id
           WHERE a.ledger_id=? AND (a.active=1 OR a.deleted_at IS NOT NULL) AND a.kind='liability' AND a.code<>'20'
           GROUP BY a.id HAVING b<>0 ORDER BY a.code""", (ledger_id,))]
    c.close()
    return ("<style>" + COMP_CSS + "</style><div class=\"donuts\">"
            + _donut(assets, "资产构成", "资产", year, "/reports?")
            + _donut(liabs, "负债构成", "负债", year, "/reports?")
            + "</div>")


def _backbar():
    """独立报表页的返回导航。"""
    link = 'text-decoration:none;border-radius:10px;padding:9px 14px;font-size:14px;display:inline-block'
    return ('<div style="display:flex;gap:8px;flex-wrap:wrap;margin-bottom:14px">'
            f'<a href="/" style="{link};background:#202124;color:#fff">← 返回账本</a>'
            f'<a href="/reports" style="{link};background:#eef0f3;color:#202124">报表</a>'
            f'<a href="/trial-balance" style="{link};background:#eef0f3;color:#202124">科目余额表</a>'
            f'<a href="/ledger" style="{link};background:#eef0f3;color:#202124">账册</a>'
            '</div>')
