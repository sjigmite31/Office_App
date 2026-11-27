"""Word invoice export using a packaged letterhead and standard-library OOXML.

The Windows embedded runtime needs no extra packages. Financial values and
case rows come from the immutable invoice snapshot, never from edited masters.
"""
import io,zipfile,copy
from pathlib import Path
from xml.etree import ElementTree as ET

W='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
R='http://schemas.openxmlformats.org/officeDocument/2006/relationships'
ET.register_namespace('w',W);ET.register_namespace('r',R)
def q(n):return '{'+W+'}'+n
def node(parent,name,attrs=None):return ET.SubElement(parent,q(name),{q(k):str(v) for k,v in (attrs or {}).items()})
def paragraph(parent,value='',bold=False,size=21,align=None,style=None,keep=False):
 p=node(parent,'p');pr=node(p,'pPr')
 if style:node(pr,'pStyle',{'val':style})
 if align:node(pr,'jc',{'val':align})
 if keep:node(pr,'keepNext')
 node(pr,'spacing',{'after':100,'line':240,'lineRule':'auto'})
 for i,line in enumerate(str(value).split('\n')):
  r=node(p,'r');rp=node(r,'rPr');node(rp,'rFonts',{'ascii':'Arial','hAnsi':'Arial'});node(rp,'sz',{'val':size})
  if bold:node(rp,'b')
  if i:node(r,'br')
  t=node(r,'t');t.set('{http://www.w3.org/XML/1998/namespace}space','preserve');t.text=line
 return p
def table(parent,headers,rows,widths,size=20):
 t=node(parent,'tbl');pr=node(t,'tblPr');node(pr,'tblW',{'w':sum(widths),'type':'dxa'});node(pr,'tblLayout',{'type':'fixed'})
 borders=node(pr,'tblBorders')
 for side in ['top','left','bottom','right','insideH','insideV']:node(borders,side,{'val':'single','sz':4,'color':'D9D9D9'})
 margins=node(pr,'tblCellMar')
 for side in ['top','bottom']:node(margins,side,{'w':100,'type':'dxa'})
 for side in ['left','right']:node(margins,side,{'w':100,'type':'dxa'})
 grid=node(t,'tblGrid')
 for width in widths:node(grid,'gridCol',{'w':width})
 for i,row in enumerate(([headers] if headers else [])+rows):
  tr=node(t,'tr');trpr=node(tr,'trPr');node(trpr,'cantSplit')
  if headers and i==0:node(trpr,'tblHeader')
  for j,value in enumerate(row):
   cell=node(tr,'tc');cp=node(cell,'tcPr');node(cp,'tcW',{'w':widths[j],'type':'dxa'});node(cp,'vAlign',{'val':'center'})
   if headers and i==0:node(cp,'shd',{'fill':'EAF0F1'})
   paragraph(cell,value,bold=bool(headers and i==0),size=size)
 return t

def invoice_docx(inv):
 from business import money,amount_words,dateval,month_label,invoice_footer,invoice_output_rows
 template=Path(__file__).with_name('invoice_letterhead.docx');out=io.BytesIO();bank=inv['bank'];office=inv['office']
 with zipfile.ZipFile(template) as src:
  parts={n:src.read(n) for n in src.namelist()}
 doc=ET.fromstring(parts['word/document.xml']);doc.attrib.pop('{http://schemas.openxmlformats.org/markup-compatibility/2006}Ignorable',None);body=doc.find(q('body'));sect=body.find(q('sectPr'));body.remove(sect)
 paragraph(body,'Invoice No.: '+inv['number'],bold=True,size=26)
 paragraph(body,bank.get('heading') or 'INVOICE',bold=True,size=32,align='center',style='Title')
 paragraph(body,'Date: '+dateval(inv['date']).strftime('%d-%m-%Y'))
 paragraph(body,'Billing month: '+month_label(inv['month']))
 if inv.get('po'):paragraph(body,'PO / reference: '+inv['po'])
 paragraph(body,'To,\n'+bank['name']+'\n'+bank['address']+'\nGSTIN: '+(bank['gstin'] or 'Unregistered'))
 paragraph(body,(bank.get('subject') or 'Professional fees for valuation reports')+' for '+month_label(inv['month']),bold=True,keep=True)
 groups={}
 for r in invoice_output_rows(inv):
  key=(r['quote']['description'],r['quote']['amount']);groups[key]=groups.get(key,0)+1
 table(body,['Product / Service','No. of cases','Rate (Rs.)','Amount (Rs.)'],[[d,str(count),format(money(rate),',.2f'),format(money(rate)*count,',.2f')] for (d,rate),count in groups.items()],[4200,1300,1600,1700])
 paragraph(body,'')
 rows=[['Taxable amount',format(money(inv['amount']),',.2f')]]
 for key in ['cgst','sgst','igst']:
  if money(bank.get(key,0)) or money(inv[key]):rows.append([key.upper()+' ('+str(bank[key])+'%)',format(money(inv[key]),',.2f')])
 rows.append(['Invoice total (Rs.)',format(money(inv['total']),',.2f')]);table(body,None,rows,[6500,2300])
 paragraph(body,'Amount in words: '+amount_words(money(inv['total'])),bold=True,size=24)
 paragraph(body,'Payment account details',bold=True,keep=True)
 paragraph(body,bank.get('payment_details',''),size=20)
 # No claim of a separate missing attachment; the annexure is physically below.
 paragraph(body,invoice_footer(inv),size=20)
 p=node(body,'p');pr=node(p,'pPr');page_section=copy.deepcopy(sect);node(page_section,'type',{'val':'nextPage'});pr.append(page_section)
 paragraph(body,'Case wise annexure',bold=True,size=27,style='Heading1',keep=True)
 paragraph(body,'Invoice '+inv['number']+' | '+month_label(inv['month'])+' | '+bank['name'],size=20)
 rows=[]
 for i,r in enumerate(invoice_output_rows(inv),1):
  detail=r['customer']+'\n'+r.get('lan','')+'\n'+r['address']
  service=r['quote']['description']+'\nReport version '+str(r['seq'])
  rows.append([str(i),detail,service,dateval(r['submitted_date']).strftime('%d-%m-%Y'),format(money(r['quote']['amount']),',.2f')])
 table(body,['Sr No','Customer / LAN / Property','Service','Submission','Fee (Rs.)'],rows,[500,3600,2100,1300,1300],size=19)
 paragraph(body,'Total professional fees: Rs. '+format(money(inv['amount']),',.2f'),bold=True)
 body.append(sect);parts['word/document.xml']=ET.tostring(doc,encoding='utf-8',xml_declaration=True)
 replacements={'{{company_name}}':office['name'],'{{company_address}}':office['address'].replace('\n',', '),'{{company_gstin}}':office['gstin']}
 for name,raw in list(parts.items()):
  if name.startswith('word/header') and name.endswith('.xml') and b'{{company_' in raw:
   root=ET.fromstring(raw);root.attrib.pop('{http://schemas.openxmlformats.org/markup-compatibility/2006}Ignorable',None)
   for t in root.iter(q('t')):
    if t.text:
     for token,value in replacements.items():t.text=t.text.replace(token,value)
   parts[name]=ET.tostring(root,encoding='utf-8',xml_declaration=True)
 with zipfile.ZipFile(out,'w',zipfile.ZIP_DEFLATED) as z:
  for name,raw in parts.items():z.writestr(name,raw)
 return out.getvalue()
