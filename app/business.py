"""Report registry, editable masters and immutable invoice snapshots for Mumbai."""
import base64, copy, difflib, html, io, math, urllib.request, urllib.error
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, ROUND_FLOOR
from core import *

DATA_FIELDS=[('report_date','Report Date'),('bank','Bank Name'),('product','Type of Case'),('customer','Customer Name'),('address','Address'),('location','Location'),('sublocation','Sub-location'),('carpet_area','Carpet Area'),('builtup_area','Built Up / Salable Area (Sq.Ft)'),('rate_sft','Rate/sft'),('land_area','Land area'),('land_rate','Land Rate/SFT'),('remarks','Remarks')]
CAPTURE_FIELDS=['sublocation','carpet_area','builtup_area','rate_sft','land_area','land_rate','remarks','latitude','longitude']
def money(v):
 try:
  n=Decimal(str(v or '0'))
  if not n.is_finite() or n<0 or n>Decimal('10000000000'):raise ValueError('Amount must be between 0 and 10,000,000,000')
  return n.quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
 except (InvalidOperation,TypeError):raise ValueError('Use a valid numeric amount')
def norm(v):return re.sub(r'[^a-z0-9]','',str(v).casefold())
def text(v,limit=12000):
 s=str(v or '').strip()
 if len(s)>limit or any(ord(c)<32 and c not in '\n\r\t' for c in s):raise ValueError('Text is too long or contains control characters')
 return s
def coord(v,latitude=True):
 try:n=float(v)
 except (ValueError,TypeError):raise ValueError('Enter decimal latitude / longitude')
 if not math.isfinite(n) or abs(n)>(90 if latitude else 180):raise ValueError('Invalid latitude / longitude')
 return n
def financial_year(date):
 d=dateval(date);return d.year if d.month>=4 else d.year-1
def read_rows(con,table):return [json.loads(r[0]) for r in con.execute('SELECT data FROM '+table+' ORDER BY rowid')]

