import base64, collections, datetime as dt, hashlib, http.cookies, json, mimetypes, os, secrets, socket, sys, threading, time, traceback, urllib.parse, webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'vendor'))
from core import *
from business import OfficeStore
import business_api
import mumbai_branches
ROOT=Path(__file__).resolve().parents[1];APP=Path(__file__).parent
DATA=Path(os.environ.get('PCPL_DATA_DIR',str(ROOT/'data')))
if os.name=='nt' and str(DATA).startswith('\\\\'):raise SystemExit('Install on the main PC local drive. The live database must not be on a network share.')
store=OfficeStore(DATA);sessions={};session_lock=threading.Lock();publication_lock=threading.Lock();attempts=collections.defaultdict(list)
setup_code=secrets.token_hex(4);PORT=int(os.environ.get('PCPL_PORT','8765'))
def public(c):return {k:v for k,v in c.items() if k!='token'}
def filtered(user):return [c for c in store.cases() if case_access(c,user)]
def publish():
 with publication_lock:
  cases=store.cases();month=today().strftime('%Y-%m');base=store.root/'Monthly'/month
  for owner in ['']+store.owner_names():
   rows=[c for c in cases if not owner or c['owner']==owner];prefix=owner or 'PCPL_Mumbai_Master'
   for kind in ['Allocation','MIS']:export_book(base/kind/(prefix+'_'+kind+'.xlsx'),rows,month,kind)
  return {'at':now().isoformat(),'message':'Monthly Allocation and MIS files saved for all Mumbai back offices','folder':str(base)}
def worker():
 while True:
  try:
   signature=[store.revision(),today().isoformat()]
   if store.setting('published_signature')!=signature:
    store.settings('publication',publish());store.settings('published_signature',signature);store.settings('publication_error',None)
  except Exception as e:store.settings('publication_error',{'at':now().isoformat(),'message':str(e)})
  try:
   backupdir=store.setting('backup_dir',r'\\Server\d\PCPL_Backups\Mumbai_HO')
   if now().hour>=17 and store.setting('last_backup_date')!=today().isoformat():
    store.settings('backup_status',{'at':now().isoformat(),'file':store.backup(backupdir,ROOT),'message':'Backup completed'});store.settings('last_backup_date',today().isoformat())
  except Exception as e:store.settings('backup_status',{'at':now().isoformat(),'message':'Backup failed; check destination/share access. '+str(e)})
  try:
   credential=store.setting('bridge_credential')
   if credential:
    from bridge import Bridge,protect
    def progress(message):
     store.settings('bridge_status',{'at':now().isoformat(),'message':message,'running':True})
    progress('Starting Engineer connection')
    details=json.loads(protect(credential,True));result=Bridge(details['login'],details['pin'],progress=progress).sync(store);store.settings('bridge_status',result)
   else:store.settings('bridge_status',{'at':now().isoformat(),'message':'Engineer office sign-in is not configured. Use Verify and connect engineer app in Office setup.'})
  except Exception as e:store.settings('bridge_status',{'at':now().isoformat(),'message':'Engineer connection failed; pending data remains on the engineer service. '+getattr(e,'public_message',type(e).__name__+((' at '+str(e.filename)) if isinstance(e,OSError) and e.filename else ''))})
  time.sleep(60)
