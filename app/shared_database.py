"""Read-only office-wide reference search, separate from case assignment and billing."""
import json, sqlite3, re
from pathlib import Path
ROLES={'admin','staff','maker','checker','maker_checker','accounts'}
def search(store,user,query='',data=None):
 if user.get('role') not in ROLES:raise PermissionError('Office account required')
 data=data or {};query=str(query).strip()[:300]
 terms=re.findall(r'[^\W_]+',query,flags=re.UNICODE)
 if not terms:return []
 out=[]
 with store.db() as con:
  reports=[json.loads(r[0]) for r in con.execute('SELECT data FROM business_reports ORDER BY rowid')]
 latest={r['case_id']:r for r in reports}
 for c in store.cases():
  if c['id']==data.get('id'):continue
  hay=' '.join(str(c.get(k,'')) for k in ['customer','address','bank','branch','lan','ref']).casefold()
  if all(t.casefold() in hay for t in terms):
   r=latest.get(c['id'],{})
   out.append({k:c.get(k,'') for k in ['id','customer','address','bank','branch','lan','owner','status']} | {'report_date':r.get('report_date',c.get('submitted_date','')),'source':'Mumbai live cases','rate_sft':r.get('rate_sft',''),'builtup_area':r.get('builtup_area',''),'reasons':['Search match; verify property and unit']})
 archive=Path(__file__).with_name('historical.sqlite3')
 if archive.exists():
  with sqlite3.connect('file:'+archive.as_posix()+'?mode=ro',uri=True) as con:
   match=' AND '.join('"'+t.replace('"','""')+'"*' for t in terms)
   for raw, in con.execute('SELECT r.data FROM lookup JOIN records r ON r.rowid=lookup.rowid WHERE lookup MATCH ? LIMIT 100',(match,)):
    r=json.loads(raw);r['reasons']=['Historical search match; verify property and unit'];out.append(r)
 return out[:150]

def duplicate_search(store,data,user):
 results={}
 for k in ['lan','customer','address']:
  value=str(data.get(k,'')).strip()
  if len(value)<5:continue
  # All tokens are required, preserving unit numbers; manual search supports partial terms.
  for r in search(store,user,value,data):results[r['id']]=r
 return list(results.values())[:150]
