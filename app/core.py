"""PCPL Mumbai local service. No Excel automation or workbook mutation."""
import base64, calendar, contextlib, datetime as dt, hashlib, hmac, json, os, re, secrets, shutil, sqlite3, threading, uuid, zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
IST=dt.timezone(dt.timedelta(hours=5,minutes=30))
def now(): return dt.datetime.now(IST)
def today(): return now().date()
LOOKUPS=json.loads(Path(__file__).with_name('lookups.json').read_text())
FIELDS=['ref','lan','product','customer','address','location','contact','contact_phone','init_date','init_time','documents_date','visit_date','visit_delay','engineer','engineer_phone','data_received','maker','checker','submitted_date','photo_link','document_link','bank','id','status','maker_date','checker_date','query','query_status','revised_date','closed_date','remarks','owner','final_approver','approval_date','delay_responsibility','excluded_days']
LABELS=['Ref No.','Bank Ref / LAN No.','Product / Case Type','Customer Name','Property Address','Location','Contact Person','Contact Number','Initiation Date','Initiation Time','Documents Received Date','Visit Date','Reason for Visit Delay','Site Engineer','Engineer Number','Data Received','Maker','Checker','Bank Submission Date','Photo and Data Folder','Document Folder','Bank','Case ID','Case Status','Maker Allocation Date','Checker Allocation Date','Query / Revision Details','Query Status','Revised Submission Date','Closure Date','Remarks','Back Office','Final Approver','Final Approval Date','Delayed Responsibility','Excluded Delay Days']
FIELDS += ['branch']
LABELS += ['Bank Branch']
FIELDS += ['customer_contact_date','km_from_office','fees']
LABELS += ['Customer Contact Date','KM from Office','Fees']
DATE_FIELDS={f for f in FIELDS if f.endswith('_date')}
STATUSES=['VISIT PENDING','VISIT FOR TOMORROW','VISIT DONE','REPORT IS IN PROCESS','REPORT IN CHECKING','REPORT FOR SIGN','REPORT SUBMITTED','HOLD FOR QUERY/DOCUMENTS','CANCELLED / RETURNED','CLOSED']
OWNERS=[s['owner'] for s in LOOKUPS['sources']]
CHECKER_NAMES=[n for n,role in LOOKUPS['people'] if 'CHECKER' in role.upper()]
PROCESSING_ROLES={'maker','checker','maker_checker'}
PROCESSING_FIELDS={'status','remarks','query','query_status','revised_date'}
def case_access(c,user):
 role=user.get('role');name=user.get('name','').casefold()
 if role=='admin':return True
 if role=='staff':return c.get('owner','').casefold()==name
 return (role in {'maker','maker_checker'} and c.get('maker','').casefold()==name) or (role in {'checker','maker_checker'} and c.get('checker','').casefold()==name)
def dateval(v):
 if not v:return None
 try:return dt.date.fromisoformat(str(v))
 except ValueError:raise ValueError('Use a valid date in YYYY-MM-DD format')
def month_bounds(m):
 if not re.fullmatch(r'\d{4}-\d{2}',m):raise ValueError('Choose month YYYY-MM')
 start=dt.date.fromisoformat(m+'-01');return start,(dt.date(start.year+1,1,1) if start.month==12 else dt.date(start.year,start.month+1,1))
def scope(cases,month):
 a,b=month_bounds(month);out=[]
 for c in cases:
  init=dateval(c.get('init_date'));sent=dateval(c.get('submitted_date'));closed=dateval(c.get('closed_date'))
  if not init:
   if month==today().strftime('%Y-%m'):out.append(c)
   continue
  if init>=b:continue
  terminal=c.get('status') in ['CANCELLED / RETURNED','CLOSED']
  if init<a and terminal and closed and closed<a:continue
  if init>=a or not sent or sent>=a:out.append(c)
 return out
def tat(c,asof=None):
 start=dateval(c.get('init_date'));time=c.get('init_time','')
 if not start or not time or c.get('submitted_date') and c['submitted_date']<c.get('init_date',''):return None,None
 cutoff=dt.time.fromisoformat(time)
 if cutoff>=dt.time(17):start+=dt.timedelta(days=1)
 end=dateval(c.get('submitted_date')) or asof or today()
 raw=max(0,(end-start).days);excluded=int(c.get('excluded_days') or 0)
 adjusted=max(0,raw-excluded) if c.get('delay_responsibility')=='By Bank-Borrower' else raw
 return raw,adjusted