class OfficeStore(Store):
 def __init__(self,root):
  super().__init__(root)
  with self.db() as con:
   con.executescript('''CREATE TABLE IF NOT EXISTS business_reports(id TEXT PRIMARY KEY,case_id TEXT NOT NULL,seq INTEGER NOT NULL,data TEXT NOT NULL,UNIQUE(case_id,seq));
CREATE TABLE IF NOT EXISTS business_invoices(id TEXT PRIMARY KEY,fy INTEGER NOT NULL,number TEXT NOT NULL COLLATE NOCASE,data TEXT NOT NULL,UNIQUE(fy,number));
CREATE TABLE IF NOT EXISTS business_billed(report_id TEXT PRIMARY KEY,invoice_id TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS business_receipts(id TEXT PRIMARY KEY,invoice_id TEXT NOT NULL,request_id TEXT UNIQUE,data TEXT NOT NULL);''')
  if not self.setting('business_config'):
   seed=json.loads(Path(__file__).with_name('business_seed.json').read_text('utf-8'))
   seed['engineers']=[{'id':uuid.uuid4().hex,'name':n,'mobile':p,'active':True} for n,p in LOOKUPS['engineers']]
   seed['version']=1
   self.settings('business_config',seed)
 def config(self):return copy.deepcopy(self.setting('business_config'))
 def owner_names(self):
  return sorted(set(OWNERS)|{a['name'] for a in self.accounts() if a['role']=='staff'})
 def validate_assignments(self,data,old=None):
  super().validate_assignments(data,old)
  for field in ['maker','checker']:
   name=data.get(field,'')
   if name and (not old or name!=old.get(field)) and not self.active_account(name):raise ValueError('Choose an active '+field+' account')
 def save_for_user(self,data,user,expected=None,request_id=''):
  data=dict(data)
  if not data.get('id'):
   try:b=self.bank(data.get('bank',''))
   except ValueError:b=None
   if b:
    if not b['active']:raise ValueError('This bank is inactive. Ask ADMIN to reactivate it before a new allocation.')
    owner=b.get('owner','')
    if owner and user['role']=='admin':data['owner']=owner
    elif owner and user['role']=='staff' and owner.casefold()!=user['name'].casefold():raise ValueError('This bank is allocated to '+owner+'. Create the case from that back office, or ask ADMIN to change the bank allocation.')
  return super().save_for_user(data,user,expected,request_id)
 def active_account(self,name):return name.casefold() not in [s.casefold() for s in self.setting('disabled_accounts',[])]
 def authenticate(self,name,password):
  u=super().authenticate(name,password)
  return u if u and self.active_account(u['name']) else None
 def create_account(self,name,role,password,actor):
  name=text(name,80).upper()
  if role not in {'staff','accounts','maker','checker','maker_checker'} or len(name)<2:raise ValueError('Choose an account name and role')
  if len(password)<10:raise ValueError('Use a password with at least 10 characters')
  with self.lock,self.db() as con:
   con.execute('BEGIN IMMEDIATE')
   if con.execute('SELECT 1 FROM users WHERE name=? COLLATE NOCASE',(name,)).fetchone():raise ValueError('Account already exists. Change its password or active status instead.')
   salt=secrets.token_hex(16);con.execute('INSERT INTO users VALUES(?,?,?,?)',(name,salt,digest(password,salt),role));self.audit(con,actor,'create_account','',{'name':name,'role':role})
  return {'name':name,'role':role}
 def account_state(self,name,active,actor):
  if name.casefold()=='admin' or name.casefold()==actor.casefold():raise ValueError('The main administrator and your own login cannot be deactivated here')
  if not any(a['name']==name for a in self.accounts()):raise ValueError('Account not found')
  with self.lock:
   disabled=[s for s in self.setting('disabled_accounts',[]) if s!=name]
   if not active:disabled.append(name)
   self.settings('disabled_accounts',disabled)
   with self.db() as con:self.audit(con,actor,'account_active','',{'name':name,'active':active})
  return {'ok':True}
 def bank(self,value,cfg=None):
  cfg=cfg or self.config();matches=[b for b in cfg['banks'] if value==b['id'] or norm(value) in {norm(b['name']),*[norm(a) for a in b.get('aliases',[])]}]
  if len(matches)!=1:raise ValueError('Select a unique billing bank in Report submission / Admin Setup')
  return matches[0]
 def save_master(self,kind,body,user):
  if user['role']!='admin':raise PermissionError('Administrator access required')
  with self.lock,self.db() as con:
   cfg=self.config()
   if body.get('version')!=cfg['version']:raise Conflict('Setup changed. Reopen it before saving.')
   item=body.get('item',{});action=body.get('action','save')
   if kind=='office':
    office={k:text(item.get(k),4000) for k in cfg['office']}
    coord(office['latitude']);coord(office['longitude'],False)
    if not office['name'] or not office['gstin']:raise ValueError('Office name and GSTIN are required')
    cfg['office']=office
   elif kind in {'banks','fees','engineers'}:
    records=cfg[kind];old=next((x for x in records if x['id']==item.get('id')),None)
    if item.get('id') and not old:raise Conflict('Master entry no longer exists')
    v=copy.deepcopy(old or {});v['id']=v.get('id') or uuid.uuid4().hex;v['active']=bool(item.get('active',True))
    if kind=='banks':
     for k in ['name','address','gstin','owner','heading','subject','payment_details','footer','sac','cgst','sgst','igst','tally_ledger','effective_date']:v[k]=text(item.get(k),4000)
     if not v['name']:raise ValueError('Bank name is required')
     v['aliases']=[text(s,200) for s in str(item.get('aliases','')).splitlines() if s.strip()]
     for b in records:
      if b['id']!=v['id'] and {norm(v['name']),*[norm(a) for a in v['aliases']]} & {norm(b['name']),*[norm(a) for a in b.get('aliases',[])]}:raise ValueError('Bank name / alias belongs to another bank')
     if v['gstin'] and not re.fullmatch(r'\d{2}[A-Z]{5}\d{4}[A-Z][A-Z0-9]Z[A-Z0-9]',v['gstin']):raise ValueError('GSTIN must have 15 valid-format characters, or remain blank for review')
     if v['owner'] and v['owner'] not in self.owner_names():raise ValueError('Choose a back office account')
     for k in ['cgst','sgst','igst']:
      if money(v[k])>100:raise ValueError('Tax percentage must be 0-100')
     if money(v['igst']) and (money(v['cgst']) or money(v['sgst'])):raise ValueError('Choose either IGST or CGST/SGST')
     v['template']=item.get('template','standard')
     if v['template'] not in ['standard','boxed','summary']:raise ValueError('Choose an invoice layout')
     v['custom_template']=text(item.get('custom_template'),60000)
     if v['custom_template'] and not all('{{'+k+'}}' in v['custom_template'] for k in ['invoice_number','fee_table','totals','recipient']):raise ValueError('Custom HTML must contain {{invoice_number}}, {{fee_table}}, {{totals}} and {{recipient}}')
     v['review_required']=not bool(item.get('reviewed'))
     dateval(v['effective_date'])
    elif kind=='engineers':
     v['name']=text(item.get('name'),100);v['mobile']=re.sub(r'\D','',str(item.get('mobile','')))
     if not v['name'] or len(v['mobile'])!=10:raise ValueError('Engineer name and 10-digit mobile are required')
     if any(x['id']!=v['id'] and (x['name'].casefold()==v['name'].casefold() or x['mobile']==v['mobile']) for x in records):raise ValueError('Engineer name or mobile already exists')
    else:
     for k in ['bank_id','product','effective_from','effective_to','note']:v[k]=text(item.get(k),2000)
     self.bank(v['bank_id'],cfg);v['rate']=str(money(item.get('rate')))
     for k in ['min_km','max_km']:
      s=str(item.get(k,'')).strip()
      if s and (not s.isdigit() or int(s)>10000):raise ValueError('Distance slabs use whole kilometres')
      v[k]=s
     if v['min_km'] and v['max_km'] and int(v['min_km'])>int(v['max_km']):raise ValueError('Minimum distance exceeds maximum')
     if not v['product'] or not v['effective_from']:raise ValueError('Billing product and effective date are required')
     dateval(v['effective_from']);dateval(v['effective_to'])
     if v['effective_to'] and v['effective_to']<v['effective_from']:raise ValueError('Effective end precedes start')
    if old:records[records.index(old)]=v
    else:records.append(v)
   else:raise ValueError('Unknown setup section')
   cfg['version']+=1
   con.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('business_config',json.dumps(cfg)));self.audit(con,user['name'],'master_'+kind,'',{'id':item.get('id'),'version':cfg['version']})
  return {'ok':True,'version':cfg['version']}
 def move_bank(self,body,user):
  if user['role']!='admin':raise PermissionError('Administrator access required')
  with self.lock,self.db() as con:
   cfg=self.config()
   if body.get('version')!=cfg['version']:raise Conflict('Setup changed. Reload before moving banks.')
   b=self.bank(body['bank_id'],cfg);owner=text(body.get('owner'),80)
   if owner not in self.owner_names() or not self.active_account(owner):raise ValueError('Choose an active back office')
   b['owner']=owner;cfg['version']+=1;count=0
   if body.get('pending'):
    for id,raw in con.execute('SELECT id,data FROM cases').fetchall():
     c=json.loads(raw)
     try:match=self.bank(c['bank'],cfg)['id']==b['id']
     except ValueError:match=False
     if match and not c.get('submitted_date') and c['status'] not in ['CLOSED','CANCELLED / RETURNED']:
      previous=c['owner'];c['owner']=owner;c['updated_at']=now().isoformat();con.execute('UPDATE cases SET version=version+1,data=? WHERE id=?',(json.dumps(c),id));self.audit(con,user['name'],'bank_reassign',id,{'from':previous,'to':owner});count+=1
   con.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('business_config',json.dumps(cfg)));self.audit(con,user['name'],'bank_default_owner','',{'bank':b['name'],'owner':owner,'pending_moved':count})
  return {'ok':True,'pending_moved':count}
 def duplicates(self,data,user):
  if user['role'] not in ['admin','staff','maker','checker','maker_checker','accounts']:raise PermissionError('Back office access required')
  addr=norm(data.get('address'));lan=norm(data.get('lan'));customer=norm(data.get('customer'));out=[]
  with self.db() as con:reports=read_rows(con,'business_reports')
  latest={r['case_id']:r for r in reports}
  for c in self.cases():
   if c['id']==data.get('id'):continue
   a=norm(c.get('address'));reasons=[]
   if lan and len(lan)>=5 and lan==norm(c.get('lan')):reasons.append('Same LAN / reference')
   if addr and len(addr)>=12 and a==addr:reasons.append('Same property address')
   elif addr and a and len(addr)>=20 and difflib.SequenceMatcher(None,addr,a).ratio()>=.88:reasons.append('Similar property address; verify unit / flat')
   if customer and len(customer)>=6 and customer==norm(c.get('customer')):reasons.append('Same customer; verify property')
   if reasons:
    r=latest.get(c['id']);out.append({'id':c['id'],'customer':c['customer'],'bank':c['bank'],'address':c['address'],'status':c['status'],'report_date':r['report_date'] if r else c.get('submitted_date',''),'reasons':reasons})
  from shared_database import duplicate_search
  merged={r['id']:r for r in out}
  for r in duplicate_search(self,data,user):merged.setdefault(r['id'],r)
  return list(merged.values())[:150]
 def reports(self,user=None):
  with self.db() as con:rows=read_rows(con,'business_reports')
  allowed={c['id'] for c in self.cases() if not user or case_access(c,user)}
  return [r for r in rows if r['case_id'] in allowed]
 def report_access(self,id,user):
  with self.db() as con:r=con.execute('SELECT data FROM business_reports WHERE id=?',(id,)).fetchone()
  if not r:raise ValueError('Report not found')
  r=json.loads(r[0])
  if not case_access(self.get(r['case_id']),user):raise PermissionError('This case is not assigned to you')
  return r
 def report_submit(self,body,user):
  if user['role'] not in ['admin','staff']:raise PermissionError('Back office uploads finalised reports')
  from ai_capture import submission_provenance,docx_sources
  request_id=text(body.get('request_id'),100)
  if not request_id:raise ValueError('Submission request ID required')
  with self.lock,self.db() as con:
   con.execute('BEGIN IMMEDIATE');c=self.get(body['case_id'])
   if not case_access(c,user):raise PermissionError('This case is not assigned to you')
   previous=[r for r in read_rows(con,'business_reports') if r['case_id']==c['id']]
   existing=next((r for r in previous if r['request_id']==request_id),None)
   if existing:return existing
   if c['version']!=body.get('case_version'):raise Conflict('Case changed. Reopen report submission.')
   provenance=submission_provenance(self,body,user)
   if c['status'] not in ['REPORT FOR SIGN','REPORT SUBMITTED','CLOSED']:raise ValueError('Complete checker review before uploading the finalised report')
   cfg=self.config();b=self.bank(body.get('bank_id'),cfg)
   if not b['active']:raise ValueError('Billing bank is inactive')
   r={'id':uuid.uuid4().hex,'case_id':c['id'],'seq':len(previous)+1,'request_id':request_id,'report_date':text(body.get('report_date'),10),'submitted_date':text(body.get('submitted_date'),10),'bank_id':b['id'],'bank':b['name'],'customer':c['customer'],'address':c['address'],'location':c['location'],'product':c['product'],'lan':c['lan'],'owner':c['owner'],'checker':c.get('checker',''),'by':user['name'],'at':now().isoformat()}
   for k in ['report_date','submitted_date']:
    if not r[k]:raise ValueError('Report date and bank submission date are required')
    dateval(r[k])
   if r['submitted_date']<r['report_date']:raise ValueError('Submission date cannot precede report date')
   if previous and r['submitted_date']<previous[-1]['submitted_date']:raise ValueError('Revised submission cannot precede the previous submission')
   if not previous and c.get('init_date') and r['submitted_date']<c['init_date']:raise ValueError('Submission date cannot precede initiation')
   if provenance:r['ai_extraction']=provenance
   for k in CAPTURE_FIELDS:r[k]=text(body.get(k))
   if r['latitude'] or r['longitude']:coord(r['latitude']);coord(r['longitude'],False)
   r['change_summary']=text(body.get('change_summary'),4000)
   if previous and not r['change_summary']:raise ValueError('Describe changes in this revised report')
   old=previous[-1] if previous else {}
   r['changes']={k:{'before':old.get(k,''),'after':r.get(k,'')} for k in ['report_date',*CAPTURE_FIELDS] if old.get(k,'')!=r.get(k,'')}
   r['rule_id']=text(body.get('rule_id'),100);r['approval']={k:text(body.get('approval',{}).get(k),4000) for k in ['amount','by','date','evidence']}
   r['chargeable']=bool(body.get('chargeable',not previous))
   if not previous and not r['chargeable']:raise ValueError('Original report requires a billing fee; use approved zero fee if waived')
   if r['approval']['amount'] or previous and r['chargeable']:
    money(r['approval']['amount'])
    if r['approval']['amount']=='':raise ValueError('Revised report fee requires approved amount')
    if not all(r['approval'][k] for k in ['by','date','evidence']):raise ValueError('Special/revision fee requires approver, approval date and evidence reference')
    dateval(r['approval']['date'])
   r['files']=[];files=body.get('files',[])
   if not 1<=len(files)<=20:raise ValueError('Upload a PDF or 1-20 screenshots for this report')
   prepared=[]
   for f in files:
    raw=base64.b64decode(f['data'],validate=True);ext=Path(f['name']).suffix.lower()
    valid=ext=='.pdf' and raw.startswith(b'%PDF-') or ext in ['.jpg','.jpeg'] and raw.startswith(b'\xff\xd8\xff') or ext=='.png' and raw.startswith(b'\x89PNG\r\n\x1a\n')
    if ext=='.docx' and raw.startswith(b'PK') and len(raw)<=15_000_000:docx_sources(f['name'],raw);valid=True
    if not valid or len(raw)>15_000_000:raise ValueError('Use PDF, JPEG, PNG or screenshot Word reports under 15 MB each')
    name=uuid.uuid4().hex[:8]+'_'+re.sub(r'[^\w .-]','_',Path(f['name']).name)[:100];prepared.append((name,raw))
   folder=self.root/'Reports'/r['id'];folder.mkdir(parents=True,exist_ok=False)
   try:
    for name,raw in prepared:
     (folder/name).write_bytes(raw);r['files'].append({'name':name,'sha256':hashlib.sha256(raw).hexdigest(),'size':len(raw)})
    con.execute('INSERT INTO business_reports VALUES(?,?,?,?)',(r['id'],c['id'],r['seq'],json.dumps(r)))
    c.pop('version',None);c['status']='REPORT SUBMITTED';c['revised_date' if previous else 'submitted_date']=r['submitted_date'];c['updated_at']=r['at']
    con.execute('UPDATE cases SET version=version+1,data=? WHERE id=?',(json.dumps(c),c['id']));self.audit(con,user['name'],'report_revision' if previous else 'report_submitted',c['id'],{'report_id':r['id'],'seq':r['seq'],'changes':r['changes'],'summary':r['change_summary']})
   except Exception:shutil.rmtree(folder,ignore_errors=True);raise
  return r
 def road_distance(self,body,user,fetcher=None):
  if user['role'] not in ['admin','staff']:raise PermissionError('Back office access required')
  with self.lock:
   c=self.get(body['case_id'])
   if not case_access(c,user):raise PermissionError('This case is not assigned to you')
   cfg=self.config();o=cfg['office'];dest=[coord(body['latitude']),coord(body['longitude'],False)];origin=[coord(o['latitude']),coord(o['longitude'],False)]
   source='Google Routes';evidence=''
   if body.get('manual'):
    try:km=Decimal(str(body.get('km','')))
    except InvalidOperation:raise ValueError('Enter a valid road distance')
    if not km.is_finite() or km<0 or km>10000:raise ValueError('Road distance must be 0-10000 km')
    evidence=text(body.get('evidence'),2000)
    if not evidence:raise ValueError('Provide the map / route evidence for the verified one-way road distance')
    source='Manually verified road route'
   else:
    from bridge import protect
    key=self.setting('routing_key')
    if not key:raise ValueError('Configure a Google Routes API key in Admin Setup, or enter a verified road distance with evidence')
    request={'origin':{'location':{'latLng':{'latitude':origin[0],'longitude':origin[1]}}},'destination':{'location':{'latLng':{'latitude':dest[0],'longitude':dest[1]}}},'travelMode':'DRIVE','routingPreference':'TRAFFIC_UNAWARE','computeAlternativeRoutes':False,'units':'METRIC'}
    req=urllib.request.Request('https://routes.googleapis.com/directions/v2:computeRoutes',data=json.dumps(request).encode(),headers={'Content-Type':'application/json','X-Goog-Api-Key':protect(key,True),'X-Goog-FieldMask':'routes.distanceMeters'})
    try:
     with (fetcher or urllib.request.urlopen)(req,timeout=30) as response:answer=json.loads(response.read(100000))
     metres=answer['routes'][0]['distanceMeters'];km=Decimal(str(metres))/1000
    except Exception:raise ValueError('Road route could not be calculated. Check routing configuration or use a verified road distance; no straight-line fallback was used.') from None
   record={'km':str(km),'billing_km':int(km.to_integral_value(rounding=ROUND_FLOOR)),'origin':origin,'destination':dest,'source':source,'evidence':evidence,'at':now().isoformat(),'by':user['name']}
   with self.db() as con:
    con.execute('INSERT OR REPLACE INTO settings VALUES(?,?)',('road_'+c['id'],json.dumps(record)));self.audit(con,user['name'],'road_distance',c['id'],record)
   return record
 def quote(self,r,cfg):
  if not r['chargeable']:return {'amount':'0.00','description':'Revision (no fee approved)','ready':False,'error':'No fee approved for this revision'}
  if r['approval']['amount']!='':return {'amount':str(money(r['approval']['amount'])),'description':('Revised report' if r['seq']>1 else 'Special approved fee'),'ready':True,'approval':r['approval']}
  if r['seq']>1:return {'ready':False,'error':'Revision fee approval required'}
  rule=next((x for x in cfg['fees'] if x['id']==r['rule_id'] and x['bank_id']==r['bank_id'] and x['active']),None)
  if not rule:return {'ready':False,'error':'Select an active product fee rule'}
  if r['submitted_date']<rule['effective_from'] or rule['effective_to'] and r['submitted_date']>rule['effective_to']:return {'ready':False,'error':'Fee rule not effective on submission date'}
  result={'amount':str(money(rule['rate'])),'description':rule['product'],'ready':True,'rule':copy.deepcopy(rule)}
  if rule['min_km']!='' or rule['max_km']!='':
   distance=self.setting('road_'+r['case_id']);o=cfg['office']
   try:dest=[coord(r['latitude']),coord(r['longitude'],False)]
   except ValueError:return {'ready':False,'error':'Property coordinates required for distance fee'}
   if not distance or distance['destination']!=dest or distance['origin']!=[coord(o['latitude']),coord(o['longitude'],False)]:return {'ready':False,'error':'Calculate / verify one-way road distance for these coordinates'}
   k=distance['billing_km']
   if rule['min_km']!='' and k<int(rule['min_km']) or rule['max_km']!='' and k>int(rule['max_km']):return {'ready':False,'error':'Selected product fee does not match road-distance slab ('+str(k)+' km)'}
   result['distance']=distance
  return result
 def fee_assign(self,body,user):
  if user['role'] not in ['admin','staff','accounts']:raise PermissionError('Billing access required')
  with self.lock,self.db() as con:
   row=con.execute('SELECT data FROM business_reports WHERE id=?',(body['report_id'],)).fetchone()
   if not row:raise ValueError('Report not found')
   r=json.loads(row[0]);c=self.get(r['case_id'])
   if user['role']=='staff' and not case_access(c,user):raise PermissionError('This case is not assigned to you')
   if con.execute('SELECT 1 FROM business_billed WHERE report_id=?',(r['id'],)).fetchone():raise ValueError('Issued invoice fees cannot be changed')
   if r['seq']==1 and not body.get('chargeable',True):raise ValueError('Original fee waivers require an approved zero amount')
   before=copy.deepcopy(r);r['rule_id']=text(body.get('rule_id'),100);r['chargeable']=bool(body.get('chargeable',True));r['approval']={k:text(body.get('approval',{}).get(k),4000) for k in ['amount','by','date','evidence']}
   if r['approval']['amount']!='' or r['seq']>1 and r['chargeable']:
    if not all(r['approval'][k] for k in ['amount','by','date','evidence']):raise ValueError('Complete approved amount, approver, date and evidence')
    money(r['approval']['amount']);dateval(r['approval']['date'])
   con.execute('UPDATE business_reports SET data=? WHERE id=?',(json.dumps(r),r['id']));self.audit(con,user['name'],'report_fee',r['case_id'],{'before':before,'after':r})
  return {'ok':True}
 def billing_rows(self,month,bank_id,user):
  if user['role'] not in ['admin','accounts']:raise PermissionError('Admin / accounts access required')
  month_bounds(month);cfg=self.config()
  with self.db() as con:
   rows=read_rows(con,'business_reports');billed=dict(con.execute('SELECT report_id,invoice_id FROM business_billed'))
  result=[]
  for r in rows:
   if r['submitted_date'][:7]>month or (r['id'] in billed and r['submitted_date'][:7]!=month) or bank_id and r['bank_id']!=bank_id:continue
   quote=self.quote(r,cfg)
   # A retained report revision is not automatically an invoice charge.
   # Hide only known zero / non-chargeable revisions, never unresolved fees.
   if r['seq']>1 and ('amount' in quote and money(quote['amount'])==0 or not r['chargeable']):continue
   result.append(dict(r,quote=quote,invoice_id=billed.get(r['id'])))
  return result
 def issue_invoice(self,body,user):
  if user['role'] not in ['admin','accounts']:raise PermissionError('Admin / accounts access required')
  with self.lock,self.db() as con:
   con.execute('BEGIN IMMEDIATE');cfg=self.config();b=self.bank(body['bank_id'],cfg);month=text(body['month'],7);month_bounds(month);date=text(body['date'],10);fy=financial_year(date);number=text(body['number'],16)
   if not re.fullmatch(r'[A-Za-z0-9/-]{1,16}',number):raise ValueError('Invoice number: 1-16 letters, numbers, slash or hyphen')
   if b.get('review_required') or not b['active']:raise ValueError('ADMIN must review and confirm this bank’s invoice details / template first')
   if not b['address'] or not b['gstin'] and not body.get('unregistered_confirmed'):raise ValueError('Bank address and GSTIN are required; explicitly confirm if the recipient is unregistered')
   ids=body.get('report_ids',[])
   if not ids or len(ids)!=len(set(ids)):raise ValueError('Select unique unbilled report charges')
   rows={r['id']:r for r in self.billing_rows(month,b['id'],user)};selected=[]
   for id in ids:
    r=rows.get(id)
    if not r or r['invoice_id']:raise Conflict('A report is unavailable or already billed. Reload the billing list.')
    if not r['quote']['ready']:raise ValueError(r['quote']['error'])
    if r['submitted_date']>date:raise ValueError('Invoice date cannot precede a selected submission')
    selected.append(r)
   total=sum((money(r['quote']['amount']) for r in selected),Decimal(0));cgst=money(total*money(b['cgst'])/100);sgst=money(total*money(b['sgst'])/100);igst=money(total*money(b['igst'])/100)
   inv={'id':uuid.uuid4().hex,'number':number,'date':date,'month':month,'bank':b,'office':cfg['office'],'rows':selected,'amount':str(total),'cgst':str(cgst),'sgst':str(sgst),'igst':str(igst),'total':str(total+cgst+sgst+igst),'by':user['name'],'at':now().isoformat(),'po':text(body.get('po'),100)}
   # Preview is tied to exact details/rates/route evidence; reject stale browser previews.
   stamp=self.invoice_stamp(inv)
   if any(i['bank']['id']==b['id'] and i['month']==month for i in read_rows(con,'business_invoices')):raise ValueError('A consolidated invoice already exists for this bank/month. Unbilled late charges carry forward to the next month.')
   if body.get('preview'):
    return dict(inv,stamp=stamp)
   if body.get('stamp')!=stamp:raise Conflict('Invoice details changed. Preview again before issuing.')
   try:con.execute('INSERT INTO business_invoices VALUES(?,?,?,?)',(inv['id'],fy,number,json.dumps(inv)))
   except sqlite3.IntegrityError:raise ValueError('Invoice number already used in this financial year')
   for r in selected:con.execute('INSERT INTO business_billed VALUES(?,?)',(r['id'],inv['id']))
   self.audit(con,user['name'],'invoice_issued','',{'id':inv['id'],'number':number,'total':inv['total']})
  return inv
 def invoice_stamp(self,inv):
  x={k:v for k,v in inv.items() if k not in ['id','at','by']}
  return hashlib.sha256(json.dumps(x,sort_keys=True).encode()).hexdigest()
 def invoices(self,user):
  if user['role'] not in ['admin','accounts']:raise PermissionError('Admin / accounts access required')
  with self.db() as con:invoices=read_rows(con,'business_invoices');receipts=read_rows(con,'business_receipts')
  for inv in invoices:
   inv['receipts']=[r for r in receipts if r['invoice_id']==inv['id']]
   inv['received']=str(sum((money(r['amount']) for r in inv['receipts']),Decimal(0)));inv['tds']=str(sum((money(r['tds']) for r in inv['receipts']),Decimal(0)));inv['balance']=str(money(inv['total'])-money(inv['received'])-money(inv['tds']))
  return invoices
 def receipt(self,body,user):
  if user['role'] not in ['admin','accounts']:raise PermissionError('Admin / accounts access required')
  with self.lock,self.db() as con:
   con.execute('BEGIN IMMEDIATE');req=text(body.get('request_id'),100)
   if not req:raise ValueError('Receipt request ID required')
   prior=con.execute('SELECT data FROM business_receipts WHERE request_id=?',(req,)).fetchone()
   if prior:return json.loads(prior[0])
   inv=next((i for i in self.invoices(user) if i['id']==body['invoice_id']),None)
   if not inv:raise ValueError('Invoice not found')
   r={'id':uuid.uuid4().hex,'invoice_id':inv['id'],'date':text(body.get('date'),10),'amount':str(money(body.get('amount'))),'tds':str(money(body.get('tds'))),'utr':text(body.get('utr'),150),'narration':text(body.get('narration'),2000),'bank_ledger':text(body.get('bank_ledger'),200),'tds_ledger':text(body.get('tds_ledger'),200),'voucher_number':text(body.get('voucher_number'),100),'by':user['name'],'at':now().isoformat()}
   if not r['date']:raise ValueError('Receipt date is required')
   dateval(r['date'])
   if r['date']<inv['date']:raise ValueError('Receipt date cannot precede invoice date')
   if money(r['amount'])+money(r['tds'])<=0:raise ValueError('Enter a receipt amount or TDS amount')
   if money(r['amount'])+money(r['tds'])>Decimal(inv['balance']):raise ValueError('Receipt plus TDS exceeds invoice balance')
   if r['voucher_number'] and any(x.get('voucher_number','').casefold()==r['voucher_number'].casefold() and financial_year(x['date'])==financial_year(r['date']) for x in read_rows(con,'business_receipts')):raise ValueError('Tally receipt voucher number already used this financial year')
   con.execute('INSERT INTO business_receipts VALUES(?,?,?,?)',(r['id'],inv['id'],req,json.dumps(r)));self.audit(con,user['name'],'receipt_manual','',r)
  return r
 def receipt_details(self,body,user):
  if user['role'] not in ['admin','accounts']:raise PermissionError('Admin / accounts access required')
  with self.lock,self.db() as con:
   rows=read_rows(con,'business_receipts');r=next((r for r in rows if r['id']==body['id']),None)
   if not r:raise ValueError('Receipt not found')
   before=copy.deepcopy(r)
   for key in ['voucher_number','bank_ledger','tds_ledger','utr','narration']:r[key]=text(body.get(key),2000)
   if r['voucher_number'] and any(x['id']!=r['id'] and x.get('voucher_number','').casefold()==r['voucher_number'].casefold() and financial_year(x['date'])==financial_year(r['date']) for x in rows):raise ValueError('Tally receipt voucher number already used this financial year')
   con.execute('UPDATE business_receipts SET data=? WHERE id=?',(json.dumps(r),r['id']));self.audit(con,user['name'],'receipt_tally_details','',{'before':before,'after':r})
  return {'ok':True}

