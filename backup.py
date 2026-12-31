"""Consistent SQLite backup; run with NAMAZI_DB set to the live database."""
import os,sqlite3,sys,pathlib
src=pathlib.Path(os.environ.get('NAMAZI_DB','namazi.db')).resolve()
dst=pathlib.Path(sys.argv[1]).resolve()
if not src.is_file() or dst.exists(): raise SystemExit('Source must exist and destination must be new')
with sqlite3.connect(src) as a, sqlite3.connect(dst) as b:
 a.backup(b)
 if b.execute('PRAGMA integrity_check').fetchone()[0]!='ok': raise SystemExit('Backup integrity check failed')
os.chmod(dst,0o600)
print(dst)