def metrics(cases,m):
 a,b=month_bounds(m);selected=scope(cases,m);asof=min(today(),b-dt.timedelta(days=1))
 sent=[c for c in cases if c.get('submitted_date') and a<=dateval(c['submitted_date'])<b]
 valid=[tat(c,asof)[0] for c in sent if tat(c,asof)[0] is not None]
 pending=[c for c in selected if not c.get('submitted_date') and c.get('status') not in ['CANCELLED / RETURNED','CLOSED']]
 return {'month':m,'received':sum(bool(c.get('init_date')) and a<=dateval(c['init_date'])<b for c in cases),'submitted':len(sent),'average_tat':round(sum(valid)/len(valid),2) if valid else None,'pending':len(pending),'within_tat':sum(t<=2 for t in valid),'delayed':sum(t>2 for t in valid),'missing_inputs':sum(not c.get('init_date') or not c.get('init_time') for c in selected),'carry_forward':sum(bool(c.get('init_date')) and dateval(c['init_date'])<a for c in selected)}
def digest(password,salt):return hashlib.pbkdf2_hmac('sha256',password.encode(),bytes.fromhex(salt),180000).hex()
class Conflict(ValueError):pass
class Store:
 def __init__(self,root):
  self.root=Path(root).resolve();self.root.mkdir(parents=True,exist_ok=True);self.lock=threading.RLock();self.path=self.root/'cases.sqlite3'
  with self.db() as con:con.executescript('CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY,version INTEGER NOT NULL,data TEXT NOT NULL);CREATE TABLE IF NOT EXISTS users(name TEXT PRIMARY KEY,salt TEXT,hash TEXT,role TEXT);CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY,at TEXT,actor TEXT,action TEXT,case_id TEXT,data TEXT);CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);CREATE TABLE IF NOT EXISTS requests(key TEXT PRIMARY KEY,case_id TEXT NOT NULL);')
 @contextlib.contextmanager
 def db(self):
  con=sqlite3.connect(self.path,timeout=30)
  try:
   con.execute('PRAGMA busy_timeout=30000');con.execute('PRAGMA journal_mode=WAL')
   yield con
   con.commit()
  except Exception:con.rollback();raise
  finally:con.close()
 def setting(self,k,default=None):
  with self.db() as con:r=con.execute('SELECT value FROM settings WHERE key=?',(k,)).fetchone()
  return json.loads(r[0]) if r else default
 def settings(self,k,v):
  with self.lock,self.db() as con:con.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',(k,json.dumps(v)))
 def revision(self):
  with self.db() as con:return con.execute('SELECT COALESCE(MAX(seq),0) FROM audit').fetchone()[0]
 def audit(self,con,actor,action,id,data):con.execute('INSERT INTO audit(at,actor,action,case_id,data) VALUES(?,?,?,?,?)',(now().isoformat(),actor,action,id,json.dumps(data)))
 def setup(self,admin,staff):
  if len(admin)<10 or len(staff)<10:raise ValueError('Use passwords with at least 10 characters')
  with self.lock,self.db() as con:
   con.execute('BEGIN IMMEDIATE')
   if con.execute('SELECT COUNT(*) FROM users').fetchone()[0]:raise ValueError('Setup is already complete')
   for name,role,pw in [('ADMIN','admin',admin)]+[(o,'staff',staff) for o in OWNERS]:
    salt=secrets.token_hex(16);con.execute('INSERT INTO users VALUES(?,?,?,?)',(name,salt,digest(pw,salt),role))
 def authenticate(self,name,password):
  with self.db() as con:r=con.execute('SELECT salt,hash,role,name FROM users WHERE name=? COLLATE NOCASE',(str(name).strip(),)).fetchone()
  return {'name':r[3],'role':r[2]} if r and hmac.compare_digest(r[1],digest(password,r[0])) else None
 def accounts(self):
  with self.db() as con:return [{'name':name,'role':role} for name,role in con.execute('SELECT name,role FROM users ORDER BY name COLLATE NOCASE')]
 def create_account(self,name,role,password,actor):
  name=str(name).strip()
  if not 2<=len(name)<=80 or any(ord(ch)<32 for ch in name) or role not in PROCESSING_ROLES:raise ValueError('Enter a name (2-80 characters) and a Maker/Checker role')
  if role in {'checker','maker_checker'}:
   canonical=next((n for n in CHECKER_NAMES if n.casefold()==name.casefold()),None)
   if not canonical:raise ValueError('Choose a Mumbai checker from the configured staff list.')
   name=canonical
  if len(password)<10:raise ValueError('Use a password with at least 10 characters')
  salt=secrets.token_hex(16)
  with self.lock,self.db() as con:
   con.execute('BEGIN IMMEDIATE')
   if con.execute('SELECT 1 FROM users WHERE name=? COLLATE NOCASE',(name,)).fetchone():raise ValueError('This account already exists; use Change account password if needed')
   con.execute('INSERT INTO users VALUES(?,?,?,?)',(name,salt,digest(password,salt),role));self.audit(con,actor,'create_account','',{'name':name,'role':role})
  return {'name':name,'role':role}
 def password(self,name,password):
  if len(password)<10:raise ValueError('Use a password with at least 10 characters')
  salt=secrets.token_hex(16)
  with self.lock,self.db() as con:
   if not con.execute('SELECT 1 FROM users WHERE name=?',(name,)).fetchone():raise ValueError('Choose a valid account')
   con.execute('UPDATE users SET salt=?,hash=? WHERE name=?',(salt,digest(password,salt),name))
 def validate_assignments(self,data,old=None):
  accounts={a['name']:a['role'] for a in self.accounts()}
  for field,roles in [('maker',{'maker','maker_checker'}),('checker',{'checker','maker_checker'})]:
   name=str(data.get(field,'') or '').strip()
   if name and (not old or name!=old.get(field,'')) and accounts.get(name) not in roles:raise ValueError('Create a '+field+' login in Office setup before assigning '+name)
 def save_for_user(self,data,user,expected=None,request_id=''):
  with self.lock:
   data=dict(data);old=self.get(data['id']) if data.get('id') else None
   if old and not case_access(old,user):raise PermissionError('This case is not assigned to you')
   if user['role'] in PROCESSING_ROLES:
    if not old:raise PermissionError('Only back office or administrator can create cases')
    forbidden=[k for k,v in data.items() if k in FIELDS and k not in PROCESSING_FIELDS and str(v or '')!=str(old.get(k,'') or '')]
    if forbidden:raise PermissionError('Only processing status, queries and remarks can be edited. Use Send to maker to transfer a case.')
    if data.get('status') and data['status']!=old['status']:
     allowed={'HOLD FOR QUERY/DOCUMENTS'}
     if user['role'] in {'maker','maker_checker'} and old.get('maker','').casefold()==user['name'].casefold():allowed.add('REPORT IS IN PROCESS')
     if user['role'] in {'checker','maker_checker'} and old.get('checker','').casefold()==user['name'].casefold():allowed.add('REPORT IN CHECKING')
     if data['status'] not in allowed:raise PermissionError('Use Send to checker or Checking complete for the next stage. Bank submission is handled by back office.')
    data={**old,**{k:v for k,v in data.items() if k in PROCESSING_FIELDS}}
   elif user['role']=='staff':data['owner']=user['name']
   elif user['role']!='admin':raise PermissionError('Account role is not permitted')
   self.validate_assignments(data,old)
   return self.save(data,user['name'],expected,request_id)
 def transfer_maker(self,id,target,user,expected,reason=''):
  with self.lock:
   c=self.get(id)
   if not case_access(c,user):raise PermissionError('This case is not assigned to you')
   if c['version']!=expected:raise Conflict('This case changed. Reload the cases list before transferring it.')
   if target==c.get('maker'):raise ValueError('Choose a different maker')
   previous=c.get('maker','');c['status']='REPORT IS IN PROCESS' if c['status']=='REPORT IN CHECKING' else c['status'];c['maker']=target;c['maker_date']=today().isoformat();self.validate_assignments(c,{**c,'maker':previous})
   if not target:raise ValueError('Choose a maker account')
   result=self.save(c,user['name'],expected)
   with self.db() as con:self.audit(con,user['name'],'transfer_maker',id,{'from':previous,'to':target,'reason':str(reason)[:2000]})
   return result
 def send_to_checker(self,id,target,user,expected,reason=''):
  with self.lock:
   c=self.get(id)
   if not case_access(c,user):raise PermissionError('This case is not assigned to you')
   if user['role']=='checker':raise PermissionError('Maker or back office must send the report for checking')
   if user['role']=='maker_checker' and c.get('maker','').casefold()!=user['name'].casefold():raise PermissionError('Only the assigned maker can send this report for checking')
   if c['version']!=expected:raise Conflict('This case changed. Reload the cases list before sending it for checking.')
   if not target:raise ValueError('Choose a checker account')
   previous=c.get('checker','');c['checker']=target;self.validate_assignments(c,{**c,'checker':''})
   c['checker_date']=today().isoformat();c['status']='REPORT IN CHECKING'
   result=self.save(c,user['name'],expected)
   with self.db() as con:self.audit(con,user['name'],'send_to_checker',id,{'from':previous,'to':target,'reason':str(reason)[:2000]})
   return result
 def complete_checking(self,id,user,expected):
  with self.lock:
   c=self.get(id)
   if not (user['role']=='admin' or user['role'] in {'checker','maker_checker'} and c.get('checker','').casefold()==user['name'].casefold()):raise PermissionError('Only the assigned checker can complete checking')
   if c['version']!=expected:raise Conflict('This case changed. Reload it before completing checking.')
   if c['status']!='REPORT IN CHECKING':raise ValueError('This case must be in REPORT IN CHECKING before checking can be completed')
   c['status']='REPORT FOR SIGN';result=self.save(c,user['name'],expected)
   with self.db() as con:self.audit(con,user['name'],'checking_complete',id,{'status':'REPORT FOR SIGN'})
   return result
 def cases(self):
  with self.db() as con:rows=[dict(json.loads(v),version=n) for _,n,v in con.execute('SELECT id,version,data FROM cases ORDER BY rowid DESC')]
  for c in rows:c['photo_link']=c.get('photo_link') or str(self.root/c['folder'])
  return rows
 def get(self,id):
  with self.db() as con:r=con.execute('SELECT version,data FROM cases WHERE id=?',(id,)).fetchone()
  if not r:raise ValueError('Case not found')
  c=dict(json.loads(r[1]),version=r[0]);c['photo_link']=c.get('photo_link') or str(self.root/c['folder']);return c
 @staticmethod
 def visit_folder_name(value):
  name=re.sub(r'[^\w .-]','_',value)[:30].strip(' .') or 'Unassigned'
  return '_'+name if re.match(r'(?i)^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:[.]|$)',name) else name
 def route_pending_visit_folder(self,c):
  # Managed case folders are identified by their case-specific hash suffix.
  # Keep existing paths available for documents and any legacy visit files.
  previous=Path(c['folder'])
  suffix='_'+hashlib.sha256(c['id'].encode()).hexdigest()[:16]
  if c.get('visits') or not previous.name.endswith(suffix) or not re.fullmatch(r'[0-9]{4}-[0-9]{2}',previous.parent.parent.name):
   return
  target=previous.parent.parent/self.visit_folder_name(c.get('engineer',''))/previous.name
  if str(target).casefold()==str(previous).casefold():return
  retained=c.get('legacy_paths',[])
  c['legacy_paths']=list(dict.fromkeys([*retained,str(self.root/previous),*([c['photo_link']] if c.get('photo_link') else [])]))
  c['folder']=str(target)
  c['photo_link']=str(self.root/target)
 def prepare(self,data,old=None,allow_legacy=False):
  c={f:str(data.get(f,'') or '').strip() for f in FIELDS};c['id']=old['id'] if old else c['id'] or 'MUMBAI-'+uuid.uuid4().hex[:16]
  if not c['customer'] or not c['bank'] or c['owner'] not in getattr(self,'owner_names',lambda:OWNERS)():raise ValueError('Customer, bank and back office are required')
  if not old and not allow_legacy and not c.get('branch'):raise ValueError('Bank branch is required for a new case')
  if len(c['customer'])>200 or any(len(v)>12000 for v in c.values()):raise ValueError('One or more fields are too long')
  for f in DATE_FIELDS:dateval(c[f])
  if c['init_time']:dt.time.fromisoformat(c['init_time'])
  excluded=int(c['excluded_days'] or 0)
  if excluded<0 or excluded>3660:raise ValueError('Excluded days must be between 0 and 3660')
  c['excluded_days']=str(excluded);c['status']=c['status'] or 'VISIT PENDING'
  if c['status'] not in STATUSES:raise ValueError('Choose a valid case status')
  if c['submitted_date'] and c['init_date'] and c['submitted_date']<c['init_date'] and not allow_legacy and not (old and old.get('submitted_date')==c['submitted_date'] and old.get('init_date')==c['init_date']):raise ValueError('Submission date cannot precede initiation')
  # Retain an incomplete historical record during import and unrelated edits.
  # New submissions, or removal of a previously recorded date, still require it.
  retained_legacy_gap=bool(old and old.get('legacy_sources') and old.get('status')=='REPORT SUBMITTED' and not old.get('submitted_date'))
  if c['status']=='REPORT SUBMITTED' and not c['submitted_date'] and not allow_legacy and not retained_legacy_gap:raise ValueError('Report Submitted requires the bank submission date')
  if old:
   for key in ['folder','token','created_at']:c[key]=old[key]
  else:
   month=(c['init_date'] or today().isoformat())[:7]
   c['folder']=str(Path(self.setting('visit_root',str(self.root/'Site_Visit_Data')))/month/self.visit_folder_name(c['engineer'])/(self.visit_folder_name(c['customer'])+'_'+hashlib.sha256(c['id'].encode()).hexdigest()[:16]))
   c['token']=secrets.token_urlsafe(24);c['created_at']=now().isoformat()
  c['photo_link']=(old.get('photo_link') if old else '') or c.get('photo_link') or str(self.root/c['folder']);c['updated_at']=now().isoformat()
  if old:
   for key in ['visits','legacy_sources','legacy_paths','import_review','bridge_blocked','shared_document_path','legacy_case_id']:
    if key in old:c[key]=old[key]
   self.route_pending_visit_folder(c)
  return c
 def save(self,data,actor,expected=None,request_id=''):
  with self.lock,self.db() as con:
   con.execute('BEGIN IMMEDIATE')
   key=hashlib.sha256((actor+'|'+request_id).encode()).hexdigest() if request_id and not data.get('id') else ''
   if key:
    previous=con.execute('SELECT c.version,c.data FROM requests r JOIN cases c ON c.id=r.case_id WHERE r.key=?',(key,)).fetchone()
    if previous:return dict(json.loads(previous[1]),version=previous[0])
   r=con.execute('SELECT version,data FROM cases WHERE id=?',(str(data.get('id','')),)).fetchone()
   old=json.loads(r[1]) if r else None
   if old and expected!=r[0]:raise Conflict('Another user saved this case. Reload it before making further changes; your draft remains on this device.')
   if not old and expected is not None:raise Conflict('The case no longer matches this edit')
   c=self.prepare(data,old);version=r[0]+1 if r else 1
   (self.root/c['folder']).mkdir(parents=True,exist_ok=True)
   con.execute('INSERT OR REPLACE INTO cases VALUES(?,?,?)',(c['id'],version,json.dumps(c)));self.audit(con,actor,'update' if old else 'create',c['id'],c)
   if key:con.execute('INSERT INTO requests VALUES(?,?)',(key,c['id']))
  return dict(c,version=version)
 def visit(self,id,token,packet,actor='ENGINEER',expected_engineer_mobile=None):
  with self.lock:
   c=self.get(id)
   if not hmac.compare_digest(c['token'],token):raise ValueError('Invalid visit link')
   request=str(packet.get('request_id',''))
   if not request or len(request)>100:raise ValueError('A visit request ID is required')
   visits=c.get('visits',[])
   if any(v['request_id']==request for v in visits):return c
   if expected_engineer_mobile is not None:
    def mobile(value):
     digits=re.sub(r'\D','',str(value or ''))
     return digits[2:] if len(digits)==12 and digits.startswith('91') else digits
    sender=mobile(expected_engineer_mobile)
    if len(sender)!=10 or sender!=mobile(c.get('engineer_phone')):
     raise ValueError('The case was reassigned during download. The visit remains on the engineer service for office review.')
   dateval(packet.get('visit_date'))
   if not packet.get('visit_date'):raise ValueError('Visit date required')
   files=packet.get('photos',[])
   if not isinstance(files,list) or len(files)>30:raise ValueError('At most 30 photos per visit')
   prepared=[]
   for photo in files:
    raw=base64.b64decode(photo['data'],validate=True)
    if len(raw)>5_000_000 or not (raw.startswith(b'\xff\xd8\xff') or raw.startswith(b'\x89PNG\r\n\x1a\n')):raise ValueError('Use JPEG or PNG photos under 5 MB')
    prepared.append((uuid.uuid4().hex+('.jpg' if raw[:2]==b'\xff\xd8' else '.png'),raw))
   self.route_pending_visit_folder(c)
   visitid=uuid.uuid4().hex;relative=Path(c['folder'])/('Visit_'+visitid);folder=self.root/relative;folder.mkdir(parents=True,exist_ok=False)
   record={'request_id':request,'visit_date':packet['visit_date'],'notes':str(packet.get('notes',''))[:20000],'gps':str(packet.get('gps',''))[:100],'received_at':now().isoformat(),'folder':str(relative),'photos':[n for n,_ in prepared]}
   try:
    for name,raw in prepared:(folder/name).write_bytes(raw)
    (folder/'Visit_Data.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
    c['visits']=visits+[record];c['visit_date']=record['visit_date'];c['data_received']='Y'
    if c['status'] in STATUSES[:2]:c['status']='VISIT DONE'
    with self.db() as con:
     c.pop('version');con.execute('UPDATE cases SET version=version+1,data=? WHERE id=?',(json.dumps(c),id));self.audit(con,actor,'visit',id,record)
   except Exception:shutil.rmtree(folder,ignore_errors=True);raise
   return self.get(id)
 def backup(self,destination,application_root=None):
  from preservation import full_backup
  return full_backup(self,destination,application_root or Path(__file__).resolve().parents[1])

def read_xlsx(path,sheet_name='Allocation'):
 ns={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
 with zipfile.ZipFile(path) as z:
  strings=[]
  if 'xl/sharedStrings.xml' in z.namelist():strings=[''.join(n.itertext()) for n in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si',ns)]
  wb=ET.fromstring(z.read('xl/workbook.xml'));sheet=next((s for s in wb.findall('m:sheets/m:sheet',ns) if s.attrib['name']==sheet_name),None)
  if sheet is None:raise ValueError(f'{path.name}: Allocation worksheet missing')
  rid=sheet.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'];rels=ET.fromstring(z.read('xl/_rels/workbook.xml.rels'));target=next(n.attrib['Target'] for n in rels if n.attrib['Id']==rid);target=target.lstrip('/') if target.startswith('/') else 'xl/'+target
  rows=[]
  for r in ET.fromstring(z.read(target)).findall('m:sheetData/m:row',ns):
   vals={}
   for cell in r:
    name=re.sub(r'\d','',cell.attrib['r']);i=0
    for ch in name:i=i*26+ord(ch)-64
    t=cell.attrib.get('t');v=cell.find('m:v',ns);val=v.text if v is not None and v.text else ''
    if t=='s':val=strings[int(val)]
    elif t=='inlineStr':val=''.join(cell.find('m:is',ns).itertext())
    vals[i-1]=val
   rows.append([vals.get(i,'') for i in range(38)])
  return rows
LEGACY_MAP={1:'ref',2:'lan',3:'product',4:'customer',5:'address',6:'location',7:'contact',8:'contact_phone',9:'init_date',10:'init_time',11:'documents_date',12:'visit_date',13:'visit_delay',14:'engineer',15:'engineer_phone',16:'data_received',18:'maker',19:'checker',20:'submitted_date',21:'photo_link',22:'document_link',23:'bank',24:'id',25:'status',26:'maker_date',27:'checker_date',28:'query',29:'query_status',30:'revised_date',31:'closed_date',32:'remarks',33:'owner',34:'final_approver',35:'approval_date',36:'delay_responsibility',37:'excluded_days'}
def legacy_value(v,key):
 if not v:return ''
 if key in DATE_FIELDS:
  try:return (dt.date(1899,12,30)+dt.timedelta(days=int(float(v)))).isoformat()
  except ValueError:
   for fmt in ['%d-%m-%Y','%Y-%m-%d','%d/%m/%Y']:
    try:return dt.datetime.strptime(v,fmt).date().isoformat()
    except ValueError:pass
   raise ValueError('Unrecognized date: '+str(v))
 if key=='init_time':
  try:mins=round((float(v)%1)*1440)%1440;return f'{mins//60:02}:{mins%60:02}'
  except ValueError:return dt.time.fromisoformat(v).strftime('%H:%M')
 return str(v)
def import_legacy(store,folder):
 folder=Path(folder);config=json.loads((folder/'config.json').read_text('utf-8-sig'));incoming=[];ids=set()
 for source in config['sources']:
  if source['owner'] not in OWNERS:raise ValueError('This importer is for Mumbai staff workbooks only')
  rows=read_xlsx(folder/source['file'])
  if not rows or rows[0][4]!='Customer Name' or rows[0][24]!='Case ID':raise ValueError('Unexpected workbook headings; no cases imported')
  for number,row in enumerate(rows[1:],2):
   if not any(row[i] for i in [1,2,4,5]):continue
   c={key:legacy_value(row[i],key) for i,key in LEGACY_MAP.items()};c['owner']=source['owner']
   c['id']=c['id'] or 'IMPORT-'+hashlib.sha256((c['owner']+'|'+c['ref']+'|'+c['customer']+'|'+c['address']).encode()).hexdigest()[:20]
   if c['id'] in ids:raise ValueError('Duplicate case ID in source workbooks: '+c['id'])
   ids.add(c['id']);c=store.prepare(c);incoming.append(c)
 if not incoming:raise ValueError('No saved cases found in the staff workbooks')
 added=0;skipped=0
 with store.lock,store.db() as con:
  con.execute('BEGIN IMMEDIATE')
  for c in incoming:
   if con.execute('SELECT 1 FROM cases WHERE id=?',(c['id'],)).fetchone():skipped+=1;continue
   (store.root/c['folder']).mkdir(parents=True,exist_ok=True)
   con.execute('INSERT INTO cases VALUES(?,1,?)',(c['id'],json.dumps(c)));store.audit(con,'ADMIN','import',c['id'],c);added+=1
 visits=0;warnings=[];known={c['id']:c for c in store.cases()}
 photo_root=folder/'Site_Visit_Data'
 if photo_root.exists():
  for path in photo_root.rglob('Visit_Data.json'):
   try:
    packet=json.loads(path.read_text('utf-8-sig'));f=packet.get('fields',{});id=f.get('caseId') or packet.get('caseId');c=known.get(id)
    if not c:continue
    request='legacy-'+str(packet.get('id',hashlib.sha256(str(path.relative_to(photo_root)).encode()).hexdigest()))+'-'+str(packet.get('revision',1))
    if any(v['request_id']==request for v in c.get('visits',[])):continue
    photos=[{'data':base64.b64encode(p.read_bytes()).decode()} for p in path.parent.iterdir() if p.is_file() and p.suffix.lower() in ['.jpg','.jpeg','.png']]
    result=store.visit(id,c['token'],{'request_id':request,'visit_date':f.get('visitDate') or packet.get('visitDate') or c.get('visit_date'),'notes':json.dumps(f,ensure_ascii=False),'photos':photos},'ADMIN IMPORT')
    target=store.root/result['visits'][-1]['folder']/'Original_Visit_Data.json';shutil.copy2(path,target);known[id]=result;visits+=1
   except Exception as e:warnings.append(str(path.relative_to(photo_root))+': '+str(e))
 return {'imported':added,'skipped_existing':skipped,'visit_packets_copied':visits,'warnings':warnings,'source':str(folder)}

def export_book(path,cases,month,kind='MIS',bank_only=False):
 import xlsxwriter
 path=Path(path);path.parent.mkdir(parents=True,exist_ok=True);temp=path.with_name('.'+uuid.uuid4().hex+'.xlsx')
 chosen=scope(cases,month);a,b=month_bounds(month);asof=min(today(),b-dt.timedelta(days=1));fields=list(FIELDS)
 if bank_only:fields=[f for f in fields if f not in ['photo_link','document_link','contact_phone','engineer_phone','remarks','query','excluded_days','delay_responsibility']]
 try:
  with xlsxwriter.Workbook(temp,{'strings_to_formulas':False,'strings_to_urls':False}) as w:
   head=w.add_format({'bold':True,'bg_color':'#183B4E','font_color':'white','text_wrap':True});datefmt=w.add_format({'num_format':'dd-mm-yyyy'});wrap=w.add_format({'text_wrap':True,'valign':'top'});num=w.add_format({'num_format':'0.0'})
   abstract=w.add_worksheet('Abstract');abstract.set_column(0,0,35);abstract.set_column(1,9,20);abstract.write(0,0,'PCPL Mumbai '+kind+' | '+month,head);abstract.write(1,0,'Generated '+now().strftime('%d-%m-%Y %H:%M'));abstract.write(2,0,'Monthly cases include pending carry forward. Undated cases are flagged, excluded from dated receipts.')
   m=metrics(cases,month)
   for i,(key,v) in enumerate(m.items(),4):abstract.write(i,0,key.replace('_',' ').title());abstract.write(i,1,'' if v is None else v)
   labels=[LABELS[FIELDS.index(f)] for f in fields]+(['TAT Days','aTAT Days','Review Required'] if kind=='MIS' else [])
   def details(title,rows):
    sheet=w.add_worksheet(title)
    for i,label in enumerate(labels):sheet.write(0,i,label,head)
    sheet.freeze_panes(1,4);sheet.autofilter(0,0,max(1,len(rows)),len(labels)-1);sheet.set_row(0,40);sheet.set_column(0,len(labels)-1,20)
    for j,f in enumerate(fields):
     if f in ['address','remarks','query','photo_link','document_link']:sheet.set_column(j,j,55)
     elif f in ['customer','engineer','bank']:sheet.set_column(j,j,28)
    for i,c in enumerate(rows,1):
     sheet.set_row(i,45)
     for j,f in enumerate(fields):
      v=c.get(f,'')
      if f in DATE_FIELDS and v:sheet.write_datetime(i,j,dt.datetime.combine(dateval(v),dt.time()),datefmt)
      elif f=='excluded_days':sheet.write_number(i,j,int(v or 0))
      else:sheet.write_string(i,j,str(v),wrap)
     if kind=='MIS':
      t,at=tat(c,asof);n=len(fields)
      for j,v in enumerate([t,at,'CHECK INITIATION DATE/TIME' if t is None else ''],n):sheet.write(i,j,'' if v is None else v)
    return sheet
   details('Allocation' if kind=='Allocation' else 'All Cases',chosen)
   banks=sorted({c['bank'] for c in chosen})
   summary_headers=['Bank','Received','Visit Pending','Visit For Tomorrow','Visit Done','Report In Progress','Report In Checking','Report For Sign','Report Sent','Hold Query/Documents','Cancelled/Returned','Carry Forward']
   for j,v in enumerate(summary_headers):abstract.write(17,j,v,head)
   abstract.set_row(17,42);abstract.set_column(1,11,20)
   for r,bank in enumerate(banks,18):
    rows=[c for c in chosen if c['bank']==bank];mm=metrics([c for c in cases if c['bank']==bank],month)
    counts=[bank,mm['received']]+[sum(c['status']==status for c in rows) for status in STATUSES[:9]]+[mm['carry_forward']]
    for j,v in enumerate(counts):abstract.write(r,j,v)
   if kind=='MIS' and not bank_only:
    index=w.add_worksheet('Bank Index');index.set_column(0,1,40);index.write_row(0,0,['Bank','Worksheet'],head)
    for i,bank in enumerate(banks,1):
     name=('B'+str(i).zfill(2)+' '+re.sub(r'[\\/?*\[\]:]',' ',bank))[:31]
     details(name,[c for c in chosen if c['bank']==bank]);index.write(i,0,bank);index.write_url(i,1,"internal:'"+name.replace("'","''")+"'!A1",string=name)
   if kind=='MIS':
    s=w.add_worksheet('Monthly TAT');columns=['Month','Received','Submitted','Average TAT','Pending','Within TAT','Delayed','Missing Inputs','Carry Forward'];s.set_column(0,8,19)
    for j,v in enumerate(columns):s.write(0,j,v,head)
    months=sorted({month}|{c['init_date'][:7] for c in cases if c.get('init_date')}|{c['submitted_date'][:7] for c in cases if c.get('submitted_date')})
    for i,mo in enumerate(months,1):
     mm=metrics(cases,mo)
     for j,key in enumerate(['month','received','submitted','average_tat','pending','within_tat','delayed','missing_inputs','carry_forward']):s.write(i,j,'' if mm[key] is None else mm[key],num if j==3 else None)
    for typ,col,title,atcell in [('column',1,'Cases received and submitted','A7'),('line',3,'Average submitted TAT','J7')]:
     chart=w.add_chart({'type':typ});chart.add_series({'name':['Monthly TAT',0,col],'categories':['Monthly TAT',1,0,len(months),0],'values':['Monthly TAT',1,col,len(months),col]})
     if col==1:chart.add_series({'name':['Monthly TAT',0,2],'categories':['Monthly TAT',1,0,len(months),0],'values':['Monthly TAT',1,2,len(months),2]})
     chart.set_title({'name':title});s.insert_chart(('A' if col==1 else 'J')+str(len(months)+4),chart)
   w.set_properties({'title':'PCPL Mumbai '+kind,'comments':'Snapshot from the central case database. Enter changes in the PCPL application.'})
  os.replace(temp,path)
 finally:temp.unlink(missing_ok=True)
 return str(path)


def case_folders(store,c):
 roots=[('Uploads',store.root/c['folder'])]
 for i,p in enumerate(c.get('legacy_paths',[])):
  if not p:continue
  # Workbook exports sometimes double every backslash. Normalize only for filesystem access.
  if os.name=='nt':p=(chr(92)*2 if p.startswith(chr(92)*2) else '')+chr(92).join(x for x in p.split(chr(92)) if x)
  roots.append(('Original'+str(i+1),Path(p)))
 unique=[];seen=set()
 for label,p in roots:
  key=str(p).casefold()
  if key not in seen:unique.append((label,p));seen.add(key)
 return unique
