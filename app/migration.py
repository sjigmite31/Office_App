"""Read-only migration of Mumbai source workbooks; originals and links remain intact."""
import collections,datetime as dt,hashlib,json,os,re,sqlite3,sys,zipfile
from pathlib import Path
from xml.etree import ElementTree as ET
from core import Store,FIELDS,DATE_FIELDS,STATUSES,LOOKUPS,OWNERS,now,legacy_value
NS={'m':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
def text(v):
 if v is None:return ''
 if isinstance(v,float) and v.is_integer():return str(int(v))
 return str(v).strip()
def norm(v):return ' '.join(text(v).casefold().split())
def sheets(path):
 path=Path(path)
 if zipfile.is_zipfile(path):
  with zipfile.ZipFile(path) as z:
   strings=[]
   if 'xl/sharedStrings.xml' in z.namelist():strings=[''.join(x.itertext()) for x in ET.fromstring(z.read('xl/sharedStrings.xml')).findall('m:si',NS)]
   wb=ET.fromstring(z.read('xl/workbook.xml'));rels={x.attrib['Id']:x.attrib['Target'] for x in ET.fromstring(z.read('xl/_rels/workbook.xml.rels'))}
   for sh in wb.findall('m:sheets/m:sheet',NS):
    rid=sh.attrib['{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'];target=rels[rid];target=target.lstrip('/') if target.startswith('/') else 'xl/'+target
    rows=[]
    for row in ET.fromstring(z.read(target)).findall('m:sheetData/m:row',NS):
     vals={}
     for c in row:
      col=re.sub('[0-9]','',c.attrib.get('r',''));i=0
      for ch in col:i=i*26+ord(ch)-64
      v=c.find('m:v',NS);value=v.text if v is not None else ''
      if c.attrib.get('t')=='s':value=strings[int(value)]
      elif c.attrib.get('t')=='inlineStr':value=''.join(c.find('m:is',NS).itertext())
      vals[i-1]=value or ''
     rows.append((int(row.attrib.get('r',len(rows)+1)),[vals.get(i,'') for i in range(max(44,max(vals,default=0)+1))]))
    yield sh.attrib['name'],rows
 else:
  import xlrd
  w=xlrd.open_workbook(str(path),on_demand=True)
  try:
   for sh in w.sheets():yield sh.name,[(i+1,sh.row_values(i)+['']*max(0,44-sh.ncols)) for i in range(sh.nrows)]
  finally:w.release_resources()
def status(v,review):
 v=text(v).upper().strip()
 mapping={'VISIT SCHEDULED':'VISIT FOR TOMORROW','VISIT FOR TOMORROW':'VISIT FOR TOMORROW','REPORT IN PROGRESS':'REPORT IS IN PROCESS','REPORT IN PROCESS':'REPORT IS IN PROCESS','REPORT SENT':'REPORT SUBMITTED','REPORT FOR SIGNATURE':'REPORT FOR SIGN','HOLD FOR QUERY / DOCUMENTS':'HOLD FOR QUERY/DOCUMENTS','CANCELLED/RETURNED':'CANCELLED / RETURNED','CANCELLED / RETURNED':'CANCELLED / RETURNED'}
 v=mapping.get(v,v)
 if not v:return 'VISIT PENDING'
 if v in STATUSES:return v
 review.append('Unmapped source status retained in source row: '+v)
 return 'HOLD FOR QUERY/DOCUMENTS'
AMAP={1:'ref',2:'lan',3:'product',4:'customer',5:'address',6:'location',7:'contact',8:'contact_phone',9:'init_date',10:'init_time',11:'documents_date',12:'visit_date',13:'visit_delay',14:'engineer',15:'engineer_phone',16:'data_received',18:'maker',19:'checker',20:'submitted_date',21:'photo_link',22:'document_link',23:'bank',24:'id',25:'status',26:'maker_date',27:'checker_date',28:'query',29:'query_status',30:'revised_date',31:'closed_date',32:'remarks',33:'owner'}
MMAP={0:'ref',1:'lan',2:'product',3:'customer',4:'address',5:'location',6:'documents_date',7:'init_date',8:'init_time',9:'customer_contact_date',10:'visit_date',11:'submitted_date',12:'status',14:'visit_delay',15:'delay_responsibility',16:'engineer',17:'maker',18:'checker',19:'km_from_office',20:'fees',22:'id',23:'contact',24:'contact_phone',25:'engineer_phone',26:'data_received',27:'photo_link',28:'document_link',29:'bank',31:'maker_date',32:'checker_date',33:'query',34:'query_status',35:'revised_date',36:'closed_date',37:'remarks',38:'owner',39:'ref'}
def convert(row,mapping,owner,bank):
 c={f:'' for f in FIELDS};review=[]
 for i,key in mapping.items():
  v=row[i] if i<len(row) else ''
  if text(v) and text(v).upper() not in ['NA','N/A','N.A.','NOT AVAILABLE','NOT APPLICABLE']:
   try:
    value=text(v)
    if key in DATE_FIELDS and re.fullmatch(r'\d{1,2}[-./]\d{1,2}[-./]\d{2,4}',value):
     parts=re.split(r'[-./]',value);value=dt.datetime.strptime('-'.join(parts),'%d-%m-%y' if len(parts[2])==2 else '%d-%m-%Y').date().isoformat()
    if key=='init_time' and re.fullmatch(r'\d{1,2}\s*[aApP][mM]',value):value=dt.datetime.strptime(value.replace(' ','').upper(),'%I%p').strftime('%H:%M')
    c[key]=legacy_value(value,key)
   except (ValueError,OverflowError):review.append('Source '+key+' could not be normalized: '+text(v))
 c['owner']=owner;c['bank']=c['bank'] or bank;c['status']=status(c['status'],review)
 c['data_received']='Y' if c['data_received'].upper() in ['Y','YES'] else 'N' if c['data_received'].upper() in ['N','NO'] else c['data_received']
 if not c['customer']:c['customer']='Customer name not available';review.append('Source customer name not available')
 if c.get('submitted_date') and c.get('init_date') and c['submitted_date']<c['init_date']:review.append('Source submission date precedes initiation; both dates retained; TAT not calculated.')
 if c.get('init_date') and int(c['init_date'][:4])<2020:review.append('Source initiation year before 2020; verify original date.')
 if c['engineer'].casefold()=='shankar manekar':c['engineer_phone']='9921788727'
 return c,review
def identity(c):
 # A LAN plus the same customer/property or a source reference is needed to merge rows without a shared ID.
 return tuple(norm(c.get(k)) for k in ['owner','bank','lan','customer','address']) if c.get('lan') else tuple(norm(c.get(k)) for k in ['owner','bank','ref','customer','address'])
def plan_mumbai(folder):
 root=Path(folder).resolve();ac=json.loads((root/'Allocation/config.json').read_text('utf-8-sig'));mc=json.loads((root/'MIS/config.json').read_text('utf-8-sig'))
 grouped={};index=collections.defaultdict(set);reports=[];sources=[]
 for source in mc['sources']:
  p=root/'MIS'/source['file'];sources.append(('MIS',source['owner'],p,set(source['sheets'])))
 # Read historic inputs where present, but not generated Month_Wise or backup snapshots.
 history=root/'MIS/History'
 if history.is_dir():
  for source in mc['sources']:
   for p in sorted(history.rglob('*')):
    if p.is_file() and p.stem.casefold()==Path(source['file']).stem.casefold() and p.suffix.lower() in ['.xls','.xlsx']:sources.insert(0,('MIS',source['owner'],p,None))
 for source in ac['sources']:sources.append(('Allocation',source['owner'],root/'Allocation'/source['file'],{'allocation'}))
 for kind,owner,path,wanted in sources:
  if owner not in OWNERS:raise ValueError('Unrecognized back office '+owner)
  path=path.resolve()
  if not path.is_relative_to(root):raise ValueError('Source workbook path leaves the selected Mumbai folder')
  if not path.is_file():raise ValueError('Missing source workbook: '+str(path))
  before=hashlib.sha256(path.read_bytes()).hexdigest();count=0;matched=set()
  for title,rows in sheets(path):
   header=next((r for n,r in rows if n==1),[])
   recognized=kind=='MIS' and len(header)>=13 and 'name' in norm(header[3]) and 'status' in norm(header[12])
   if title.casefold() not in {s.casefold() for s in wanted or []} and not recognized:continue
   matched.add(title.casefold())
   if kind=='Allocation':
    if len(header)<25 or 'customer' not in norm(header[4]) or 'case id' not in norm(header[24]):raise ValueError('Unexpected Allocation header: '+str(path))
   else:
    if len(header)<13 or 'name' not in norm(header[3]):raise ValueError('Unexpected MIS header: '+str(path)+' / '+title)
   for number,row in rows:
    if number<=1:continue
    useful=[1,2,4,5] if kind=='Allocation' else [1,3,4]
    if not any(text(row[i]) for i in useful):continue
    if norm(row[3 if kind=='MIS' else 4]) in ['cous. name','customer name']:continue
    c,review=convert(row,AMAP if kind=='Allocation' else MMAP,owner,title if kind=='MIS' else 'Bank not available')
    key=identity(c);id=c['id']
    if not id and len(index[key])==1:id=next(iter(index[key]))
    if not id:id='MUMBAI-LEGACY-'+hashlib.sha256('|'.join(key).encode()).hexdigest()[:20]
    # If distinct source IDs exist for an identical identity, retain both and flag the ambiguity.
    if id in grouped and grouped[id]['owner']!=owner:raise ValueError('Case ID shared across different offices; manual resolution required: '+id)
    collision=None
    if id in grouped and norm(grouped[id]['customer'])!=norm(c['customer']):
     original=id;previous=grouped.pop(id);alternate='MUMBAI-CONFLICT-'+hashlib.sha256((original+'|'+identity(previous).__repr__()).encode()).hexdigest()[:18];previous['id']=alternate;previous['bridge_blocked']=True;previous['import_review'].append('Original Case ID reused for a different customer: '+original+'. Engineer sync blocked for office review.');grouped[alternate]=previous
     for keys in index.values():
      if original in keys:keys.remove(original);keys.add(alternate)
     c['bridge_blocked']=True;review.append('Original Case ID reused for a different customer: '+original+'. Engineer sync blocked for office review.')
    raw={'kind':kind,'file':str(path.relative_to(root)),'sheet':title,'row':number,'headers':[text(v) for v in header], 'cells':[text(v) for v in row]}
    c['id']=id;c['legacy_sources']=[raw];c['import_review']=review;c['legacy_paths']=list(dict.fromkeys(p for p in [c.get('photo_link'),c.get('document_link')] if p))
    if id in grouped:
     prev=grouped[id]
     for f in FIELDS:
      if c.get(f) and prev.get(f) and c[f]!=prev[f] and f not in ['id','engineer_phone']:
       prev['import_review'].append(f+': conflicting source values retained; '+kind+' value used for '+f)
     merged={**prev,**{k:v for k,v in c.items() if k in FIELDS and v}}
     # An empty newer status must not erase an existing recorded submission.
     if merged.get('submitted_date'):merged['status']='REPORT SUBMITTED'
     merged['legacy_sources']=prev['legacy_sources']+[raw];merged['import_review']=list(dict.fromkeys(prev['import_review']+review));merged['legacy_paths']=list(dict.fromkeys(prev['legacy_paths']+c['legacy_paths']));grouped[id]=merged
    else:grouped[id]=c
    index[key].add(id);count+=1
  missing={s.casefold() for s in wanted or []}-matched
  if missing:raise ValueError('Source sheets missing: '+str(path)+' / '+', '.join(sorted(missing)))
  after=hashlib.sha256(path.read_bytes()).hexdigest()
  if after!=before:raise ValueError('Source workbook changed during reading; close all users and retry: '+str(path))
  reports.append({'file':str(path.relative_to(root)),'kind':kind,'owner':owner,'rows':count,'sha256':before})
 # Reconcile all parsed case rows with retained source provenance.
 assert sum(r['rows'] for r in reports)==sum(len(c['legacy_sources']) for c in grouped.values())
 return list(grouped.values()),reports

def import_mumbai(store,folder):
 if store.setting('mumbai_import_complete'):raise ValueError('Mumbai data is already migrated. Import is one-time; restore/import never overwrites live app cases.')
 cases,reports=plan_mumbai(folder);root=Path(folder).resolve();prepared=[]
 document_counts=collections.Counter(norm(c['document_link']) for c in cases if c.get('document_link'))
 for c in cases:
  if c.get('document_link') and document_counts[norm(c['document_link'])]>1:
   c['shared_document_path']=True;c['legacy_paths']=[p for p in c['legacy_paths'] if norm(p)!=norm(c['document_link'])]
 config=json.loads((root/'Allocation/MobileBridge/Bridge_Settings.json').read_text('utf-8-sig'))
 # Configure before prepare so NEW app folders use the original shared destination.
 store.settings('visit_root',config.get('visitFolder') or str(root/'Allocation/Site_Visits'))
 for c in cases:
  if c.get('status')=='REPORT SUBMITTED' and not c.get('submitted_date'):
   c.setdefault('import_review',[]).append('Source marked REPORT SUBMITTED without a valid bank submission date; original status retained and date left blank for office review.')
  raw=c.copy();prepared_c=store.prepare(c,allow_legacy=True)
  for k in ['legacy_sources','import_review','legacy_paths','bridge_blocked','shared_document_path']:
   if k in raw:prepared_c[k]=raw[k]
  if raw.get('photo_link'):prepared_c['photo_link']=raw['photo_link']
  prepared.append(prepared_c)
 with store.lock,store.db() as con:
  con.execute('BEGIN IMMEDIATE')
  if con.execute('SELECT COUNT(*) FROM cases').fetchone()[0]:raise ValueError('Target already contains cases. Migration cannot replace them.')
  for c in prepared:
   con.execute('INSERT INTO cases VALUES(?,1,?)',(c['id'],json.dumps(c,ensure_ascii=False)));store.audit(con,'MIGRATION','import',c['id'],{'source_rows':len(c['legacy_sources'])})
  if con.execute('SELECT COUNT(*) FROM cases').fetchone()[0]!=len(prepared):raise ValueError('Migration count mismatch')
 result={'at':now().isoformat(),'cases':len(prepared),'source_rows':sum(r['rows'] for r in reports),'source_files':reports,'review_cases':sum(bool(c['import_review']) for c in prepared),'source_folder':str(root),'note':'Overlapping shared Case IDs consolidated; all original source rows retained. Existing photo/document link strings retained. Historical duplicates without shared identity need office review.'}
 store.settings('mumbai_import_complete',result);store.settings('legacy_root',str(root));store.settings('backup_dir',r'\\Server\d\PCPL_Backups\Mumbai_HO');store.settings('last_import',result)
 return result
if __name__=='__main__':
 root=Path(__file__).resolve().parents[1];store=Store(root/'data')
 result=import_mumbai(store,sys.argv[1]);(root/'MIGRATION_REPORT.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps({k:v for k,v in result.items() if k!='source_files'}))
