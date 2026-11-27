"""Combined Word export using the Windows embedded Python standard library."""
import io,json,hashlib,zipfile,struct
from pathlib import Path
from xml.etree import ElementTree as ET
from core import case_folders,FIELDS,LABELS
from invoice_word import node,paragraph,table,W,R,q
def image_size(raw):
 if raw.startswith(b'\x89PNG\r\n\x1a\n'):return struct.unpack('>II',raw[16:24]),'png'
 if not raw.startswith(b'\xff\xd8'):raise ValueError('Use JPEG or PNG')
 f=io.BytesIO(raw);f.read(2)
 while True:
  ch=f.read(1)
  if not ch:raise ValueError('Invalid JPEG')
  if ch!=b'\xff':continue
  marker=f.read(1)
  while marker==b'\xff':marker=f.read(1)
  if marker in [b'\xd8',b'\xd9',b'\x00']:continue
  length=struct.unpack('>H',f.read(2))[0]
  if marker[0] in {0xc0,0xc1,0xc2,0xc3,0xc5,0xc6,0xc7,0xc9,0xca,0xcb,0xcd,0xce,0xcf}:
   _,h,w=struct.unpack('>BHH',f.read(5));return (w,h),'jpg'
  f.seek(length-2,1)
def clean(v):return ''.join(c for c in str(v) if c in '\n\r\t' or ord(c)>=32)
def pretty(v):
 if isinstance(v,dict):return '\n'.join(str(k)+': '+pretty(x) for k,x in v.items())
 if isinstance(v,list):return '\n\n'.join(pretty(x) for x in v)
 return clean(v if v is not None else '')
def make_visit_word(store,c):
 labels=json.loads(Path(__file__).with_name('visit_labels.json').read_text('utf-8'))
 labels.update(visit_date='Visit date',received_at='Received at',gps='GPS coordinates',rooms='Room measurements',request_id='Submission reference')
 doc=ET.Element(q('document'));body=node(doc,'body')
 paragraph(body,'PCPL site visit data and photos',bold=True,size=32,style='Title');paragraph(body,c.get('customer',''),size=24)
 table(body,None,[[LABELS[FIELDS.index(k)],clean(c.get(k,'') or '')] for k in ['id','bank','branch','ref','lan','address','engineer','visit_date']],[3300,6780],size=22);paragraph(body,'')
 paths=[];seen=set();warnings=[]
 for label,folder in case_folders(store,c):
  if not folder.is_dir():warnings.append(label+' folder unavailable');continue
  for p in sorted(folder.rglob('*')):
   if p.is_file() and p.suffix.lower() in {'.json','.jpg','.jpeg','.png','.webp'}:
    key=str(p.resolve()).casefold()
    if key not in seen:paths.append(p);seen.add(key)
 for p in paths:
  if p.suffix.lower()!='.json':continue
  try:packet=json.loads(p.read_text('utf-8-sig'))
  except Exception:warnings.append('Could not read '+p.name);continue
  if not isinstance(packet,dict) or not any(k in packet for k in ['fields','notes','rooms','visit_date','visitDate']):continue
  paragraph(body,'Engineer visit submission',bold=True,size=26,keep=True)
  fields=packet.get('fields') or packet.get('notes') or {}
  if isinstance(fields,str):
   try:fields=json.loads(fields)
   except ValueError:fields={'Site notes':fields}
  if not isinstance(fields,dict):fields={'Visit details':fields}
  values={k:v for k,v in packet.items() if k not in ['fields','notes','photos','token','folder']};values.update(fields)
  table(body,None,[[labels.get(k,clean(k)),pretty(v)] for k,v in values.items()],[3300,6780],size=22);paragraph(body,'')
 parts={};rels=ET.Element('Relationships',xmlns='http://schemas.openxmlformats.org/package/2006/relationships');hashes=set();count=0
 for p in paths:
  if p.suffix.lower()=='.json':continue
  try:
   raw=p.read_bytes();digest=hashlib.sha256(raw).hexdigest()
   if digest in hashes:continue
   (width,height),ext=image_size(raw)
   if not width or not height:raise ValueError('Invalid size')
   count+=1;name='image'+str(count)+'.'+ext;rid='rId'+str(count)
   parts['word/media/'+name]=raw;ET.SubElement(rels,'Relationship',Id=rid,Type=R+'/image',Target='media/'+name)
   page=node(body,'p');node(node(page,'r'),'br',{'type':'page'})
   paragraph(body,'Site photograph '+str(count),bold=True,size=26,keep=True);paragraph(body,p.name)
   scale=min(7/width,7.5/height);cx=int(width*scale*914400);cy=int(height*scale*914400)
   drawing=node(node(node(body,'p'),'r'),'drawing')
   drawing.append(ET.fromstring(f'''<wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture" xmlns:r="{R}"><wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{count}" name="Site photograph {count}"/><a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="0" name="{name}"/><pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip r:embed="{rid}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline>'''))
   hashes.add(digest)
  except Exception:warnings.append('Photo unavailable or unsupported: '+p.name)
 if not count:paragraph(body,'No photos are currently available for this case.')
 if warnings:
  paragraph(body,'Files requiring attention',bold=True,size=26)
  for warning in warnings:paragraph(body,warning)
 sect=node(body,'sectPr');node(sect,'pgSz',{'w':12240,'h':15840});node(sect,'pgMar',{'top':1080,'bottom':1080,'left':1080,'right':1080})
 parts['word/document.xml']=ET.tostring(doc,encoding='utf-8',xml_declaration=True)
 parts['word/_rels/document.xml.rels']=ET.tostring(rels,encoding='utf-8',xml_declaration=True)
 parts['_rels/.rels']=b'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>'
 parts['[Content_Types].xml']=b'<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Default Extension="jpg" ContentType="image/jpeg"/><Default Extension="png" ContentType="image/png"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'
 result=io.BytesIO()
 with zipfile.ZipFile(result,'w',zipfile.ZIP_DEFLATED) as z:
  for name,raw in parts.items():z.writestr(name,raw)
 return result.getvalue()