class Handler(BaseHTTPRequestHandler):
 business=store
 def log_message(self,fmt,*args):print(now().strftime('%H:%M:%S'),self.address_string(),fmt%args,flush=True)
 def send(self,status,value,ctype='application/json',headers=None):
  content=json.dumps(value,ensure_ascii=False).encode() if ctype=='application/json' else value
  self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(content)));self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('Referrer-Policy','no-referrer')
  for k,v in (headers or {}).items():self.send_header(k,v)
  self.end_headers();self.wfile.write(content)
 def user(self):
  cookie=http.cookies.SimpleCookie();cookie.load(self.headers.get('Cookie',''));token=cookie.get('pcpl');token=token.value if token else ''
  with session_lock:s=sessions.get(token)
  if not s or s['expires']<time.time() or not store.active_account(s['name']):raise PermissionError('Sign in to continue')
  return s
 def authorized_case(self,id,user):
  c=store.get(id)
  if not case_access(c,user):raise PermissionError('This case is not assigned to you')
  return c
 def do_GET(self):
  try:self.get()
  except PermissionError as e:self.send(401,{'error':str(e)})
  except (ValueError,KeyError) as e:self.send(400,{'error':str(e)})
  except Exception as e:traceback.print_exc();self.send(500,{'error':'Operation failed. See the server window; your saved records remain in the database.'})
 def get(self):
  u=urllib.parse.urlsplit(self.path);q=dict(urllib.parse.parse_qsl(u.query));p=u.path
  if p in ['/','/index.html'] or p.startswith('/visit/'):return self.send(200,(APP/'index.html').read_bytes(),'text/html; charset=utf-8')
  if p=='/business.js':return self.send(200,(APP/'business.js').read_bytes(),'text/javascript; charset=utf-8')
  if p=='/maker_ui.js':return self.send(200,(APP/'maker_ui.js').read_bytes(),'text/javascript; charset=utf-8')
  if p=='/ai_ui.js':return self.send(200,(APP/'ai_ui.js').read_bytes(),'text/javascript; charset=utf-8')
  if p=='/logo.png':return self.send(200,(APP/'logo.png').read_bytes(),'image/png')
  if p=='/api/health':
   with store.db() as con:ready=bool(con.execute('SELECT COUNT(*) FROM users').fetchone()[0])
   return self.send(200,{'application':'PCPL_MUMBAI_FRESH','ready':ready,'server_time':now().isoformat(),'version':'2.2.0'})
  if p=='/api/visit':
   c=store.get(q['id'])
   if not secrets.compare_digest(q.get('token',''),c['token']):raise PermissionError('Invalid visit link')
   return self.send(200,{k:c.get(k,'') for k in ['id','customer','bank','branch','address','engineer','contact','contact_phone']})
  user=self.user()
  if p=='/api/me':return self.send(200,{'name':user['name'],'role':user['role'],'csrf':user['csrf'],'now':now().isoformat()})
  if business_api.get_route(self,p,q,user):return
  if p=='/api/database-check':
   from shared_database import search
   return self.send(200,search(store,user,q.get('q','')))
  if p=='/api/visit-word':
   from visit_word import make_visit_word
   c=self.authorized_case(q['id'],user)
   return self.send(200,make_visit_word(store,c),'application/vnd.openxmlformats-officedocument.wordprocessingml.document',{'Content-Disposition':'attachment; filename=PCPL_Visit_Data_Photos.docx'})
  if p=='/api/lookups':
   cfg=store.config()
   branch_data,_=mumbai_branches.catalog(store,cfg['banks'],{c['bank'] for c in filtered(user)},[b['name'] for b in cfg['banks'] if b['active']])
   cfg=store.config();accounts=[a for a in store.accounts() if store.active_account(a['name'])]
   return self.send(200,{'fields':FIELDS,'labels':LABELS,'statuses':STATUSES,'owners':store.owner_names(),'engineers':[[e['name'],e['mobile']] for e in cfg['engineers'] if e['active']],'checker_names':[a['name'] for a in accounts if a['role'] in ['checker','maker_checker']],'people':[a['name'] for a in accounts],'makers':[a['name'] for a in accounts if a['role'] in ['maker','maker_checker']],'checkers':[a['name'] for a in accounts if a['role'] in ['checker','maker_checker']],**branch_data,'bank_owners':{alias:b.get('owner','') for b in cfg['banks'] if b['active'] for alias in [b['name'],*b.get('aliases',[])]}})
  if p=='/api/cases':return self.send(200,[public(c) for c in filtered(user)])
  if p=='/api/accounts':
   if user['role']!='admin':raise PermissionError('Administrator access required')
   return self.send(200,store.accounts())
  if p=='/api/status' and user['role']!='admin':return self.send(200,{'count':len(filtered(user)),'revision':store.revision()})
  if p=='/api/status':return self.send(200,{'backup_folder':store.setting('backup_dir',r'\\Server\d\PCPL_Backups\Mumbai_HO'),'publication':store.setting('publication'),'publication_error':store.setting('publication_error'),'backup':store.setting('backup_status'),'bridge':store.setting('bridge_status'),'last_import':store.setting('last_import'),'count':len(filtered(user)),'revision':store.revision()})
  if p=='/api/metrics':return self.send(200,metrics(filtered(user),q.get('month',today().strftime('%Y-%m'))))
  if p=='/api/visit-link':
   if user['role'] in PROCESSING_ROLES:raise PermissionError('Only back office can issue engineer visit links')
   c=self.authorized_case(q['id'],user)
   if c.get('bridge_blocked'):raise ValueError('Reused legacy Case ID needs office review before issuing an engineer link')
   host=self.headers.get('Host','localhost:'+str(PORT))
   if host.startswith('127.0.0.1:') or host.startswith('localhost:'):host=socket.gethostname()+':'+str(PORT)
   return self.send(200,{'path':'http://'+host+'/visit/'+urllib.parse.quote(c['id'],safe='')+'?token='+c['token']})
  if p=='/api/legacy':
   c=self.authorized_case(q['id'],user)
   return self.send(200,{'sources':c.get('legacy_sources',[]),'review':c.get('import_review',[])})
  if p=='/api/files':
   c=self.authorized_case(q['id'],user);files=[];warnings=['Shared document folder retained as a reference; upload case-specific documents here for maker/checker access.'] if c.get('shared_document_path') else [];roots=case_folders(store,c)
   for label,folder in roots:
    try:
     if not folder.is_dir():warnings.append(label+': folder unavailable on main PC: '+str(folder));continue
     for path in folder.rglob('*'):
      if path.is_file():files.append({'name':label+'/'+str(path.relative_to(folder)),'size':path.stat().st_size,'url':'/api/file?id='+urllib.parse.quote(c['id'],safe='')+'&name='+urllib.parse.quote(label+'/'+str(path.relative_to(folder)),safe='')})
    except OSError as e:warnings.append(label+': '+str(e))
   return self.send(200,{'folder':c.get('photo_link',''),'document_folder':c.get('document_link',''),'files':files,'warnings':warnings})
  if p=='/api/file':
   c=self.authorized_case(q['id'],user);label,relative=q['name'].split('/',1);roots=dict(case_folders(store,c))
   if label not in roots:raise PermissionError('Invalid file location')
   folder=roots[label].resolve();target=(folder/relative).resolve()
   if folder not in target.parents or not target.is_file():raise PermissionError('Invalid file path')
   return self.send(200,target.read_bytes(),'application/octet-stream',{'Content-Disposition':"attachment; filename*=UTF-8''"+urllib.parse.quote(target.name)})
  if p=='/api/export':
   rows=filtered(user);month=q.get('month',today().strftime('%Y-%m'));month_bounds(month);kind=q.get('kind','MIS')
   if kind not in ['MIS','Allocation']:raise ValueError('Invalid report type')
   bank=q.get('bank','');rows=[c for c in rows if not bank or c['bank']==bank]
   name=kind+'_'+month+'_'+uuid.uuid4().hex[:8]+'.xlsx';path=store.root/'Exports'/name
   with publication_lock:export_book(path,rows,month,kind,bool(bank))
   return self.send(200,path.read_bytes(),'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',{'Content-Disposition':'attachment; filename="'+name+'"'})
  if p=='/api/audit':
   if user['role']!='admin':raise PermissionError('Administrator access required')
   with store.db() as con:rows=con.execute('SELECT at,actor,action,case_id FROM audit ORDER BY seq DESC LIMIT 300').fetchall()
   return self.send(200,rows)
  self.send(404,{'error':'Not found'})
 def do_POST(self):
  try:self.post()
  except Conflict as e:self.send(409,{'error':str(e)})
  except PermissionError as e:self.send(403,{'error':str(e)})
  except (ValueError,KeyError,TypeError) as e:self.send(400,{'error':str(e)})
  except Exception as e:traceback.print_exc();self.send(500,{'error':'The operation could not be completed. Check the server window. Do not re-import or overwrite records.'})
 def post(self):
  origin=self.headers.get('Origin');host=self.headers.get('Host')
  if origin and urllib.parse.urlsplit(origin).netloc!=host:raise PermissionError('Cross-site requests are not allowed')
  if not self.headers.get('Content-Type','').startswith('application/json'):raise ValueError('Send JSON data')
  length=int(self.headers.get('Content-Length',0))
  if not 0<length<=40_000_000:raise ValueError('Request exceeds 40 MB')
  body=json.loads(self.rfile.read(length));p=urllib.parse.urlsplit(self.path).path
  if p=='/api/setup':
   if self.client_address[0] not in ['127.0.0.1','::1']:raise PermissionError('Complete initial setup in the browser on the main PC')
   if not secrets.compare_digest(str(body.get('code','')),setup_code):raise PermissionError('Enter the setup code shown in the server window')
   store.setup(body['admin_password'],body['staff_password']);return self.send(200,{'ok':True})
  if p=='/api/login':
   ip=self.client_address[0];attempts[ip]=[t for t in attempts[ip] if t>time.time()-60]
   if len(attempts[ip])>=10:return self.send(429,{'error':'Too many attempts. Wait one minute.'})
   attempts[ip].append(time.time());user=store.authenticate(body.get('name',''),body.get('password',''))
   if not user:raise PermissionError('Incorrect account or password')
   token=secrets.token_urlsafe(32);user.update(csrf=secrets.token_urlsafe(24),expires=time.time()+28800)
   with session_lock:sessions[token]=user
   return self.send(200,{'name':user['name'],'role':user['role'],'csrf':user['csrf']},headers={'Set-Cookie':'pcpl='+token+'; HttpOnly; SameSite=Strict; Path=/; Max-Age=28800'})
  if p=='/api/visit':return self.send(200,{'ok':True,'version':store.visit(body['id'],body['token'],body)['version']})
  user=self.user()
  if not secrets.compare_digest(self.headers.get('X-PCPL-CSRF',''),user['csrf']):raise PermissionError('Refresh the page and try again')
  if p=='/api/logout':
   with session_lock:
    for key in list(sessions):
     if sessions[key] is user:del sessions[key]
   return self.send(200,{'ok':True},headers={'Set-Cookie':'pcpl=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0'})
  if p=='/api/bank-branches':
   configured=store.config()['banks']
   return self.send(200,mumbai_branches.add(store,body,user,configured,{c['bank'] for c in filtered(user)},[b['name'] for b in configured if b['active']]))
  if business_api.post_route(self,p,body,user):return
  if p=='/api/cases':
   request_id=str(body.get('request_id',''))
   if len(request_id)>100:raise ValueError('Invalid save request ID')
   return self.send(200,public(store.save_for_user(body['case'],user,body.get('version'),request_id)))
  if p=='/api/transfer-maker':
   result=store.transfer_maker(body['id'],str(body.get('maker','')),user,body.get('version'),body.get('reason',''))
   return self.send(200,{'ok':True,'id':result['id']})
  if p=='/api/send-checker':
   result=store.send_to_checker(body['id'],str(body.get('checker','')),user,body.get('version'),body.get('reason',''))
   return self.send(200,{'ok':True,'id':result['id']})
  if p=='/api/finish-checking':
   result=store.complete_checking(body['id'],user,body.get('version'))
   return self.send(200,{'ok':True,'status':result['status'],'message':'Checking completed. Status is REPORT FOR SIGN; monthly MIS files refresh automatically within one minute.'})
  if p=='/api/new-engineer-id':
   if user['role'] not in ['admin','staff']:raise PermissionError('Back office must verify the customer before issuing a new engineer ID')
   with store.lock,store.db() as con:
    c=self.authorized_case(body['id'],user)
    if not c.get('bridge_blocked'):raise ValueError('This case does not need an engineer ID correction')
    if c['version']!=body.get('version'):raise Conflict('Case changed; reload before resolving the ID')
    if con.execute('SELECT 1 FROM business_reports WHERE case_id=?',(c['id'],)).fetchone():raise ValueError('A final report is linked to this case. Resolve the engineer ID with administrator support so report and billing history stay linked.')
    old=c['id'];new='MUMBAI-'+uuid.uuid4().hex[:16];c['id']=new;c['bridge_blocked']=False;c['token']=secrets.token_urlsafe(24);c['legacy_case_id']=old;c.pop('version',None)
    c['import_review']=[v for v in c.get('import_review',[]) if 'Engineer sync blocked' not in v];c['import_review'].append('Back office verified customer and issued a fresh engineer ID; original source ID '+old+' remains in the source records.')
    con.execute('UPDATE cases SET id=?,version=version+1,data=? WHERE id=?',(new,json.dumps(c),old));con.execute('UPDATE requests SET case_id=? WHERE case_id=?',(new,old));store.audit(con,user['name'],'new_engineer_id',new,{'old_id':old})
   return self.send(200,{'ok':True,'id':new})
  if p=='/api/upload':
   with store.lock:return self.upload(body,user)
  if user['role']!='admin':raise PermissionError('Administrator access required')
  if p=='/api/accounts':return self.send(200,store.create_account(body.get('name',''),body.get('role',''),body.get('password',''),user['name']))
  if p=='/api/import':
   from migration import import_mumbai
   result=import_mumbai(store,body['folder']);store.settings('last_import',result);return self.send(200,result)
  if p=='/api/publish':
   result=publish();store.settings('publication',result);return self.send(200,result)
  if p=='/api/backup':
   destination=body.get('folder') or store.setting('backup_dir',r'\\Server\d\PCPL_Backups\Mumbai_HO');store.settings('backup_dir',destination)
   result={'at':now().isoformat(),'message':'Backup completed','file':store.backup(destination,ROOT)};store.settings('backup_status',result);return self.send(200,result)
  if p=='/api/password':
   store.password(body['name'],body['password'])
   with session_lock:
    for key in list(sessions):
     if sessions[key]['name']==body['name']:del sessions[key]
   return self.send(200,{'ok':True})
  if p=='/api/bridge':
   from bridge import Bridge,protect
   Bridge(body['login'],body['pin']);store.settings('bridge_credential',protect(json.dumps({'login':body['login'],'pin':body['pin']})));return self.send(200,{'message':'Engineer service login verified. Automatic sync every minute; stop the old Excel bridge before using this connection.'})
  self.send(404,{'error':'Not found'})
 def upload(self,body,user):
   c=self.authorized_case(body['id'],user);raw=base64.b64decode(body['data'],validate=True)
   if len(raw)>15_000_000:raise ValueError('File exceeds 15 MB')
   ext=Path(body['name']).suffix.lower()
   if ext not in ['.pdf','.jpg','.jpeg','.png','.docx','.xlsx','.json','.txt']:raise ValueError('Allowed files: PDF, images, Word, Excel, JSON and text')
   name=re.sub(r'[^\w .-]','_',Path(body['name']).name)[:100];folder=store.root/c['folder']/'Documents';folder.mkdir(parents=True,exist_ok=True)
   with store.lock,store.db() as con:
    (folder/(uuid.uuid4().hex[:8]+'_'+name)).write_bytes(raw);store.audit(con,user['name'],'attachment',c['id'],{'name':name})
   return self.send(200,{'ok':True})
