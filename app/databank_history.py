"""Historical reference rows in Data Bank without creating cases or billing entries."""
import json,re,sqlite3,datetime as dt
from pathlib import Path
def archive_path():return Path(__file__).with_name('historical.sqlite3')
def archive_where(query):
 terms=re.findall(r'[^\W_]+',str(query or '')[:300],flags=re.UNICODE)
 if not terms:return '',[]
 return ' WHERE r.rowid IN (SELECT rowid FROM lookup WHERE lookup MATCH ?)', [' AND '.join('"'+t+'"*' for t in terms)]
def historical_rows(query='',limit=None,offset=0):
 path=archive_path()
 if not path.exists():return
 where,args=archive_where(query)
 sql='SELECT r.data FROM records r'+where+' ORDER BY r.rowid'
 if limit is not None:sql+=' LIMIT ? OFFSET ?';args.extend([limit,offset])
 with sqlite3.connect('file:'+path.as_posix()+'?mode=ro',uri=True) as con:
  for raw, in con.execute(sql,args):
   a=json.loads(raw);r={k:a.get(k,'') for k in ['customer','address','location','bank','branch','lan','product','report_date','rate_sft','builtup_area','request_date','source','source_row','sheet']}
   r.update(id=a['id'],case_id=a.get('legacy_case_no',''),seq='',submitted_date='',at='',by='',change_summary='Historical reference',files=[],changes={},historical=True)
   yield r
def historical_count(query=''):
 if not archive_path().exists():return 0
 where,args=archive_where(query)
 with sqlite3.connect('file:'+archive_path().as_posix()+'?mode=ro',uri=True) as con:return con.execute('SELECT COUNT(*) FROM records r'+where,args).fetchone()[0]
def live_rows(store,user,history=False,query=''):
 rows=store.reports(user)
 if not history:rows=list({r['case_id']:r for r in rows}.values())
 q=str(query or '').casefold().strip()
 return [dict(r,source='Current Data Bank',source_row='',branch=r.get('branch','')) for r in rows if not q or q in ' '.join(str(r.get(k,'')) for k in ['customer','address','bank','branch','lan','location','sublocation','product','remarks']).casefold()]
def view(store,user,q):
 if user.get('role') not in {'admin','staff','maker','checker','maker_checker','accounts'}:raise PermissionError('Office account required')
 page=max(0,min(100000,int(q.get('page',0))));size=100;query=q.get('q','');source=q.get('source','all')
 live=live_rows(store,user,q.get('history')=='1',query) if source!='historical' else []
 hc=historical_count(query) if source!='current' else 0
 start=page*size;rows=live[start:start+size]
 if hc and len(rows)<size:rows.extend(historical_rows(query,size-len(rows),max(0,start-len(live))))
 return dict(rows=rows,total=len(live)+hc,current_count=len(live),historical_count=hc,page=page,page_size=size)
def export(store,user,history=False):
 from business import DATA_FIELDS,export_table
 rows=live_rows(store,user,history);rows.extend(historical_rows())
 headers=['Sr No',*[label for _,label in DATA_FIELDS],'Case ID','LAN','Version','Bank Submission Date','Last Updated','Updated By','Summary of Changes','Report Files','Latitude','Longitude','Source','Source Row','Bank Branch','Request Date']
 def date(v):
  if not v:return ''
  try:return dt.datetime.fromisoformat(str(v)).date()
  except ValueError:return str(v)
 values=[]
 for i,r in enumerate(rows,1):
  values.append([i,*[date(r.get(k)) if k=='report_date' else r.get(k,'') for k,_ in DATA_FIELDS],r.get('case_id',''),r.get('lan',''),r.get('seq',''),date(r.get('submitted_date')),r.get('at',''),r.get('by',''),r.get('change_summary',''),'; '.join(f['name'] for f in r.get('files',[])),r.get('latitude',''),r.get('longitude',''),r.get('source',''),r.get('source_row',''),r.get('branch',''),date(r.get('request_date'))])
 return export_table(headers,values,'Revision History' if history else 'Data Bank')
