#!/usr/bin/env python3
"""Import MoneyWiz Report.csv into a Family Ledger database.

Supports account-section exports (an account title row followed by a column header
and transactions), Y/D/M dates (YYYY/DD/MM), and per-account running-balance checks.
The source CSV and destination database are never overwritten by a dry run.
"""
from __future__ import annotations
import argparse, csv, json, re, sys, hashlib
from pathlib import Path
from datetime import datetime, date
from decimal import Decimal, ROUND_HALF_UP

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
import app.main as app

ALIASES={
 'date':['date','transaction date','日期','交易日期','时间'],
 'amount':['amount','value','金额','交易金额','支出/收入'],
 'balance':['balance','running balance','余额','账户余额','结余'],
 'memo':['payee','description','memo','note','摘要','备注','商户'],
 'category':['category','分类','类别'],
 'account':['account','account name','账户','账户名称'],
 'type':['type','transaction type','类型','交易类型'],
 'to_account':['to account','transfer account','destination account','转入账户','目标账户','转账'],
 'currency':['currency','币种']}

def norm(x): return re.sub(r'\s+',' ',str(x or '').strip().lower().replace('\ufeff',''))
def pick(headers,key):
    hs={norm(h):h for h in headers}
    for a in ALIASES[key]:
        if norm(a) in hs:return hs[norm(a)]
    for h in headers:
        n=norm(h)
        if any(norm(a) in n for a in ALIASES[key]):return h
    return None

def parse_date(v):
    s=str(v or '').strip()
    for fmt in ('%Y/%d/%m','%Y-%d-%m','%Y.%d.%m','%Y/%m/%d','%Y-%m-%d','%Y.%m.%d','%d/%m/%Y','%m/%d/%Y','%d-%m-%Y','%Y%m%d'):
        try:return datetime.strptime(s,fmt).date()
        except ValueError:pass
    raise ValueError(f'无法识别日期（支持 年/日/月）：{s}')

def fen(v):
    s=str(v or '').strip().replace(',','').replace('¥','').replace('$','').replace('￥','')
    if not s:return None
    neg=s.startswith('(') and s.endswith(')')
    if neg:s=s[1:-1]
    d=Decimal(s).quantize(Decimal('0.01'),rounding=ROUND_HALF_UP)
    n=int(d*100)
    return -n if neg else n

def read_sections(path):
    raw=path.read_text(encoding='utf-8-sig',errors='replace')
    try: dialect=csv.Sniffer().sniff(raw[:8192],delimiters=',;\t')
    except csv.Error: dialect=csv.excel
    rows=list(csv.reader(raw.splitlines(),dialect))
    sections=[]; account=''; headers=None; current=[]
    def flush():
        nonlocal current
        if headers and current: sections.append((account,headers,current)); current=[]
    for row in rows:
        cells=[x.strip() for x in row]
        nonempty=[x for x in cells if x]
        if not nonempty: continue
        normalized=[norm(x) for x in cells]
        date_col=any(any(norm(a)==x or norm(a) in x for a in ALIASES['date']) for x in normalized)
        amount_col=any(any(norm(a)==x or norm(a) in x for a in ALIASES['amount']) for x in normalized)
        if date_col and amount_col:
            flush(); headers=cells; continue
        if headers:
            # 账户标题行：命名 + 当前余额，且账户/日期为空（MoneyWiz 分段导出）
            def _num(x):
                try:
                    fen(x); return True
                except Exception:
                    return False
            if (len(cells) > 2 and cells[0].strip() and _num(cells[1]) and not cells[2].strip()
                    and (len(cells) < 7 or not cells[6].strip())):
                flush(); account=cells[0].strip(); continue
            if len(nonempty)==1 and not any(x in normalized[0] for x in ('total','report','generated')):
                flush(); account=nonempty[0]; headers=None; continue
            padded=(cells+['']*len(headers))[:len(headers)]
            current.append(dict(zip(headers,padded)))
        elif len(nonempty)==1:
            account=nonempty[0]
    flush()
    if not sections: raise ValueError('CSV 中未找到包含日期和金额列的账户分段表头')
    return sections

CARD_NAMES={'示例信用卡','示例信用卡2','示例信用卡3','信用卡'}

def classify_kind(raw_category, typ, raw_amount):
    """判断 MoneyWiz 流水是收入还是支出。类目任一层级含「收入」都算收入，不能只看第一段。"""
    if raw_category:
        parts=[p.strip() for p in re.split(r'►|▶',raw_category) if p.strip()]
        top=parts[0] if parts else ''
        alltext=' '.join(parts)
        if '收入' in alltext: return 'income'
        if '支出' in alltext: return 'expense'
        if top in ('职业收入','投资','医药费报销'): return 'income'
    if 'income' in typ or '收入' in typ: return 'income'
    if 'expense' in typ or '支出' in typ: return 'expense'
    return 'income' if raw_amount>0 else 'expense'

