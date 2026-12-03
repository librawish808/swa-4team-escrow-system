"""Wait for the final mock-carrier drain; collect consistent, independently checked evidence."""
import hashlib
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path

root = Path(__file__).resolve().parent
base = '/home/tmluser2/escrow-qas01-http2-20261202'

def remote(script):
    return subprocess.check_output(['ssh', 'tml-server', 'python3 -'], input=script, text=True)

for _ in range(45):
    state = remote(f'''import sqlite3,json
with sqlite3.connect("file:{base}/final/data/qas01.sqlite3?mode=ro",uri=True) as c:
 print(json.dumps(dict(c.execute("select status,count(*) from receipts group by status"))))
''')
    print(state.strip(), flush=True)
    if json.loads(state) == {'VALID': 1000}:
        break
    time.sleep(20)
else:
    raise RuntimeError('Not all 1000 carrier checks finished')

env = ['env', f'PYTHONPATH={base}/source', f'ESCROW_DB_PATH={base}/final/data/qas01.sqlite3', f'QAS_OBSERVATIONS={base}/final/data/holds.jsonl', f'QAS_FIXTURE={base}/final/data/fixture.json', f'{base}/python-runtime', f'{base}/source/tools/server.py', 'audit']
audit = subprocess.check_output(['ssh', 'tml-server', shlex.join(env)], text=True)
(root/'final/audit-final-completed.json').write_text(audit)
a = json.loads(audit)
assert a['receipt_statuses'] == {'VALID': 1000}
assert a['payout_instructions'] == a['payout_transfers'] == 0
assert a['invariants']['passed'] is True
script = f'''import sqlite3,gzip,shutil,json
from pathlib import Path
b=Path("{base}/final/data")
src=sqlite3.connect(b/'qas01.sqlite3');dst=sqlite3.connect(b/'qas01.completed.sqlite3');src.backup(dst)
assert dst.execute('pragma integrity_check').fetchall()==[('ok',)]
dst.close();src.close()
with open(b/'qas01.completed.sqlite3','rb') as s,gzip.open(b/'qas01.completed.sqlite3.gz','wb') as d:shutil.copyfileobj(s,d)
print('backup integrity ok')
'''
print(subprocess.check_output(['ssh','tml-server',f'{base}/python-runtime -'], input=script,text=True).strip(),flush=True)
for source,dest in [('data/qas01.completed.sqlite3.gz','final-database.sqlite3.gz'),('data/holds.jsonl','hold-completions-final.jsonl'),('server.log','server-final.log'),('host-monitor.jsonl','host-monitor.jsonl'),('progress.jsonl','progress-final.jsonl')]:
    subprocess.run(['scp','-q',f'tml-server:{base}/final/{source}',str(root/'final'/dest)],check=True)
subprocess.run([sys.executable,str(root/'final/verify_evidence.py')],check=True)
files = list((root/'final').glob('*'))
(root/'final/evidence-sha256.json').write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files if p.is_file() and p.name!='evidence-sha256.json'},indent=2))
print('COLLECTION AND 18 CHECKS COMPLETE',flush=True)
