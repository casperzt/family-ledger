from __future__ import annotations
import os, sqlite3, secrets, hashlib, hmac, json, zipfile, io, time, shutil
from contextlib import contextmanager, closing, asynccontextmanager
from datetime import datetime, date, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Optional, List
from fastapi import FastAPI, Depends, HTTPException, Request, Response, Header
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from app.reports_page import build_page as _build_reports_page, build_trial_balance as _build_tb, build_ledger as _build_ledger, build_composition as _build_composition

os.umask(0o077)
DB_PATH=Path(os.getenv('LEDGER_DB','/data/family-ledger.db'))
BACKUP_DIR=Path(os.getenv('LEDGER_BACKUP_DIR','/backups'))
BACKUP_SENTINEL=Path(os.getenv('LEDGER_BACKUP_SENTINEL','/backups/.family-ledger-backup-volume'))
COOKIE_SECURE=os.getenv('LEDGER_COOKIE_SECURE','false').lower()=='true'
SESSION_DAYS=int(os.getenv('LEDGER_SESSION_DAYS','30'))

SCHEMA='''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL, password_hash TEXT NOT NULL, created_at TEXT NOT NULL, is_active INTEGER NOT NULL DEFAULT 1);
CREATE TABLE IF NOT EXISTS ledgers(id INTEGER PRIMARY KEY, name TEXT NOT NULL, owner_user_id INTEGER NOT NULL REFERENCES users(id), created_at TEXT NOT NULL, is_archived INTEGER NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS client_sessions(id INTEGER PRIMARY KEY, token_hash TEXT NOT NULL UNIQUE, user_id INTEGER NOT NULL REFERENCES users(id), ledger_id INTEGER NOT NULL REFERENCES ledgers(id), created_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, expires_at TEXT NOT NULL, revoked_at TEXT);
CREATE TABLE IF NOT EXISTS accounts(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), code TEXT NOT NULL, parent_id INTEGER REFERENCES accounts(id), name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('asset','liability','equity')), is_system INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, archived_at TEXT, deleted_at TEXT, created_at TEXT NOT NULL, UNIQUE(ledger_id,code));
CREATE UNIQUE INDEX IF NOT EXISTS ux_accounts_parent_code ON accounts(ledger_id,parent_id,substr(code,-2));
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), code TEXT NOT NULL, parent_id INTEGER REFERENCES categories(id), name TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('income','expense')), is_system INTEGER NOT NULL DEFAULT 0, active INTEGER NOT NULL DEFAULT 1, archived_at TEXT, deleted_at TEXT, created_at TEXT NOT NULL, UNIQUE(ledger_id,code));
CREATE UNIQUE INDEX IF NOT EXISTS ux_categories_parent_code ON categories(ledger_id,parent_id,substr(code,-2));
CREATE TABLE IF NOT EXISTS vouchers(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), txn_date TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('expense','income','transfer','adjust_balance','monthly_close','yearly_close','opening')), amount_fen INTEGER NOT NULL, memo TEXT, account_id INTEGER REFERENCES accounts(id), category_id INTEGER REFERENCES categories(id), to_account_id INTEGER REFERENCES accounts(id), target_balance_fen INTEGER, status TEXT NOT NULL CHECK(status IN ('draft','posted','reversed')), created_at TEXT NOT NULL, updated_at TEXT NOT NULL, posted_at TEXT, unposted_at TEXT, revision INTEGER NOT NULL DEFAULT 1, source_month TEXT, is_system INTEGER NOT NULL DEFAULT 0, vno INTEGER);
CREATE INDEX IF NOT EXISTS idx_vouchers_ledger_date ON vouchers(ledger_id,txn_date DESC,id DESC);
CREATE TABLE IF NOT EXISTS journal_lines(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), voucher_id INTEGER NOT NULL REFERENCES vouchers(id), account_id INTEGER REFERENCES accounts(id), category_id INTEGER REFERENCES categories(id), account_name_snapshot TEXT, category_name_snapshot TEXT, account_code_snapshot TEXT, category_code_snapshot TEXT, line_order INTEGER NOT NULL, memo TEXT NOT NULL DEFAULT '', signed_fen INTEGER NOT NULL DEFAULT 0, debit_fen INTEGER NOT NULL DEFAULT 0 CHECK(debit_fen>=0), credit_fen INTEGER NOT NULL DEFAULT 0 CHECK(credit_fen>=0), CHECK((debit_fen>0 AND credit_fen=0) OR (credit_fen>0 AND debit_fen=0)), CHECK((account_id IS NOT NULL AND category_id IS NULL) OR (account_id IS NULL AND category_id IS NOT NULL)));
CREATE INDEX IF NOT EXISTS idx_lines_voucher ON journal_lines(ledger_id,voucher_id,line_order);
CREATE INDEX IF NOT EXISTS idx_lines_account ON journal_lines(ledger_id,account_id);
CREATE TABLE IF NOT EXISTS common_memos(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), memo TEXT NOT NULL, use_count INTEGER NOT NULL DEFAULT 0, last_used TEXT NOT NULL, UNIQUE(ledger_id,memo));
CREATE TABLE IF NOT EXISTS audit_logs(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), voucher_id INTEGER, entity_type TEXT NOT NULL, entity_id TEXT NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL, reason TEXT, before_snapshot TEXT, after_snapshot TEXT);
CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit_logs BEGIN SELECT RAISE(ABORT,'audit_logs is append-only'); END;
CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit_logs BEGIN SELECT RAISE(ABORT,'audit_logs is append-only'); END;
CREATE TABLE IF NOT EXISTS idempotency_keys(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), key TEXT NOT NULL, payload_hash TEXT NOT NULL, response_json TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(ledger_id,key));
CREATE TABLE IF NOT EXISTS closings(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), month TEXT NOT NULL, voucher_id INTEGER REFERENCES vouchers(id), closed_at TEXT NOT NULL, needs_recalc INTEGER NOT NULL DEFAULT 0, UNIQUE(ledger_id,month));
CREATE TABLE IF NOT EXISTS yearly_closings(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), year INTEGER NOT NULL, voucher_id INTEGER REFERENCES vouchers(id), closed_at TEXT NOT NULL, UNIQUE(ledger_id,year));
CREATE TABLE IF NOT EXISTS year_snapshots(id INTEGER PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), year INTEGER NOT NULL, snapshot_json TEXT NOT NULL, sha256 TEXT NOT NULL, created_at TEXT NOT NULL, UNIQUE(ledger_id,year));
CREATE TABLE IF NOT EXISTS restore_previews(id TEXT PRIMARY KEY, ledger_id INTEGER NOT NULL REFERENCES ledgers(id), backup_file TEXT NOT NULL, sha256 TEXT NOT NULL, ledger_fingerprint TEXT NOT NULL, expires_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS app_settings(ledger_id INTEGER NOT NULL REFERENCES ledgers(id), key TEXT NOT NULL, value TEXT NOT NULL, updated_at TEXT NOT NULL, PRIMARY KEY(ledger_id,key));
CREATE TRIGGER IF NOT EXISTS posted_voucher_insert_guard BEFORE INSERT ON vouchers
WHEN NEW.status='posted' AND COALESCE((SELECT value FROM app_settings WHERE ledger_id=NEW.ledger_id AND key='restore_mode'),'0')!='1'
BEGIN SELECT RAISE(ABORT,'create voucher as draft and post after balanced lines'); END;
CREATE TRIGGER IF NOT EXISTS posted_voucher_requires_balance BEFORE UPDATE ON vouchers
WHEN OLD.status='draft' AND NEW.status='posted' AND COALESCE((SELECT value FROM app_settings WHERE ledger_id=NEW.ledger_id AND key='restore_mode'),'0')!='1'
AND ((SELECT COUNT(*) FROM journal_lines WHERE ledger_id=NEW.ledger_id AND voucher_id=NEW.id)<2 OR (SELECT COALESCE(SUM(signed_fen),0) FROM journal_lines WHERE ledger_id=NEW.ledger_id AND voucher_id=NEW.id)!=0)
BEGIN SELECT RAISE(ABORT,'voucher journal lines must balance before posting'); END;
CREATE TRIGGER IF NOT EXISTS posted_voucher_no_update BEFORE UPDATE ON vouchers
WHEN OLD.status='posted' AND NEW.status='posted'
BEGIN SELECT RAISE(ABORT,'posted voucher must be unposted before editing'); END;
CREATE TRIGGER IF NOT EXISTS posted_voucher_transition_guard BEFORE UPDATE ON vouchers
WHEN OLD.status='posted' AND NEW.status IN ('draft','reversed') AND NOT (
 ((OLD.is_system=0 AND NEW.status='draft') OR (OLD.is_system=1 AND OLD.kind IN ('monthly_close','yearly_close') AND NEW.status='reversed'))
 AND NEW.ledger_id IS OLD.ledger_id AND NEW.txn_date IS OLD.txn_date AND NEW.kind IS OLD.kind
 AND NEW.amount_fen IS OLD.amount_fen AND NEW.memo IS OLD.memo AND NEW.account_id IS OLD.account_id
 AND NEW.category_id IS OLD.category_id AND NEW.to_account_id IS OLD.to_account_id
 AND NEW.target_balance_fen IS OLD.target_balance_fen AND NEW.created_at IS OLD.created_at
 AND NEW.posted_at IS OLD.posted_at AND NEW.revision IS OLD.revision
 AND NEW.source_month IS OLD.source_month AND NEW.is_system IS OLD.is_system)
BEGIN SELECT RAISE(ABORT,'unpost/reverse cannot change voucher content'); END;
CREATE TRIGGER IF NOT EXISTS reversed_voucher_no_update BEFORE UPDATE ON vouchers
WHEN OLD.status='reversed' AND COALESCE((SELECT value FROM app_settings WHERE ledger_id=OLD.ledger_id AND key='restore_mode'),'0')!='1'
BEGIN SELECT RAISE(ABORT,'reversed voucher is immutable'); END;
CREATE TRIGGER IF NOT EXISTS posted_voucher_no_delete BEFORE DELETE ON vouchers
WHEN OLD.status IN ('posted','reversed') AND COALESCE((SELECT value FROM app_settings WHERE ledger_id=OLD.ledger_id AND key='restore_mode'),'0')!='1'
BEGIN SELECT RAISE(ABORT,'posted voucher cannot be deleted'); END;
CREATE TRIGGER IF NOT EXISTS posted_lines_no_insert BEFORE INSERT ON journal_lines
WHEN (SELECT status FROM vouchers WHERE id=NEW.voucher_id) IN ('posted','reversed') AND COALESCE((SELECT value FROM app_settings WHERE ledger_id=NEW.ledger_id AND key='restore_mode'),'0')!='1'
BEGIN SELECT RAISE(ABORT,'cannot add lines to posted voucher'); END;
CREATE TRIGGER IF NOT EXISTS posted_lines_no_update BEFORE UPDATE ON journal_lines
WHEN (SELECT status FROM vouchers WHERE id=OLD.voucher_id) IN ('posted','reversed') AND COALESCE((SELECT value FROM app_settings WHERE ledger_id=OLD.ledger_id AND key='restore_mode'),'0')!='1'
BEGIN SELECT RAISE(ABORT,'cannot edit lines of posted voucher'); END;
CREATE TRIGGER IF NOT EXISTS posted_lines_no_delete BEFORE DELETE ON journal_lines
WHEN (SELECT status FROM vouchers WHERE id=OLD.voucher_id) IN ('posted','reversed') AND COALESCE((SELECT value FROM app_settings WHERE ledger_id=OLD.ledger_id AND key='restore_mode'),'0')!='1'
BEGIN SELECT RAISE(ABORT,'cannot delete lines of posted voucher'); END;
'''

def now(): return datetime.now().astimezone().isoformat(timespec='seconds')
def db_connect(path=DB_PATH):
    path.parent.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect(path,timeout=30); c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON'); c.execute('PRAGMA busy_timeout=30000'); c.execute('PRAGMA journal_mode=WAL')
    try: os.chmod(path,0o600)
    except OSError: pass
    return c
@contextmanager
def db(path=DB_PATH):
    c=db_connect(path)
    try:
        yield c; c.commit()
    except Exception:
        c.rollback(); raise
    finally: c.close()

def pbkdf_hash(password: str, iterations=600000):
    salt=secrets.token_bytes(16); digest=hashlib.pbkdf2_hmac('sha256',password.encode(),salt,iterations)
    import base64
    return 'pbkdf2_sha256$%d$%s$%s'%(iterations,base64.urlsafe_b64encode(salt).decode(),base64.urlsafe_b64encode(digest).decode())
def verify_password(password, encoded):
    try:
        import base64
        scheme,it,salt,expected=encoded.split('$',3)
        if scheme!='pbkdf2_sha256' or int(it)<100000: return False
        actual=hashlib.pbkdf2_hmac('sha256',password.encode(),base64.urlsafe_b64decode(salt),int(it))
        return hmac.compare_digest(actual,base64.urlsafe_b64decode(expected))
    except Exception: return False

def audit(c,ledger_id,entity_type,entity_id,action,before=None,after=None,reason=None,actor='user',voucher_id=None):
    c.execute('INSERT INTO audit_logs(ledger_id,voucher_id,entity_type,entity_id,action,actor,created_at,reason,before_snapshot,after_snapshot) VALUES(?,?,?,?,?,?,?,?,?,?)',
      (ledger_id,voucher_id,entity_type,str(entity_id),action,actor,now(),reason,json.dumps(before,ensure_ascii=False,sort_keys=True) if before is not None else None,json.dumps(after,ensure_ascii=False,sort_keys=True) if after is not None else None))

