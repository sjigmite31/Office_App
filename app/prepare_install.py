"""Verify backup, migrate saved sources, and recover existing Windows-only bridge sign-in."""
import hashlib,json,os,shutil,subprocess,sys,zipfile
from pathlib import Path
from core import Store
from migration import import_mumbai
root=Path(__file__).resolve().parents[1]
def backup(source,destination):
 source=Path(source).resolve();destination=Path(destination).resolve();destination.parent.mkdir(parents=True,exist_ok=True)
 manifest={}
 with zipfile.ZipFile(destination,'w',zipfile.ZIP_DEFLATED) as z:
  for p in source.rglob('*'):
   if not p.is_file() or 'Upgrade_Backups' in p.relative_to(source).parts or any(x.startswith('Office_App_Preparing_') for x in p.relative_to(source).parts):continue
   # ZIP entries use forward slashes on Windows too; the hash manifest must
   # use the exact same member name when reading the completed backup.
   relative=p.relative_to(source).as_posix();before=hashlib.sha256(p.read_bytes()).hexdigest();z.write(p,relative)
   if hashlib.sha256(p.read_bytes()).hexdigest()!=before:raise ValueError('File changed during backup: '+relative)
   manifest[relative]=before
  z.writestr('BACKUP_SHA256.json',json.dumps(manifest,indent=2))
 with zipfile.ZipFile(destination) as z:
  if z.testzip():raise ValueError('Backup ZIP failed verification')
  for n,h in manifest.items():
   if hashlib.sha256(z.read(n)).hexdigest()!=h:raise ValueError('Backup hash mismatch: '+n)
 print('Full original folder backup verified:',len(manifest),'files')
def recover_bridge(source,store):
 if os.name!='nt':return False
 from bridge import protect
 source=Path(source);settings=json.loads((source/'Allocation/MobileBridge/Bridge_Settings.json').read_text('utf-8-sig'))
 roots=[str(source/'Allocation'),settings.get('allocationFolder',''),settings.get('sharedAllocationFolder','')]+settings.get('previousAllocationFolders',[])
 for p in roots:
  if not p:continue
  key=hashlib.sha256(p.rstrip('\\/').lower().encode()).hexdigest();xml=Path(os.environ['LOCALAPPDATA'])/'PCPL_MobileBridge'/(key+'.xml')
  if not xml.is_file():continue
  env=dict(os.environ,PCPL_CREDENTIAL_XML=str(xml))
  command="$ErrorActionPreference='Stop';$c=Import-Clixml -LiteralPath $env:PCPL_CREDENTIAL_XML;@{login=$c.UserName;pin=$c.GetNetworkCredential().Password}|ConvertTo-Json -Compress"
  try:
   result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],capture_output=True,text=True,env=env,timeout=15,check=True)
   credential=json.loads(result.stdout)
   if credential.get('login') and credential.get('pin'):store.settings('bridge_credential',protect(json.dumps(credential)));return True
  except Exception:continue
 return False
if __name__=='__main__':
 if sys.argv[1]=='backup':backup(sys.argv[2],sys.argv[3])
 else:
  source=Path(sys.argv[2]);store=Store(root/'data');r=import_mumbai(store,source);r['engineer_signin_recovered']=recover_bridge(source,store)
  (root/'MIGRATION_REPORT.json').write_text(json.dumps(r,indent=2),encoding='utf-8')
  print('MIGRATION VERIFIED:',r['cases'],'cases from',r['source_rows'],'source rows. Review flags:',r['review_cases'])
  print('Engineer office sign-in recovered.' if r['engineer_signin_recovered'] else 'Engineer connection: use Office setup to sign in once if status requests it. Existing account and service URL are unchanged.')