def export_table(headers,rows,title='Data Bank'):
 import xlsxwriter
 out=io.BytesIO()
 with xlsxwriter.Workbook(out,{'in_memory':True,'strings_to_formulas':False,'strings_to_urls':False}) as w:
  s=w.add_worksheet(title);head=w.add_format({'bold':True,'bg_color':'#123b42','font_color':'white','text_wrap':True});wrap=w.add_format({'text_wrap':True,'valign':'top'});dates=w.add_format({'num_format':'dd-mm-yyyy','valign':'top'});num=w.add_format({'num_format':'#,##0.00','valign':'top'})
  s.set_column(0,len(headers)-1,22);s.set_row(0,45);s.freeze_panes(1,1);s.write_row(0,0,headers,head)
  for i,row in enumerate(rows,1):
   s.set_row(i,60)
   for j,v in enumerate(row):
    if isinstance(v,dt.date):s.write_datetime(i,j,dt.datetime.combine(v,dt.time()),dates)
    elif isinstance(v,Decimal):s.write_number(i,j,float(v),num)
    elif isinstance(v,(int,float)):s.write_number(i,j,v)
    else:s.write_string(i,j,str(v or ''),wrap)
  s.autofilter(0,0,max(1,len(rows)),len(headers)-1);s.protect(secrets.token_urlsafe(18),{'autofilter':True,'select_locked_cells':True})
 return out.getvalue()