def _leaf(c, lid, row):
    """如果账户有下级（不能直接记账），自动落到最底层：优先人民币，其次 99 其他，再否则第一个下级。"""
    if not row: return None
    kids=c.execute('SELECT * FROM accounts WHERE ledger_id=? AND parent_id=? AND deleted_at IS NULL ORDER BY code',(lid,row['id'])).fetchall()
    if not kids: return row
    for k in kids:
        if k['name']=='人民币': return _leaf(c,lid,k)
    for k in kids:
        if str(k['code']).endswith('99'): return _leaf(c,lid,k)
    return _leaf(c,lid,kids[0])


def account_for(c, lid, name):
    """按名字找账户；找不到就挂到固定父级下自动创建（银行/信用卡/应付）。返回最底层账户。"""
    row=c.execute('SELECT * FROM accounts WHERE ledger_id=? AND name=? AND deleted_at IS NULL ORDER BY length(code) DESC LIMIT 1',(lid,name)).fetchone()
    if row: return _leaf(c,lid,row)
    if name=='现金': return _leaf(c,lid,c.execute('SELECT * FROM accounts WHERE ledger_id=? AND code=?',(lid,'1001')).fetchone())
    elif name in ('其他应付','应付账款'): return _leaf(c,lid,c.execute('SELECT * FROM accounts WHERE ledger_id=? AND code=?',(lid,'2002')).fetchone())
    elif name in CARD_NAMES: parent_code='2001'
    else: parent_code='1002'
    parent=c.execute('SELECT * FROM accounts WHERE ledger_id=? AND code=?',(lid,parent_code)).fetchone()
    if not parent: return None
    code=app.next_code(c,'accounts',lid,parent['id'],parent_code,name)
    c.execute('INSERT INTO accounts(ledger_id,code,parent_id,name,kind,is_system,active,created_at) VALUES(?,?,?,?,?,0,1,?)',
              (lid,code,parent['id'],name,parent['kind'],app.now()))
    return c.execute('SELECT * FROM accounts WHERE ledger_id=? AND code=?',(lid,code)).fetchone()


def category_for(c, lid, kind, raw_name):
    """把 '父 ► 子' 拆成层级，返回最末级分类。"""
    root_code='50' if kind=='income' else '60'
    root=c.execute('SELECT * FROM categories WHERE ledger_id=? AND code=?',(lid,root_code)).fetchone()
    if not root: return None
    parts=[p.strip() for p in re.split(r'►|▶',raw_name or '') if p.strip()] or ['其他未分类']
    parent=root
    for part in parts:
        row=c.execute('SELECT * FROM categories WHERE ledger_id=? AND parent_id=? AND name=? AND kind=?',
                      (lid,parent['id'],part,kind)).fetchone()
        if row: parent=row; continue
        try:
            code=app.next_code(c,'categories',lid,parent['id'],parent['code'],part)
        except Exception:
            # 99 已被同级其他"其他/未分类"占用：挂到该 99 节点下面
            node=c.execute("SELECT * FROM categories WHERE ledger_id=? AND parent_id=? AND code=?",
                           (lid,parent['id'],parent['code']+'99')).fetchone()
            if not node: raise
            sub=c.execute('SELECT * FROM categories WHERE ledger_id=? AND parent_id=? AND name=? AND kind=?',
                          (lid,node['id'],part,kind)).fetchone()
            if sub: parent=sub; continue
            code=app.next_code(c,'categories',lid,node['id'],node['code'],part)
            parent=node
        cid=c.execute('INSERT INTO categories(ledger_id,code,parent_id,name,kind,is_system,active,created_at) VALUES(?,?,?,?,?,0,1,?)',
                      (lid,code,parent['id'],part,kind,app.now())).lastrowid
        parent=c.execute('SELECT * FROM categories WHERE id=?',(cid,)).fetchone()
    return parent



def read_account_titles(path):
    """返回 {账户名: 当前余额分}，来自 MoneyWiz 的账户标题行。"""
    raw=path.read_text(encoding='utf-8-sig',errors='replace')
    try: dialect=csv.Sniffer().sniff(raw[:8192],delimiters=',;\t')
    except csv.Error: dialect=csv.excel
    titles={}
    for row in csv.reader(raw.splitlines(),dialect):
        cells=[x.strip() for x in row]
        if len(cells)>2 and cells[0] and cells[1] and not cells[2]:
            try: titles[cells[0]]=fen(cells[1])
            except Exception: pass
    return titles


