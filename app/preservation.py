import contextlib,hashlib,json,os,sqlite3,uuid,zipfile
from pathlib import Path
from datetime import datetime

def full_backup(store,destination,application_root):
 destination=Path(destination).resolve();app=Path(application_root).resolve();legacy=Path(store.setting('legacy_root',str(app.parent))).resolve()
 if destination==legacy or legacy in destination.parents or destination==store.root or store.root in destination.parents:raise ValueError('Choose a backup folder outside the Mumbai installation.')
 visit=Path(store.setting('visit_root',str(store.root/'Site_Visit_Data')))
 if not visit.is_dir():raise ValueError('Engineer photo/data folder is unavailable; full backup not completed: '+str(visit))
 destination.mkdir(parents=True,exist_ok=True);name='PCPL_Mumbai_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:6]+'.zip';target=destination/name;partial=target.with_suffix('.partial');snapshot=store.root/('backup_'+uuid.uuid4().hex+'.sqlite3');manifest={}
 def add(z,p,label):
  if p.is_symlink():raise ValueError('Backup requires review of symbolic link: '+str(p))
  before=hashlib.sha256(p.read_bytes()).hexdigest();z.write(p,label)
  if hashlib.sha256(p.read_bytes()).hexdigest()!=before:raise ValueError('File changed during backup: '+str(p))
  manifest[label]=before
 with store.lock:
  try:
   with store.db() as source,contextlib.closing(sqlite3.connect(snapshot)) as dest:source.backup(dest)
   with zipfile.ZipFile(partial,'w',zipfile.ZIP_DEFLATED) as z:
    add(z,snapshot,'Office_App/data/cases.sqlite3')
    for p in app.rglob('*'):
     if not p.is_file() or '__pycache__' in p.parts or p==snapshot or p.name.startswith('backup_') or p.name in ['cases.sqlite3','cases.sqlite3-wal','cases.sqlite3-shm']:continue
     add(z,p,'Office_App/'+str(p.relative_to(app)).replace('\\','/'))
    for p in legacy.rglob('*'):
     if not p.is_file():continue
     rel=p.relative_to(legacy)
     if any(x in ['Office_App','Upgrade_Backups','Number_Update_Backups','Business_Update_Backups','Engineer_Connection_Backups'] or x.startswith('Office_App_Preparing_') for x in rel.parts):continue
     add(z,p,'Original_Mumbai/'+str(rel).replace('\\','/'))
    for p in visit.rglob('*'):
     if p.is_file():add(z,p,'Engineer_Site_Data/'+str(p.relative_to(visit)).replace('\\','/'))
    z.writestr('BACKUP_SHA256.json',json.dumps(manifest,indent=2))
   with zipfile.ZipFile(partial) as z:
    if z.testzip():raise ValueError('Backup ZIP failed integrity verification')
   os.replace(partial,target)
  finally:snapshot.unlink(missing_ok=True);partial.unlink(missing_ok=True)
 return str(target)