def data_bank_xlsx(store,user,history=False):
 from databank_history import export
 return export(store,user,history)

def ledger_xlsx(store,user):
 headers=['Date','Particulars','Voucher No.','Gross Total','AMOUNT','CGST','SGST','RECIVED DATE','RECIVED AMOUNT','TDS','BANK NAME/ UTR NUMBER','REMARK','NARRATION','TDS (cumulative)','Balance','IGST','Invoice ID','Entry Type']
 rows=[]
 for i in store.invoices(user):
  rows.append([dateval(i['date']),i['bank']['name'],i['number'],money(i['total']),money(i['amount']),money(i['cgst']),money(i['sgst']),'','','','','Issued invoice','',money(i['tds']),Decimal(i['balance']),money(i['igst']),i['id'],'Invoice'])
  for r in i['receipts']:rows.append(['',i['bank']['name'],i['number'],'','','','',dateval(r['date']),money(r['amount']),money(r['tds']),r['bank_ledger']+' / '+r['utr'],'Receipt / TDS entered manually',r['narration'],'','','',i['id'],'Receipt'])
 return export_table(headers,rows,'Bill Register')

def invoice_output_rows(inv):
 return [r for r in inv['rows'] if not (r.get('seq',1)>1 and money(r['quote']['amount'])==0)]

