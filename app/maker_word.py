"""Fill the original ICICI table without changing its rows, labels or grid."""
import copy,hashlib,io,json,struct,zipfile
from pathlib import Path
from xml.etree import ElementTree as E
from invoice_word import paragraph,table,node,q,W,R

ROOT=Path(__file__).parent/'maker_templates'
MAPPING=json.loads((ROOT/'icici_worksheet.json').read_text('utf-8'))
NA='not available/not applicable'

def cell_text(cell,text):
 oldp=cell.find(q('p'));ppr=copy.deepcopy(oldp.find(q('pPr'))) if oldp is not None and oldp.find(q('pPr')) is not None else None
 rpr=copy.deepcopy(oldp.find('.//'+q('rPr'))) if oldp is not None and oldp.find('.//'+q('rPr')) is not None else None
 for child in list(cell):
  if child.tag!=q('tcPr'):cell.remove(child)
 p=node(cell,'p')
 if ppr is not None:p.append(ppr)
 for i,line in enumerate(str(text).splitlines() or [NA]):
  r=node(p,'r')
  if rpr is not None:r.append(copy.deepcopy(rpr))
  if i:node(r,'br')
  node(r,'t').text=line

def page(body,sect,title):
 p=node(body,'p');pr=node(p,'pPr');s=copy.deepcopy(sect);node(s,'type',{'val':'nextPage'});pr.append(s)
 paragraph(body,title,bold=True,size=26,keep=True)

def image_size(raw):
 if raw.startswith(b'\x89PNG'):return struct.unpack('>II',raw[16:24])
 if raw[:2]==b'\xff\xd8':
  pos=2
  while pos+4<len(raw):
   if raw[pos]!=255:pos+=1;continue
   marker=raw[pos+1];pos+=2
   if marker in [0xD8,0xD9] or 0xD0<=marker<=0xD7:continue
   length=struct.unpack('>H',raw[pos:pos+2])[0]
   if marker in [0xC0,0xC1,0xC2,0xC3,0xC5,0xC6,0xC7,0xC9,0xCA,0xCB,0xCD,0xCE,0xCF]:h,w=struct.unpack('>HH',raw[pos+3:pos+7]);return w,h
   if length<2:break
   pos+=length
 raise ValueError('Photo dimensions cannot be read')

def embed_photo(cell,raw,rid,index):
 width,height=image_size(raw)
 if not width or not height:raise ValueError('Invalid photo dimensions')
 scale=min(2300000/width,2600000/height);cx=int(width*scale);cy=int(height*scale)
 wp='http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing';a='http://schemas.openxmlformats.org/drawingml/2006/main';pic='http://schemas.openxmlformats.org/drawingml/2006/picture'
 p=node(cell,'p');pr=node(p,'pPr');node(pr,'jc',{'val':'center'});r=node(p,'r');draw=node(r,'drawing');inline=E.SubElement(draw,'{'+wp+'}inline',{'distT':'0','distB':'0','distL':'0','distR':'0'})
 E.SubElement(inline,'{'+wp+'}extent',{'cx':str(cx),'cy':str(cy)});E.SubElement(inline,'{'+wp+'}docPr',{'id':str(100+index),'name':'Source photo '+str(index)})
 graphic=E.SubElement(inline,'{'+a+'}graphic');data=E.SubElement(graphic,'{'+a+'}graphicData',{'uri':pic});im=E.SubElement(data,'{'+pic+'}pic');nv=E.SubElement(im,'{'+pic+'}nvPicPr');E.SubElement(nv,'{'+pic+'}cNvPr',{'id':str(index),'name':'Source photo'});E.SubElement(nv,'{'+pic+'}cNvPicPr')
 fill=E.SubElement(im,'{'+pic+'}blipFill');E.SubElement(fill,'{'+a+'}blip',{'{'+R+'}embed':rid});stretch=E.SubElement(fill,'{'+a+'}stretch');E.SubElement(stretch,'{'+a+'}fillRect')
 sp=E.SubElement(im,'{'+pic+'}spPr');x=E.SubElement(sp,'{'+a+'}xfrm');E.SubElement(x,'{'+a+'}off',{'x':'0','y':'0'});E.SubElement(x,'{'+a+'}ext',{'cx':str(cx),'cy':str(cy)});g=E.SubElement(sp,'{'+a+'}prstGeom',{'prst':'rect'});E.SubElement(g,'{'+a+'}avLst')