def migrate_negative_lines(c):
    """放宽分录表金额约束：允许负借方/负贷方（费用退款记借方负数）。"""
    row=c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='journal_lines'").fetchone()
    if not row or 'debit_fen>=0' not in (row[0] or ''): return
    sql=row[0]
    trigs=[(r[0],r[1]) for r in c.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL") if 'journal_lines' in (r[1] or '')]
    for n,_ in trigs: c.execute('DROP TRIGGER '+n)
    idx=[r[0] for r in c.execute("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='journal_lines' AND sql IS NOT NULL")]
    new=sql.replace('CHECK(debit_fen>=0)','').replace('CHECK(credit_fen>=0)','')
    new=new.replace('CHECK((debit_fen>0 AND credit_fen=0) OR (credit_fen>0 AND debit_fen=0))','CHECK((debit_fen<>0 AND credit_fen=0) OR (credit_fen<>0 AND debit_fen=0))')
    new=new.replace('journal_lines','journal_lines_new',1)
    c.execute(new)
    c.execute('INSERT INTO journal_lines_new SELECT * FROM journal_lines')
    c.execute('DROP TABLE journal_lines')
    c.execute('ALTER TABLE journal_lines_new RENAME TO journal_lines')
    for stmt in idx+[t[1] for t in trigs]: c.execute(stmt)

def seed_ledger(c,ledger_id,seed_other_payable_500=True):
    stamp=now()
    def a(code,name,kind,parent=None,system=True):
        cur=c.execute('INSERT INTO accounts(ledger_id,code,parent_id,name,kind,is_system,created_at) VALUES(?,?,?,?,?,?,?)',(ledger_id,code,parent,name,kind,int(system),stamp)); return cur.lastrowid
    def cat(code,name,kind,parent=None,system=True):
        cur=c.execute('INSERT INTO categories(ledger_id,code,parent_id,name,kind,is_system,created_at) VALUES(?,?,?,?,?,?,?)',(ledger_id,code,parent,name,kind,int(system),stamp)); return cur.lastrowid
    assets=a('10','资产','asset'); liabilities=a('20','负债','liability'); equity=a('30','净资产','equity')
    cash=a('1001','现金','asset',assets); bank=a('1002','银行存款','asset',assets); receivable=a('1003','应收账款','asset',assets)
    card=a('2001','信用卡','liability',liabilities); payable=a('2002','应付账款','liability',liabilities)
    a('200101','浦发财星','liability',card,False)
    a('3001','期初净资产','equity',equity); a('3002','本年利润','equity',equity)
    a('100101','人民币','asset',cash,False); a('100199','其他','asset',cash,False)
    a('100399','其他应收','asset',receivable,False); a('200299','其他应付','liability',payable,False)
    cat('50','收入','income'); cat('60','费用','expense')
    if seed_other_payable_500:
        other_payable=c.execute("SELECT id FROM accounts WHERE ledger_id=? AND code='200299'",(ledger_id,)).fetchone()['id']
        opening_equity=c.execute("SELECT id FROM accounts WHERE ledger_id=? AND code='3001'",(ledger_id,)).fetchone()['id']
        vid=new_voucher(c,ledger_id,'opening',date.today().isoformat(),50000,'期初余额凭证：其他应付（¥500.00）',is_system=True)
        add_line(c,ledger_id,vid,account_id=other_payable,credit=50000)
        add_line(c,ledger_id,vid,account_id=opening_equity,debit=50000)
        post_lines(c,ledger_id,vid)
        audit(c,ledger_id,'voucher',vid,'seed_opening_payable',None,voucher_snapshot(c,ledger_id,vid),actor='system',voucher_id=vid)

def migrate_vouchers_journal_kind():
    """给 vouchers.kind 增加 journal（多行复式凭证）。需要重建表，故用独立连接关外键。"""
    if not DB_PATH.exists(): return
    c=sqlite3.connect(DB_PATH, timeout=30); c.row_factory=sqlite3.Row
    try:
        row=c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='vouchers'").fetchone()
        if not row or "'journal'" in (row[0] or ''): return
        c.execute('PRAGMA foreign_keys=OFF'); c.execute('BEGIN IMMEDIATE')
        trigs=[(r['name'],r['sql']) for r in c.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL") if 'vouchers' in (r['sql'] or '')]
        for n,_ in trigs: c.execute('DROP TRIGGER '+n)
        idx=[r['sql'] for r in c.execute("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='vouchers' AND sql IS NOT NULL")]
        sql=row[0].replace("CHECK(kind IN ('expense','income','transfer','adjust_balance','monthly_close','yearly_close','opening'))",
                           "CHECK(kind IN ('expense','income','transfer','journal','adjust_balance','monthly_close','yearly_close','opening'))")
        if "'journal'" not in sql: raise RuntimeError('未找到凭证类型约束')
        c.execute(sql.replace('vouchers','vouchers_new',1))
        c.execute('INSERT INTO vouchers_new SELECT * FROM vouchers')
        c.execute('DROP TABLE vouchers')
        c.execute('ALTER TABLE vouchers_new RENAME TO vouchers')
        for st in idx+[t[1] for t in trigs]: c.execute(st)
        if c.execute('PRAGMA foreign_key_check').fetchall(): raise RuntimeError('外键校验失败')
        c.commit(); c.execute('PRAGMA foreign_keys=ON')
    except Exception:
        c.rollback(); raise
    finally: c.close()

def migrate_lines_both_sides(c):
    """允许一行同时填借方和贷方（净额），只要有金额即可。"""
    row=c.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='journal_lines'").fetchone()
    if not row or 'CHECK((debit_fen<>0 AND credit_fen=0) OR (credit_fen<>0 AND debit_fen=0))' not in (row[0] or ''): return
    sql=row[0]
    trigs=[(r['name'],r['sql']) for r in c.execute("SELECT name,sql FROM sqlite_master WHERE type='trigger' AND sql IS NOT NULL") if 'journal_lines' in (r['sql'] or '')]
    for n,_ in trigs: c.execute('DROP TRIGGER '+n)
    idx=[r['sql'] for r in c.execute("SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name='journal_lines' AND sql IS NOT NULL")]
    new=sql.replace('CHECK((debit_fen<>0 AND credit_fen=0) OR (credit_fen<>0 AND debit_fen=0))','CHECK(debit_fen<>0 OR credit_fen<>0)').replace('journal_lines','journal_lines_new',1)
    c.execute(new)
    c.execute('INSERT INTO journal_lines_new SELECT * FROM journal_lines')
    c.execute('DROP TABLE journal_lines')
    c.execute('ALTER TABLE journal_lines_new RENAME TO journal_lines')
    for st in idx+[t[1] for t in trigs]: c.execute(st)

def init_db():
    with db() as c:
        c.execute('DROP TRIGGER IF EXISTS posted_voucher_transition_guard')
        c.execute('DROP TRIGGER IF EXISTS posted_voucher_requires_balance')
        c.executescript(SCHEMA)
        try: c.execute('ALTER TABLE vouchers ADD COLUMN vno INTEGER')
        except Exception: pass
        cols={r['name'] for r in c.execute('PRAGMA table_info(journal_lines)')}
        if 'signed_fen' not in cols:
            c.execute('ALTER TABLE journal_lines ADD COLUMN signed_fen INTEGER NOT NULL DEFAULT 0')
            for row in c.execute('SELECT id FROM ledgers').fetchall(): c.execute("INSERT OR REPLACE INTO app_settings(ledger_id,key,value,updated_at) VALUES(?,?,?,?)",(row['id'],'restore_mode','1',now()))
            c.execute('UPDATE journal_lines SET signed_fen=debit_fen-credit_fen')
            c.execute("DELETE FROM app_settings WHERE key='restore_mode'")
        # In-place V0.3 -> V1 normalization: expose no adjustment/draft workflow.
        c.execute("UPDATE vouchers SET status='posted',posted_at=COALESCE(posted_at,created_at) WHERE status='draft' AND id IN (SELECT voucher_id FROM journal_lines GROUP BY voucher_id HAVING COUNT(*)>=2 AND COALESCE(SUM(signed_fen),0)=0)")
        c.execute("DELETE FROM journal_lines WHERE voucher_id IN (SELECT id FROM vouchers WHERE status='draft')")
        c.execute("DELETE FROM vouchers WHERE status='draft'")
        c.execute("UPDATE accounts SET name='应收账款' WHERE code='1003' AND name='其他应收'")
        c.execute("UPDATE accounts SET name='应付账款' WHERE code='2002' AND name='其他应付'")
        for row in c.execute('SELECT id FROM ledgers').fetchall():
            lid=row['id']
            c.execute("DELETE FROM accounts WHERE ledger_id=? AND code='40' AND NOT EXISTS (SELECT 1 FROM journal_lines j WHERE j.account_id=accounts.id)",(lid,))
            c.execute("INSERT OR REPLACE INTO app_settings(ledger_id,key,value,updated_at) VALUES(?,?,?,?)",(lid,'schema_version','5',now()))
        migrate_negative_lines(c)
        migrate_lines_both_sides(c)
        c.execute('PRAGMA user_version=5')

@asynccontextmanager
async def lifespan(app):
    init_db()
    migrate_vouchers_journal_kind()
    yield
app=FastAPI(title='Family Ledger API',version='1.0.0',lifespan=lifespan)
app.mount('/static',StaticFiles(directory=str(Path(__file__).parent/'static')),name='static')

class RegisterIn(BaseModel): username:str=Field(min_length=2,max_length=64,pattern=r'^[A-Za-z0-9_.-]+$'); display_name:str=Field(min_length=1,max_length=80); password:str=Field(min_length=8,max_length=200); ledger_name:str=Field(default='家庭账本',max_length=80)
class LoginIn(BaseModel): username:str; password:str; client_name:str='browser'
class VoucherIn(BaseModel): txn_date:date; period_month:str=Field(pattern=r'^\d{4}-\d{2}$'); kind:str=Field(pattern='^(expense|income|transfer)$'); amount_fen:int; account_id:int; category_id:Optional[int]=None; to_account_id:Optional[int]=None; memo:Optional[str]=None; revision:Optional[int]=None; reason:Optional[str]=None
class NodeIn(BaseModel): name:str=Field(min_length=1,max_length=80); parent_id:int; kind:str; code:Optional[str]=None
class NodeEdit(BaseModel): name:Optional[str]=None; active:Optional[bool]=None
class CloseIn(BaseModel): month:str=Field(pattern=r'^\d{4}-\d{2}$')
class RestoreIn(BaseModel): preview_id:str

@app.get('/health')
def health(): return {'status':'ok','version':'1.0.0'}
@app.get('/')
def home(): return FileResponse(Path(__file__).parent/'static'/'index.html', headers={'Cache-Control':'no-store'})
@app.get('/sw.js')
def service_worker():
    return FileResponse(Path(__file__).parent/'static'/'sw.js', media_type='application/javascript', headers={'Cache-Control':'no-store','Service-Worker-Allowed':'/'})

def create_session(c,user_id,ledger_id,client_name='browser'):
    token=secrets.token_urlsafe(48); stamp=now(); exp=(datetime.now().astimezone()+timedelta(days=SESSION_DAYS)).isoformat(timespec='seconds')
    c.execute('INSERT INTO client_sessions(token_hash,user_id,ledger_id,created_at,last_seen_at,expires_at) VALUES(?,?,?,?,?,?)',(hashlib.sha256(token.encode()).hexdigest(),user_id,ledger_id,stamp,stamp,exp))
    return token,exp

def current(request:Request, authorization:Optional[str]=Header(default=None)):
    token=None; bearer=False
    if authorization and authorization.lower().startswith('bearer '): token=authorization[7:].strip(); bearer=True
    if not token: token=request.cookies.get('ledger_session')
    if not token: raise HTTPException(401,'请先登录')
    if not bearer and request.method not in ('GET','HEAD','OPTIONS'):
        csrf=request.cookies.get('ledger_csrf',''); sent=request.headers.get('X-CSRF-Token','')
        if not csrf or not sent or not hmac.compare_digest(csrf,sent): raise HTTPException(403,'页面安全令牌已过期，请刷新页面后重试')
        origin=request.headers.get('Origin')
        if origin and origin.split('://',1)[-1].split('/',1)[0] != request.headers.get('host'): raise HTTPException(403,'Origin 校验失败')
    with db() as c:
        row=c.execute('SELECT s.*,u.username,u.display_name FROM client_sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>? AND u.is_active=1',(hashlib.sha256(token.encode()).hexdigest(),now())).fetchone()
        if not row: raise HTTPException(401,'会话已过期，请重新登录')
        c.execute('UPDATE client_sessions SET last_seen_at=? WHERE id=?',(now(),row['id']))
        return {'user_id':row['user_id'],'ledger_id':row['ledger_id'],'username':row['username'],'display_name':row['display_name'],'bearer':bearer}

@app.post('/api/register')
def register(data:RegisterIn,response:Response):
    with db() as c:
        if c.execute('SELECT COUNT(*) FROM users').fetchone()[0]>0: raise HTTPException(403,'单用户账本已初始化，请使用现有口令登录')
        if c.execute('SELECT 1 FROM users WHERE username=?',(data.username,)).fetchone(): raise HTTPException(409,'用户名已存在')
        cur=c.execute('INSERT INTO users(username,display_name,password_hash,created_at) VALUES(?,?,?,?)',(data.username,data.display_name,pbkdf_hash(data.password),now())); uid=cur.lastrowid
        lcur=c.execute('INSERT INTO ledgers(name,owner_user_id,created_at) VALUES(?,?,?)',(data.ledger_name,uid,now())); lid=lcur.lastrowid
        seed_ledger(c,lid); token,exp=create_session(c,uid,lid,'browser')
    csrf=secrets.token_urlsafe(32); response.set_cookie('ledger_session',token,httponly=True,secure=COOKIE_SECURE,samesite='lax',max_age=SESSION_DAYS*86400,path='/'); response.set_cookie('ledger_csrf',csrf,httponly=False,secure=COOKIE_SECURE,samesite='lax',max_age=SESSION_DAYS*86400,path='/')
    return {'ok':True,'expires_at':exp,'csrf_token':csrf}

@app.post('/api/login')
def login(data:LoginIn,response:Response):
    with db() as c:
        u=c.execute('SELECT * FROM users WHERE username=? AND is_active=1',(data.username,)).fetchone()
        if not u or not verify_password(data.password,u['password_hash']): raise HTTPException(401,'用户名或密码错误')
        l=c.execute('SELECT * FROM ledgers WHERE owner_user_id=? AND is_archived=0 ORDER BY id LIMIT 1',(u['id'],)).fetchone()
        if not l: raise HTTPException(403,'没有可用账本')
        token,exp=create_session(c,u['id'],l['id'],data.client_name)
    if data.client_name!='browser': return {'ok':True,'token':token,'expires_at':exp,'token_type':'Bearer'}
    csrf=secrets.token_urlsafe(32); response.set_cookie('ledger_session',token,httponly=True,secure=COOKIE_SECURE,samesite='lax',max_age=SESSION_DAYS*86400,path='/'); response.set_cookie('ledger_csrf',csrf,httponly=False,secure=COOKIE_SECURE,samesite='lax',max_age=SESSION_DAYS*86400,path='/')
    return {'ok':True,'expires_at':exp,'csrf_token':csrf}

@app.post('/api/logout')
def logout(request:Request,response:Response,ctx=Depends(current)):
    tok=request.cookies.get('ledger_session')
    if ctx.get('bearer'):
        auth=request.headers.get('Authorization',''); tok=auth[7:].strip() if auth.lower().startswith('bearer ') else None
    if tok:
        with db() as c:c.execute('UPDATE client_sessions SET revoked_at=? WHERE token_hash=?',(now(),hashlib.sha256(tok.encode()).hexdigest()))
    response.delete_cookie('ledger_session',path='/'); response.delete_cookie('ledger_csrf',path='/'); return {'ok':True}

def ledger(c,ctx):
    row=c.execute('SELECT * FROM ledgers WHERE id=? AND owner_user_id=? AND is_archived=0',(ctx['ledger_id'],ctx['user_id'])).fetchone()
    if not row: raise HTTPException(403,'账本不可用')
    return row

def account_rows(c,lid,active_only=False):
    q='SELECT * FROM accounts WHERE ledger_id=?'+(' AND active=1 AND deleted_at IS NULL' if active_only else '')+' ORDER BY code'
    return [dict(x) for x in c.execute(q,(lid,))]
def category_rows(c,lid,active_only=False):
    q='SELECT * FROM categories WHERE ledger_id=?'+(' AND active=1 AND deleted_at IS NULL' if active_only else '')+' ORDER BY code'
    return [dict(x) for x in c.execute(q,(lid,))]
def acct_balance(c,lid,aid,as_of=None):
    date_clause=' AND v.txn_date<=?' if as_of else ''
    params=(as_of,lid,aid) if as_of else (lid,aid)
    r=c.execute(f'''SELECT a.kind,COALESCE(SUM(CASE WHEN v.status='posted' THEN j.signed_fen ELSE 0 END),0) signed
        FROM accounts a LEFT JOIN journal_lines j ON j.account_id=a.id AND j.ledger_id=a.ledger_id
        LEFT JOIN vouchers v ON v.id=j.voucher_id AND v.ledger_id=j.ledger_id AND v.status='posted'{date_clause}
        WHERE a.ledger_id=? AND a.id=? GROUP BY a.id''', (as_of,lid,aid) if as_of else (lid,aid)).fetchone()
    if not r:return 0
    return int(r['signed'] if r['kind']=='asset' else -r['signed'])

def account_balances(c,lid,as_of=None):
    out={}
    for a in c.execute('SELECT * FROM accounts WHERE ledger_id=?',(lid,)):
        out[a['id']]=acct_balance(c,lid,a['id'],as_of)
    rows=account_rows(c,lid)
    for a in sorted(rows,key=lambda x:len(x['code']),reverse=True):
        if a['parent_id']:
            out[a['parent_id']]=out.get(a['parent_id'],0)+out.get(a['id'],0)
    return out

def p_and_l(c,lid,year=None,month=None):
    where="ledger_id=? AND status='posted'"; params=[lid]
    if year is not None: where+=' AND substr(txn_date,1,4)=?';params.append(str(year))
    if month is not None: where+=' AND substr(txn_date,1,7)=?';params.append(month)
    # 收入=收入科目的贷方发生数，费用=费用科目的借方发生数（按分类树，不按凭证类型猜）
    rows=c.execute(f"""SELECT cat.kind k,COALESCE(SUM(j.signed_fen),0) v
        FROM journal_lines j JOIN categories cat ON cat.id=j.category_id AND cat.ledger_id=j.ledger_id
        JOIN vouchers v ON v.id=j.voucher_id AND v.ledger_id=j.ledger_id
        WHERE j.ledger_id=? AND v.status='posted' AND v.is_system=0 {('AND substr(v.txn_date,1,4)=?' if year is not None else '')} {('AND substr(v.txn_date,1,7)=?' if month is not None else '')}
        GROUP BY cat.kind""",params).fetchall()
    vals={r['k']:int(r['v']) for r in rows}
    return -vals.get('income',0), vals.get('expense',0)

def unclosed_p_and_l(c,lid,as_of=None):
    sql="""SELECT cat.kind,COALESCE(SUM(j.signed_fen),0) signed_balance
        FROM categories cat JOIN journal_lines j ON j.category_id=cat.id AND j.ledger_id=cat.ledger_id
        JOIN vouchers v ON v.id=j.voucher_id AND v.ledger_id=j.ledger_id
        WHERE cat.ledger_id=? AND v.status='posted'"""
    params=[lid]
    if as_of: sql+=' AND v.txn_date<=?';params.append(as_of)
    sql+=' GROUP BY cat.kind'
    income=expense=0
    for r in c.execute(sql,params):
        if r['kind']=='income': income=-int(r['signed_balance'])
        else: expense=int(r['signed_balance'])
    return income,expense

def balance_check(c,lid,as_of=None):
    date_clause=' AND v.txn_date<=?' if as_of else ''; params=[lid]+([as_of] if as_of else [])
    sums=c.execute(f'''SELECT a.kind,COALESCE(SUM(CASE WHEN v.status='posted' THEN j.signed_fen ELSE 0 END),0) signed FROM accounts a LEFT JOIN journal_lines j ON j.account_id=a.id AND j.ledger_id=a.ledger_id LEFT JOIN vouchers v ON v.id=j.voucher_id AND v.ledger_id=j.ledger_id{date_clause} WHERE a.ledger_id=? GROUP BY a.kind''', ((as_of,lid) if as_of else (lid,))).fetchall()
    vals={r['kind']:int(r['signed'] if r['kind']=='asset' else -r['signed']) for r in sums}
    income,expense=unclosed_p_and_l(c,lid,as_of)
    # Current-period unclosed P&L participates in net assets until monthly close transfers it to 3002.
    # Closed periods have no remaining category balances, so this formula remains stable.
    assets=vals.get('asset',0); liabilities=vals.get('liability',0); equity=vals.get('equity',0)
    diff=assets-liabilities-equity-(income-expense)
    return {'assets_fen':assets,'liabilities_fen':liabilities,'equity_accounts_fen':equity,'unclosed_profit_fen':income-expense,'net_assets_fen':equity+income-expense,'diff_fen':diff}

def node_children(c,table,lid,node_id): return c.execute(f'SELECT COUNT(*) FROM {table} WHERE ledger_id=? AND parent_id=? AND deleted_at IS NULL',(lid,node_id)).fetchone()[0]
def get_node(c,table,lid,node_id): return c.execute(f'SELECT * FROM {table} WHERE ledger_id=? AND id=?',(lid,node_id)).fetchone()
SPECIAL_NAMES=('其他','未分类','其他未分类','其他应收','其他应付','其他未分类收入','其他未分类费用')
def is_special_name(name):return name in SPECIAL_NAMES
def is_fixed_account_group(node):return node is not None and node['code'] in ('1001','1002','1003','2001','2002')

def resolve_code(c,table,lid,p,name,manual):
    """手工指定两位编号（01-98，99 留给特殊名称），留空则自动取下一个。"""
    special = is_special_name(name)
    if manual:
        sub = str(manual).strip()
        if not (len(sub) == 2 and sub.isdigit()):
            raise HTTPException(400, '科目编号必须是两位数字，例如 06')
        if sub == '00':
            raise HTTPException(400, '科目编号不能是 00')
        if sub == '99' and not special:
            raise HTTPException(400, '编号 99 只用于「其他」类科目')
        if special and sub != '99':
            raise HTTPException(400, '特殊名称必须使用编号 99')
        code = p['code'] + sub
        if c.execute(f'SELECT 1 FROM {table} WHERE ledger_id=? AND code=?', (lid, code)).fetchone():
            raise HTTPException(409, f'编号 {code} 已存在')
        return code
    return next_code(c, table, lid, p['id'], p['code'], name)


def next_code(c,table,lid,parent_id,parent_code,name):
    special=is_special_name(name); seq=99 if special else None
    used={int(str(r['code'])[-2:]) for r in c.execute(f'SELECT code FROM {table} WHERE ledger_id=? AND parent_id=?',(lid,parent_id))}
    if special:
        if 99 in used: raise HTTPException(409,'本级已存在特殊科目')
    else:
        seq=next((i for i in range(1,99) if i not in used),None)
        if seq is None: raise HTTPException(409,'本级编号已满')
    return parent_code+f'{seq:02d}'

def add_line(c,lid,vid,account_id=None,category_id=None,debit=0,credit=0,memo=''):
    an=cn=acode=ccode=None
    if account_id is not None:
        row=c.execute('SELECT name,code FROM accounts WHERE id=? AND ledger_id=?',(account_id,lid)).fetchone();an,acode=row['name'],row['code']
    if category_id is not None:
        row=c.execute('SELECT name,code FROM categories WHERE id=? AND ledger_id=?',(category_id,lid)).fetchone();cn,ccode=row['name'],row['code']
    c.execute('INSERT INTO journal_lines(ledger_id,voucher_id,account_id,category_id,account_name_snapshot,category_name_snapshot,account_code_snapshot,category_code_snapshot,line_order,memo,signed_fen,debit_fen,credit_fen) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(lid,vid,account_id,category_id,an,cn,acode,ccode,c.execute('SELECT COUNT(*) FROM journal_lines WHERE voucher_id=?',(vid,)).fetchone()[0]+1,memo,debit-credit,debit,credit))

def new_voucher(c,lid,kind,txn_date,amount,memo,account_id=None,category_id=None,to_account_id=None,target_balance=None,is_system=False,vid=None):
    stamp=now()
    if vid is None:
        try:
            mv=c.execute("SELECT MAX(vno) FROM vouchers WHERE ledger_id=? AND substr(txn_date,1,7)=?",(lid,txn_date[:7])).fetchone()[0]
            fixed=c.execute("SELECT 1 FROM vouchers WHERE ledger_id=? AND substr(txn_date,1,7)=? AND vno IS NOT NULL LIMIT 1",(lid,txn_date[:7])).fetchone()
            if fixed: vno=(mv or 0)+1
            else: vno=None
        except Exception: vno=None
    else:
        vno=None
    if vid is not None:
        c.execute('INSERT INTO vouchers(id,ledger_id,txn_date,kind,amount_fen,memo,account_id,category_id,to_account_id,target_balance_fen,status,created_at,updated_at,posted_at,is_system,vno) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(vid,lid,txn_date,kind,amount,memo,account_id,category_id,to_account_id,target_balance,'draft',stamp,stamp,None,int(is_system),vno)); return vid
    cur=c.execute('INSERT INTO vouchers(ledger_id,txn_date,kind,amount_fen,memo,account_id,category_id,to_account_id,target_balance_fen,status,created_at,updated_at,posted_at,is_system,vno) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',(lid,txn_date,kind,amount,memo,account_id,category_id,to_account_id,target_balance,'draft',stamp,stamp,None,int(is_system),vno)); return cur.lastrowid

def post_lines(c,lid,vid):
    sums=c.execute('SELECT COALESCE(SUM(signed_fen),0),COUNT(*) FROM journal_lines WHERE ledger_id=? AND voucher_id=?',(lid,vid)).fetchone()
    if sums[1]<2 or sums[0]!=0: raise HTTPException(400,'凭证分录带符号金额合计必须为 0')
    c.execute("UPDATE vouchers SET status='posted',posted_at=?,updated_at=? WHERE id=? AND ledger_id=?",(now(),now(),vid,lid))
    return int(sums[0])

def build_user_voucher(c,lid,d,post=True,vid=None):
    ensure_year_open(c,lid,d.txn_date.isoformat()); ensure_month_open(c,lid,d.txn_date.isoformat())
    if d.period_month != d.txn_date.strftime('%Y-%m'): raise HTTPException(400,'凭证日期必须属于顶部全局账期')
    if d.amount_fen==0: raise HTTPException(400,'金额不能为 0')
    a=get_node(c,'accounts',lid,d.account_id)
    if not a or not a['active'] or a['deleted_at'] is not None or a['kind'] not in ('asset','liability','equity'): raise HTTPException(400,'账户不存在、已归档或类型不可记账')
    if node_children(c,'accounts',lid,d.account_id): raise HTTPException(400,'请选择最底层账户（上级科目下面还有明细，不能直接记账）')
    kind=d.kind; amount=abs(d.amount_fen) if kind=='transfer' else d.amount_fen; vid=new_voucher(c,lid,kind,d.txn_date.isoformat(),d.amount_fen,d.memo,d.account_id,d.category_id,d.to_account_id,getattr(d,'target_balance_fen',None),vid=vid)
    def inc_account(aid,amt):
        ac=get_node(c,'accounts',lid,aid); debit=amt if ac['kind']=='asset' else 0; credit=amt if ac['kind']!='asset' else 0; add_line(c,lid,vid,account_id=aid,debit=debit,credit=credit)
    def dec_account(aid,amt):
        ac=get_node(c,'accounts',lid,aid); debit=amt if ac['kind']!='asset' else 0; credit=amt if ac['kind']=='asset' else 0; add_line(c,lid,vid,account_id=aid,debit=debit,credit=credit)
    if kind in ('expense','income'):
        if a['kind'] not in ('asset','liability'): raise HTTPException(400,'收付账户必须是资产或负债科目')
        if not d.category_id: raise HTTPException(400,'请选择分类')
        cat=get_node(c,'categories',lid,d.category_id)
        if not cat or not cat['active'] or cat['deleted_at'] is not None or cat['kind']!=kind or cat['code'] in ('50','60') or cat['is_system']: raise HTTPException(400,'分类不存在、已归档或类型不匹配')
        if node_children(c,'categories',lid,d.category_id): raise HTTPException(400,'请选择最底层分类')
        if kind=='expense':
            # 费用只记借方；退款用负数借方
            add_line(c,lid,vid,category_id=d.category_id,debit=amount); add_line(c,lid,vid,account_id=d.account_id,credit=amount)
        else:
            # 收入只记贷方；冲减用负数贷方
            add_line(c,lid,vid,account_id=d.account_id,debit=amount); add_line(c,lid,vid,category_id=d.category_id,credit=amount)
    elif kind=='transfer':
        if d.amount_fen<0: raise HTTPException(400,'转账金额必须为正数')
        if not d.to_account_id or d.to_account_id==d.account_id: raise HTTPException(400,'请选择不同的转入账户')
        to=get_node(c,'accounts',lid,d.to_account_id)
        if not to or not to['active'] or to['deleted_at'] is not None or to['kind'] not in ('asset','liability','equity') or node_children(c,'accounts',lid,d.to_account_id): raise HTTPException(400,'转入账户无效或不是最底层账户或固定账户组')
        if a['kind'] not in ('asset','liability','equity'): raise HTTPException(400,'转账只能使用资产、负债或净资产科目')
        # A transfer always debits the destination and credits the source; normal-balance semantics
        # make this correct for asset-to-asset, card repayment, cash advance and liability transfers.
        add_line(c,lid,vid,account_id=d.to_account_id,debit=amount)
        add_line(c,lid,vid,account_id=d.account_id,credit=amount)
    elif kind=='adjust_balance':
        raise HTTPException(400,'已取消调整余额；请使用期初余额凭证或正常收支/转账')
        if d.target_balance_fen is None: raise HTTPException(400,'请输入调整后的目标余额')
        old=acct_balance(c,lid,d.account_id); delta=d.target_balance_fen-old
        if delta==0: raise HTTPException(400,'目标余额与当前余额相同，无需调整')
        equity=c.execute("SELECT id FROM accounts WHERE ledger_id=? AND code='3001'",(lid,)).fetchone()['id']
        # Positive delta means increase in account's normal balance.
        if delta>0:
            inc_account(d.account_id,delta)
            if a['kind']=='asset': inc_account(equity,delta)
            else: dec_account(equity,delta)
        else:
            dec_account(d.account_id,-delta)
            if a['kind']=='asset': dec_account(equity,-delta)
            else: inc_account(equity,-delta)
        c.execute('UPDATE vouchers SET amount_fen=?,target_balance_fen=? WHERE id=?',(delta,d.target_balance_fen,vid))
    else: raise HTTPException(400,'不支持的记账类型')
    if post:post_lines(c,lid,vid)
    return vid


def api_lines(c,lid,vid):
    out=[]
    for x in c.execute('SELECT * FROM journal_lines WHERE ledger_id=? AND voucher_id=? ORDER BY line_order',(lid,vid)):
        d=dict(x); d['amount_fen']=int(d['signed_fen']); out.append(d)
    return out

def voucher_no(c,lid,vid):
    v=c.execute('SELECT txn_date,id,vno FROM vouchers WHERE ledger_id=? AND id=?',(lid,vid)).fetchone()
    if not v: return None
    if v['vno'] is not None: return v['vno']
    m=v['txn_date'][:7]
    return c.execute('SELECT COUNT(*) FROM vouchers WHERE ledger_id=? AND substr(txn_date,1,7)=? AND vno IS NULL AND (txn_date<? OR (txn_date=? AND id<=?))',
                     (lid,m,v['txn_date'],v['txn_date'],vid)).fetchone()[0]

def voucher_snapshot(c,lid,vid):
    v=c.execute('SELECT * FROM vouchers WHERE ledger_id=? AND id=?',(lid,vid)).fetchone()
    if not v:return None
    lines=api_lines(c,lid,vid)
    public=dict(v); public['no']=voucher_no(c,lid,vid); public['kind']='opening' if public.get('kind')=='adjust_balance' else public.get('kind'); public.pop('status',None); public.pop('unposted_at',None); return {'voucher':public,'lines':lines}

def mark_recalc(c,lid,txn_month):
    c.execute('UPDATE closings SET needs_recalc=1 WHERE ledger_id=? AND month>=?',(lid,txn_month))

def ensure_month_open(c,lid,txn_date):
    mx=c.execute('SELECT MAX(month) FROM closings WHERE ledger_id=?',(lid,)).fetchone()[0]
    if mx and txn_date[:7]<=mx:
        raise HTTPException(409,f'{mx} 已结账，凭证日期必须晚于 {mx}（或先反结账）')

def ensure_year_open(c,lid,txn_date):
    year=int(txn_date[:4])
    if c.execute('SELECT 1 FROM yearly_closings WHERE ledger_id=? AND year=?',(lid,year)).fetchone():
        raise HTTPException(409,f'{year}年度已封存，不能修改历史凭证')


@app.get('/reports', response_class=HTMLResponse)
def reports_page(year: Optional[int]=None, account: Optional[str]=None, embed: int=0, ctx=Depends(current)):
    return HTMLResponse(_build_reports_page(str(DB_PATH), ctx['ledger_id'], year, account, bool(embed)), headers={'Cache-Control':'no-store'})


@app.get('/reports/composition', response_class=HTMLResponse)
def composition_fragment(year: Optional[str] = None, ctx=Depends(current)):
    return HTMLResponse(_build_composition(str(DB_PATH), ctx['ledger_id'], year))


@app.get('/trial-balance', response_class=HTMLResponse)
def trial_balance(start: Optional[str]=None, end: Optional[str]=None, embed: int=0, ctx=Depends(current)):
    start=start or date.today().replace(day=1).isoformat()
    end=end or date.today().isoformat()
    return HTMLResponse(_build_tb(str(DB_PATH), ctx['ledger_id'], start, end, bool(embed)), headers={'Cache-Control':'no-store'})


@app.get('/ledger', response_class=HTMLResponse)
def ledger_page(account: Optional[str]=None, year: Optional[str]=None, ctx=Depends(current)):
    import datetime as _dt
    year = year or str(_dt.date.today().year)
    if not account:
        with db() as c:
            rows=c.execute("SELECT code,name FROM accounts WHERE ledger_id=? AND kind IN ('asset','liability') AND code NOT IN ('10','20') ORDER BY code",(ctx['ledger_id'],)).fetchall()
        links="".join(f'<li><a href="/ledger?account={r["code"]}&year={year}">{r["code"]} {r["name"]}</a></li>' for r in rows)
        return HTMLResponse('<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>账册</title></head><body style="font:15px -apple-system,\'PingFang SC\',sans-serif;padding:24px"><h1>账册</h1><ul>'+links+'</ul></body></html>')
    return HTMLResponse(_build_ledger(str(DB_PATH), ctx['ledger_id'], account, year), headers={'Cache-Control':'no-store'})


class LedgerIn(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    display_name: str = Field(min_length=1, max_length=40)
    username: str = Field(min_length=2, max_length=40, pattern=r'^[A-Za-z0-9_.-]+$')
    password: str = Field(min_length=8, max_length=128)


@app.get('/api/ledgers')
def list_ledgers(ctx=Depends(current)):
    with db() as c:
        rows = c.execute("""SELECT l.id, l.name, l.created_at, u.username, u.display_name,
            (SELECT COUNT(*) FROM vouchers v WHERE v.ledger_id=l.id) AS vouchers
            FROM ledgers l JOIN users u ON u.id=l.owner_user_id ORDER BY l.id""").fetchall()
        return [dict(r) for r in rows]


@app.post('/api/ledgers')
def create_ledger(d: LedgerIn, ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx)
        if c.execute('SELECT 1 FROM users WHERE username=?', (d.username,)).fetchone():
            raise HTTPException(409, '这个登录名已经被占用了')
        uid = c.execute('INSERT INTO users(username,display_name,password_hash,created_at,is_active) VALUES(?,?,?,?,1)',
                        (d.username, d.display_name, pbkdf_hash(d.password), now())).lastrowid
        lid = c.execute('INSERT INTO ledgers(name,owner_user_id,created_at,is_archived,revision) VALUES(?,?,?,0,0)',
                        (d.name, uid, now())).lastrowid
        seed_ledger(c, lid)
        audit(c, lid, 'ledger', lid, 'create', None, {'name': d.name, 'username': d.username}, actor=ctx['username'])
        return {'id': lid, 'name': d.name, 'username': d.username}



class LedgerPatch(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=60)
    display_name: Optional[str] = Field(default=None, min_length=1, max_length=40)
    username: Optional[str] = Field(default=None, min_length=2, max_length=40, pattern=r'^[A-Za-z0-9_.-]+$')
    password: Optional[str] = Field(default=None, min_length=8, max_length=128)


@app.patch('/api/ledgers/{lid}')
def patch_ledger(lid: int, d: LedgerPatch, ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx)
        l = c.execute('SELECT * FROM ledgers WHERE id=?', (lid,)).fetchone()
        if not l:
            raise HTTPException(404, '账套不存在')
        before = {'name': l['name']}
        if d.name:
            c.execute('UPDATE ledgers SET name=? WHERE id=?', (d.name.strip(), lid))
        u = c.execute('SELECT * FROM users WHERE id=?', (l['owner_user_id'],)).fetchone()
        before.update({'username': u['username'], 'display_name': u['display_name']})
        if d.username and d.username != u['username']:
            if c.execute('SELECT 1 FROM users WHERE username=?', (d.username,)).fetchone():
                raise HTTPException(409, '这个登录名已经被占用了')
            c.execute('UPDATE users SET username=? WHERE id=?', (d.username, u['id']))
        if d.display_name:
            c.execute('UPDATE users SET display_name=? WHERE id=?', (d.display_name.strip(), u['id']))
        if d.password:
            c.execute('UPDATE users SET password_hash=? WHERE id=?', (pbkdf_hash(d.password), u['id']))
        audit(c, lid, 'ledger', lid, 'edit', before,
              {'name': d.name or l['name'], 'username': d.username or u['username']}, actor=ctx['username'])
        return {'ok': True}

@app.delete('/api/ledgers/{lid}')
def delete_ledger(lid: int, ctx=Depends(current)):
    """彻底删除一个账套及其全部数据（当前账套不允许删除）。"""
    with db() as c:
        ledger(c, ctx)
        if lid == ctx['ledger_id']:
            raise HTTPException(409, '不能删除当前正在使用的账套')
        l = c.execute('SELECT * FROM ledgers WHERE id=?', (lid,)).fetchone()
        if not l:
            raise HTTPException(404, '账套不存在')
        owner = l['owner_user_id']
        # 用 restore_mode 绕过记账凭证只读触发器（与恢复流程同一机制）
        c.execute("INSERT OR REPLACE INTO app_settings(ledger_id,key,value,updated_at) VALUES(?, 'restore_mode','1',?)", (lid, now()))
        trig = c.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='audit_no_delete'").fetchone()
        if trig: c.execute('DROP TRIGGER audit_no_delete')
        for t in ('restore_previews', 'year_snapshots', 'yearly_closings', 'closings',
                  'idempotency_keys', 'audit_logs', 'common_memos', 'journal_lines', 'vouchers',
                  'categories', 'accounts', 'app_settings', 'client_sessions'):
            c.execute(f'DELETE FROM {t} WHERE ledger_id=?', (lid,))
        c.execute('DELETE FROM ledgers WHERE id=?', (lid,))
        if trig: c.execute(trig[0])
        if not c.execute('SELECT 1 FROM ledgers WHERE owner_user_id=?', (owner,)).fetchone():
            c.execute('DELETE FROM users WHERE id=?', (owner,))
        return {'ok': True}

@app.get('/api/bootstrap')
def bootstrap(ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx); memos=[dict(x) for x in c.execute('SELECT * FROM common_memos WHERE ledger_id=? ORDER BY last_used DESC LIMIT 30',(ctx['ledger_id'],))]
        return {'user':ctx['display_name'],'ledger_id':ctx['ledger_id'],'accounts':account_rows(c,ctx['ledger_id']),'categories':category_rows(c,ctx['ledger_id']),'memos':memos,'closings':[dict(x) for x in c.execute('SELECT month,closed_at,needs_recalc FROM closings WHERE ledger_id=? ORDER BY month',(ctx['ledger_id'],))]}

@app.get('/api/home')
def home_data(month:str=date.today().strftime('%Y-%m'),ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx); lid=ctx['ledger_id']; as_of=month+'-31'; chk=balance_check(c,lid,as_of); balances=account_balances(c,lid,as_of)
        assets=sum(balances[a['id']] for a in account_rows(c,lid) if a['code']=='10')
        liabilities=sum(balances[a['id']] for a in account_rows(c,lid) if a['code']=='20')
        income,expense=p_and_l(c,lid,month=month)
        recent=[dict(x) for x in c.execute("SELECT id,txn_date,kind,amount_fen,COALESCE(NULLIF(TRIM(v.memo),''),(SELECT GROUP_CONCAT(m, ' / ') FROM (SELECT DISTINCT TRIM(j.memo) m FROM journal_lines j WHERE j.voucher_id=v.id AND TRIM(COALESCE(j.memo,''))<>'')),'') memo FROM vouchers v WHERE ledger_id=? AND status='posted' AND is_system=0 AND substr(txn_date,1,7)=? ORDER BY txn_date DESC,id DESC LIMIT 5",(lid,month))]
        for v in recent:v['kind']='opening' if v['kind']=='adjust_balance' else v['kind']
        accounts=[]
        for a in account_rows(c,lid,True):
            if a['code'] in ('10','20','30') or a['kind'] not in ('asset','liability'):continue
            accounts.append({**a,'balance_fen':balances.get(a['id'],0)})
        neg=[]
        for a in account_rows(c,lid,True):
            if a['kind']!='asset' or not (a['code'].startswith('1001') or a['code'].startswith('1002')): continue
            bal=balances.get(a['id'],0)
            if bal<0: neg.append({'code':a['code'],'name':a['name'],'balance_fen':bal})
        return {'month':month,'assets_fen':assets,'liabilities_fen':liabilities,'net_assets_fen':chk['net_assets_fen'],'income_fen':income,'expense_fen':expense,'surplus_fen':income-expense,'balance_check':chk,'accounts':accounts,'recent':recent,'negative_accounts':neg}

@app.get('/api/transactions')
def transactions(month:Optional[str]=None,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx); lid=ctx['ledger_id']; q='SELECT * FROM vouchers WHERE ledger_id=? AND is_system=0'; params=[lid]
        if month:q+=' AND substr(txn_date,1,7)=?';params.append(month)
        q+=' ORDER BY txn_date DESC,id DESC'
        rows=[dict(x) for x in c.execute(q,params)]
        for v in rows:v['kind']='opening' if v.get('kind')=='adjust_balance' else v.get('kind'); v.pop('status',None); v.pop('unposted_at',None); v['lines']=api_lines(c,lid,v['id'])
        return rows

@app.get('/api/accounts/{account_id}/transactions')
def account_transactions(account_id:int,month:str=date.today().strftime('%Y-%m'),ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx); lid=ctx['ledger_id']; a=get_node(c,'accounts',lid,account_id)
        if not a:raise HTTPException(404,'账户不存在')
        subtree=[r['id'] for r in c.execute('SELECT id FROM accounts WHERE ledger_id=? AND substr(code,1,?)=?',(lid,len(a['code']),a['code']))]
        marks=','.join('?' for _ in subtree)
        rows=c.execute(f'''SELECT DISTINCT v.* FROM vouchers v JOIN journal_lines j ON j.voucher_id=v.id AND j.ledger_id=v.ledger_id WHERE v.ledger_id=? AND j.account_id IN ({marks}) AND v.status IN ('posted','draft') AND v.is_system=0 AND substr(v.txn_date,1,7)=? ORDER BY v.txn_date,v.id''',(lid,*subtree,month)).fetchall()
        end=month+'-31';rr=c.execute(f'''SELECT COALESCE(SUM(CASE WHEN a.kind='asset' THEN j.signed_fen ELSE -j.signed_fen END),0) FROM accounts a JOIN journal_lines j ON j.account_id=a.id AND j.ledger_id=a.ledger_id JOIN vouchers v ON v.id=j.voucher_id AND v.ledger_id=j.ledger_id WHERE a.ledger_id=? AND a.id IN ({marks}) AND v.status='posted' AND v.txn_date<=?''',(lid,*subtree,end)).fetchone();bal=int(rr[0] or 0);running=bal;out=[]
        for v in reversed(rows):
            lines=api_lines(c,lid,v['id'])
            delta=0
            if v['status']=='posted':
                for line in lines:
                    if line['account_id'] in subtree:delta+=(line['amount_fen']) if a['kind']=='asset' else (-line['amount_fen'])
            vv=dict(v); vv['kind']='opening' if vv.get('kind')=='adjust_balance' else vv.get('kind'); vv.pop('status',None); vv.pop('unposted_at',None); out.append({'voucher':vv,'lines':lines,'balance_after_fen':running});running-=delta
        return list(reversed(out))

@app.post('/api/vouchers')
def create_voucher(d:VoucherIn,request:Request,ctx=Depends(current),idempotency_key:Optional[str]=Header(default=None,alias='Idempotency-Key')):
    key=idempotency_key or request.headers.get('X-Idempotency-Key')
    if not key:raise HTTPException(400,'缺少 Idempotency-Key')
    payload=d.model_dump(mode='json'); digest=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    with db() as c:
        ledger(c,ctx); lid=ctx['ledger_id']; old=c.execute('SELECT * FROM idempotency_keys WHERE ledger_id=? AND key=?',(lid,key)).fetchone()
        if old:
            if old['payload_hash']!=digest:raise HTTPException(409,'幂等键内容冲突')
            return json.loads(old['response_json'])
        vid=build_user_voucher(c,lid,d)
        audit(c,lid,'voucher',vid,'post',None,voucher_snapshot(c,lid,vid),actor=ctx['username'],voucher_id=vid)
        if d.memo and d.memo.strip():c.execute('INSERT INTO common_memos(ledger_id,memo,use_count,last_used) VALUES(?,?,1,?) ON CONFLICT(ledger_id,memo) DO UPDATE SET use_count=use_count+1,last_used=excluded.last_used',(lid,d.memo.strip(),now()))
        mark_recalc(c,lid,d.txn_date.strftime('%Y-%m'))
        result={'id':vid,'no':voucher_no(c,lid,vid),'message':'保存成功'};c.execute('INSERT INTO idempotency_keys(ledger_id,key,payload_hash,response_json,created_at) VALUES(?,?,?,?,?)',(lid,key,digest,json.dumps(result),now()));c.execute('UPDATE ledgers SET revision=revision+1 WHERE id=?',(lid,));return result

@app.get('/api/flow')
def flow_api(start: Optional[str] = None, end: Optional[str] = None, month: Optional[str] = None, order: Optional[str] = 'desc', ctx=Depends(current)):
    """全部流水：不分账户，按日期段显示已入账记录。默认当月。"""
    with db() as c:
        ledger(c, ctx)
        lid = ctx['ledger_id']
        if month:
            start = start or month + '-01'
        start = start or date.today().strftime('%Y-%m') + '-01'
        end = end or start[:7] + '-31'
        rows = c.execute("""SELECT id, COALESCE(v.vno, (SELECT COUNT(*) FROM vouchers v2 WHERE v2.ledger_id=v.ledger_id AND substr(v2.txn_date,1,7)=substr(v.txn_date,1,7) AND v2.vno IS NULL AND (v2.txn_date<v.txn_date OR (v2.txn_date=v.txn_date AND v2.id<=v.id)))) AS no,
            txn_date, kind, COALESCE((SELECT GROUP_CONCAT(m, ' / ') FROM (SELECT DISTINCT TRIM(j2.memo) m FROM journal_lines j2 WHERE j2.voucher_id=v.id AND TRIM(COALESCE(j2.memo,''))<>'')), NULLIF(TRIM(v.memo),''), '') memo, amount_fen, is_system
            FROM vouchers v WHERE ledger_id=? AND status='posted' AND txn_date BETWEEN ? AND ?
            AND kind NOT IN ('monthly_close','yearly_close')
            ORDER BY v.txn_date {d}, v.id {d}""".replace('{d}', 'ASC' if (order or '').lower()=='asc' else 'DESC'), (lid, start, end)).fetchall()
        out = []
        for r in rows:
            lines = c.execute("""SELECT COALESCE(a.code,j.account_code_snapshot) ac, COALESCE(a.name,j.account_name_snapshot) an,
                COALESCE(ct.code,j.category_code_snapshot) cc, COALESCE(ct.name,j.category_name_snapshot) cn, j.signed_fen, j.debit_fen, j.credit_fen
                FROM journal_lines j
                LEFT JOIN accounts a ON a.id=j.account_id AND a.ledger_id=j.ledger_id
                LEFT JOIN categories ct ON ct.id=j.category_id AND ct.ledger_id=j.ledger_id
                WHERE j.voucher_id=? ORDER BY j.line_order""", (r['id'],)).fetchall()
            debit_subjects = []; credit_subjects = []
            for l in lines:
                label = ((l['ac'] or l['cc'] or '') + ' ' + (l['an'] or l['cn'] or '')).strip()
                if l['debit_fen'] and label not in debit_subjects: debit_subjects.append(label)
                if l['credit_fen'] and label not in credit_subjects: credit_subjects.append(label)
            out.append({'id': r['id'], 'no': r['no'], 'txn_date': r['txn_date'], 'kind': r['kind'],
                        'memo': r['memo'], 'amount_fen': r['amount_fen'], 'is_system': r['is_system'],
                        'debit_subjects': debit_subjects, 'credit_subjects': credit_subjects,
                        'lines': [{'code': (l['ac'] or l['cc'] or ''), 'name': (l['an'] or l['cn'] or ''), 'amount_fen': l['signed_fen']} for l in lines]})
        return {'start': start, 'end': end, 'rows': out}

@app.get('/api/category-ledger')
def category_ledger(category: str, start: Optional[str] = None, end: Optional[str] = None, order: Optional[str] = 'desc', sort: Optional[str] = 'date', ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx)
        lid = ctx['ledger_id']
        cat = c.execute("SELECT id,code,name,kind FROM categories WHERE ledger_id=? AND (active=1 OR deleted_at IS NOT NULL) AND code=?", (lid, category)).fetchone()
        if not cat: raise HTTPException(404, '分类不存在')
        start = start or date.today().strftime('%Y-%m') + '-01'
        end = end or start[:7] + '-31'
        sign = 1 if cat['kind'] == 'expense' else -1
        opening = c.execute("""SELECT COALESCE(SUM(j.debit_fen),0) - COALESCE(SUM(j.credit_fen),0)
            FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
            WHERE j.category_id=? AND v.ledger_id=? AND v.status='posted' AND v.txn_date < ?""",
            (cat['id'], lid, start)).fetchone()[0]
        no_map = {}
        _cnt = {}
        for _r in c.execute('SELECT id, txn_date, vno FROM vouchers WHERE ledger_id=? ORDER BY txn_date, id', (lid,)):
            if _r['vno'] is not None: no_map[_r['id']] = _r['vno']; continue
            _m = _r['txn_date'][:7]; _cnt[_m] = _cnt.get(_m, 0) + 1; no_map[_r['id']] = _cnt[_m]
        rows = c.execute("""SELECT v.id vid, v.txn_date, COALESCE(NULLIF(TRIM(j.memo),''), (SELECT GROUP_CONCAT(m, ' / ') FROM (SELECT DISTINCT TRIM(j2.memo) m FROM journal_lines j2 WHERE j2.voucher_id=v.id AND TRIM(COALESCE(j2.memo,''))<>'')), NULLIF(TRIM(v.memo),''), '') memo, j.debit_fen d, j.credit_fen cr
            FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
            WHERE j.category_id=? AND v.ledger_id=? AND v.status='posted' AND v.txn_date BETWEEN ? AND ?
            ORDER BY v.txn_date, v.id, j.line_order""", (cat['id'], lid, start, end)).fetchall()
        def _key(r):
            n = sign * ((r['d'] or 0) - (r['cr'] or 0))
            return (r['txn_date'], -n, r['vid'])
        rows = sorted(rows, key=_key)
        def _key2(r):
            n = sign * ((r['d'] or 0) - (r['cr'] or 0))
            return (r['txn_date'], -n, r['vid'])
        rows = sorted(rows, key=_key2)
        bal = opening; out = []
        for r in rows:
            bal += (r['d'] or 0) - (r['cr'] or 0)
            out.append({'voucher_id': r['vid'], 'no': no_map.get(r['vid']), 'txn_date': r['txn_date'], 'memo': r['memo'],
                        'debit_fen': r['d'] or 0, 'credit_fen': r['cr'] or 0, 'balance_fen': sign * bal})
        if (sort or '').lower() == 'no':
            out.sort(key=lambda x: x['no'] or 0, reverse=(order or '').lower() != 'asc')
        elif (order or '').lower()!='asc': out.reverse()
        return {'subject': {'code': cat['code'], 'name': cat['name'], 'kind': cat['kind']},
                'start': start, 'end': end, 'opening_fen': sign * opening, 'rows': out}

@app.get('/api/ledger')
def ledger_api(account: str, start: Optional[str] = None, end: Optional[str] = None,
               year: Optional[str] = None, order: Optional[str] = 'desc', sort: Optional[str] = 'date', ctx=Depends(current)):
    """账户账册：日期段可选，默认当月。期初 + 借 − 贷 = 期末。"""
    with db() as c:
        ledger(c, ctx)
        lid = ctx['ledger_id']
        a = c.execute("SELECT id,code,name,kind FROM accounts WHERE ledger_id=? AND (active=1 OR deleted_at IS NOT NULL) AND code=?", (lid, account)).fetchone()
        if not a: raise HTTPException(404, '账户不存在')
        if year and not start:
            start, end = year + '-01-01', year + '-12-31'
        start = start or date.today().strftime('%Y-%m') + '-01'
        end = end or start[:7] + '-31'
        # 期初：start 之前该账户的借方 − 贷方
        opening = c.execute("""SELECT COALESCE(SUM(j.debit_fen),0) - COALESCE(SUM(j.credit_fen),0)
            FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
            WHERE j.account_id=? AND v.ledger_id=? AND v.status='posted' AND v.txn_date < ?""",
            (a['id'], lid, start)).fetchone()[0]
        no_map = {}
        _cnt = {}
        for _r in c.execute('SELECT id, txn_date, vno FROM vouchers WHERE ledger_id=? ORDER BY txn_date, id', (lid,)):
            if _r['vno'] is not None: no_map[_r['id']] = _r['vno']; continue
            _m = _r['txn_date'][:7]; _cnt[_m] = _cnt.get(_m, 0) + 1; no_map[_r['id']] = _cnt[_m]
        rows = c.execute("""SELECT v.id vid, v.txn_date, COALESCE(NULLIF(TRIM(j.memo),''), (SELECT GROUP_CONCAT(m, ' / ') FROM (SELECT DISTINCT TRIM(j2.memo) m FROM journal_lines j2 WHERE j2.voucher_id=v.id AND TRIM(COALESCE(j2.memo,''))<>'')), NULLIF(TRIM(v.memo),''), '') memo, j.debit_fen d, j.credit_fen cr
            FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
            WHERE j.account_id=? AND v.ledger_id=? AND v.status='posted' AND v.txn_date BETWEEN ? AND ?
            ORDER BY v.txn_date, v.id, j.line_order""", (a['id'], lid, start, end)).fetchall()
        sign = -1 if a['kind'] == 'liability' else 1
        def _key(r):
            n = sign * ((r['d'] or 0) - (r['cr'] or 0))
            return (r['txn_date'], -n, r['vid'])
        rows = sorted(rows, key=_key)
        def _key2(r):
            n = sign * ((r['d'] or 0) - (r['cr'] or 0))
            return (r['txn_date'], -n, r['vid'])
        rows = sorted(rows, key=_key2)
        bal = opening; out = []
        for r in rows:
            bal += (r['d'] or 0) - (r['cr'] or 0)
            out.append({'voucher_id': r['vid'], 'no': no_map.get(r['vid']), 'txn_date': r['txn_date'], 'memo': r['memo'],
                        'debit_fen': r['d'] or 0, 'credit_fen': r['cr'] or 0, 'balance_fen': sign * bal})
        if (sort or '').lower() == 'no':
            out.sort(key=lambda x: x['no'] or 0, reverse=(order or '').lower() != 'asc')
        elif (order or '').lower()!='asc': out.reverse()
        return {'account': {'code': a['code'], 'name': a['name'], 'kind': a['kind']},
                'start': start, 'end': end, 'opening_fen': sign * opening, 'rows': out}

@app.get('/api/subject-usage')
def subject_usage(limit: int = 6, ctx=Depends(current)):
    limit = max(1, min(limit, 20))
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        rows = c.execute("""SELECT s.subject, COUNT(*) cnt, MAX(s.d) last_date FROM (
            SELECT CASE WHEN j.account_id IS NOT NULL THEN 'account:'||j.account_id ELSE 'category:'||j.category_id END subject, v.txn_date d
            FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id AND v.ledger_id=j.ledger_id
            LEFT JOIN accounts a ON a.id=j.account_id AND a.ledger_id=j.ledger_id
            LEFT JOIN categories ct ON ct.id=j.category_id AND ct.ledger_id=j.ledger_id
            WHERE j.ledger_id=? AND v.status='posted' AND v.is_system=0
              AND ((j.account_id IS NOT NULL AND a.active=1 AND a.deleted_at IS NULL) OR (j.category_id IS NOT NULL AND ct.active=1 AND ct.deleted_at IS NULL))
            ) s GROUP BY s.subject ORDER BY cnt DESC, last_date DESC, s.subject LIMIT ?""", (lid, limit)).fetchall()
        return {'items': [{'subject': r['subject'], 'count': r['cnt']} for r in rows]}

@app.get('/api/subject-balance')
def subject_balance(subject: str, as_of: Optional[str] = None, ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        parts = (subject or '').split(':')
        if len(parts) != 2 or parts[0] not in ('account', 'category') or not parts[1].isdigit():
            raise HTTPException(400, '科目格式不正确')
        typ, sid = parts[0], int(parts[1])
        as_of = as_of or date.today().isoformat()
        try:
            date.fromisoformat(as_of)
        except Exception:
            raise HTTPException(400, '日期格式不正确')
        if typ == 'account':
            a = c.execute('SELECT id,code,name,kind FROM accounts WHERE ledger_id=? AND id=?', (lid, sid)).fetchone()
            if not a: raise HTTPException(404, '科目不存在')
            bal = acct_balance(c, lid, sid, as_of)
            return {'type': 'account', 'id': sid, 'code': a['code'], 'name': a['name'], 'kind': a['kind'],
                    'as_of': as_of, 'balance_fen': bal, 'label': '余额', 'detail': '截至 ' + as_of}
        cat = c.execute('SELECT id,code,name,kind FROM categories WHERE ledger_id=? AND id=?', (lid, sid)).fetchone()
        if not cat: raise HTTPException(404, '科目不存在')
        m = as_of[:7]
        r = c.execute("""SELECT COALESCE(SUM(j.signed_fen),0) s FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id
            WHERE j.category_id=? AND v.ledger_id=? AND v.status='posted' AND v.is_system=0 AND v.txn_date>=? AND v.txn_date<=?""",
            (sid, lid, m + '-01', as_of)).fetchone()
        signed = int(r['s'] or 0)
        bal = -signed if cat['kind'] == 'income' else signed
        return {'type': 'category', 'id': sid, 'code': cat['code'], 'name': cat['name'], 'kind': cat['kind'],
                'as_of': as_of, 'balance_fen': bal, 'label': '本月累计', 'detail': m + ' 截至 ' + as_of}

@app.post('/api/vouchers/renumber')
def renumber_vouchers(ctx=Depends(current)):
    """按录入顺序（id）给每月凭证固定 1..n 编号，之后删除不再前补。"""
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        rows = c.execute('SELECT id, txn_date FROM vouchers WHERE ledger_id=? ORDER BY id', (lid,)).fetchall()
        trig = c.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='posted_voucher_no_update'").fetchone()
        if trig: c.execute('DROP TRIGGER posted_voucher_no_update')
        cnt = {}
        for r in rows:
            m = r['txn_date'][:7]; cnt[m] = cnt.get(m, 0) + 1
            c.execute('UPDATE vouchers SET vno=? WHERE id=?', (cnt[m], r['id']))
        if trig: c.execute(trig[0])
        audit(c, lid, 'voucher', 0, 'renumber', None, {'count': len(rows)}, actor=ctx['username'])
        return {'ok': True, 'count': len(rows)}

@app.post('/api/vouchers/renumber/clear')
def clear_renumber(ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx)
        trig = c.execute("SELECT sql FROM sqlite_master WHERE type='trigger' AND name='posted_voucher_no_update'").fetchone()
        if trig: c.execute('DROP TRIGGER posted_voucher_no_update')
        c.execute('UPDATE vouchers SET vno=NULL WHERE ledger_id=?', (ctx['ledger_id'],))
        if trig: c.execute(trig[0])
        return {'ok': True}

def journal_memo(d):
    m=(d.memo or '').strip()
    if m:return m
    seen=[]
    for x in d.lines:
        t=(x.memo or '').strip()
        if t and t not in seen:seen.append(t)
    return ' / '.join(seen)

def journal_amount(lines):
    pos_d = sum(x.debit_fen for x in lines if x.debit_fen > 0)
    pos_c = sum(x.credit_fen for x in lines if x.credit_fen > 0)
    neg_d = abs(sum(x.debit_fen for x in lines if x.debit_fen < 0))
    neg_c = abs(sum(x.credit_fen for x in lines if x.credit_fen < 0))
    return max(pos_d, pos_c, neg_d, neg_c)

class JournalLineIn(BaseModel):
    subject: str
    debit_fen: int = 0
    credit_fen: int = 0
    memo: Optional[str] = None

class JournalIn(BaseModel):
    txn_date: date
    period_month: str = Field(pattern=r'^\d{4}-\d{2}$')
    memo: Optional[str] = None
    lines: List[JournalLineIn]

def _fill_journal(c, lid, vid, d):
    if d.period_month != d.txn_date.strftime('%Y-%m'): raise HTTPException(400, '凭证日期必须属于顶部账期')
    lines = [ln for ln in d.lines if ln.debit_fen or ln.credit_fen]
    if len(lines) < 2: raise HTTPException(400, '至少需要两条有金额的分录')
    td = tc = 0
    for ln in lines:
        if ln.debit_fen == 0 and ln.credit_fen == 0: raise HTTPException(400, '每行至少填一个金额')
        parts = (ln.subject or '').split(':')
        if len(parts) != 2 or not parts[1].isdigit(): raise HTTPException(400, '科目格式不正确')
        typ, sid = parts[0], int(parts[1])
        if typ == 'account':
            a = get_node(c, 'accounts', lid, sid)
            if not a or not a['active'] or a['deleted_at'] is not None: raise HTTPException(400, '账户不存在或已归档')
            if node_children(c, 'accounts', lid, sid): raise HTTPException(400, '请选择最底层账户')
            add_line(c, lid, vid, account_id=sid, debit=ln.debit_fen, credit=ln.credit_fen, memo=ln.memo or '')
        elif typ == 'category':
            cat = get_node(c, 'categories', lid, sid)
            if not cat or not cat['active'] or cat['deleted_at'] is not None: raise HTTPException(400, '分类不存在或已归档')
            if node_children(c, 'categories', lid, sid): raise HTTPException(400, '请选择最底层分类')
            if cat['kind'] == 'expense' and ln.credit_fen != 0: raise HTTPException(400, '费用科目只能记借方')
            if cat['kind'] == 'income' and ln.debit_fen != 0: raise HTTPException(400, '收入科目只能记贷方')
            add_line(c, lid, vid, category_id=sid, debit=ln.debit_fen, credit=ln.credit_fen, memo=ln.memo or '')
        else:
            raise HTTPException(400, '科目格式不正确')
        td += ln.debit_fen; tc += ln.credit_fen
    if td != tc: raise HTTPException(400, '借方合计与贷方合计必须相等')

@app.post('/api/journal')
def create_journal(d: JournalIn, ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        d.lines = [ln for ln in d.lines if ln.debit_fen or ln.credit_fen]
        ensure_year_open(c, lid, d.txn_date.isoformat())
        ensure_month_open(c, lid, d.txn_date.isoformat())
        vid = new_voucher(c, lid, 'journal', d.txn_date.isoformat(), 0, journal_memo(d))
        _fill_journal(c, lid, vid, d)
        c.execute('UPDATE vouchers SET amount_fen=? WHERE id=?', (journal_amount(d.lines), vid))
        post_lines(c, lid, vid)
        for memo in {(x.memo or '').strip() for x in d.lines if (x.memo or '').strip()}:
            c.execute('INSERT INTO common_memos(ledger_id,memo,use_count,last_used) VALUES(?,?,1,?) ON CONFLICT(ledger_id,memo) DO UPDATE SET use_count=use_count+1,last_used=excluded.last_used', (lid, memo, now()))
        mark_recalc(c, lid, d.txn_date.strftime('%Y-%m'))
        c.execute('UPDATE ledgers SET revision=revision+1 WHERE id=?', (lid,))
        audit(c, lid, 'voucher', vid, 'create', None, voucher_snapshot(c, lid, vid), actor=ctx['username'], voucher_id=vid)
        return {'id': vid, 'no': voucher_no(c, lid, vid)}

@app.put('/api/journal/{vid}')
def edit_journal(vid: int, d: JournalIn, ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        d.lines = [ln for ln in d.lines if ln.debit_fen or ln.credit_fen]
        v = c.execute('SELECT * FROM vouchers WHERE ledger_id=? AND id=?', (lid, vid)).fetchone()
        if not v or v['is_system']: raise HTTPException(404, '凭证不存在或不可修改')
        if v['status'] != 'posted': raise HTTPException(409, '凭证状态异常')
        ensure_year_open(c, lid, v['txn_date']); ensure_year_open(c, lid, d.txn_date.isoformat())
        ensure_month_open(c,lid,v['txn_date']); ensure_month_open(c,lid,d.txn_date.isoformat())
        before = voucher_snapshot(c, lid, vid); keep = dict(v)
        vno = keep['vno'] if 'vno' in keep.keys() else None
        c.execute("UPDATE vouchers SET status='draft' WHERE id=?", (vid,))
        c.execute('DELETE FROM journal_lines WHERE ledger_id=? AND voucher_id=?', (lid, vid))
        c.execute("UPDATE vouchers SET kind='journal', txn_date=?, memo=?, amount_fen=0, status='draft', updated_at=?, revision=?, created_at=?, vno=? WHERE id=?",
                  (d.txn_date.isoformat(), journal_memo(d), now(), v['revision'] + 1, v['created_at'], vno, vid))
        _fill_journal(c, lid, vid, d)
        c.execute('UPDATE vouchers SET amount_fen=? WHERE id=?', (journal_amount(d.lines), vid))
        post_lines(c, lid, vid)
        for memo in {(x.memo or '').strip() for x in d.lines if (x.memo or '').strip()}:
            c.execute('INSERT INTO common_memos(ledger_id,memo,use_count,last_used) VALUES(?,?,1,?) ON CONFLICT(ledger_id,memo) DO UPDATE SET use_count=use_count+1,last_used=excluded.last_used', (lid, memo, now()))
        mark_recalc(c, lid, v['txn_date'][:7]); mark_recalc(c, lid, d.txn_date.strftime('%Y-%m'))
        c.execute('UPDATE ledgers SET revision=revision+1 WHERE id=?', (lid,))
        audit(c, lid, 'voucher', vid, 'edit', before, voucher_snapshot(c, lid, vid), actor=ctx['username'], voucher_id=vid)
        return {'id': vid, 'no': voucher_no(c, lid, vid)}

@app.get('/api/vouchers/{vid}')
def get_voucher(vid:int,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx); s=voucher_snapshot(c,ctx['ledger_id'],vid)
        if not s:raise HTTPException(404,'凭证不存在')
        s['audit']=[dict(x) for x in c.execute('SELECT * FROM audit_logs WHERE ledger_id=? AND voucher_id=? ORDER BY id',(ctx['ledger_id'],vid))];return s

@app.post('/api/vouchers/{vid}/unpost')
def unpost(vid:int,ctx=Depends(current)):
    raise HTTPException(410,'已取消解除记账；请直接编辑凭证，保存时自动重记账')

@app.put('/api/vouchers/{vid}')
def edit_voucher(vid:int,d:VoucherIn,ctx=Depends(current)):
    with db() as c:
        c.execute('PRAGMA defer_foreign_keys=ON')
        ledger(c,ctx);lid=ctx['ledger_id'];v=c.execute('SELECT * FROM vouchers WHERE ledger_id=? AND id=?',(lid,vid)).fetchone()
        if not v or v['is_system']:raise HTTPException(404,'凭证不存在或不可操作')
        ensure_year_open(c,lid,v['txn_date']); ensure_year_open(c,lid,d.txn_date.isoformat())
        ensure_month_open(c,lid,v['txn_date']); ensure_month_open(c,lid,d.txn_date.isoformat())
        if v['status']!='posted':raise HTTPException(409,'凭证状态异常')
        if d.revision!=v['revision']:raise HTTPException(409,'凭证版本已变化，请刷新')
        before=voucher_snapshot(c,lid,vid)
        created_at=v['created_at']
        keep_vno=(dict(v).get('vno') if 'vno' in v.keys() else None)
        c.execute("UPDATE vouchers SET status='draft',unposted_at=?,updated_at=? WHERE id=?",(now(),now(),vid))
        c.execute('DELETE FROM journal_lines WHERE ledger_id=? AND voucher_id=?',(lid,vid))
        c.execute('DELETE FROM vouchers WHERE id=?',(vid,))
        build_user_voucher(c,lid,d,post=False,vid=vid)
        c.execute('UPDATE vouchers SET revision=?,created_at=?,vno=? WHERE id=?',(v['revision']+1,created_at,keep_vno,vid))
        post_lines(c,lid,vid)
        after=voucher_snapshot(c,lid,vid);audit(c,lid,'voucher',vid,'edit',before,after,d.reason,ctx['username'],vid);mark_recalc(c,lid,v['txn_date'][:7]);mark_recalc(c,lid,d.txn_date.strftime('%Y-%m'));c.execute('UPDATE ledgers SET revision=revision+1 WHERE id=?',(lid,));return {'id':vid,'no':voucher_no(c,lid,vid),'revision':v['revision']+1}

@app.post('/api/vouchers/{vid}/post')
def post_voucher(vid:int,ctx=Depends(current)):
    raise HTTPException(410,'凭证保存即入账，不再提供独立记账流程')

@app.delete('/api/vouchers/{vid}')
def delete_draft(vid:int,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];v=c.execute('SELECT * FROM vouchers WHERE ledger_id=? AND id=?',(lid,vid)).fetchone()
        if not v or v['is_system']:raise HTTPException(409,'凭证不存在或系统凭证不可删除')
        ensure_year_open(c,lid,v['txn_date'])
        ensure_month_open(c, lid, v['txn_date'])
        before=voucher_snapshot(c,lid,vid);
        if v['status']=='posted':c.execute("UPDATE vouchers SET status='draft',unposted_at=?,updated_at=? WHERE id=?",(now(),now(),vid))
        audit(c,lid,'voucher',vid,'delete',before,None,actor=ctx['username'],voucher_id=vid);c.execute('DELETE FROM journal_lines WHERE ledger_id=? AND voucher_id=?',(lid,vid));c.execute('DELETE FROM vouchers WHERE id=?',(vid,));mark_recalc(c,lid,v['txn_date'][:7]);return {'ok':True}

@app.post('/api/accounts')
def create_account(d:NodeIn,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];p=get_node(c,'accounts',lid,d.parent_id);name=d.name.strip()
        if not name:raise HTTPException(400,'账户名称不能为空')
        existing=c.execute('SELECT * FROM accounts WHERE ledger_id=? AND parent_id=? AND name=?',(lid,d.parent_id,name)).fetchone()
        if existing:
            if existing['deleted_at'] is not None:raise HTTPException(409,'同名账户已逻辑删除，编号已保留，不能重建')
            if not existing['active']:raise HTTPException(409,'同名账户已归档，请先恢复')
            return {'id':existing['id'],'code':existing['code'],'name':existing['name'],'existing':True}
        if not p or not p['active']:raise HTTPException(400,'父级账户无效')
        if len(p['code'])//2>=8:raise HTTPException(400,'最多支持8级')
        pbal=acct_balance(c,lid,p['id'])
        if pbal!=0:raise HTTPException(409,f'该账户还有余额 {abs(pbal)/100:,.2f} 元，先把余额转到 0 才能新增下级')
        if p['kind'] not in ('asset','liability'):raise HTTPException(400,'只能在资产或负债科目下新增账户')
        code=resolve_code(c,'accounts',lid,p,name,d.code)
        nid=c.execute('INSERT INTO accounts(ledger_id,code,parent_id,name,kind,is_system,created_at) VALUES(?,?,?,?,?,0,?)',(lid,code,p['id'],name,p['kind'],now())).lastrowid
        audit(c,lid,'account',nid,'create',None,dict(get_node(c,'accounts',lid,nid)),actor=ctx['username'])
        return {'id':nid,'code':code,'name':name,'existing':False}

@app.post('/api/categories')
def create_category(d:NodeIn,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];p=get_node(c,'categories',lid,d.parent_id);name=d.name.strip()
        if not name:raise HTTPException(400,'分类名称不能为空')
        existing=c.execute('SELECT * FROM categories WHERE ledger_id=? AND parent_id=? AND name=? AND kind=?',(lid,d.parent_id,name,d.kind)).fetchone()
        if existing:
            if existing['deleted_at'] is not None:raise HTTPException(409,'同名分类已逻辑删除，编号已保留，不能重建')
            if not existing['active']:raise HTTPException(409,'同名分类已归档，请先恢复')
            return {'id':existing['id'],'code':existing['code'],'name':existing['name'],'existing':True}
        if not p or not p['active']:raise HTTPException(400,'父级分类无效')
        if d.kind!=p['kind']:raise HTTPException(400,'分类类型与父级不一致')
        if len(p['code'])//2>=8:raise HTTPException(400,'最多支持8级')
        pbal=c.execute("SELECT COALESCE(SUM(j.signed_fen),0) FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.ledger_id=? AND j.category_id=? AND v.status='posted'",(lid,p['id'])).fetchone()[0]
        if pbal!=0:raise HTTPException(409,f'该分类还有余额 {abs(pbal)/100:,.2f} 元，先冲销到 0 才能新增下级')
        code=resolve_code(c,'categories',lid,p,name,d.code)
        nid=c.execute('INSERT INTO categories(ledger_id,code,parent_id,name,kind,is_system,created_at) VALUES(?,?,?,?,?,0,?)',(lid,code,p['id'],name,d.kind,now())).lastrowid
        audit(c,lid,'category',nid,'create',None,dict(get_node(c,'categories',lid,nid)),actor=ctx['username'])
        return {'id':nid,'code':code,'name':name,'existing':False}

@app.patch('/api/accounts/{nid}')
def edit_account(nid:int,d:NodeEdit,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];n=get_node(c,'accounts',lid,nid)
        if not n:raise HTTPException(404,'账户不存在')
        if n['deleted_at'] is not None:raise HTTPException(409,'已逻辑删除的账户不可修改')
        if n['is_system'] or n['code'] in ('10','20','30','1001','1002','1003','2001','2002','3001','3002'):raise HTTPException(409,'固定账户不可修改')
        if node_children(c,'accounts',lid,nid):raise HTTPException(409,'该账户有下级，只能修改最底层账户')
        before=dict(n)
        if d.name is not None:
            name=d.name.strip()
            if not name:raise HTTPException(400,'账户名称不能为空')
            if is_special_name(name)!=(n['code'][-2:]=='99'):raise HTTPException(409,'特殊名称必须使用本级编号99；科目编号创建后固定')
            c.execute('UPDATE accounts SET name=? WHERE id=?',(name,nid))
        if d.active is not None:
            if d.active is True and n['deleted_at'] is not None:raise HTTPException(409,'已逻辑删除的账户不能恢复')
            if d.active is False:
                bal=acct_balance(c,lid,nid)
                if bal!=0:raise HTTPException(409,f'该账户还有余额 {abs(bal)/100:,.2f} 元，先转账把它清零，再归档')
                if c.execute("SELECT 1 FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.ledger_id=? AND j.account_id=? AND v.status='draft' LIMIT 1",(lid,nid)).fetchone():raise HTTPException(409,'仍有待定凭证引用该账户，请先处理待定记录')
            c.execute('UPDATE accounts SET active=? ,archived_at=? WHERE id=?',(int(d.active),None if d.active else now(),nid))
        after=dict(get_node(c,'accounts',lid,nid));audit(c,lid,'account',nid,'edit',before,after,actor=ctx['username']);return {'ok':True}

@app.patch('/api/categories/{nid}')
def edit_category(nid:int,d:NodeEdit,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];n=get_node(c,'categories',lid,nid)
        if not n:raise HTTPException(404,'分类不存在')
        if n['deleted_at'] is not None:raise HTTPException(409,'已逻辑删除的分类不可修改')
        if n['is_system'] or n['code'] in ('50','60'):raise HTTPException(409,'固定分类不可修改')
        if node_children(c,'categories',lid,nid):raise HTTPException(409,'该分类有下级，只能修改最底层分类')
        before=dict(n)
        if d.name is not None:
            name=d.name.strip()
            if not name:raise HTTPException(400,'分类名称不能为空')
            if is_special_name(name)!=(n['code'][-2:]=='99'):raise HTTPException(409,'特殊名称必须使用本级编号99；科目编号创建后固定')
            c.execute('UPDATE categories SET name=? WHERE id=?',(name,nid))
        if d.active is not None:
            if d.active is True and n['deleted_at'] is not None:raise HTTPException(409,'已逻辑删除的分类不能恢复')
            if d.active is False:
                balance=c.execute("SELECT COALESCE(SUM(signed_fen),0) FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.ledger_id=? AND j.category_id=? AND v.status='posted'",(lid,nid)).fetchone()[0]
                if balance!=0:raise HTTPException(409,f'该分类还有余额 {abs(balance)/100:,.2f} 元，先把相关凭证冲销到 0，再归档')
                if c.execute("SELECT 1 FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.ledger_id=? AND j.category_id=? AND v.status='draft' LIMIT 1",(lid,nid)).fetchone():raise HTTPException(409,'仍有待定凭证引用该分类，请先处理待定记录')
            c.execute('UPDATE categories SET active=?,archived_at=? WHERE id=?',(int(d.active),None if d.active else now(),nid))
        audit(c,lid,'category',nid,'edit',before,dict(get_node(c,'categories',lid,nid)),actor=ctx['username']);return {'ok':True}

@app.delete('/api/accounts/{nid}')
def logical_delete_account(nid:int,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];n=get_node(c,'accounts',lid,nid)
        if not n or n['is_system'] or n['code'] in ('10','20','30','1001','1002','1003','2001','2002','3001','3002'):raise HTTPException(409,'固定账户不能删除')
        if n['deleted_at'] is not None:raise HTTPException(409,'账户已经逻辑删除')
        if n['active']:raise HTTPException(409,'请先归档账户，再执行逻辑删除')
        if node_children(c,'accounts',lid,nid):raise HTTPException(409,'有下级账户，不能删除')
        if acct_balance(c,lid,nid)!=0:raise HTTPException(409,'账户余额必须先清零')
        years=[r[0] for r in c.execute('SELECT DISTINCT substr(v.txn_date,1,4) FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.ledger_id=? AND j.account_id=?',(lid,nid))]
        for y in years:
            if not c.execute('SELECT 1 FROM yearly_closings WHERE ledger_id=? AND year=?',(lid,int(y))).fetchone():raise HTTPException(409,f'{y}年度尚未封存，不能逻辑删除')
        before=dict(n);c.execute('UPDATE accounts SET active=0,deleted_at=? WHERE id=?',(now(),nid));audit(c,lid,'account',nid,'logical_delete',before,dict(get_node(c,'accounts',lid,nid)),actor=ctx['username']);return {'ok':True}

@app.delete('/api/categories/{nid}')
def logical_delete_category(nid:int,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];n=get_node(c,'categories',lid,nid)
        if not n or n['is_system'] or n['code'] in ('50','60'):raise HTTPException(409,'固定分类不能删除')
        if n['deleted_at'] is not None:raise HTTPException(409,'分类已经逻辑删除')
        if n['active']:raise HTTPException(409,'请先归档分类，再执行逻辑删除')
        if node_children(c,'categories',lid,nid):raise HTTPException(409,'有下级分类，不能删除')
        bal=c.execute("SELECT COALESCE(SUM(j.signed_fen),0) FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.ledger_id=? AND j.category_id=? AND v.status='posted'",(lid,nid)).fetchone()[0]
        if bal!=0:raise HTTPException(409,'分类余额必须先清零才能逻辑删除')
        years=[r[0] for r in c.execute('SELECT DISTINCT substr(v.txn_date,1,4) FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.ledger_id=? AND j.category_id=?',(lid,nid))]
        for y in years:
            if not c.execute('SELECT 1 FROM yearly_closings WHERE ledger_id=? AND year=?',(lid,int(y))).fetchone():raise HTTPException(409,f'{y}年度尚未封存，不能逻辑删除')
        before=dict(n);c.execute('UPDATE categories SET active=0,deleted_at=? WHERE id=?',(now(),nid));audit(c,lid,'category',nid,'logical_delete',before,dict(get_node(c,'categories',lid,nid)),actor=ctx['username']);return {'ok':True}

@app.get('/api/reports/balance-check')
def api_balance_check(ctx=Depends(current)):
    with db() as c:ledger(c,ctx);return balance_check(c,ctx['ledger_id'])

@app.get('/api/reports/balance-sheet')
def balance_sheet(as_of:Optional[str]=None,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];bal=account_balances(c,lid,as_of);rows=account_rows(c,lid,True)
        def tree(kind):
            return [{'id':a['id'],'code':a['code'],'name':a['name'],'balance_fen':bal.get(a['id'],0),'parent_id':a['parent_id']} for a in rows if a['kind']==kind]
        check=balance_check(c,lid,as_of)
        return {'assets':tree('asset'),'liabilities':tree('liability'),'equity':tree('equity'),'check':check}

@app.get('/api/reports/net-worth')
def net_worth_report(year:Optional[int]=None,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];rows=[];prev={'assets_fen':0,'liabilities_fen':0,'net_assets_fen':0}
        months=[r['m'] for r in c.execute("SELECT DISTINCT substr(txn_date,1,7) m FROM vouchers WHERE ledger_id=? AND status='posted' ORDER BY m",(lid,))]
        for m in months:
            chk=balance_check(c,lid,m+'-31');inc,exp=p_and_l(c,lid,month=m)
            if year is None or int(m[:4])==year: rows.append({'month':m,**chk,'income_fen':inc,'expense_fen':exp,'surplus_fen':inc-exp,'assets_change_fen':chk['assets_fen']-prev['assets_fen'],'liabilities_change_fen':chk['liabilities_fen']-prev['liabilities_fen'],'net_assets_change_fen':chk['net_assets_fen']-prev['net_assets_fen']})
            prev={'assets_fen':chk['assets_fen'],'liabilities_fen':chk['liabilities_fen'],'net_assets_fen':chk['net_assets_fen']}
        return rows

@app.get('/api/reports/net-worth/{month}')
def net_worth_detail(month:str,ctx=Depends(current)):
    if len(month)!=7 or month[4]!='-':raise HTTPException(400,'月份格式应为 YYYY-MM')
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];end=month+'-31';bal=account_balances(c,lid,end);rows=account_rows(c,lid,True)
        vouchers=[dict(x) for x in c.execute("SELECT * FROM vouchers WHERE ledger_id=? AND status='posted' AND substr(txn_date,1,7)=? ORDER BY txn_date,id",(lid,month))]
        for v in vouchers:v['kind']='opening' if v.get('kind')=='adjust_balance' else v.get('kind'); v.pop('status',None); v.pop('unposted_at',None); v['lines']=api_lines(c,lid,v['id'])
        return {'month':month,'check':balance_check(c,lid,end),'accounts':[{**a,'balance_fen':bal.get(a['id'],0)} for a in rows],'vouchers':vouchers}

@app.get('/api/reports/yearly/{year}')
def yearly_report(year:int,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);row=c.execute('SELECT snapshot_json,sha256 FROM year_snapshots WHERE ledger_id=? AND year=?',(ctx['ledger_id'],year)).fetchone()
        if not row:raise HTTPException(404,'该年度尚未封存')
        if hashlib.sha256(row['snapshot_json'].encode()).hexdigest()!=row['sha256']:raise HTTPException(500,'年度快照校验失败')
        return json.loads(row['snapshot_json'])

@app.get('/api/v1/reports/trend')
def api_v1_trend(year:int,ctx=Depends(current)):
    with db() as c:
        lid=ctx['ledger_id']; out=[]
        for mo in range(1,13):
            m=f'{year}-{mo:02d}'; import calendar; end=f"{m}-{calendar.monthrange(year,mo)[1]:02d}"; b=balance_check(c,lid,end)
            out.append({'month':m,'assets_fen':b['assets_fen'],'liabilities_fen':b['liabilities_fen'],'net_assets_fen':b['net_assets_fen']})
        return {'year':year,'months':out}

@app.get('/api/v1/reports/expenses')
def api_v1_expenses(month:str,ctx=Depends(current)):
    with db() as c:
        lid=ctx['ledger_id']; year=month[:4]
        rows=c.execute("SELECT c.id,c.parent_id,c.code,c.name,COALESCE(SUM(CASE WHEN substr(v.txn_date,1,7)=? THEN v.amount_fen ELSE 0 END),0) month_fen,COALESCE(SUM(CASE WHEN substr(v.txn_date,1,4)=? THEN v.amount_fen ELSE 0 END),0) year_fen FROM categories c LEFT JOIN vouchers v ON v.category_id=c.id AND v.ledger_id=c.ledger_id AND v.kind='expense' AND v.status='posted' WHERE c.ledger_id=? AND (c.active=1 OR c.deleted_at IS NOT NULL) AND c.kind='expense' GROUP BY c.id ORDER BY c.code",(month,year,lid)).fetchall()
        items=[dict(x) for x in rows]; byid={x['id']:x for x in items}
        for x in sorted(items,key=lambda z:len(z['code']),reverse=True):
            if x['parent_id'] in byid:
                byid[x['parent_id']]['month_fen']+=x['month_fen']; byid[x['parent_id']]['year_fen']+=x['year_fen']
        leaves=[x for x in items if not any(y['parent_id']==x['id'] for y in items)]; total=sum(int(x['month_fen']) for x in leaves)
        return {'month':month,'items':[dict(x,share=(int(x['month_fen'])/total if total else 0)) for x in items]}

@app.get('/api/reports/expense-ranking')
def expense_ranking(month:str=date.today().strftime('%Y-%m'),ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];return [dict(r) for r in c.execute('''SELECT c.id,c.code,c.name,COALESCE(SUM(v.amount_fen),0) amount_fen FROM categories c JOIN vouchers v ON v.category_id=c.id AND v.ledger_id=c.ledger_id AND v.status='posted' WHERE c.ledger_id=? AND (c.active=1 OR c.deleted_at IS NOT NULL) AND c.kind='expense' AND substr(v.txn_date,1,7)=? AND v.kind='expense' GROUP BY c.id ORDER BY amount_fen DESC''',(lid,month))]

@app.post('/api/closings')
def close_month(d:CloseIn,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx); lid=ctx['ledger_id']; m=d.month
        import calendar
        try: y,mo=map(int,m.split('-')); last=calendar.monthrange(y,mo)[1]
        except Exception: raise HTTPException(400,'月份格式应为 YYYY-MM')
        end=f'{m}-{last:02d}'
        has_month=c.execute("SELECT 1 FROM vouchers WHERE ledger_id=? AND status='posted' AND is_system=0 AND substr(txn_date,1,7)=? LIMIT 1",(lid,m)).fetchone()
        old=c.execute('SELECT * FROM closings WHERE ledger_id=? AND month=?',(lid,m)).fetchone()
        prior=c.execute('SELECT MAX(month) FROM closings WHERE ledger_id=?',(lid,)).fetchone()[0]
        if not old:
            if prior:
                py,pm=map(int,prior.split('-')); expected=f'{py+1}-01' if pm==12 else f'{py}-{pm+1:02d}'
                if m!=expected: raise HTTPException(409,f'必须按月份顺延，先结账 {expected}')
            else:
                expected=c.execute("SELECT MIN(substr(txn_date,1,7)) FROM vouchers WHERE ledger_id=? AND status='posted' AND is_system=0",(lid,)).fetchone()[0]
                if not expected: raise HTTPException(409,'账本没有业务凭证，不能开始结账')
                if m!=expected: raise HTTPException(409,f'必须从最早有凭证的月份 {expected} 开始结账')
            current_month=date.today().strftime('%Y-%m')
            if not has_month and m>current_month: raise HTTPException(409,'未来月份没有业务凭证，不能结账')
        if old and not old['needs_recalc']: return {'month':m,'already_closed':True,'closed':True,'message':'已结平'}
        # Re-close only the currently unclosed category balance. Existing closing vouchers remain intact.
        vid=new_voucher(c,lid,'monthly_close',end,0,'结转本月 '+m,is_system=True)
        cats=c.execute("SELECT c.id,c.kind,COALESCE(SUM(CASE WHEN v.id IS NOT NULL THEN -j.signed_fen ELSE 0 END),0) bal FROM categories c LEFT JOIN journal_lines j ON j.category_id=c.id AND j.ledger_id=c.ledger_id LEFT JOIN vouchers v ON v.id=j.voucher_id AND v.status='posted' AND v.txn_date<=? WHERE c.ledger_id=? GROUP BY c.id",(end,lid)).fetchall()
        profit=c.execute("SELECT id FROM accounts WHERE ledger_id=? AND code='3002'",(lid,)).fetchone()['id']
        for x in cats:
            b=int(x['bal'])
            if b>0: add_line(c,lid,vid,category_id=x['id'],debit=b); add_line(c,lid,vid,account_id=profit,credit=b)
            elif b<0: add_line(c,lid,vid,account_id=profit,debit=-b); add_line(c,lid,vid,category_id=x['id'],credit=-b)
        has_lines=c.execute('SELECT 1 FROM journal_lines WHERE voucher_id=?',(vid,)).fetchone()
        if has_lines: post_lines(c,lid,vid)
        else: c.execute('DELETE FROM vouchers WHERE id=?',(vid,)); vid=None
        c.execute('INSERT INTO closings(ledger_id,month,voucher_id,closed_at,needs_recalc) VALUES(?,?,?,?,0) ON CONFLICT(ledger_id,month) DO UPDATE SET voucher_id=excluded.voucher_id,closed_at=excluded.closed_at,needs_recalc=0',(lid,m,vid,now()))
        annual=None
        chk=balance_check(c,lid,end)
        if chk['diff_fen']!=0: raise HTTPException(409,'结账后账务校验不平，操作已回滚')
        audit(c,lid,'closing',m,'close_or_reclose',None,{'voucher_id':vid,'yearly_voucher_id':annual},actor=ctx['username'],voucher_id=vid)
        return {'month':m,'voucher_id':vid,'yearly_voucher_id':annual,'closed':True,'already_closed':False,'message':'已结平' if vid is None and annual is None else '结账完成','balance_check':chk}

@app.post('/api/closings/{month}/recalc')
def recalc_month(month:str,ctx=Depends(current)):
    with db() as c: ledger(c,ctx); c.execute('UPDATE closings SET needs_recalc=1 WHERE ledger_id=? AND month=?',(ctx['ledger_id'],month))
    return close_month(CloseIn(month=month),ctx)

@app.delete('/api/closings/{month}')
def reverse_close(month:str,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx); lid=ctx['ledger_id']; latest=c.execute('SELECT MAX(month) FROM closings WHERE ledger_id=?',(lid,)).fetchone()[0]
        if latest!=month: raise HTTPException(409,'只能从最新已结月份开始反结账')
        row=c.execute('SELECT * FROM closings WHERE ledger_id=? AND month=?',(lid,month)).fetchone()
        if not row: raise HTTPException(404,'该月份尚未结账')
        if c.execute('SELECT 1 FROM yearly_closings WHERE ledger_id=? AND year=?',(lid,int(month[:4]))).fetchone():
            raise HTTPException(409,'该年度已经过年结，请先反年结，再反月结')
        # A re-close is a delta voucher, so reverse every monthly close voucher for this month.
        month_ids=[x['id'] for x in c.execute("SELECT id FROM vouchers WHERE ledger_id=? AND is_system=1 AND kind='monthly_close' AND substr(txn_date,1,7)=?",(lid,month))]
        year_ids=[]
        if month.endswith('-12'):
            y=int(month[:4]); c.execute('DELETE FROM yearly_closings WHERE ledger_id=? AND year=?',(lid,y)); c.execute('DELETE FROM year_snapshots WHERE ledger_id=? AND year=?',(lid,y))
            year_ids=[x['id'] for x in c.execute("SELECT id FROM vouchers WHERE ledger_id=? AND is_system=1 AND kind='yearly_close' AND substr(txn_date,1,4)=?",(lid,str(y)))]
        c.execute('DELETE FROM closings WHERE ledger_id=? AND month=?',(lid,month))
        all_ids=month_ids+year_ids
        if all_ids:
            c.execute("INSERT OR REPLACE INTO app_settings(ledger_id,key,value,updated_at) VALUES(?,?,?,?)",(lid,'restore_mode','1',now()))
            marks=','.join('?' for _ in all_ids)
            c.execute(f"UPDATE vouchers SET status='reversed' WHERE ledger_id=? AND id IN ({marks})",(lid,*all_ids))
            c.execute(f'DELETE FROM journal_lines WHERE ledger_id=? AND voucher_id IN ({marks})',(lid,*all_ids))
            c.execute(f'DELETE FROM vouchers WHERE ledger_id=? AND id IN ({marks})',(lid,*all_ids))
            c.execute("DELETE FROM app_settings WHERE ledger_id=? AND key='restore_mode'",(lid,))
        audit(c,lid,'closing',month,'reverse_latest',None,{'monthly_vouchers':len(month_ids),'yearly_vouchers':len(year_ids)},actor=ctx['username'])
        return {'month':month,'reversed':True,'monthly_vouchers_removed':len(month_ids),'yearly_vouchers_removed':len(year_ids)}

@app.get('/api/closings/status')
def closings_status(ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        first = c.execute("SELECT MIN(substr(txn_date,1,7)) FROM vouchers WHERE ledger_id=? AND status='posted' AND is_system=0", (lid,)).fetchone()[0]
        closed = sorted(r[0] for r in c.execute('SELECT month FROM closings WHERE ledger_id=?', (lid,)))
        if not first:
            return {'months': [], 'next': None, 'latest': None}
        y, m = map(int, first.split('-'))
        cur = date.today().strftime('%Y-%m')
        end = max(cur, closed[-1] if closed else cur)
        out = []
        while f'{y}-{m:02d}' <= end:
            mm = f'{y}-{m:02d}'
            out.append({'month': mm, 'closed': mm in closed})
            m += 1
            if m > 12: y += 1; m = 1
        nxt = next((x['month'] for x in out if not x['closed']), None)
        return {'months': out, 'next': nxt, 'latest': closed[-1] if closed else None}

@app.get('/api/closings')
def list_closings(ctx=Depends(current)):
    with db() as c:ledger(c,ctx);return [dict(x) for x in c.execute('SELECT * FROM closings WHERE ledger_id=? ORDER BY month DESC',(ctx['ledger_id'],))]

@app.get('/api/closings/yearly')
def list_yearly(ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx)
        return [dict(x) for x in c.execute('SELECT year,voucher_id,closed_at FROM yearly_closings WHERE ledger_id=? ORDER BY year DESC',(ctx['ledger_id'],))]

@app.post('/api/closings/yearly/{year}')
def close_year(year:int, ctx=Depends(current)):
    """过年结账：把本年利润 3002 余额转入期初净资产 3001。"""
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        if c.execute('SELECT 1 FROM yearly_closings WHERE ledger_id=? AND year=?', (lid, year)).fetchone():
            return {'year': year, 'already_closed': True, 'message': f'{year} 年已经年结'}
        end = f'{year}-12-31'
        first = c.execute("SELECT MIN(substr(txn_date,1,7)) FROM vouchers WHERE ledger_id=? AND status='posted' AND is_system=0", (lid,)).fetchone()[0]
        if not first:
            raise HTTPException(409, '账本没有业务凭证，不能年结')
        fy, fm = map(int, first.split('-'))
        start_month = fm if fy == year else 1
        closed = {r[0] for r in c.execute('SELECT month FROM closings WHERE ledger_id=?', (lid,))}
        missing = [f'{year}-{m:02d}' for m in range(start_month, 13) if f'{year}-{m:02d}' not in closed]
        if missing:
            raise HTTPException(409, '还有月份没有结账：' + '、'.join(missing))
        earlier = c.execute("SELECT MAX(CAST(substr(month,1,4) AS INTEGER)) FROM closings WHERE ledger_id=? AND substr(month,1,4)<?", (lid, str(year))).fetchone()[0]
        if earlier and not c.execute('SELECT 1 FROM yearly_closings WHERE ledger_id=? AND year=?', (lid, earlier)).fetchone():
            raise HTTPException(409, f'请先完成 {earlier} 年度结账')
        profit = c.execute("SELECT id FROM accounts WHERE ledger_id=? AND code='3002'", (lid,)).fetchone()['id']
        init = c.execute("SELECT id FROM accounts WHERE ledger_id=? AND code='3001'", (lid,)).fetchone()['id']
        amount = acct_balance(c, lid, profit, end)
        vid = new_voucher(c, lid, 'yearly_close', end, abs(amount), f'{year}年利润转入期初净资产', is_system=True)
        if amount > 0:
            add_line(c, lid, vid, account_id=profit, debit=amount); add_line(c, lid, vid, account_id=init, credit=amount)
        elif amount < 0:
            add_line(c, lid, vid, account_id=init, debit=-amount); add_line(c, lid, vid, account_id=profit, credit=-amount)
        if amount: post_lines(c, lid, vid)
        else: c.execute('DELETE FROM vouchers WHERE id=?', (vid,)); vid = None
        snap_check = balance_check(c, lid, end); ab = account_balances(c, lid, end)
        snap = {'balance': snap_check, 'accounts': [{**a, 'balance_fen': ab.get(a['id'], 0)} for a in account_rows(c, lid)], 'categories': category_rows(c, lid), 'year': year}
        raw = json.dumps(snap, ensure_ascii=False, sort_keys=True)
        c.execute('INSERT OR REPLACE INTO year_snapshots(ledger_id,year,snapshot_json,sha256,created_at) VALUES(?,?,?,?,?)', (lid, year, raw, hashlib.sha256(raw.encode()).hexdigest(), now()))
        c.execute('INSERT OR REPLACE INTO yearly_closings(ledger_id,year,voucher_id,closed_at) VALUES(?,?,?,?)', (lid, year, vid, now()))
        audit(c, lid, 'closing', year, 'year_close', None, {'voucher_id': vid, 'amount_fen': amount}, actor=ctx['username'], voucher_id=vid)
        return {'year': year, 'voucher_id': vid, 'amount_fen': amount, 'closed': True, 'message': f'{year} 年结完成'}

@app.delete('/api/closings/yearly/{year}')
def reverse_year(year:int, ctx=Depends(current)):
    """反年结：只允许最新年度。"""
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        latest = c.execute('SELECT MAX(year) FROM yearly_closings WHERE ledger_id=?', (lid,)).fetchone()[0]
        if latest is None:
            raise HTTPException(404, '没有年结记录')
        if latest != year:
            raise HTTPException(409, '只能从最新年度开始反年结')
        ids = [x['id'] for x in c.execute("SELECT id FROM vouchers WHERE ledger_id=? AND is_system=1 AND kind='yearly_close' AND substr(txn_date,1,4)=?", (lid, str(year)))]
        # 先删引用凭证的子表，再删凭证
        c.execute('DELETE FROM yearly_closings WHERE ledger_id=? AND year=?', (lid, year))
        c.execute('DELETE FROM year_snapshots WHERE ledger_id=? AND year=?', (lid, year))
        c.execute('INSERT OR REPLACE INTO app_settings(ledger_id,key,value,updated_at) VALUES(?,?,?,?)', (lid, 'restore_mode', '1', now()))
        if ids:
            marks = ','.join('?' for _ in ids)
            c.execute(f'DELETE FROM journal_lines WHERE ledger_id=? AND voucher_id IN ({marks})', (lid, *ids))
            c.execute(f'DELETE FROM vouchers WHERE ledger_id=? AND id IN ({marks})', (lid, *ids))
        c.execute('DELETE FROM app_settings WHERE ledger_id=? AND key=?', (lid, 'restore_mode'))
        audit(c, lid, 'closing', year, 'year_reverse', {'vouchers': len(ids)}, None, actor=ctx['username'])
        return {'year': year, 'reversed': True}

# Ledger-scoped JSON backup with explicit row manifests; user credentials and sessions are never exported.
BACKUP_TABLES=['accounts','categories','vouchers','journal_lines','common_memos','idempotency_keys','closings','yearly_closings','year_snapshots','app_settings']
def export_ledger(c,lid):
    payload={}
    for t in BACKUP_TABLES:payload[t]=[dict(r) for r in c.execute(f'SELECT * FROM {t} WHERE ledger_id=?',(lid,))]
    return payload
def ledger_fingerprint(c,lid):
    return hashlib.sha256(json.dumps(export_ledger(c,lid),sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
def backup_bytes(c,lid):
    integrity=c.execute('PRAGMA integrity_check').fetchone()[0]
    if integrity!='ok':raise HTTPException(500,'数据库完整性检查失败，拒绝备份')
    if c.execute('PRAGMA foreign_key_check').fetchall():raise HTTPException(500,'数据库外键检查失败，拒绝备份')
    data=export_ledger(c,lid);meta={'format':'family-ledger-ledger-backup','version':4,'schema_version':4,'integrity_check':integrity,'foreign_key_check':'ok','created_at':now(),'ledger_id':lid,'counts':{k:len(v) for k,v in data.items()}}
    raw=json.dumps({'manifest':meta,'data':data},ensure_ascii=False,sort_keys=True).encode();return raw,meta

@app.post('/api/backups')
def create_backup(ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);raw,meta=backup_bytes(c,ctx['ledger_id'])
    if not BACKUP_SENTINEL.is_file():raise HTTPException(503,'独立备份盘标记不存在，拒绝写入')
    BACKUP_DIR.mkdir(parents=True,exist_ok=True);dest=BACKUP_DIR/f"family-ledger-ledger{ctx['ledger_id']}-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.json"
    if dest.exists():raise HTTPException(409,'备份文件重名')
    dest.write_bytes(raw);os.chmod(dest,0o600);return {'file':dest.name,'size_bytes':dest.stat().st_size,'sha256':hashlib.sha256(raw).hexdigest(),'counts':meta['counts']}

@app.delete('/api/backups/{filename}')
def delete_backup(filename: str, ctx=Depends(current)):
    if not re.fullmatch(r'family-ledger-ledger\d+-[0-9-]+\.json', filename):
        raise HTTPException(400, '备份文件名不合法')
    p = BACKUP_DIR / filename
    if not p.is_file():
        raise HTTPException(404, '备份文件不存在')
    p.unlink()
    return {'ok': True}


def _xlsx_bytes(sheets):
    """极简 XLSX 生成：sheets = [(名称, [[单元格...], ...]), ...]"""
    import zipfile, io
    from xml.sax.saxutils import escape
    def colname(i):
        out=''
        i+=1
        while i:
            i,r=divmod(i-1,26); out=chr(65+r)+out
        return out
    def sheet_xml(rows):
        buf=['<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
        for ri,row in enumerate(rows,1):
            buf.append(f'<row r="{ri}">')
            for ci,val in enumerate(row):
                ref=f'{colname(ci)}{ri}'
                if isinstance(val,(int,float)) and not isinstance(val,bool):
                    buf.append(f'<c r="{ref}"><v>{val}</v></c>')
                else:
                    buf.append(f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{escape(str(val))}</t></is></c>')
            buf.append('</row>')
        buf.append('</sheetData></worksheet>')
        return ''.join(buf)
    mem=io.BytesIO()
    with zipfile.ZipFile(mem,'w',zipfile.ZIP_DEFLATED) as z:
        ct='<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        for i in range(1,len(sheets)+1):
            ct+=f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
        ct+='</Types>'
        z.writestr('[Content_Types].xml',ct)
        z.writestr('_rels/.rels','<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        wb='<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
        rels='<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        for i,(name,rows) in enumerate(sheets,1):
            safe=escape(name)[:31]
            wb+=f'<sheet name="{safe}" sheetId="{i}" r:id="rId{i}"/>'
            rels+=f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
            z.writestr(f'xl/worksheets/sheet{i}.xml',sheet_xml(rows))
        wb+='</sheets></workbook>'
        rels+='</Relationships>'
        z.writestr('xl/workbook.xml',wb)
        z.writestr('xl/_rels/workbook.xml.rels',rels)
    return mem.getvalue()

KIND_CN={'expense':'支出','income':'收入','transfer':'转账','journal':'凭证','opening':'期初余额','adjust_balance':'期初余额','monthly_close':'月结','yearly_close':'年结'}

def _ledger_sheet_rows(c, lid, subject, start, end):
    """返回 (sheet 名, 行数据) ；start/end 为空时按全部日期。"""
    typ, _, sid_s = subject.partition(':')
    try: sid = int(sid_s)
    except Exception: raise HTTPException(400, '科目参数不正确')
    s2 = start or '0000-01-01'; e2 = end or '9999-12-31'
    if typ == 'category':
        node = c.execute('SELECT id,code,name,kind FROM categories WHERE ledger_id=? AND id=?', (lid, sid)).fetchone()
        col = 'category_id'; sign = 1 if (node and node['kind'] == 'expense') else -1
        label = '费用' if sign == 1 else '收入'
    else:
        node = c.execute('SELECT id,code,name,kind FROM accounts WHERE ledger_id=? AND id=?', (lid, sid)).fetchone()
        col = 'account_id'; sign = -1 if (node and node['kind'] == 'liability') else 1
        label = {'asset':'资产','liability':'负债','equity':'净资产'}.get(node['kind'] if node else '', '资产')
    if not node: raise HTTPException(404, '科目不存在')
    opening = c.execute(f"SELECT COALESCE(SUM(j.signed_fen),0) FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.{col}=? AND v.ledger_id=? AND v.status='posted' AND v.txn_date<?", (sid, lid, s2)).fetchone()[0]
    raw = c.execute(f"SELECT v.id vid, v.txn_date, COALESCE(NULLIF(TRIM(j.memo),''), (SELECT GROUP_CONCAT(m, ' / ') FROM (SELECT DISTINCT TRIM(j2.memo) m FROM journal_lines j2 WHERE j2.voucher_id=v.id AND TRIM(COALESCE(j2.memo,''))<>'')), NULLIF(TRIM(v.memo),''), '') memo, j.debit_fen d, j.credit_fen cr FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.{col}=? AND v.ledger_id=? AND v.status='posted' AND v.txn_date BETWEEN ? AND ? ORDER BY v.txn_date, v.id, j.line_order", (sid, lid, s2, e2)).fetchall()
    no_map = {}; cnt = {}
    for r in c.execute('SELECT id, txn_date, vno FROM vouchers WHERE ledger_id=? ORDER BY txn_date, id', (lid,)):
        if r['vno'] is not None: no_map[r['id']] = r['vno']; continue
        m = r['txn_date'][:7]; cnt[m] = cnt.get(m, 0) + 1; no_map[r['id']] = cnt[m]
    period = (start + ' 至 ' + end) if (start or end) else '全部日期'
    rows = [[f"{node['code']} {node['name']}（{label}）账册  {period}"],
            ['期初余额', '', '', '', '', round(sign*opening/100, 2)],
            ['编号','时间','摘要','借方发生额（元）','贷方发生额（元）','余额（元）']]
    bal = opening
    for r in raw:
        bal += (r['d'] or 0) - (r['cr'] or 0)
        rows.append([no_map.get(r['vid'], ''), r['txn_date'], r['memo'], round((r['d'] or 0)/100, 2), round((r['cr'] or 0)/100, 2), round(sign*bal/100, 2)])
    import re as _re
    sheet = _re.sub(r'[\[\]\:\*\?\/\\]', '', f"{node['code']} {node['name']}")[:31] or '账册'
    return sheet, rows

def _xlsx_headers(fname):
    from urllib.parse import quote
    return {'Content-Disposition': f"attachment; filename=export.xlsx; filename*=UTF-8''{quote(fname)}", 'Cache-Control': 'no-store'}

@app.get('/api/export/ledger.xlsx')
def export_ledger_xlsx(subject: str, start: Optional[str] = None, end: Optional[str] = None, ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx); lid = ctx['ledger_id']
        name, rows = _ledger_sheet_rows(c, lid, subject, start, end)
        data = _xlsx_bytes([(name, rows)])
    period = (f"-{start}至{end}" if (start and end) else (f"-{start}" if start else (f"-至{end}" if end else "")))
    fname = f"{name}-账册{period}.xlsx"
    return Response(content=data, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers=_xlsx_headers(fname))

@app.get('/api/export/xlsx')
def export_xlsx(start: Optional[str] = None, end: Optional[str] = None, subjects: Optional[str] = None, subject: Optional[str] = None, ctx=Depends(current)):
    subs = [x.strip() for x in (subjects or subject or '').split(',') if x.strip()]
    if subs:
        with db() as c:
            ledger(c, ctx); lid = ctx['ledger_id']
            sheets = []; used = set()
            for sub in subs:
                nm, rows = _ledger_sheet_rows(c, lid, sub, start, end)
                base = nm; k = 2
                while nm in used:
                    nm = (base[:28] + '_' + str(k)); k += 1
                used.add(nm); sheets.append((nm, rows))
            data = _xlsx_bytes(sheets)
        period = (f"-{start}至{end}" if (start and end) else (f"-{start}" if start else (f"-至{end}" if end else "")))
        fname = f"账册-{len(subs)}个科目{period}.xlsx"
        return Response(content=data, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers=_xlsx_headers(fname))
    with db() as c:
        ledger(c,ctx); lid=ctx['ledger_id']
        cond = ""; dparams = []
        if start: cond += " AND txn_date>=?"; dparams.append(start)
        if end: cond += " AND txn_date<=?"; dparams.append(end)
        no_map={}; cnt={}
        for r in c.execute('SELECT id,txn_date,vno FROM vouchers WHERE ledger_id=? ORDER BY txn_date,id',(lid,)):
            if r['vno'] is not None: no_map[r['id']]=r['vno']; continue
            m=r['txn_date'][:7]; cnt[m]=cnt.get(m,0)+1; no_map[r['id']]=cnt[m]
        vs=c.execute("SELECT id,txn_date,kind,amount_fen,COALESCE(memo,'') memo FROM vouchers WHERE ledger_id=? AND status='posted'"+cond+" ORDER BY txn_date,id",[lid]+dparams).fetchall()
        vrows=[['凭证编号','日期','类型','摘要','金额（元）']]
        lrows=[['凭证编号','日期','类型','摘要','科目编码','科目名称','借方发生额（元）','贷方发生额（元）']]
        for v in vs:
            no=no_map.get(v['id'],''); d=v['txn_date']; k=KIND_CN.get(v['kind'],v['kind'])
            vrows.append([no,d,k,v['memo'],round(v['amount_fen']/100,2)])
            for l in c.execute("""SELECT j.*, COALESCE(a.code,j.account_code_snapshot) cur_acode, COALESCE(a.name,j.account_name_snapshot) cur_aname,
                COALESCE(ct.code,j.category_code_snapshot) cur_ccode, COALESCE(ct.name,j.category_name_snapshot) cur_cname
                FROM journal_lines j LEFT JOIN accounts a ON a.id=j.account_id AND a.ledger_id=j.ledger_id
                LEFT JOIN categories ct ON ct.id=j.category_id AND ct.ledger_id=j.ledger_id
                WHERE j.voucher_id=? ORDER BY j.line_order""",(v['id'],)):
                code=l['cur_acode'] or l['cur_ccode'] or ''
                name=l['cur_aname'] or l['cur_cname'] or ''
                lrows.append([no,d,k,l['memo'] or v['memo'],code,name,round((l['debit_fen'] or 0)/100,2),round((l['credit_fen'] or 0)/100,2)])
        last=end or (vs[-1]['txn_date'] if vs else date.today().isoformat())
        brows=[['科目编码','科目名称','类别','余额（元）','方向']]
        for a in c.execute("SELECT id,code,name,kind FROM accounts WHERE ledger_id=? AND code NOT IN ('10','20','30') ORDER BY code",(lid,)):
            sv=sum((r[0] or 0) for r in c.execute("SELECT j.signed_fen FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.account_id=? AND v.status='posted' AND v.txn_date<=?",(a['id'],last)))
            kind={'asset':'资产','liability':'负债','equity':'净资产'}.get(a['kind'],a['kind'])
            if a['kind']=='asset': val=round(sv/100,2); direction='借'
            else: val=round(-sv/100,2); direction='贷'
            brows.append([a['code'],a['name'],kind,val,direction])
        for a in c.execute("SELECT id,code,name,kind FROM categories WHERE ledger_id=? ORDER BY code",(lid,)):
            sv=sum((r[0] or 0) for r in c.execute("SELECT j.signed_fen FROM journal_lines j JOIN vouchers v ON v.id=j.voucher_id WHERE j.category_id=? AND v.status='posted' AND v.txn_date<=?",(a['id'],last)))
            kind='收入' if a['kind']=='income' else '费用'
            val=round(-sv/100,2) if a['kind']=='income' else round(sv/100,2)
            brows.append([a['code'],a['name'],kind,val,'贷' if a['kind']=='income' else '借'])
        raw=_xlsx_bytes([('分录明细',lrows),('凭证一览',vrows),('账户科目余额',brows)])
    fname=f"家庭账本-{datetime.now().strftime('%Y%m%d-%H%M')}.xlsx"
    return Response(content=raw, media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', headers=_xlsx_headers(fname))

@app.get('/api/backups/export')
def export_backup_file(ctx=Depends(current)):
    with db() as c:
        ledger(c, ctx)
        raw, meta = backup_bytes(c, ctx['ledger_id'])
    name = f"family-ledger-ledger{ctx['ledger_id']}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    return Response(content=raw, media_type='application/json',
                    headers={'Content-Disposition': f'attachment; filename="{name}"'})


@app.post('/api/backups/upload')
async def upload_backup(request: Request, ctx=Depends(current)):
    raw = await request.body()
    if len(raw) > 50 * 1024 * 1024:
        raise HTTPException(413, '备份文件太大')
    name = f"family-ledger-ledger{ctx['ledger_id']}-upload-{datetime.now().strftime('%Y%m%d-%H%M%S-%f')}.json"
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    dest = BACKUP_DIR / name
    dest.write_bytes(raw); os.chmod(dest, 0o600)
    return preview_restore(name, ctx)


@app.get('/api/backups')
def list_backups(ctx=Depends(current)):
    files=sorted(BACKUP_DIR.glob(f'family-ledger-ledger{ctx["ledger_id"]}-*.json'),key=lambda p:p.stat().st_mtime,reverse=True) if BACKUP_DIR.exists() else []
    out=[]
    for p in files:
        try:
            obj=json.loads(p.read_text());out.append({'file':p.name,'size_bytes':p.stat().st_size,'modified':datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec='seconds'),'counts':obj['manifest']['counts'],'sha256':hashlib.sha256(p.read_bytes()).hexdigest()})
        except Exception:out.append({'file':p.name,'size_bytes':p.stat().st_size,'integrity':'invalid'})
    return out

def backup_data_summary(data):
    accounts={r['id']:r for r in data['accounts']};categories={r['id']:r for r in data['categories']}
    vouchers={r['id']:r for r in data['vouchers'] if r['status']=='posted'}
    account_own={i:0 for i in accounts};category_own={i:0 for i in categories}
    for line in data['journal_lines']:
        if line['voucher_id'] not in vouchers:continue
        if line['account_id'] in accounts:
            a=accounts[line['account_id']];signed=int(line.get('signed_fen',int(line.get('debit_fen',0))-int(line.get('credit_fen',0)))); account_own[a['id']]+=(signed if a['kind']=='asset' else -signed)
        if line['category_id'] in categories:
            cat=categories[line['category_id']];signed=int(line.get('signed_fen',int(line.get('debit_fen',0))-int(line.get('credit_fen',0)))); category_own[cat['id']]+=(-signed if cat['kind']=='income' else signed)
    assets=sum(account_own[i] for i,a in accounts.items() if a['kind']=='asset')
    liabilities=sum(account_own[i] for i,a in accounts.items() if a['kind']=='liability')
    equity=sum(account_own[i] for i,a in accounts.items() if a['kind']=='equity')
    pnl=sum(category_own[i] if cat['kind']=='income' else -category_own[i] for i,cat in categories.items());net=equity+pnl
    account_summary=[]
    for a in sorted(data['accounts'],key=lambda x:x['code']):
        bal=sum(v for i,v in account_own.items() if accounts[i]['code'].startswith(a['code']))
        account_summary.append({'code':a['code'],'name':a['name'],'kind':a['kind'],'active':bool(a['active']),'deleted':bool(a.get('deleted_at')),'balance_fen':bal})
    category_summary=[]
    for cat in sorted(data['categories'],key=lambda x:x['code']):
        bal=sum(v for i,v in category_own.items() if categories[i]['code'].startswith(cat['code']))
        category_summary.append({'code':cat['code'],'name':cat['name'],'kind':cat['kind'],'active':bool(cat['active']),'deleted':bool(cat.get('deleted_at')),'balance_fen':bal})
    memos=sorted(data['common_memos'],key=lambda x:(-x['use_count'],x['memo']))
    return {'balance_check':{'assets_fen':assets,'liabilities_fen':liabilities,'net_assets_fen':net,'diff_fen':assets-liabilities-net},'accounts':account_summary,'categories':category_summary,'memos':memos[:30]}

@app.post('/api/backups/{filename}/preview')
def preview_restore(filename:str,ctx=Depends(current)):
    if '/' in filename or '\\' in filename or not filename.startswith(f'family-ledger-ledger{ctx["ledger_id"]}-'):raise HTTPException(400,'备份文件名无效')
    path=BACKUP_DIR/filename
    if not path.is_file():raise HTTPException(404,'备份不存在')
    raw=path.read_bytes();sha=hashlib.sha256(raw).hexdigest()
    try:obj=json.loads(raw);m=obj['manifest'];data=obj['data']
    except Exception:raise HTTPException(400,'备份文件格式错误')
    if m.get('format')!='family-ledger-ledger-backup' or m.get('version') not in (3,4) or m.get('schema_version') not in (3,4):raise HTTPException(400,'备份版本不兼容')
    if m.get('integrity_check')!='ok' or m.get('foreign_key_check')!='ok':raise HTTPException(400,'备份完整性标记无效')
    if m.get('ledger_id')!=ctx['ledger_id']:raise HTTPException(400,'备份不属于当前账本')
    if any(not isinstance(data.get(t),list) for t in BACKUP_TABLES):raise HTTPException(400,'备份内容不完整')
    for line in data['journal_lines']:
        if 'signed_fen' not in line: line['signed_fen']=int(line.get('debit_fen',0))-int(line.get('credit_fen',0))
    if any(row.get('ledger_id')!=ctx['ledger_id'] for table in BACKUP_TABLES for row in data[table]):raise HTTPException(400,'备份中存在跨账本数据')
    if m.get('counts')!={k:len(v) for k,v in data.items()}:raise HTTPException(400,'备份清单数量与实际数据不一致')
    with db() as c:
        ledger(c,ctx);fp=ledger_fingerprint(c,ctx['ledger_id']);pid=secrets.token_urlsafe(24);exp=(datetime.now().astimezone()+timedelta(minutes=10)).isoformat(timespec='seconds')
        c.execute('INSERT INTO restore_previews(id,ledger_id,backup_file,sha256,ledger_fingerprint,expires_at) VALUES(?,?,?,?,?,?)',(pid,ctx['ledger_id'],filename,sha,fp,exp))
    return {'preview_id':pid,'file':filename,'sha256':sha,'created_at':m['created_at'],'counts':m['counts'],'summary':backup_data_summary(data),'current_ledger_will_be_replaced':True,'expires_in_minutes':10}

@app.post('/api/backups/restore')
def restore_backup(d:RestoreIn,ctx=Depends(current)):
    if not BACKUP_SENTINEL.is_file():raise HTTPException(503,'独立备份盘标记不存在，拒绝恢复')
    with db() as c:
        ledger(c,ctx);p=c.execute('SELECT * FROM restore_previews WHERE id=? AND ledger_id=?',(d.preview_id,ctx['ledger_id'])).fetchone()
        if not p or p['expires_at']<now():raise HTTPException(409,'还原预览已过期，请重新预览')
        if ledger_fingerprint(c,ctx['ledger_id'])!=p['ledger_fingerprint']:raise HTTPException(409,'预览后账本发生变化，拒绝恢复，请重新预览')
        path=BACKUP_DIR/p['backup_file'];raw=path.read_bytes()
        if hashlib.sha256(raw).hexdigest()!=p['sha256']:raise HTTPException(400,'备份校验失败')
        obj=json.loads(raw);data=obj['data'];lid=ctx['ledger_id']
        for line in data['journal_lines']:
            if 'signed_fen' not in line: line['signed_fen']=int(line.get('debit_fen',0))-int(line.get('credit_fen',0))
        # Safety backup before destructive replacement.
        safety,meta=backup_bytes(c,lid);safety_path=BACKUP_DIR/f'family-ledger-ledger{lid}-safety-{datetime.now().strftime("%Y%m%d-%H%M%S-%f")}.json';safety_path.write_bytes(safety);os.chmod(safety_path,0o600)
        c.execute('INSERT OR REPLACE INTO app_settings(ledger_id,key,value,updated_at) VALUES(?,?,?,?)',(lid,'restore_mode','1',now()))
        order=['journal_lines','closings','yearly_closings','vouchers','idempotency_keys','year_snapshots','common_memos']
        for t in order:c.execute(f'DELETE FROM {t} WHERE ledger_id=?',(lid,))
        for t in ['categories','accounts']:
            ids=[r[0] for r in c.execute(f'SELECT id FROM {t} WHERE ledger_id=? ORDER BY length(code) DESC,id DESC',(lid,))]
            for nid in ids:c.execute(f'DELETE FROM {t} WHERE id=?',(nid,))
        # Restore rows with original IDs; detect collisions with another ledger and fail atomically.
        for t in ['accounts','categories','vouchers','journal_lines','common_memos','idempotency_keys','closings','yearly_closings','year_snapshots']:
            for row in data[t]:
                cols=list(row.keys());vals=[row[k] for k in cols]
                try:c.execute(f"INSERT INTO {t}({','.join(cols)}) VALUES({','.join('?' for _ in cols)})",vals)
                except sqlite3.IntegrityError as e:raise HTTPException(409,f'恢复冲突，已回滚：{t} / {e}')
        c.execute('DELETE FROM app_settings WHERE ledger_id=?',(lid,))
        for row in data['app_settings']:
            cols=list(row.keys());vals=[row[k] for k in cols]
            c.execute(f"INSERT INTO app_settings({','.join(cols)}) VALUES({','.join('?' for _ in cols)})",vals)
        # Normalize V0.3 backups to the V1 ledger contract after restore.
        c.execute("UPDATE vouchers SET status='posted',posted_at=COALESCE(posted_at,created_at) WHERE ledger_id=? AND status='draft' AND id IN (SELECT voucher_id FROM journal_lines WHERE ledger_id=? GROUP BY voucher_id HAVING COUNT(*)>=2 AND COALESCE(SUM(signed_fen),0)=0)",(lid,lid))
        c.execute("DELETE FROM journal_lines WHERE ledger_id=? AND voucher_id IN (SELECT id FROM vouchers WHERE ledger_id=? AND status='draft')",(lid,lid))
        c.execute("DELETE FROM vouchers WHERE ledger_id=? AND status='draft'",(lid,))
        c.execute("UPDATE accounts SET name='应收账款' WHERE ledger_id=? AND code='1003' AND name='其他应收'",(lid,))
        c.execute("UPDATE accounts SET name='应付账款' WHERE ledger_id=? AND code='2002' AND name='其他应付'",(lid,))
        c.execute("DELETE FROM accounts WHERE ledger_id=? AND code='40' AND NOT EXISTS (SELECT 1 FROM journal_lines j WHERE j.account_id=accounts.id)",(lid,))
        c.execute("INSERT OR REPLACE INTO app_settings(ledger_id,key,value,updated_at) VALUES(?,?,?,?)",(lid,'schema_version','4',now()))
        fk=c.execute('PRAGMA foreign_key_check').fetchall()
        if fk:raise HTTPException(409,'恢复后外键校验失败，已回滚')
        bad=c.execute("SELECT v.id FROM vouchers v LEFT JOIN journal_lines j ON j.voucher_id=v.id AND j.ledger_id=v.ledger_id WHERE v.ledger_id=? GROUP BY v.id HAVING COUNT(j.id)<2 OR COALESCE(SUM(j.signed_fen),0)!=0 LIMIT 1",(lid,)).fetchone()
        if bad:raise HTTPException(409,f'恢复后凭证 {bad[0]} 分录不平，已回滚')
        check=balance_check(c,lid)
        if check['diff_fen']!=0:raise HTTPException(409,'恢复后资产负债校验不平，已回滚')
        c.execute('DELETE FROM restore_previews WHERE id=?',(d.preview_id,));c.execute('UPDATE ledgers SET revision=revision+1 WHERE id=?',(lid,));audit(c,lid,'ledger',lid,'restore',None,{'backup_file':p['backup_file'],'safety_backup':safety_path.name,'balance_check':check},actor=ctx['username'])
    return {'restored':True,'safety_backup':safety_path.name}


@app.get('/api/memos')
def get_memos(ctx=Depends(current)):
    with db() as c: ledger(c,ctx); return [dict(x) for x in c.execute('SELECT * FROM common_memos WHERE ledger_id=? ORDER BY last_used DESC',(ctx['ledger_id'],))]

@app.patch('/api/memos/{memo_id}')
def rename_memo(memo_id:int, data:dict, ctx=Depends(current)):
    memo=str(data.get('memo','')).strip()
    if not memo or len(memo)>200: raise HTTPException(400,'摘要不能为空且不超过200字')
    with db() as c:
        ledger(c,ctx)
        row=c.execute('SELECT * FROM common_memos WHERE ledger_id=? AND id=?',(ctx['ledger_id'],memo_id)).fetchone()
        if not row: raise HTTPException(404,'摘要不存在')
        if c.execute('SELECT 1 FROM common_memos WHERE ledger_id=? AND memo=? AND id<>?',(ctx['ledger_id'],memo,memo_id)).fetchone():
            raise HTTPException(409,'已有同名摘要')
        c.execute('UPDATE common_memos SET memo=? WHERE id=?',(memo,memo_id))
        return {'ok':True,'memo':memo}

@app.delete('/api/memos/{memo_id}')
def delete_memo(memo_id:int,ctx=Depends(current)):
    with db() as c: ledger(c,ctx); c.execute('DELETE FROM common_memos WHERE ledger_id=? AND id=?',(ctx['ledger_id'],memo_id)); return {'ok':True}

class PasswordIn(BaseModel): old_password:str; new_password:str=Field(min_length=8,max_length=200)
@app.post('/api/password')
def change_password(d:PasswordIn,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx); u=c.execute('SELECT * FROM users WHERE id=?',(ctx['user_id'],)).fetchone()
        if not verify_password(d.old_password,u['password_hash']): raise HTTPException(400,'当前密码不正确')
        c.execute('UPDATE users SET password_hash=? WHERE id=?',(pbkdf_hash(d.new_password),ctx['user_id']))
        c.execute('UPDATE client_sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL',(now(),ctx['user_id']))
    return {'ok':True,'message':'密码已修改，请重新登录'}

@app.get('/api/search/transactions')
def search_transactions(q:str,offset:int=0,limit:int=100,ctx=Depends(current)):
    term=q.strip()
    if not term:return {'total':0,'items':[]}
    offset=max(0,offset); limit=max(1,min(limit,200))
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];like='%'+term+'%';params=[lid,like,like,like,like]
        amount=None
        try:amount=int((Decimal(term)*100).quantize(Decimal('1'),rounding=ROUND_HALF_UP))
        except Exception:pass
        where="WHERE ledger_id=? AND is_system=0 AND status='posted' AND (COALESCE(memo,'') LIKE ? OR EXISTS(SELECT 1 FROM journal_lines j WHERE j.voucher_id=vouchers.id AND COALESCE(j.memo,'') LIKE ?) OR CAST(amount_fen AS TEXT) LIKE ? OR CAST(ABS(amount_fen) AS TEXT) LIKE ?"
        if amount is not None:where+=' OR amount_fen=?';params.append(amount)
        where+=' )'
        total=c.execute('SELECT COUNT(*) FROM vouchers '+where,params).fetchone()[0]
        rows=[dict(x) for x in c.execute("SELECT id,txn_date,kind,amount_fen,COALESCE(NULLIF(TRIM(memo),''),(SELECT GROUP_CONCAT(m, ' / ') FROM (SELECT DISTINCT TRIM(j.memo) m FROM journal_lines j WHERE j.voucher_id=vouchers.id AND TRIM(COALESCE(j.memo,''))<>'')),'') memo,account_id,category_id,to_account_id FROM vouchers "+where+' ORDER BY txn_date DESC,id DESC LIMIT ? OFFSET ?',params+[limit,offset])]
        for v in rows:v['kind']='opening' if v['kind']=='adjust_balance' else v['kind']
        return {'total':total,'items':rows}

@app.get('/api/search')
def search_nodes(q:str,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx);lid=ctx['ledger_id'];term=q.strip()
        if not term:return {'accounts':[],'categories':[]}
        like=term+'%';contains='%'+term+'%'
        ac=[dict(x) for x in c.execute('SELECT id,code,name,kind,parent_id FROM accounts WHERE ledger_id=? AND active=1 AND (code LIKE ? OR name LIKE ?) ORDER BY code LIMIT 30',(lid,like,contains))]
        ca=[dict(x) for x in c.execute('SELECT id,code,name,kind,parent_id FROM categories WHERE ledger_id=? AND active=1 AND (code LIKE ? OR name LIKE ?) ORDER BY code LIMIT 30',(lid,like,contains))]
        return {'accounts':ac,'categories':ca}

@app.get('/api/vouchers/{vid}/audit')
def voucher_audit(vid:int,ctx=Depends(current)):
    with db() as c:
        ledger(c,ctx)
        if not c.execute('SELECT 1 FROM vouchers WHERE ledger_id=? AND id=?',(ctx['ledger_id'],vid)).fetchone():raise HTTPException(404,'凭证不存在')
        return [dict(x) for x in c.execute('SELECT * FROM audit_logs WHERE ledger_id=? AND voucher_id=? ORDER BY id',(ctx['ledger_id'],vid))]

@app.get('/api/audit')
def audit_list(limit:int=100,ctx=Depends(current)):
    with db() as c:ledger(c,ctx);return [dict(x) for x in c.execute('SELECT * FROM audit_logs WHERE ledger_id=? ORDER BY id DESC LIMIT ?',(ctx['ledger_id'],max(1,min(limit,500))))]


# Frozen API V1 aliases for native clients. Monetary values are integer fen; journal lines expose signed amount_fen.
@app.post('/api/v1/login')
def v1_login(data:LoginIn,response:Response): return login(data,response)
@app.post('/api/v1/logout')
def v1_logout(request:Request,response:Response,ctx=Depends(current)): return logout(request,response,ctx)
@app.get('/api/v1/bootstrap')
def v1_bootstrap(ctx=Depends(current)): return bootstrap(ctx)
@app.get('/api/v1/accounts')
def v1_accounts(ctx=Depends(current)):
    with db() as c: ledger(c,ctx); return account_rows(c,ctx['ledger_id'])
@app.post('/api/v1/accounts')
def v1_create_account(d:NodeIn,ctx=Depends(current)): return create_account(d,ctx)
@app.patch('/api/v1/accounts/{nid}')
def v1_edit_account(nid:int,d:NodeEdit,ctx=Depends(current)): return edit_account(nid,d,ctx)
@app.get('/api/v1/categories')
def v1_categories(ctx=Depends(current)):
    with db() as c: ledger(c,ctx); return category_rows(c,ctx['ledger_id'])
@app.post('/api/v1/categories')
def v1_create_category(d:NodeIn,ctx=Depends(current)): return create_category(d,ctx)
@app.patch('/api/v1/categories/{nid}')
def v1_edit_category(nid:int,d:NodeEdit,ctx=Depends(current)): return edit_category(nid,d,ctx)
@app.delete('/api/v1/accounts/{nid}')
def v1_delete_account(nid:int,ctx=Depends(current)): return logical_delete_account(nid,ctx)
@app.delete('/api/v1/categories/{nid}')
def v1_delete_category(nid:int,ctx=Depends(current)): return logical_delete_category(nid,ctx)
@app.post('/api/v1/vouchers')
def v1_create_voucher(d:VoucherIn,request:Request,ctx=Depends(current),idempotency_key:Optional[str]=Header(default=None,alias='Idempotency-Key')): return create_voucher(d,request,ctx,idempotency_key)
@app.get('/api/v1/vouchers/{vid}')
def v1_get_voucher(vid:int,ctx=Depends(current)): return get_voucher(vid,ctx)
@app.put('/api/v1/vouchers/{vid}')
def v1_edit_voucher(vid:int,d:VoucherIn,ctx=Depends(current)): return edit_voucher(vid,d,ctx)
@app.delete('/api/v1/vouchers/{vid}')
def v1_delete_voucher(vid:int,ctx=Depends(current)): return delete_draft(vid,ctx)
@app.get('/api/v1/vouchers')
def v1_list_vouchers(month:Optional[str]=None,ctx=Depends(current)): return transactions(month,ctx)
@app.post('/api/v1/closings')
def v1_close(d:CloseIn,ctx=Depends(current)): return close_month(d,ctx)
@app.delete('/api/v1/closings/{month}')
def v1_reverse_close(month:str,ctx=Depends(current)): return reverse_close(month,ctx)
@app.get('/api/v1/closings')
def v1_list_closings(ctx=Depends(current)): return list_closings(ctx)
@app.get('/api/v1/memos')
def v1_memos(ctx=Depends(current)): return get_memos(ctx)
@app.post('/api/v1/memos')
def v1_add_memo(data:dict,ctx=Depends(current)):
    memo=str(data.get('memo','')).strip()
    if not memo or len(memo)>200: raise HTTPException(400,'摘要不能为空且不超过200字')
    with db() as c: ledger(c,ctx); c.execute('INSERT INTO common_memos(ledger_id,memo,use_count,last_used) VALUES(?,?,1,?) ON CONFLICT(ledger_id,memo) DO UPDATE SET use_count=use_count+1,last_used=excluded.last_used',(ctx['ledger_id'],memo,now())); return {'memo':memo}
@app.delete('/api/v1/memos/{memo_id}')
def v1_delete_memo(memo_id:int,ctx=Depends(current)): return delete_memo(memo_id,ctx)
@app.get('/api/v1/reports/trend')
def v1_trend(year:int,ctx=Depends(current)): return api_v1_trend(year,ctx)
@app.get('/api/v1/reports/expenses')
def v1_expenses(month:str,ctx=Depends(current)): return api_v1_expenses(month,ctx)
@app.get('/api/v1/backups')
def v1_backups(ctx=Depends(current)): return list_backups(ctx)
@app.post('/api/v1/backups')
def v1_create_backup(ctx=Depends(current)): return create_backup(ctx)
@app.post('/api/v1/backups/{filename}/preview')
def v1_preview(filename:str,ctx=Depends(current)): return preview_restore(filename,ctx)
@app.post('/api/v1/backups/restore')
def v1_restore(d:RestoreIn,ctx=Depends(current)): return restore_backup(d,ctx)

@app.get('/api/v1/reports/balance-sheet')
def v1_balance_sheet(as_of:Optional[str]=None,ctx=Depends(current)): return balance_sheet(as_of,ctx)
@app.get('/api/v1/reports/balance-check')
def v1_balance_check(ctx=Depends(current)): return api_balance_check(ctx)
@app.get('/api/v1/reports/monthly')
def v1_monthly_report(year:Optional[int]=None,ctx=Depends(current)): return net_worth_report(year,ctx)
@app.get('/api/v1/reports/monthly/{month}')
def v1_monthly_detail(month:str,ctx=Depends(current)): return net_worth_detail(month,ctx)

@app.get('/api/v1/home')
def v1_home(month:str,ctx=Depends(current)): return home_data(month,ctx)
@app.get('/api/v1/accounts/{account_id}/transactions')
def v1_account_transactions(account_id:int,month:str,ctx=Depends(current)): return account_transactions(account_id,month,ctx)