def annexure_xlsx(inv):
 return export_table(['Sr No','Case ID','Customer','LAN','Address','Product','Report Version','Report Date','Submission Date','Charge Description','Road KM','Billing KM','Fee','Approval By','Approval Date','Approval Evidence'],[[n,r['case_id'],r['customer'],r['lan'],r['address'],r['product'],r['seq'],dateval(r['report_date']),dateval(r['submitted_date']),r['quote']['description'],r['quote'].get('distance',{}).get('km',''),r['quote'].get('distance',{}).get('billing_km',''),money(r['quote']['amount']),r['approval']['by'],r['approval']['date'],r['approval']['evidence']] for n,r in enumerate(invoice_output_rows(inv),1)],'Case Annexure')

def month_label(value):
 month_bounds(value)
 return dt.date.fromisoformat(value+'-01').strftime('%B %Y')

def invoice_footer(inv):
 o=inv['office'];b=inv['bank']
 return 'For, '+o['name']+'\n\nDIRECTOR\nPAN CARD NO -AAGCP0250Q\nGST No.: - '+o['gstin']+'\nSAC NO -'+(b.get('sac') or '998321')+'\nMSME No.: UDYAM-MH-19-0103096'

def invoice_html(inv):
 e=lambda v:html.escape(str(v or ''));br=lambda v:e(v).replace('\n','<br>');bank=inv['bank'];office=inv['office'];groups={}
 for r in invoice_output_rows(inv):
  key=(r['quote']['description'],r['quote']['amount']);groups[key]=groups.get(key,0)+1
 table='<table><thead><tr><th>Product / Service</th><th>No. of Cases</th><th>Rate Rs. / Case</th><th>Amount Rs.</th></tr></thead><tbody>'+''.join('<tr><td>'+e(d)+'</td><td>'+str(q)+'</td><td>'+e(rate)+'</td><td>'+str(money(rate)*q)+'</td></tr>' for (d,rate),q in groups.items())+'</tbody></table>'
 totals='<table class="totals">'+''.join('<tr><th>'+k+'</th><td>Rs. '+e(inv[v])+'</td></tr>' for k,v in [('Taxable amount','amount'),('CGST ('+bank['cgst']+'%)','cgst'),('SGST ('+bank['sgst']+'%)','sgst'),('IGST ('+bank['igst']+'%)','igst'),('Invoice total','total')])+'</table>'
 recipient='<strong>'+e(bank['name'])+'</strong><br>'+br(bank['address'])+'<br>GSTIN: '+e(bank['gstin'] or 'Unregistered')
 sender='<strong>'+e(office['name'])+'</strong><br>'+br(office['address'])+'<br>GSTIN: '+e(office['gstin'])+'<br>SAC: '+e(bank['sac'])
 values={'invoice_number':e(inv['number']),'invoice_date':e(dateval(inv['date']).strftime('%d-%m-%Y')),'month':e(month_label(inv['month'])),'heading':e(bank['heading'] or 'INVOICE'),'recipient':recipient,'sender':sender,'fee_table':table,'totals':totals,'payment_details':br(bank['payment_details']),'footer':br(invoice_footer(inv)),'subject':e(bank['subject']),'po':e(inv.get('po','')),'amount_words':amount_words(money(inv['total']))}
 template=bank.get('custom_template')
 if not template:
  template='''<h1>{{heading}}</h1><div class="columns"><section><b>Invoice No.: {{invoice_number}}</b><br>Date: {{invoice_date}}<br>Billing month: {{month}}<br>PO / reference: {{po}}</section></div><h3>Details of Receiver (Billed to)</h3><section>{{recipient}}</section><h3>{{subject}} — {{month}}</h3>{{fee_table}}{{totals}}<p>Amount in words: {{amount_words}}</p><h3>Payment Account Details</h3><p>{{payment_details}}</p><p></p><p class="sign">{{footer}}</p>'''
 for key,val in values.items():template=template.replace('{{'+key+'}}',val)
 css='body{font:12px Arial;color:#111;max-width:760px;margin:25px auto;padding:20px}h1{text-align:center;font-size:21px}h3{font-size:13px;margin-top:22px}.columns{display:flex;justify-content:space-between;gap:30px}.columns section{width:48%}table{border-collapse:collapse;width:100%;margin:18px 0}th,td{padding:9px;border:1px solid #888;text-align:left}td:not(:first-child){text-align:right}.totals{margin-left:auto;width:55%}.sign{text-align:right;margin-top:45px}section{line-height:1.6}button{padding:12px;margin-bottom:20px}@page{size:A4;margin:14mm}@media print{button{display:none}body{margin:0;padding:0}tr{break-inside:avoid}}'
 if bank['template']=='boxed':css+='section{border:1px solid #555;padding:10px}'
 logo=base64.b64encode(Path(__file__).with_name('logo.png').read_bytes()).decode()
 letterhead='<div class="letterhead"><img alt="PCPL" src="data:image/png;base64,'+logo+'"><div><strong>'+e(office['name'])+'</strong><br>Valuers and Appraisals<br>'+br(office['address'])+'<br>GSTIN: '+e(office['gstin'])+'</div></div>'
 annexure='<div class="annexure"><h2>Case-wise annexure</h2><p>Invoice '+e(inv['number'])+' | '+e(month_label(inv['month']))+'</p><table><thead><tr><th>Sr No</th><th>Customer / LAN / Property</th><th>Service</th><th>Submission</th><th>Fee (Rs.)</th></tr></thead><tbody>'+''.join('<tr><td>'+str(i)+'</td><td>'+br(r['customer']+'\n'+r.get('lan','')+'\n'+r['address'])+'</td><td>'+e(r['quote']['description'])+'</td><td>'+dateval(r['submitted_date']).strftime('%d-%m-%Y')+'</td><td>'+format(money(r['quote']['amount']),',.2f')+'</td></tr>' for i,r in enumerate(invoice_output_rows(inv),1))+'</tbody></table></div>'
 css+='.letterhead{display:flex;gap:18px;align-items:center;margin-bottom:25px;font-size:11px;line-height:1.5}.letterhead strong{font-size:17px}.letterhead img{width:75px;height:75px;object-fit:contain}.annexure{break-before:page;margin-top:30px}.sign{text-align:left;margin-top:28px}'
 return '<!doctype html><html><meta charset="utf-8"><title>Invoice '+e(inv['number'])+'</title><style>'+css+'</style><button onclick="print()">Print / Save as PDF</button>'+letterhead+template+annexure+'</html>'


