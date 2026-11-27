"""Optional compatibility with the existing Mumbai engineer service."""
import base64, ctypes, hashlib, http.cookiejar, json, os, urllib.request, urllib.parse, urllib.error
from core import now, STATUSES
ORIGIN='https://pcpl-engineer-visits.pcpl-0903.chatgpt.site'
USER_AGENT='PCPL-Mumbai-Office/1.0'
class EngineerConnectionError(ValueError):
 def __init__(self,message):
  self.public_message=message
  super().__init__(message)
def protect(text,decode=False):
 if os.name!='nt':raise ValueError('Saving engineer-service credentials requires Windows DPAPI. Run this setup on the Mumbai master PC.')
 class Blob(ctypes.Structure):_fields_=[('size',ctypes.c_ulong),('data',ctypes.POINTER(ctypes.c_ubyte))]
 raw=base64.b64decode(text) if decode else text.encode();buf=ctypes.create_string_buffer(raw);source=Blob(len(raw),ctypes.cast(buf,ctypes.POINTER(ctypes.c_ubyte)));out=Blob()
 fn=ctypes.windll.crypt32.CryptUnprotectData if decode else ctypes.windll.crypt32.CryptProtectData
 ok=fn(ctypes.byref(source),None,None,None,None,1,ctypes.byref(out))
 if not ok:raise ValueError('Windows could not protect/unprotect the saved credential for this Windows account')
 try:result=ctypes.string_at(out.data,out.size)
 finally:ctypes.windll.kernel32.LocalFree(out.data)
 return result.decode() if decode else base64.b64encode(result).decode()
def mobile(v):
 digits=''.join(c for c in str(v) if c.isdigit())
 if len(digits)==12 and digits.startswith('91'):digits=digits[2:]
 return digits