def main():
    apx=argparse.ArgumentParser(description=__doc__)
    apx.add_argument('--csv',required=True); apx.add_argument('--db',required=True); apx.add_argument('--ledger-id',type=int,required=True)
    apx.add_argument('--report',help='对账报告 JSON 路径；默认 <CSV>.reconciliation.json')
    apx.add_argument('--dry-run',action='store_true'); apx.add_argument('--allow-balance-mismatch',action='store_true')
    args=apx.parse_args(); src=Path(args.csv).resolve(); db=Path(args.db).resolve()
    if not src.is_file() or not db.is_file(): raise SystemExit('CSV 或数据库文件不存在')
    source_hash=hashlib.sha256(src.read_bytes()).hexdigest(); sections=read_sections(src); summary={'source':str(src),'ledger_id':args.ledger_id,'date_format':'优先 YYYY/DD/MM（年/日/月）','accounts':[],'imported':0,'errors':[]}; opening_lines=[]; opening_date=None; opening_total=0; transfer_seen=set()
    rolled_back=False
    with app.db(db) as c:
        import_key='moneywiz_import_'+source_hash
        if c.execute('SELECT 1 FROM app_settings WHERE ledger_id=? AND key=?',(args.ledger_id,import_key)).fetchone(): raise SystemExit('该 CSV 文件 SHA-256 已导入，拒绝重复导入')
        c.execute('SAVEPOINT moneywiz_import')
        if not c.execute('SELECT 1 FROM ledgers WHERE id=?',(args.ledger_id,)).fetchone(): raise SystemExit('账本 ID 不存在')
        for section_account,headers,records in sections:
            col={k:pick(headers,k) for k in ALIASES}
            if not col['date'] or not col['amount'] or not col['balance']:
                summary['errors'].append({'account':section_account,'error':'必须包含日期、金额和余额（running balance）列'}); continue
            acct_name=section_account or (records[0].get(col['account'],'') if col['account'] else '')
            acct=account_for(c,args.ledger_id,acct_name)
            if not acct:
                summary['errors'].append({'account':acct_name,'error':'账户无法匹配或自动创建'}); continue
            tx=[]
            for i,r in enumerate(records,1):
                if not str(r.get(col['date']) or '').strip(): continue
                try:
                    dt=parse_date(r.get(col['date'])); amount=fen(r.get(col['amount'])); bal=fen(r.get(col['balance']))
                    if amount is None or amount==0: continue
                    tx.append({'date':dt,'raw_amount':amount,'balance':bal,'memo':(r.get(col['memo']) or '').strip() if col['memo'] else '', 'category':(r.get(col['category']) or '').strip() if col['category'] else '', 'type':(r.get(col['type']) or '').strip() if col['type'] else '', 'to_account':(r.get(col['to_account']) or '').strip() if col['to_account'] else '', 'row':i})
                except Exception as e: summary['errors'].append({'account':acct_name,'row':i,'error':str(e)})
            # MoneyWiz 导出按时间倒序（最新在前），余额是"这笔之后"的余额：
            # 因此 prev.balance - prev.amount 应等于下一行（更早一笔）的余额。
            balance_checks=[]
            for prev,nxt in zip(tx,tx[1:]):
                if prev['balance'] is not None and nxt['balance'] is not None:
                    expect=nxt['balance']
                    actual=prev['balance']-prev['raw_amount']
                    if actual!=expect:
                        balance_checks.append({'date':nxt['date'].isoformat(),'expected_delta_fen':nxt['raw_amount'],'actual_delta_fen':prev['balance']-expect,'difference_fen':actual-expect})
            opening=0
            if tx and tx[-1]['balance'] is not None: opening=tx[-1]['balance']-tx[-1]['raw_amount']
            summary['accounts'].append({'account':acct_name,'account_code':acct['code'],'rows':len(tx),'opening_balance_fen':opening,'running_balance_checks':max(0,len(tx)-1),'mismatch_count':len(balance_checks),'mismatches':balance_checks,'ending_balance_fen':tx[0]['balance'] if tx else None})
            if balance_checks and not args.allow_balance_mismatch: continue
            if args.dry_run: continue
            # Opening balances are aggregated into one balanced opening voucher after all account sections are parsed.
            if opening:
                opening_lines.append((acct,opening)); opening_total+=abs(opening); _d=min(x['date'] for x in tx); opening_date=min(opening_date,_d) if opening_date else _d
            for row in tx:
                typ=row['type'].lower();
                transfer_source=acct; transfer_target=None
                if (col['to_account'] and row['to_account']) or 'transfer' in typ or '转账' in typ:
                    target_name=row['to_account']
                    target=account_for(c,args.ledger_id,target_name) if target_name else None
                    if not target or target['id']==acct['id']:
                        summary['errors'].append({'account':acct_name,'date':row['date'].isoformat(),'error':'转账行缺少有效的转入/转出账户'}); continue
                    kind='transfer'
                    incoming=(row['raw_amount']>0)
                    if incoming: transfer_source,transfer_target=target,acct
                    else: transfer_source,transfer_target=acct,target
                    transfer_key=(row['date'].isoformat(),min(transfer_source['id'],transfer_target['id']),max(transfer_source['id'],transfer_target['id']),abs(row['raw_amount']))
                    if transfer_key in transfer_seen: continue
                    transfer_seen.add(transfer_key)
                else:
                    kind=classify_kind(row['category'], typ, row['raw_amount'])
                if kind=='income' and acct['code'][:4] not in ('1001','1002'):
                    # 报销等非资金账户上的"收入"：按费用冲减（负数费用），不进收入
                    kind='expense'
                amount=abs(row['raw_amount'])
                cid=None
                if kind in ('income','expense'):
                    cat=category_for(c,args.ledger_id,kind,row['category'])
                    cid=cat['id'] if cat else None
                payload=type('VoucherPayload',(),{'amount_fen':(amount if kind=='transfer' else (row['raw_amount'] if kind=='income' else -row['raw_amount'])),'kind':kind,'account_id':transfer_source['id'] if kind=='transfer' else acct['id'],'category_id':cid,'to_account_id':transfer_target['id'] if kind=='transfer' else None,'txn_date':row['date'],'period_month':row['date'].strftime('%Y-%m'),'memo':row['memo'] or 'MoneyWiz导入'})()
                try: app.build_user_voucher(c,args.ledger_id,payload)
                except Exception as e:
                    summary['errors'].append({'account':acct_name,'date':row['date'].isoformat(),'category':row['category'],'kind':kind,'amount':row['raw_amount'],'error':str(e)}); continue
                summary['imported']+=1
        titles=read_account_titles(src)
        seen={a for a,_ in opening_lines}
        for a in summary['accounts']: seen.add(a['account'])
        for name,bal in titles.items():
            if name in seen or not bal: continue
            acct=account_for(c,args.ledger_id,name)
            if acct: opening_lines.append((acct,bal))
        if not args.dry_run and opening_lines:
            eq=c.execute("SELECT id FROM accounts WHERE ledger_id=? AND code='3001'",(args.ledger_id,)).fetchone()['id']
            from datetime import timedelta as _td
            vid=app.new_voucher(c,args.ledger_id,'opening',(opening_date-_td(days=1)).isoformat(),opening_total,'MoneyWiz账户期初余额汇总',is_system=True)
            for acct,opening in opening_lines:
                # 直接按带符号余额写：账户 signed=opening，期初净资产 signed=-opening
                app.add_line(c,args.ledger_id,vid,account_id=acct['id'],
                             debit=opening if opening>0 else 0, credit=-opening if opening<0 else 0)
                app.add_line(c,args.ledger_id,vid,account_id=eq,
                             debit=-opening if opening<0 else 0, credit=opening if opening>0 else 0)
            app.post_lines(c,args.ledger_id,vid)
        failed=bool(summary['errors'] or (any(x['mismatch_count'] for x in summary['accounts']) and not args.allow_balance_mismatch))
        if failed:
            c.execute('ROLLBACK TO moneywiz_import'); c.execute('RELEASE moneywiz_import'); rolled_back=True
        else:
            if not args.dry_run: c.execute('INSERT INTO app_settings(ledger_id,key,value,updated_at) VALUES(?,?,?,?)',(args.ledger_id,import_key,app.now(),app.now()))
            c.execute('RELEASE moneywiz_import')
    if rolled_back: summary['imported']=0
    report=Path(args.report).resolve() if args.report else Path(str(src)+'.reconciliation.json')
    summary['result']='DRY_RUN_OK' if args.dry_run else ('RECONCILIATION_FAILED_NO_DATA_IMPORTED' if rolled_back else ('IMPORTED_WITH_MISMATCHES' if summary['errors'] or any(x['mismatch_count'] for x in summary['accounts']) else 'IMPORT_OK'))
    summary['source_sha256']=source_hash; report.write_text(json.dumps(summary,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({'result':summary['result'],'imported':summary['imported'],'report':str(report),'accounts':summary['accounts'],'errors':summary['errors']},ensure_ascii=False,indent=2))
    if summary['errors'] or (any(x['mismatch_count'] for x in summary['accounts']) and not args.allow_balance_mismatch): raise SystemExit(2)
if __name__=='__main__': main()