def amount_words(n):
 ones=['Zero','One','Two','Three','Four','Five','Six','Seven','Eight','Nine','Ten','Eleven','Twelve','Thirteen','Fourteen','Fifteen','Sixteen','Seventeen','Eighteen','Nineteen'];tens=['','','Twenty','Thirty','Forty','Fifty','Sixty','Seventy','Eighty','Ninety']
 def f(x):
  if x<20:return ones[x]
  if x<100:return tens[x//10]+(' '+f(x%10) if x%10 else '')
  for size,label in [(10000000,'Crore'),(100000,'Lakh'),(1000,'Thousand'),(100,'Hundred')]:
   if x>=size:return f(x//size)+' '+label+(' '+f(x%size) if x%size else '')
 return 'Rupees '+f(int(n))+(' and '+f(int((n%1)*100))+' Paise' if n%1 else '')+' Only'

def tally_xml(inv,kind='sales',receipt=None):
 o=inv['office'];b=inv['bank'];required=['tally_company','sales_type','sales_ledger','cgst_ledger','sgst_ledger'] if kind=='sales' else ['tally_company','receipt_type']
 if any(not o.get(k) for k in required) or not b['tally_ledger']:raise ValueError('Complete Tally company / ledger mapping in Admin Setup')
 root=ET.Element('ENVELOPE');ET.SubElement(ET.SubElement(root,'HEADER'),'TALLYREQUEST').text='Import Data';imp=ET.SubElement(ET.SubElement(root,'BODY'),'IMPORTDATA');desc=ET.SubElement(imp,'REQUESTDESC');ET.SubElement(desc,'REPORTNAME').text='Vouchers';ET.SubElement(ET.SubElement(desc,'STATICVARIABLES'),'SVCURRENTCOMPANY').text=o['tally_company'];msg=ET.SubElement(ET.SubElement(imp,'REQUESTDATA'),'TALLYMESSAGE');v=ET.SubElement(msg,'VOUCHER',{'VCHTYPE':o['sales_type'] if kind=='sales' else o['receipt_type'],'ACTION':'Create','OBJVIEW':'Accounting Voucher View'})
 def tag(parent,k,x):ET.SubElement(parent,k).text=str(x)
 tag(v,'DATE',(inv['date'] if kind=='sales' else receipt['date']).replace('-',''));tag(v,'VOUCHERTYPENAME',o['sales_type'] if kind=='sales' else o['receipt_type']);tag(v,'VOUCHERNUMBER',inv['number'] if kind=='sales' else receipt['voucher_number']);tag(v,'PARTYLEDGERNAME',b['tally_ledger']);tag(v,'PERSISTEDVIEW','Accounting Voucher View')
 stable=uuid.uuid5(uuid.NAMESPACE_URL,'pcpl-mumbai-'+(inv['id'] if kind=='sales' else receipt['id']));tag(v,'GUID',stable);tag(v,'REMOTEID',stable);tag(v,'NARRATION',('PCPL monthly invoice '+inv['number']) if kind=='sales' else receipt['utr']+' '+receipt['narration'])
 def entry(ledger,amount,ref=False):
  le=ET.SubElement(v,'ALLLEDGERENTRIES.LIST');tag(le,'LEDGERNAME',ledger);tag(le,'ISDEEMEDPOSITIVE','Yes' if amount<0 else 'No');tag(le,'AMOUNT',format(amount,'.2f'))
  if ref:
   a=ET.SubElement(le,'BILLALLOCATIONS.LIST');tag(a,'NAME',inv['number']);tag(a,'BILLTYPE','New Ref' if kind=='sales' else 'Agst Ref');tag(a,'AMOUNT',format(amount,'.2f'))
 if kind=='sales':
  entry(b['tally_ledger'],-money(inv['total']),True);entry(o['sales_ledger'],money(inv['amount']))
  for k in ['cgst','sgst','igst']:
   if money(inv[k]):
    if not o.get(k+'_ledger'):raise ValueError('Configure '+k.upper()+' ledger')
    entry(o[k+'_ledger'],money(inv[k]))
 else:
  if not receipt['voucher_number']:raise ValueError('Enter the manual Tally receipt voucher number before export')
  if money(receipt['amount']) and not receipt['bank_ledger'] or money(receipt['tds']) and not receipt['tds_ledger']:raise ValueError('Enter the actual bank / TDS ledger before receipt export')
  entry(b['tally_ledger'],money(receipt['amount'])+money(receipt['tds']),True)
  if money(receipt['amount']):entry(receipt['bank_ledger'],-money(receipt['amount']))
  if money(receipt['tds']):entry(receipt['tds_ledger'],-money(receipt['tds']))
 return ET.tostring(root,encoding='utf-8',xml_declaration=True)
