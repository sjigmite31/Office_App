"""Authenticated business routes; shared sessions and CSRF remain in server.py."""
from business import *
from invoice_word import invoice_docx
import mimetypes, urllib.parse
import ai_capture
import maker_engine

def get_route(h,p,q,user):
 s=h.business
 if p=='/api/business/databank-view':
  from databank_history import view
  h.send(200,view(s,user,q))
 elif p=='/api/business/maker-list':h.send(200,maker_engine.listing(s,user,q.get('case_id','')))
 elif p=='/api/business/maker-job':
  j=maker_engine.load(s,q['id'],user);r=maker_engine.public(j);r['labels']=maker_engine.LABELS
  try:maker_engine.access(s,j,user,True);r['can_edit']=True
  except PermissionError:r['can_edit']=False
  h.send(200,r)
 elif p=='/api/business/maker-word':
  j=maker_engine.load(s,q['id'],user);folder=s.root/'MakerDrafts'/j['id']
  if q.get('revision'):
   rev=next((r for r in j['revisions'] if str(r['number'])==q['revision']),None)
   if not rev:raise ValueError('Draft revision not found')
   raw=(folder/rev['file']).read_bytes()
   if hashlib.sha256(raw).hexdigest()!=rev['sha256']:raise ValueError('Draft file differs from its recorded hash')
  else:
   if not j.get('analysis'):raise ValueError('Source analysis is not ready')
   from maker_word import make_word
   raw=make_word(j,None,folder)
  download(h,raw,'ICICI_Maker_Draft'+('_Revision_'+q['revision'] if q.get('revision') else '_Unreviewed')+'.docx')
 elif p=='/api/business/ai-config':
  if user['role']!='admin':raise PermissionError('Administrator access required')
  h.send(200,ai_capture.config(s))
 elif p=='/api/business/ai-job':h.send(200,ai_capture.load_job(s,q['id'],user))
 elif p=='/api/business/ai-samples':h.send(200,ai_capture.samples(s,user))
 elif p=='/api/business/config':
  cfg=s.config()
  if user['role']!='admin':
   cfg={k:cfg[k] for k in ['version','banks','fees','office']}
   cfg['routing_configured']=bool(s.setting('routing_key'))
   cfg['banks']=[{k:b.get(k) for k in ['id','name','active','aliases','owner','sample']} for b in cfg['banks']]
  else:
   cfg['accounts']=[dict(a,active=s.active_account(a['name'])) for a in s.accounts()];cfg['routing_configured']=bool(s.setting('routing_key'))
  h.send(200,cfg)
 elif p=='/api/business/reports':h.send(200,s.reports(user))
 elif p=='/api/business/databank.xlsx':download(h,data_bank_xlsx(s,user,q.get('history')=='1'),'Data_Bank'+('_History' if q.get('history')=='1' else '')+'.xlsx')
 elif p=='/api/business/report-file':
  r=s.report_access(q['id'],user);f=next((f for f in r['files'] if f['name']==q['name']),None)
  if not f:raise ValueError('Report file not found')
  path=s.root/'Reports'/r['id']/f['name']
  if hashlib.sha256(path.read_bytes()).hexdigest()!=f['sha256']:raise ValueError('Stored report differs from its recorded hash; review the file before use')
  h.send(200,path.read_bytes(),mimetypes.guess_type(path.name)[0] or 'application/octet-stream',{'Content-Disposition':"attachment; filename*=UTF-8''"+urllib.parse.quote(path.name)})
 elif p=='/api/business/sample':
  if user['role']!='admin':raise PermissionError('Administrator access required')
  b=s.bank(q['bank_id']);sample=b.get('sample')
  if not sample:raise ValueError('No reference sample supplied for this bank')
  h.send(200,(Path(__file__).parent/'invoice_samples'/Path(sample).name).read_bytes(),'application/pdf')
 elif p=='/api/business/billing':h.send(200,s.billing_rows(q['month'],q.get('bank_id',''),user))
 elif p=='/api/business/invoices':h.send(200,s.invoices(user))
 elif p=='/api/business/ledger.xlsx':download(h,ledger_xlsx(s,user),'PCPL_Bill_Register.xlsx')
 elif p.startswith('/api/business/invoice/'):
  inv=next((i for i in s.invoices(user) if i['id']==q['id']),None)
  if not inv:raise ValueError('Invoice not found')
  kind=p.rsplit('/',1)[-1]
  if kind=='word':download(h,invoice_docx(inv),'Invoice_'+inv['number'].replace('/','-')+'.docx')
  elif kind=='print':h.send(200,invoice_html(inv).encode(),'text/html; charset=utf-8',{'Content-Security-Policy':"sandbox allow-scripts allow-modals; default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data:"})
  elif kind=='annexure':download(h,annexure_xlsx(inv),'Invoice_'+inv['number'].replace('/','-')+'_Annexure.xlsx')
  elif kind=='sales.xml':download(h,tally_xml(inv),'Tally_Sales_'+inv['number'].replace('/','-')+'.xml')
  elif kind=='receipt.xml':
   r=next((r for r in inv['receipts'] if r['id']==q.get('receipt_id')),None)
   if not r:raise ValueError('Receipt not found')
   download(h,tally_xml(inv,'receipt',r),'Tally_Receipt_'+r['id'][:10]+'.xml')
  else:return False
 else:return False
 return True

def download(h,raw,name):
 h.send(200,raw,('application/vnd.openxmlformats-officedocument.wordprocessingml.document' if name.endswith('.docx') else 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' if name.endswith('.xlsx') else 'application/xml'),{'Content-Disposition':'attachment; filename="'+name+'"'})

def post_route(h,p,body,user):
 s=h.business
 if p=='/api/business/maker-start':result=maker_engine.start(s,body,user)
 elif p=='/api/business/maker-research':result=maker_engine.research(s,body,user)
 elif p=='/api/business/maker-review':result=maker_engine.review(s,body,user)
 elif p=='/api/business/ai-config':result=ai_capture.save_config(s,body,user,h)
 elif p=='/api/business/ai-test':result=ai_capture.test_connection(s,user,h)
 elif p=='/api/business/ai-extract':result=ai_capture.start(s,body,user)
 elif p=='/api/business/ai-sample':result=ai_capture.start(s,{**body,'mode':'sample'},user)
 elif p=='/api/business/ai-review':result=ai_capture.review(s,body,user)
 elif p=='/api/business/master':result=s.save_master(body['kind'],body,user)
 elif p=='/api/business/move-bank':result=s.move_bank(body,user)
 elif p=='/api/business/account-state':
  if user['role']!='admin':raise PermissionError('Administrator access required')
  result=s.account_state(body['name'],bool(body['active']),user['name'])
 elif p=='/api/business/duplicates':result=s.duplicates(body,user)
 elif p=='/api/business/report':result=s.report_submit(body,user)
 elif p=='/api/business/road':result=s.road_distance(body,user)
 elif p=='/api/business/fee':result=s.fee_assign(body,user)
 elif p=='/api/business/invoice':
  result=s.issue_invoice(body,user)
  if body.get('preview'):result['html']=invoice_html(result)
 elif p=='/api/business/receipt':result=s.receipt(body,user)
 elif p=='/api/business/receipt-details':result=s.receipt_details(body,user)
 elif p=='/api/business/routing-key':
  if user['role']!='admin':raise PermissionError('Administrator access required')
  from bridge import protect
  key=text(body.get('key'),300)
  s.settings('routing_key',protect(key) if key else None);result={'ok':True,'configured':bool(key)}
 else:return False
 h.send(200,result);return True