def main():
 if os.name=='nt' and str(DATA).startswith('\\\\'):raise SystemExit('Install this folder on the main PC local drive. Do not put the live database on a network share.')
 try:server=ThreadingHTTPServer(('0.0.0.0',PORT),Handler)
 except OSError:print('Port '+str(PORT)+' is already in use. If PCPL Fresh is already running, open http://localhost:'+str(PORT)+' instead of starting another copy.');return
 print('\nPCPL MUMBAI 2.2.0\nMain PC: http://127.0.0.1:'+str(PORT)+'\nOther office PCs: http://'+socket.gethostname()+':'+str(PORT)+'\nFirst setup code: '+setup_code+'\nKeep this server window open. Stop with Ctrl+C.\n',flush=True)
 threading.Thread(target=worker,daemon=True).start()
 if '--no-browser' not in sys.argv:
  webbrowser.open('http://127.0.0.1:'+str(PORT)+'/#setup='+setup_code)
  if os.name=='nt':
   import ctypes
   ctypes.windll.user32.ShowWindow(ctypes.windll.kernel32.GetConsoleWindow(),6)
 try:server.serve_forever()
 except KeyboardInterrupt:print('Server stopped. Saved cases remain on disk.')
 finally:server.server_close()
if __name__=='__main__':main()
