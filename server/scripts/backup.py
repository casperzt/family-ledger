#!/usr/bin/env python3
"""Create ledger-scoped JSON backups for every ledger; never include credentials or sessions."""
import argparse, os, sqlite3, json, hashlib
from pathlib import Path
from datetime import datetime

TABLES=['accounts','categories','vouchers','journal_lines','common_memos','idempotency_keys','closings','yearly_closings','year_snapshots','app_settings']
def main():
    p=argparse.ArgumentParser();p.add_argument('--db',default='/opt/family-ledger-v03/data/family-ledger.db');p.add_argument('--backup-root',default='/srv/timemachine/family-ledger-v03-backup');p.add_argument('--tier',choices=['daily','monthly','yearly'],default='daily');p.add_argument('--skip-mount-check',action='store_true');a=p.parse_args()
    src=Path(a.db);root=Path(a.backup_root);mount=Path('/srv/timemachine')
    if not src.is_file():raise FileNotFoundError(src)
    if not a.skip_mount_check and not os.path.ismount(mount):raise RuntimeError('/srv/timemachine 未挂载，拒绝写入系统盘')
    sentinel=root/'.family-ledger-backup-volume'
    if not sentinel.is_file():raise RuntimeError(f'备份盘标记不存在：{sentinel}')
    root.mkdir(parents=True,exist_ok=True);stamp=datetime.now().strftime('%Y%m%d-%H%M%S-%f');outdir=root
    c=sqlite3.connect(f'file:{src.resolve()}?mode=ro',uri=True,timeout=30);c.row_factory=sqlite3.Row
    try:
        c.execute('BEGIN')
        check=c.execute('PRAGMA integrity_check').fetchone()[0]
        if check!='ok':raise RuntimeError('数据库完整性检查失败：'+check)
        fk=c.execute('PRAGMA foreign_key_check').fetchall()
        if fk:raise RuntimeError(f'数据库外键检查失败：{len(fk)}')
        ledgers=c.execute('SELECT id,name FROM ledgers WHERE is_archived=0 ORDER BY id').fetchall()
        for l in ledgers:
            data={t:[dict(r) for r in c.execute(f'SELECT * FROM {t} WHERE ledger_id=?',(l['id'],))] for t in TABLES}
            manifest={'format':'family-ledger-ledger-backup','version':4,'created_at':datetime.now().astimezone().isoformat(timespec='seconds'),'ledger_id':l['id'],'ledger_name':l['name'],'tier':a.tier,'schema_version':4,'integrity_check':check,'foreign_key_check':'ok','counts':{k:len(v) for k,v in data.items()}}
            raw=json.dumps({'manifest':manifest,'data':data},ensure_ascii=False,sort_keys=True).encode()
            dest=outdir/f'family-ledger-ledger{l["id"]}-{a.tier}-{stamp}.json'
            with open(dest,'xb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
            os.chmod(dest,0o600);print(f'BACKUP_OK {dest} bytes={len(raw)} sha256={hashlib.sha256(raw).hexdigest()}')
    finally:c.close()
    # Retention: 30 daily, 12 monthly; yearly backups are retained indefinitely.
    limits={'daily':30,'monthly':12}
    if a.tier in limits:
        for l in ledgers:
            files=sorted(outdir.glob(f'family-ledger-ledger{l["id"]}-{a.tier}-*.json'),key=lambda x:x.stat().st_mtime,reverse=True)
            for old in files[limits[a.tier]:]:old.unlink(missing_ok=True)
if __name__=='__main__':main()
