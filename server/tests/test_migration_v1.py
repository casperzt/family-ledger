import os, sqlite3, tempfile, unittest, subprocess, sys, json
from pathlib import Path
import base64, hashlib, secrets
ROOT=Path(__file__).resolve().parents[1]

class MigrationV1Tests(unittest.TestCase):
    def test_v02_to_v1_is_copy_only_and_balanced(self):
        with tempfile.TemporaryDirectory() as td:
            base=Path(td);src=base/'v02.db';out=base/'v1.db'
            c=sqlite3.connect(src)
            c.executescript('''
            CREATE TABLE accounts(id INTEGER PRIMARY KEY,name TEXT NOT NULL UNIQUE,kind TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL);
            CREATE TABLE categories(id INTEGER PRIMARY KEY,name TEXT NOT NULL,kind TEXT NOT NULL,parent_id INTEGER,active INTEGER NOT NULL DEFAULT 1,UNIQUE(name,kind,parent_id));
            CREATE TABLE vouchers(id INTEGER PRIMARY KEY,txn_date TEXT NOT NULL,kind TEXT NOT NULL,amount_fen INTEGER NOT NULL,memo TEXT,account_id INTEGER NOT NULL,category_id INTEGER,to_account_id INTEGER,status TEXT NOT NULL DEFAULT 'posted',posted_at TEXT,unposted_at TEXT,updated_at TEXT,revision INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL);
            CREATE TABLE journal_lines(id INTEGER PRIMARY KEY,voucher_id INTEGER NOT NULL,account_label TEXT NOT NULL,debit_fen INTEGER NOT NULL DEFAULT 0,credit_fen INTEGER NOT NULL DEFAULT 0,memo TEXT);
            CREATE TABLE common_memos(id INTEGER PRIMARY KEY,memo TEXT NOT NULL UNIQUE,use_count INTEGER NOT NULL DEFAULT 0,last_used TEXT NOT NULL);
            CREATE TABLE audit_logs(id INTEGER PRIMARY KEY,voucher_id INTEGER NOT NULL REFERENCES vouchers(id),action TEXT NOT NULL,actor TEXT NOT NULL,created_at TEXT NOT NULL,reason TEXT,before_snapshot TEXT,after_snapshot TEXT);
            CREATE TABLE app_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL,updated_at TEXT NOT NULL);
            CREATE TABLE idempotency_keys(key TEXT PRIMARY KEY,payload_hash TEXT NOT NULL,response_json TEXT NOT NULL,created_at TEXT NOT NULL);
            CREATE TABLE client_sessions(id INTEGER PRIMARY KEY,token_hash TEXT NOT NULL UNIQUE,client_name TEXT NOT NULL,created_at TEXT NOT NULL,last_seen_at TEXT NOT NULL,expires_at TEXT NOT NULL,revoked_at TEXT);
            INSERT INTO accounts VALUES(1,'银行卡','asset',1,'2026-01-01');
            INSERT INTO categories VALUES(1,'工资','income',NULL,1); INSERT INTO categories VALUES(2,'餐饮','expense',NULL,1);
            INSERT INTO vouchers VALUES(1,'2026-01-05','income',10000,'工资',1,1,NULL,'posted','2026-01-05',NULL,'2026-01-05',1,'2026-01-05');
            INSERT INTO journal_lines VALUES(1,1,'账户:银行卡',10000,0,NULL); INSERT INTO journal_lines VALUES(2,1,'收入:工资',0,10000,NULL);
            INSERT INTO vouchers VALUES(2,'2026-01-06','expense',2500,'午餐',1,2,NULL,'posted','2026-01-06',NULL,'2026-01-06',1,'2026-01-06');
            INSERT INTO journal_lines VALUES(3,2,'费用:餐饮',2500,0,NULL); INSERT INTO journal_lines VALUES(4,2,'账户:银行卡',0,2500,NULL);
            INSERT INTO vouchers VALUES(3,'2026-01-07','expense',1000,'草稿餐费',1,2,NULL,'draft','2026-01-07',NULL,NULL,1,'2026-01-07');
            INSERT INTO journal_lines VALUES(5,3,'费用:餐饮',1000,0,NULL); INSERT INTO journal_lines VALUES(6,3,'账户:银行卡',0,1000,NULL);
            INSERT INTO audit_logs VALUES(1,1,'post','ledger','2026-01-05',NULL,NULL,'{}');
            INSERT INTO app_settings VALUES('schema_version','2','2026-01-05');
            INSERT INTO idempotency_keys VALUES('legacy-key','hash','{}','2026-01-05');
            INSERT INTO client_sessions VALUES(1,'tokenhash','old client','2026-01-01','2026-01-01','2027-01-01',NULL);
            ''')
            c.execute('PRAGMA user_version=2');c.commit();c.close()
            salt=secrets.token_bytes(16);digest=hashlib.pbkdf2_hmac('sha256',b'migrate-password',salt,100000);enc=lambda b:base64.urlsafe_b64encode(b).decode();pwd=f'pbkdf2_sha256$100000${enc(salt)}${enc(digest)}'
            source_hash=hashlib.sha256(src.read_bytes()).hexdigest()
            env={**os.environ,'LEDGER_DB':str(base/'unused.db')}
            cmd=[sys.executable,str(ROOT/'scripts/migrate_v02_to_v1.py'),'--source',str(src),'--output',str(out),'--password-hash',pwd,'--dry-run']
            r=subprocess.run(cmd,capture_output=True,text=True,env=env)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertIn('DRY_RUN_OK',r.stdout);self.assertFalse(out.exists());self.assertTrue(src.exists());self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(),source_hash)
            cmd.remove('--dry-run');r=subprocess.run(cmd,capture_output=True,text=True,env=env)
            self.assertEqual(r.returncode,0,r.stdout+r.stderr);self.assertTrue(out.exists());self.assertTrue(src.exists());self.assertEqual(hashlib.sha256(src.read_bytes()).hexdigest(),source_hash)
            db=sqlite3.connect(out)
            self.assertEqual(db.execute('PRAGMA integrity_check').fetchone()[0],'ok')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM vouchers').fetchone()[0],3)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM journal_lines').fetchone()[0],6)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM audit_logs').fetchone()[0],2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM idempotency_keys').fetchone()[0],1)
            self.assertEqual(db.execute("SELECT value FROM app_settings WHERE key='schema_version'").fetchone()[0],'4')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM client_sessions').fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vouchers WHERE status='draft'").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM vouchers WHERE status='posted'").fetchone()[0],3)
            db.close()

if __name__=='__main__':unittest.main()