class Bridge:
 def __init__(self,login,pin,progress=None):
  self.progress=progress
  self.open=urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
  answer=self.api('/api/auth/login',{'login':login,'pin':pin})
  if answer.get('role')!='admin':raise ValueError('The engineer app office administrator login is required')
 def api(self,path,body=None,raw=False):
  progress=getattr(self,'progress',None)
  if progress:
   if path.startswith('/api/auth/'):stage='Connecting to Engineer service'
   elif path.startswith('/api/bridge/received'):stage='Receiving engineer visits'
   elif path.startswith('/api/photos/'):stage='Downloading engineer photos'
   else:stage='Sending saved engineer assignments'
   progress(stage)
  data=json.dumps(body).encode() if body is not None else None
  req=urllib.request.Request(ORIGIN+path,data=data,headers={'Origin':ORIGIN,'Accept':'application/json','Content-Type':'application/json','User-Agent':USER_AGENT})
  try:
   with self.open.open(req,timeout=40) as response:content=response.read(40_000_000)
  except urllib.error.HTTPError as error:
   # Do not expose the service response or submitted credentials to the browser.
   try:details=json.loads(error.read(4096))
   except Exception:details={}
   if not isinstance(details,dict):details={}
   if details.get('error_code')==1010:
    message='Engineer hosting rejected the office client identity (HTTP 403). Check that the latest Mumbai connection update is installed.'
   elif error.code in (401,403):
    message='Engineer service rejected this request (HTTP '+str(error.code)+'). Verify the existing engineer-app OFFICE ADMIN login/PIN and its access.'
   else:message='Engineer service returned HTTP '+str(error.code)+'. Pending data remains on the engineer service; retry after checking service availability.'
   raise EngineerConnectionError(message) from None
  return content if raw else json.loads(content)
 def sync(self,store):
  ledger=store.setting('bridge_ledger',{});messages=[];cases={c['id']:c for c in store.cases()}
  cursor='';pages=0
  while True:
   page=self.api('/api/bridge/received'+('?cursor='+urllib.parse.quote(cursor) if cursor else ''));pages+=1
   if pages>1000:raise ValueError('Engineer service pagination limit reached; review service response')
   for visit in page.get('items',[]):
    try:
     fields=visit.get('fields',{});id=fields.get('caseId');c=cases.get(id)
     if not c:messages.append('Received visit has no matching imported case: '+str(id));continue
     if c.get('bridge_blocked'):messages.append(str(id)+': reused source Case ID; return retained on service');continue
     if fields.get('customer') and ' '.join(str(fields['customer']).casefold().split())!=' '.join(c['customer'].casefold().split()):messages.append(str(id)+': customer identity differs; return retained on service');continue
     sender=mobile(visit.get('submittedByMobile') or visit.get('engineerMobile') or '')
     if not sender or sender!=mobile(c['engineer_phone']):messages.append(str(id)+': engineer identity needs review; visit retained on service');continue
     request='bridge-'+str(visit['id'])+'-'+str(visit.get('revision',1))
     if any(v['request_id']==request for v in c.get('visits',[])):continue
     photos=[]
     for photo in visit.get('photos',[]):
      data=self.api('/api/photos/'+urllib.parse.quote(str(photo['id']),safe='')+'?visit='+urllib.parse.quote(str(visit['id']),safe=''),raw=True)
      photos.append({'data':base64.b64encode(data).decode()})
     c=store.visit(id,c['token'],{'request_id':request,'visit_date':fields.get('visitDate',''),'notes':json.dumps(fields,ensure_ascii=False),'photos':photos},'ENGINEER BRIDGE',expected_engineer_mobile=sender);cases[id]=c
    except EngineerConnectionError:
     raise
    except (OSError,ValueError,KeyError,TypeError) as error:
     case_id=str(visit.get('fields',{}).get('caseId') or visit.get('id','unknown'))[:100]
     detail=type(error).__name__
     if isinstance(error,OSError) and error.filename:detail+=' at '+str(error.filename)
     messages.append(case_id+': visit save failed ('+detail+'); retained for retry. Check the shared visit-folder access if a path is shown.')
   cursor=str(page.get('next') or '')
   if not cursor:break
  # Send a bounded, rotating group; rejected rows cannot starve later cases.
  candidates=[]
  for c in sorted(cases.values(),key=lambda item:item['id']):
   if c.get('bridge_blocked'):messages.append(c['id']+': reused source Case ID; office review required');continue
   if c['status'] not in STATUSES[:2] or c['data_received']=='Y':continue
   f=dict(zip(['caseId','customer','bank','address','engineerMobile','ref','contact','contactPerson','caseType','visitDate'],[c['id'],c['customer'],c['bank'],c['address'],mobile(c['engineer_phone']),c['lan'],c['contact_phone'],c['contact'],c['product'],c['visit_date']]))
   if not all(f[k] for k in ['customer','bank','address','engineerMobile']):messages.append(c['id']+': missing assignment fields');continue
   signature=hashlib.sha256(json.dumps(f,sort_keys=True).encode()).hexdigest()
   if ledger.get(c['id'])!=signature:candidates.append((c['id'],f,signature))
  previous=str(store.setting('bridge_last_assignment',''))
  candidates=[item for item in candidates if item[0]>previous]+[item for item in candidates if item[0]<=previous]
  sent=0
  for case_id,f,signature in candidates[:10]:
   result=self.api('/api/assignments',{'cases':[f]})
   store.settings('bridge_last_assignment',case_id)
   ack=[r for r in result.get('results',[]) if r.get('caseId')==case_id and r.get('matched')]
   if result.get('errors') or len(ack)!=1:messages.append(case_id+': assignment needs review in engineer dashboard');continue
   ledger[case_id]=signature;store.settings('bridge_ledger',ledger);sent+=1
  return {'at':now().isoformat(),'message':'Engineer sync completed','assignments_sent':sent,'assignments_waiting':max(0,len(candidates)-sent),'review':messages}