def make_word(job,review=None,folder=None):
 folder=Path(folder) if folder else None;template=folder/'Template.docx' if folder and (folder/'Template.docx').is_file() else ROOT/'icici_worksheet.docx'
 with zipfile.ZipFile(template) as z:parts={n:z.read(n) for n in z.namelist()}
 doc=E.fromstring(parts['word/document.xml']);doc.attrib.pop('{http://schemas.openxmlformats.org/markup-compatibility/2006}Ignorable',None);body=doc.find(q('body'));sect=body.find(q('sectPr'));body.remove(sect)
 rows=body.find(q('tbl')).findall(q('tr'));analysis=job['analysis']
 values=review['fields'] if review else {k:(v['value'] if v['status']=='found' else NA) for k,v in analysis['fields'].items()}
 for m in MAPPING:
  value=values.get(m['key']) or NA
  if m['key'] in ['completion','recommendation']:value=('% Completion: ' if m['key']=='completion' else '% Recommendation: ')+value
  cell_text(rows[m['row']].findall(q('tc'))[m['cell']],value)
 # Keep the source template's cell widths, merges, label text and paragraph styles.
 p=E.Element(q('p'));body.insert(0,p);pr=node(p,'pPr');node(pr,'spacing',{'after':100});r=node(p,'r');rp=node(r,'rPr');node(rp,'b');node(rp,'sz',{'val':22});node(r,'t').text='ICICI MAKER DRAFT — '+job['customer']+' — '+('Review '+str(review['number']) if review else 'Unreviewed source analysis')
 page(body,sect,'Source review and discrepancies')
 paragraph(body,'Draft for maker and checker review. No bank submission or signing approval is implied. Valuation as of '+job['asof']+'.',size=20)
 for warning in analysis['discrepancies']:paragraph(body,warning,size=20)
 labels={x['key']:x['label'] for x in MAPPING}
 labels.update(legal_address='Legal address',carpet_area='Measured carpet area',builtup_area='Documented built-up area',land_area='Documented land area',latitude='Latitude',longitude='Longitude',visit_date='Visit date',engineer='Engineer',person_met='Person met',remarks='Factual remarks')
 missing=[labels.get(k,k) for k,v in analysis['fields'].items() if v['status']!='found']
 if missing:paragraph(body,'Fields requiring verification: '+'; '.join(missing),size=20)
 if review and review.get('notes'):paragraph(body,'Maker review notes: '+review['notes'],size=20)
 photo_inputs=[(i,f) for i,f in enumerate(job.get('inputs',[])) if f['category']=='photos']
 if folder and photo_inputs:
  page(body,sect,'Site photographs')
  relns='http://schemas.openxmlformats.org/package/2006/relationships';rels=E.fromstring(parts['word/_rels/document.xml.rels']);types=E.fromstring(parts['[Content_Types].xml']);ct='http://schemas.openxmlformats.org/package/2006/content-types'
  t=table(body,None,[],[4400,4400]);caption={p['file']:p['observation'] for p in analysis['photos']}
  for pos,(i,f) in enumerate(photo_inputs):
   if pos%2==0:tr=node(t,'tr');node(node(tr,'trPr'),'cantSplit')
   cell=node(tr,'tc');node(node(cell,'tcPr'),'tcW',{'w':4400,'type':'dxa'});path=folder/'Inputs'/(str(i).zfill(3)+Path(f['name']).suffix.lower());raw=path.read_bytes()
   if hashlib.sha256(raw).hexdigest()!=f['sha256']:raise ValueError('A saved source photo differs from its recorded hash')
   ext='png' if raw.startswith(b'\x89PNG') else 'jpg';target='media/maker_photo_'+str(i)+'.'+ext;rid='rMakerPhoto'+str(i);parts['word/'+target]=raw
   E.SubElement(rels,'{'+relns+'}Relationship',{'Id':rid,'Type':R+'/image','Target':target})
   if not any(x.get('Extension')==ext for x in types):E.SubElement(types,'{'+ct+'}Default',{'Extension':ext,'ContentType':'image/png' if ext=='png' else 'image/jpeg'})
   embed_photo(cell,raw,rid,i+1);paragraph(cell,f['name']+'\n'+caption.get(f['name'],'Photo observation requires verification'),size=17)
  if len(photo_inputs)%2:node(node(tr,'tc'),'p')
  E.register_namespace('',relns);parts['word/_rels/document.xml.rels']=E.tostring(rels,encoding='utf-8',xml_declaration=True)
  E.register_namespace('',ct);parts['[Content_Types].xml']=E.tostring(types,encoding='utf-8',xml_declaration=True)
 page(body,sect,'Documents rate analysis and valuation summary')
 paragraph(body,'Engineer findings and factual remarks',bold=True,keep=True)
 for key in ['legal_address','visit_date','engineer','person_met','remarks']:
  paragraph(body,labels[key]+': '+(values.get(key) or NA),size=19)
 paragraph(body,'Documents inspected',bold=True,keep=True)
 for d in analysis['documents']:paragraph(body,d['file']+'\nReference: '+(d['reference'] or NA)+'; date: '+(d['date'] or NA)+'\nParties: '+(d['parties'] or NA)+'\n'+d['details']+'\nLimitations: '+(d['limitations'] or NA),size=19)
 calc=review.get('valuation',{}) if review else {}
 paragraph(body,'Rate analysis and references',bold=True,keep=True)
 if calc.get('comparables'):
  for i,c in enumerate(calc['comparables'],1):paragraph(body,str(i)+'. '+c['title']+'\n'+c['url']+'\nDate: '+c['date']+'; '+c['area_basis']+' basis; '+c['price_type']+'; rate Rs. '+c['rate_sft']+'/sq ft.\n'+c['evidence'],size=19)
  paragraph(body,'Average rate Rs. '+calc['average_rate']+'/sq ft; less '+calc['discount_percent']+'%; adopted rate Rs. '+calc['adopted_rate']+'/sq ft (rounded to '+calc['round_to']+').',size=20)
 else:
  paragraph(body,'No maker-verified comparable set has been adopted. Market rate and FMV require review.',size=20)
  if job.get('research'):paragraph(body,'Unverified research references are available in the app for maker review. They are not adopted as valuation evidence.',size=19)
 paragraph(body,'FMV findings',bold=True,keep=True)
 if calc.get('total_value'):
  detail='Area '+calc['area']+' sq ft on '+calc['basis']+' basis × adopted rate Rs. '+calc['adopted_rate']+' = Rs. '+calc['land_or_unit_value']
  if calc['method']=='land_construction':detail+='\nConstruction: Rs. '+calc['construction_value']+'; base Rs. '+calc['construction_rate']+'/sq ft, depreciation '+calc['depreciation_percent']+'%, completion '+calc['completion_percent']+'%.\n'+calc['construction_reason']
  paragraph(body,detail,size=20);paragraph(body,'Provisional FMV: Rs. '+calc['total_value'],bold=True,size=24)
 paragraph(body,calc.get('finding','FMV not calculated. Verified area and current comparable-rate evidence are required.'),size=20)
 paragraph(body,'Document discrepancies and qualifications',bold=True,keep=True)
 for warning in analysis['discrepancies']:paragraph(body,warning,size=19)
 paragraph(body,'Maker: '+(review['by'] if review else 'Review pending')+'\nChecker approval and final signing: Pending',size=20)
 body.append(sect);parts['word/document.xml']=E.tostring(doc,encoding='utf-8',xml_declaration=True);out=io.BytesIO()
 with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
  for n,b in parts.items():z.writestr(n,b)
 return out.getvalue()
