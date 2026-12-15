import os, tempfile, unittest, sys
from pathlib import Path
from fastapi.testclient import TestClient

TMP=tempfile.TemporaryDirectory(); BASE=Path(TMP.name)
os.environ['LEDGER_DB']=str(BASE/'ledger.db'); os.environ['LEDGER_BACKUP_DIR']=str(BASE/'backups'); os.environ['LEDGER_BACKUP_SENTINEL']=str(BASE/'backups'/'.family-ledger-backup-volume')
Path(os.environ['LEDGER_BACKUP_DIR']).mkdir(parents=True,exist_ok=True); Path(os.environ['LEDGER_BACKUP_SENTINEL']).touch()
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import app.main as service

class ApiTests(unittest.TestCase):
    def setUp(self):
        for q in (service.DB_PATH,Path(str(service.DB_PATH)+'-wal'),Path(str(service.DB_PATH)+'-shm')): q.unlink(missing_ok=True)
        for q in Path(os.environ['LEDGER_BACKUP_DIR']).glob('family-ledger-*'): q.unlink(missing_ok=True)
        self.client=TestClient(service.app); self.client.__enter__()
        r=self.client.post('/api/register',json={'username':'user_'+str(id(self)),'display_name':'家庭','password':'test-password-123','ledger_name':'家庭账本'})
        self.assertEqual(r.status_code,200,r.text); self.headers={'X-CSRF-Token':r.json()['csrf_token']}; self.boot=self.client.get('/api/v1/bootstrap').json()
    def tearDown(self): self.client.__exit__(None,None,None)
    def node(self,table,code): return next(x for x in self.boot[table] if x['code']==code)
    def add_account(self,name):
        p=self.node('accounts','1002'); r=self.client.post('/api/v1/accounts',headers=self.headers,json={'name':name,'parent_id':p['id'],'kind':'asset'}); self.assertEqual(r.status_code,200,r.text); return r.json()['id']
    def add_category(self,name,kind='expense'):
        p=self.node('categories','60' if kind=='expense' else '50'); r=self.client.post('/api/v1/categories',headers=self.headers,json={'name':name,'parent_id':p['id'],'kind':kind}); self.assertEqual(r.status_code,200,r.text); return r.json()['id']
    def voucher(self,kind,amount,account,category=None,to=None,month='2026-01',key='k'):
        payload={'txn_date':month+'-15','period_month':month,'kind':kind,'amount_fen':amount,'account_id':account,'category_id':category,'to_account_id':to,'memo':'test'}
        return self.client.post('/api/v1/vouchers',headers={**self.headers,'Idempotency-Key':key},json=payload)
    def test_registration_is_single_user_only(self):
        r=self.client.post('/api/register',json={'username':'second_user','display_name':'第二用户','password':'test-password-456','ledger_name':'第二账本'})
        self.assertEqual(r.status_code,403)
    def test_ui_and_api_v1_bootstrap(self):
        html=self.client.get('/'); self.assertEqual(html.status_code,200); self.assertIn('globalMonth',html.text); self.assertNotIn('调整余额</button>',html.text); self.assertNotIn('txnStatus',html.text)
        self.assertEqual(self.client.get('/api/v1/bootstrap').status_code,200)
    def test_save_is_posted_signed_lines_and_unpost_removed(self):
        a=self.add_account('测试银行'); cat=self.add_category('餐饮')
        r=self.voucher('expense',1200,a,cat,key='exp'); self.assertEqual(r.status_code,200,r.text)
        v=self.client.get('/api/v1/vouchers/'+str(r.json()['id'])).json(); self.assertNotIn('status',v['voucher'])
        self.assertEqual(sum(x['amount_fen'] for x in v['lines']),0); self.assertTrue(all('debit_fen' not in x and 'credit_fen' not in x for x in v['lines']))
        self.assertEqual(self.client.post(f"/api/vouchers/{r.json()['id']}/unpost",headers=self.headers).status_code,410)
        self.assertEqual(self.voucher('adjust_balance',1,a,key='adj').status_code,422)
    def test_edit_posted_voucher_automatically_reposts(self):
        a=self.add_account('测试银行'); cat=self.add_category('餐饮'); r=self.voucher('expense',1000,a,cat,key='first'); vid=r.json()['id']
        v=self.client.get(f'/api/v1/vouchers/{vid}').json()['voucher']
        payload={'txn_date':'2026-01-18','period_month':'2026-01','kind':'expense','amount_fen':2000,'account_id':a,'category_id':cat,'memo':'edited','revision':v['revision']}
        e=self.client.put(f'/api/v1/vouchers/{vid}',headers=self.headers,json=payload); self.assertEqual(e.status_code,200,e.text)
        self.assertNotIn('status',self.client.get(f'/api/v1/vouchers/{vid}').json()['voucher'])
        self.assertEqual(self.client.get('/api/reports/balance-check').json()['diff_fen'],0)
    def test_month_close_requires_oldest_business_month_and_no_empty_future(self):
        a=self.add_account('银行'); cat=self.add_category('餐饮')
        self.assertEqual(self.voucher('expense',100,a,cat,month='2026-01',key='jan').status_code,200)
        self.assertEqual(self.voucher('expense',200,a,cat,month='2026-03',key='mar').status_code,200)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-03'}).status_code,409)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-02'}).status_code,409)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-01'}).status_code,200)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-03'}).status_code,409)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-02'}).status_code,200)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-03'}).status_code,200)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2027-01'}).status_code,409)
    def test_december_close_is_year_close_and_reverse_latest(self):
        a=self.add_account('银行'); cat=self.add_category('餐饮')
        self.assertEqual(self.voucher('expense',1000,a,cat,month='2026-12',key='dec').status_code,200)
        r=self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-12'}); self.assertEqual(r.status_code,200,r.text); self.assertIn('yearly_voucher_id',r.json())
        self.assertEqual(self.voucher('expense',500,a,cat,month='2026-12',key='dec2').status_code,200)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-12'}).status_code,200)
        self.assertEqual(self.client.get('/api/reports/yearly/2026').status_code,200)
        self.assertEqual(self.client.post('/api/closings/yearly/2026',headers=self.headers).status_code,410)
        rev=self.client.delete('/api/v1/closings/2026-12',headers=self.headers); self.assertEqual(rev.status_code,200,rev.text); self.assertEqual(rev.json()['monthly_vouchers_removed'],2); self.assertEqual(rev.json()['yearly_vouchers_removed'],2)
        with service.db() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM vouchers WHERE ledger_id=? AND kind IN ('monthly_close','yearly_close')",(self.boot['ledger_id'],)).fetchone()[0],0)
    def test_api_v1_account_category_and_monthly_report_routes(self):
        a=self.add_account('API账户'); cat=self.add_category('API费用')
        self.voucher('expense',500,a,cat,month='2026-01',key='api-v1-route')
        self.assertEqual(self.client.get('/api/v1/accounts').status_code,200)
        self.assertEqual(self.client.get('/api/v1/categories').status_code,200)
        self.assertEqual(self.client.get(f'/api/v1/accounts/{a}/transactions?month=2026-01').status_code,200)
        self.assertEqual(self.client.get('/api/v1/home?month=2026-01').status_code,200)
        self.assertEqual(self.client.get('/api/v1/reports/monthly?year=2026').status_code,200)
        self.assertEqual(self.client.get('/api/v1/reports/monthly/2026-01').status_code,200)
        self.assertEqual(self.client.get('/api/v1/reports/balance-sheet?as_of=2026-01-31').status_code,200)
        self.assertEqual(self.client.get('/api/v1/reports/balance-check').status_code,200)
    def test_reports_trend_expense_hierarchy(self):
        a=self.add_account('银行'); cat=self.add_category('餐饮')
        self.voucher('expense',1000,a,cat,month='2026-01',key='r1')
        trend=self.client.get('/api/v1/reports/trend?year=2026'); self.assertEqual(trend.status_code,200); self.assertEqual(len(trend.json()['months']),12)
        exp=self.client.get('/api/v1/reports/expenses?month=2026-01'); self.assertEqual(exp.status_code,200); self.assertTrue(any(x['month_fen']==1000 for x in exp.json()['items']))
    def test_memo_create_delete_does_not_touch_history(self):
        a=self.add_account('银行'); cat=self.add_category('餐饮'); r=self.voucher('expense',100,a,cat,key='memo'); vid=r.json()['id']
        self.client.post('/api/v1/memos',headers=self.headers,json={'memo':'午餐'})
        memo=next(x for x in self.client.get('/api/v1/memos').json() if x['memo']=='午餐')
        self.assertEqual(self.client.delete('/api/v1/memos/'+str(memo['id']),headers=self.headers).status_code,200)
        self.assertEqual(self.client.get('/api/v1/vouchers/'+str(vid)).json()['voucher']['memo'],'test')
    def test_backup_restore(self):
        a=self.add_account('银行'); cat=self.add_category('餐饮'); self.voucher('expense',100,a,cat,key='backup')
        b=self.client.post('/api/v1/backups',headers=self.headers); self.assertEqual(b.status_code,200,b.text)
        p=self.client.post('/api/v1/backups/'+b.json()['file']+'/preview',headers=self.headers); self.assertEqual(p.status_code,200,p.text)
        self.assertEqual(self.client.post('/api/v1/backups/restore',headers=self.headers,json={'preview_id':p.json()['preview_id']}).status_code,200)
    def test_host_backup_script_emits_v4_integrity_manifest(self):
        import subprocess, json
        backup_root=BASE/'host-backup'; backup_root.mkdir(exist_ok=True); (backup_root/'.family-ledger-backup-volume').touch()
        cmd=[sys.executable,str(Path(__file__).resolve().parents[1]/'scripts/backup.py'),'--db',str(service.DB_PATH),'--backup-root',str(backup_root),'--tier','daily','--skip-mount-check']
        r=subprocess.run(cmd,capture_output=True,text=True); self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        file=next(backup_root.glob('*.json')); obj=json.loads(file.read_text()); self.assertEqual(obj['manifest']['schema_version'],4); self.assertEqual(obj['manifest']['foreign_key_check'],'ok')
    def test_legacy_v3_backup_without_signed_field_restores(self):
        import json
        a=self.add_account('旧备份银行'); cat=self.add_category('餐饮'); self.voucher('expense',250,a,cat,key='legacybackup')
        b=self.client.post('/api/v1/backups',headers=self.headers); self.assertEqual(b.status_code,200,b.text)
        original=BASE/'backups'/b.json()['file']; obj=json.loads(original.read_text())
        for line in obj['data']['journal_lines']: line.pop('signed_fen',None)
        obj['manifest']['version']=3; obj['manifest']['schema_version']=3
        oldname=f"family-ledger-ledger{self.boot['ledger_id']}-legacy-v3.json"; (BASE/'backups'/oldname).write_text(json.dumps(obj,ensure_ascii=False))
        p=self.client.post('/api/v1/backups/'+oldname+'/preview',headers=self.headers); self.assertEqual(p.status_code,200,p.text)
        r=self.client.post('/api/v1/backups/restore',headers=self.headers,json={'preview_id':p.json()['preview_id']}); self.assertEqual(r.status_code,200,r.text)
        self.assertEqual(self.client.get('/api/reports/balance-check').json()['diff_fen'],0)
    def test_moneywiz_csv_import_y_d_m_running_balance_and_opening_voucher(self):
        import subprocess
        a=self.add_account('MoneyWiz银行')
        csvp=BASE/'Report.csv'; csvp.write_text('MoneyWiz银行\nDate,Payee,Category,Amount,Balance\n2026/02/01,工资,工资,1000.00,1100.00\n2026/03/01,午餐,餐饮,-20.00,1080.00\n',encoding='utf-8')
        cmd=[sys.executable,str(Path(__file__).resolve().parents[1]/'scripts/import_moneywiz.py'),'--csv',str(csvp),'--db',str(service.DB_PATH),'--ledger-id',str(self.boot['ledger_id'])]
        r=__import__('subprocess').run(cmd,capture_output=True,text=True); self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        report=__import__('json').loads(Path(str(csvp)+'.reconciliation.json').read_text())
        duplicate=__import__('subprocess').run(cmd,capture_output=True,text=True); self.assertNotEqual(duplicate.returncode,0)
        self.assertEqual(report['result'],'IMPORT_OK'); self.assertEqual(report['accounts'][0]['opening_balance_fen'],10000)
        with service.db() as c:
            n=c.execute("SELECT COUNT(*) FROM vouchers WHERE ledger_id=? AND kind='opening' AND memo LIKE 'MoneyWiz%'",(self.boot['ledger_id'],)).fetchone()[0]
            self.assertEqual(n,1)
        self.assertEqual(self.client.get('/api/reports/balance-check').json()['diff_fen'],0)
    def test_native_login_returns_bearer_and_logout_revokes_it(self):
        login=self.client.post('/api/v1/login',json={'username':'user_'+str(id(self)),'password':'test-password-123','client_name':'macOS'})
        self.assertEqual(login.status_code,200,login.text); token=login.json()['token']; h={'Authorization':'Bearer '+token}
        self.assertEqual(self.client.get('/api/v1/bootstrap',headers=h).status_code,200)
        self.assertEqual(self.client.post('/api/v1/logout',headers=h).status_code,200)
        self.assertEqual(self.client.get('/api/v1/bootstrap',headers=h).status_code,401)
    def test_reclose_adds_delta_without_reversing_old_closing_voucher(self):
        a=self.add_account('银行'); cat=self.add_category('餐饮')
        self.assertEqual(self.voucher('expense',100,a,cat,month='2026-01',key='c1').status_code,200)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-01'}).status_code,200)
        self.assertEqual(self.voucher('expense',250,a,cat,month='2026-01',key='c2').status_code,200)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-01'}).status_code,200)
        with service.db() as c:
            rows=c.execute("SELECT status FROM vouchers WHERE ledger_id=? AND kind='monthly_close'",(self.boot['ledger_id'],)).fetchall()
            self.assertEqual(len(rows),2); self.assertTrue(all(x['status']=='posted' for x in rows))
            self.assertEqual(c.execute("SELECT COALESCE(SUM(signed_fen),0) FROM journal_lines WHERE ledger_id=? AND category_id=?",(self.boot['ledger_id'],cat)).fetchone()[0],0)
        self.assertEqual(self.client.delete('/api/v1/closings/2026-01',headers=self.headers).status_code,200)
        with service.db() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM vouchers WHERE ledger_id=? AND kind='monthly_close'",(self.boot['ledger_id'],)).fetchone()[0],0)
    def test_reverse_close_only_latest(self):
        a=self.add_account('银行'); cat=self.add_category('餐饮')
        self.voucher('expense',100,a,cat,month='2026-01',key='rc1'); self.voucher('expense',100,a,cat,month='2026-02',key='rc2')
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-01'}).status_code,200)
        self.assertEqual(self.client.post('/api/v1/closings',headers=self.headers,json={'month':'2026-02'}).status_code,200)
        self.assertEqual(self.client.delete('/api/v1/closings/2026-01',headers=self.headers).status_code,409)
        self.assertEqual(self.client.delete('/api/v1/closings/2026-02',headers=self.headers).status_code,200)
    def test_moneywiz_transfer_rows_are_deduplicated_across_account_sections(self):
        self.add_account('Transfer Bank A'); self.add_account('Transfer Bank B')
        csvp=BASE/'TransferReport.csv'; csvp.write_text('Transfer Bank A\nDate,Type,Amount,Balance,Transfer Account\n2026/02/01,Transfer,-100.00,900.00,Transfer Bank B\nTransfer Bank B\nDate,Type,Amount,Balance,Transfer Account\n2026/02/01,Transfer,100.00,1100.00,Transfer Bank A\n',encoding='utf-8')
        cmd=[sys.executable,str(Path(__file__).resolve().parents[1]/'scripts/import_moneywiz.py'),'--csv',str(csvp),'--db',str(service.DB_PATH),'--ledger-id',str(self.boot['ledger_id'])]
        r=__import__('subprocess').run(cmd,capture_output=True,text=True); self.assertEqual(r.returncode,0,r.stdout+r.stderr)
        with service.db() as c:
            self.assertEqual(c.execute("SELECT COUNT(*) FROM vouchers WHERE ledger_id=? AND kind='transfer' AND is_system=0",(self.boot['ledger_id'],)).fetchone()[0],1)
            self.assertEqual(c.execute("SELECT COUNT(*) FROM vouchers WHERE ledger_id=? AND kind='opening' AND memo='MoneyWiz账户期初余额汇总'",(self.boot['ledger_id'],)).fetchone()[0],1)
    def test_moneywiz_running_balance_mismatch_rolls_back_all_data(self):
        a=self.add_account('Bad Balance Bank')
        csvp=BASE/'BadReport.csv'; csvp.write_text('Bad Balance Bank\nDate,Payee,Category,Amount,Balance\n2026/02/01,工资,工资,1000.00,1100.00\n2026/03/01,午餐,餐饮,-20.00,1085.00\n',encoding='utf-8')
        cmd=[sys.executable,str(Path(__file__).resolve().parents[1]/'scripts/import_moneywiz.py'),'--csv',str(csvp),'--db',str(service.DB_PATH),'--ledger-id',str(self.boot['ledger_id'])]
        r=__import__('subprocess').run(cmd,capture_output=True,text=True); self.assertEqual(r.returncode,2,r.stdout+r.stderr)
        report=__import__('json').loads(Path(str(csvp)+'.reconciliation.json').read_text()); self.assertEqual(report['result'],'RECONCILIATION_FAILED_NO_DATA_IMPORTED'); self.assertEqual(report['accounts'][0]['mismatch_count'],1)
        with service.db() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM vouchers WHERE ledger_id=? AND memo LIKE 'MoneyWiz%'",(self.boot['ledger_id'],)).fetchone()[0],0)
    def test_global_period_must_match_voucher_date(self):
        a=self.add_account('银行'); cat=self.add_category('餐饮')
        payload={'txn_date':'2026-02-01','period_month':'2026-01','kind':'expense','amount_fen':100,'account_id':a,'category_id':cat}
        r=self.client.post('/api/v1/vouchers',headers={**self.headers,'Idempotency-Key':'period'},json=payload); self.assertEqual(r.status_code,400)
    def test_account_and_category_numbering(self):
        codes={x['code']:x['name'] for x in self.boot['accounts']+self.boot['categories']}
        self.assertTrue(all(x in codes for x in ('10','20','30','40','50','60')))
        self.assertEqual([codes[x] for x in ('1001','1002','1003','2001','2002','3001','3002')],['现金','银行存款','应收账款','信用卡','应付账款','期初净资产','本年利润'])
        with service.db() as c: self.assertEqual(c.execute("SELECT COUNT(*) FROM vouchers WHERE ledger_id=? AND kind='opening'",(self.boot['ledger_id'],)).fetchone()[0],1)
        aid=self.add_account('银行A'); node=next(x for x in self.client.get('/api/v1/bootstrap').json()['accounts'] if x['id']==aid); self.assertTrue(node['code'].endswith('01'))
        other=self.client.post('/api/v1/categories',headers=self.headers,json={'name':'其他','parent_id':self.node('categories','60')['id'],'kind':'expense'})
        self.assertEqual(other.status_code,200); self.assertTrue(other.json()['code'].endswith('99'))

if __name__=='__main__': unittest.main()
