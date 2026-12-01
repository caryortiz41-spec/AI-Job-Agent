"""Versioned general-purpose resumes built exclusively from the authoritative profile."""
from datetime import datetime,timezone
from pathlib import Path
from io import BytesIO
from zipfile import ZipFile,ZIP_DEFLATED
from xml.etree import ElementTree
from xml.sax.saxutils import escape
import argparse,hashlib,json,os,re,shutil,subprocess,uuid
from app.resume_source import parse_profile,clean_text
from app.application_browser.profile import confirmed_contact
from app.workload_lock import exclusive_lock

ROOT=Path(__file__).resolve().parents[1]
PROFILE=ROOT/'data/master_career_profile.md'
DIRECTORY=ROOT/'resumes/master'
BASENAME='Cary_Ortiz_Master_Resume'
HEADLINE='Senior IT Infrastructure / IT Operations / IT Management / AI Automation Developer'
ROLE_FACTS={'R01':['F001','F002','F003','F004'],'R02':['F116','F006','F007','F008','F009','F010','F011','F012','F057'],'R03':['F013','F014'],'R04':['F015'],'R06':['F016']}
SKILLS=['F024','F025','F026','F027']
HIGHLIGHTS=['F052','F064','F084','F085','F086','F087','F089','F100','F017','F021','F022']
PROJECT=['F102','F103','F104','F105','F106','F107','F108','F109','F110','F111','F112','F113']

def sha(data):return hashlib.sha256(data).hexdigest()
def private_json(path,data):
    with path.open('x',encoding='utf-8') as out:out.write(json.dumps(data,indent=2,ensure_ascii=False))
    path.chmod(0o600)

def render(profile, answers=None):
    source=parse_profile(profile);facts=source['facts'];used=[]
    def fact(key,kind=None,scope=None):
        item=facts.get(key)
        if not item or (kind and item['kind']!=kind) or (scope and item['scope']!=scope):raise ValueError('Master resume source fact or scope requires review: '+key)
        if profile[item['start']:item['end']]!=item['source']:raise ValueError('Source provenance mismatch')
        if key=='F102' and not all(term in item['text'] for term in ['AI-assisted','OpenAI Codex CLI','not independent professional Python']):raise ValueError('AI project authorship/proficiency qualification requires review')
        used.append(key);return item['text']
    # The exact user-supplied V3 summary is an audited source fact, not model prose.
    summary_fact=fact('F134','qualification')
    prefix='Current V3 professional summary: '
    if not summary_fact.startswith(prefix):
        raise ValueError('Confirmed V3 professional summary requires review')
    summary=summary_fact[len(prefix):]
    if not summary or re.search(r'\b(?:26 years|15\+ years)\b',summary,re.I):
        raise ValueError('Age-neutral master summary requires review')
    # The LinkedIn profile is confirmed in the uploaded V3 source fact.
    linkedin_fact=fact('F117','qualification')
    linkedin=re.search(r'https://www\.linkedin\.com/in/[A-Za-z0-9_-]+/?',linkedin_fact)
    if not linkedin or not linkedin_fact.startswith('LinkedIn profile supplied on updated resume: '):
        raise ValueError('Confirmed LinkedIn source requires review')
    linkedin_url=linkedin.group(0)
    contacts=[];warnings=[]
    for key in ('email','phone'):
        entry=confirmed_contact(profile,answers or {},key)
        if entry:contacts.append(entry['value'])
        else:warnings.append(key+' requires user confirmation; omitted from documents')
    lines=['# '+source['name'],HEADLINE,source['location'],'LinkedIn: '+linkedin_url]
    if contacts:lines.append(' | '.join(contacts))
    lines+=['','## Professional Summary',summary,'','## Technical & Leadership Skills']
    lines.extend('- '+fact(key,'qualification') for key in SKILLS)
    lines+=['','## Professional Experience']
    for index,role in enumerate(source['roles']):
        if index==3:lines+=['','## Earlier Career']
        # Keep the original dates in the authoritative evidence ledger for
        # application forms and verification, but do not display them on the
        # general-purpose resume for jobs in the Earlier Career section.
        displayed_dates=role['dates'] if index<3 else 'Earlier Career'
        lines+=['','### '+role['employer'],role['title']+' | '+displayed_dates]
        lines.extend('- '+fact(key,'experience',role['id']) for key in ROLE_FACTS.get(role['id'],[]))
    lines+=['','## Selected Infrastructure & Operations Accomplishments']
    lines.extend('- '+fact(key,'qualification') for key in HIGHLIGHTS)
    # Exact user-selected ongoing project presentation, validated against
    # individually source-grounded career facts. Never add dates to this section.
    lines+=['','## AI DEVELOPMENT & INDEPENDENT PROJECTS — HOME LAB INFRASTRUCTURE & SELF-HOSTED SERVICES',
            '### AI Job Search & Career Automation Platform | Independent Project | Ongoing']
    project_intro=fact('F135','qualification')
    if 'AI-assisted Linux Mint application' not in project_intro or 'Ollama-hosted local language models' not in project_intro:
        raise ValueError('AI project authorship and model-hosting scope require review')
    lines.append('- '+project_intro)
    lines.append('- '+fact('F136','qualification'))
    lines+=['','### Camera Recording Backup & Archiving Tool | Linux Mint | Ongoing']
    lines.extend('- '+fact(key,'qualification') for key in ('F137','F138'))
    lines+=['','### Synology NAS, Network Storage & Backup Administration | Ongoing']
    lines.extend('- '+fact(key,'qualification') for key in ('F139','F140','F141'))
    lines+=['','### Rack-Mounted Power Protection & Infrastructure Continuity | Ongoing']
    lines.append('- '+fact('F142','qualification'))
    lines+=['','## PUBLICATIONS & ACHIEVEMENTS']
    lines.extend('- '+fact(key,'qualification') for key in ('F143','F144'))
    lines+=['','## Certifications & Professional Training']
    for key in source['credentials']:
        # The V3 resume supplies richer, individually sourced CITI records.
        if key=='F031':continue
        if 'Previously held' not in facts[key]['text']:lines.append('- '+fact(key,'credential'))
    for key,label in [
        ('F128','GCP for Clinical Trials with Investigational Drugs and Biologics (ICH Focus)'),
        ('F129','GCP Social and Behavioral Research Best Practices for Clinical Research'),
        ('F130','Group 1. Biomedical Investigators and Key Personnel'),
    ]:
        source_text=fact(key,'qualification')
        match=re.fullmatch(r'CITI (.+), issued September 2025, expires September 2028; credential (\d{8})\.',source_text)
        if not match or match.group(1) not in (label, label.replace('Group 1. ', 'Group 1 ')):
            raise ValueError('Individual CITI certification source requires review: '+key)
        lines+=['- '+label, 'CITI Program | Issued Sep 2025 | Expires Sep 2028 | Credential ID '+match.group(2)]
    former=[key for key in source['credentials'] if facts[key]['text'].startswith('Previously held')]
    if former:
        lines+=['','## Previously Held Clearance']
        lines.extend('- '+fact(key,'credential') for key in former)
    text='\n'.join(lines)+'\n'
    return text,dict(profile_sha256=sha(profile.encode()),fact_ids=list(dict.fromkeys(used)),facts={k:facts[k] for k in dict.fromkeys(used)},roles=source['roles'],summary_source_fact='F134',summary_edit='V3 exact professional summary; no experience-year count inserted',linkedin_source_fact='F117',contact_source='Email and phone from current authorized answers; LinkedIn from confirmed V3 source fact',warnings=warnings)

def write_pdf(path,markdown):
    from app.pdf_generator import _build
    from pypdf import PdfReader
    # Master resume can use three readable pages; do not force the tailored two-page fitter.
    # An explicitly confirmed email/phone line can push the master PDF onto
    # a fourth page; use a slightly tighter but still readable fallback.
    data=_build(markdown.splitlines(),10.5,13)
    reader=PdfReader(BytesIO(data))
    if len(reader.pages)>3:
        data=_build(markdown.splitlines(),10.0,12.5)
        reader=PdfReader(BytesIO(data))
    if len(reader.pages)>3:raise ValueError('Master resume exceeds three readable pages; review content/layout')
    if not all((page.extract_text() or '').strip() for page in reader.pages):raise ValueError('Master PDF text is not selectable')
    with path.open('xb') as output:output.write(data)
    path.chmod(0o600)
    return len(reader.pages)

def write_docx(path,markdown):
    def paragraph(text,style='Normal',bullet=False,keep=False):
        props='<w:pStyle w:val="'+style+'"/>'
        if keep:props+='<w:keepNext/>'
        if bullet:props+='<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>'
        return '<w:p><w:pPr>'+props+'</w:pPr><w:r><w:t xml:space="preserve">'+escape(text)+'</w:t></w:r></w:p>'
    body=[];before_section=True
    for line in markdown.splitlines():
        if not line:continue
        if line.startswith('# '):body.append(paragraph(line[2:],'Title'));continue
        if line.startswith('## '):before_section=False;body.append(paragraph(line[3:],'Heading1'));continue
        if line.startswith('### '):body.append(paragraph(line[4:],'Heading2'));continue
        if line.startswith('- '):body.append(paragraph(line[2:],bullet=True));continue
        style='Contact' if before_section else 'Normal'
        body.append(paragraph(line,style,keep=bool(re.search(r'\|\s*(?:Jan\s+)?(?:19|20)\d{2}',line))))
    ns='http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    document='<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="'+ns+'"><w:body>'+''.join(body)+'<w:sectPr><w:pgSz w:w="12240" w:h="15840"/><w:pgMar w:top="640" w:bottom="640" w:left="800" w:right="800"/></w:sectPr></w:body></w:document>'
    styles='<?xml version="1.0"?><w:styles xmlns:w="'+ns+'"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="DejaVu Sans" w:hAnsi="DejaVu Sans"/><w:sz w:val="21"/></w:rPr></w:rPrDefault><w:pPrDefault><w:pPr><w:spacing w:after="60" w:line="260" w:lineRule="exact"/></w:pPr></w:pPrDefault></w:docDefaults>'
    for id,size,color,center,keep in [('Normal',21,None,False,False),('Contact',21,None,True,False),('Title',36,'17365D',True,True),('Heading1',23,'17365D',False,True),('Heading2',21,None,False,True)]:
        styles+='<w:style w:type="paragraph" w:styleId="'+id+'"><w:name w:val="'+id+'"/><w:pPr>'+('<w:jc w:val="center"/>' if center else '')+('<w:keepNext/><w:spacing w:before="150" w:after="65"/>' if keep else '')+'</w:pPr><w:rPr><w:sz w:val="'+str(size)+'"/>'+('<w:b/>' if id in ('Title','Heading1','Heading2') else '')+('<w:color w:val="'+color+'"/>' if color else '')+'</w:rPr></w:style>'
    styles+='</w:styles>'
    numbering='<?xml version="1.0"?><w:numbering xmlns:w="'+ns+'"><w:abstractNum w:abstractNumId="0"><w:multiLevelType w:val="singleLevel"/><w:lvl w:ilvl="0"><w:start w:val="1"/><w:numFmt w:val="bullet"/><w:lvlText w:val="•"/><w:lvlJc w:val="left"/><w:pPr><w:ind w:left="220" w:hanging="180"/></w:pPr></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num></w:numbering>'
    types='<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
    for name,kind in [('document','document.main'),('styles','styles'),('numbering','numbering')]:types+='<Override PartName="/word/'+name+'.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.'+kind+'+xml"/>'
    types+='</Types>'
    relns='http://schemas.openxmlformats.org/package/2006/relationships';reltype='http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
    with ZipFile(path,'x',compression=ZIP_DEFLATED) as z:
        z.writestr('[Content_Types].xml',types);z.writestr('_rels/.rels','<Relationships xmlns="'+relns+'"><Relationship Id="rId1" Type="'+reltype+'officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr('word/document.xml',document);z.writestr('word/styles.xml',styles);z.writestr('word/numbering.xml',numbering)
        z.writestr('word/_rels/document.xml.rels','<Relationships xmlns="'+relns+'"><Relationship Id="rId1" Type="'+reltype+'styles" Target="styles.xml"/><Relationship Id="rId2" Type="'+reltype+'numbering" Target="numbering.xml"/></Relationships>')
    path.chmod(0o600)
    with ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith(('.xml','.rels')):ElementTree.fromstring(z.read(name))

def desktop_path():
    result=subprocess.run(['xdg-user-dir','DESKTOP'],capture_output=True,text=True,timeout=5,check=True)
    path=Path(result.stdout.strip()).expanduser()
    if not path.is_absolute():raise ValueError('Desktop path must be absolute')
    path=path.resolve()
    # Keep generated resumes out of other local agent projects without
    # embedding a particular workstation, username, or household member.
    other_agent_roots = [candidate.resolve() for candidate in Path.home().glob('*-AI-Job-Agent') if candidate.is_dir()]
    if path==Path.home().resolve() or path==Path('/') or any(path.is_relative_to(root) for root in other_agent_roots):
        raise ValueError('Desktop is disabled or unsafe')
    if not path.is_dir() or path.stat().st_uid!=os.getuid():raise ValueError('Configured Desktop is unavailable or not owned by this user')
    return path

def copy_desktop(files,desktop,replace_existing=False):
    copies={}
    for kind,source in files.items():
        wanted=desktop/(BASENAME+'.'+kind);target=wanted
        # Default operation protects unrelated or previously edited Desktop files.
        if target.exists() or target.is_symlink():
            if replace_existing:
                if target.is_symlink() or not target.is_file():raise ValueError('Refusing to replace a non-regular Desktop artifact')
                archived=desktop/(BASENAME+'_previous_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8]+'.'+kind)
                shutil.copy2(target,archived);archived.chmod(0o600)
                if sha(archived.read_bytes())!=sha(target.read_bytes()):raise ValueError('Desktop version backup verification failed')
                temporary=desktop/('.'+BASENAME+'_'+uuid.uuid4().hex+'.tmp')
                descriptor=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(descriptor,'wb') as out:out.write(source.read_bytes())
                os.replace(temporary,target);target.chmod(0o600)
                if sha(target.read_bytes())!=sha(source.read_bytes()):raise ValueError('Desktop replacement verification failed')
                copies[kind]=str(target);continue
            if not target.is_symlink() and target.is_file() and sha(target.read_bytes())==sha(source.read_bytes()):copies[kind]=str(target);continue
            target=desktop/(BASENAME+'_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8]+'.'+kind)
        descriptor=os.open(target,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(descriptor,'wb') as out:out.write(source.read_bytes())
        target.chmod(0o600)
        if sha(target.read_bytes())!=sha(source.read_bytes()):raise ValueError('Desktop copy verification failed')
        copies[kind]=str(target)
    return copies

def generate(*,copy_to_desktop=True,replace_desktop=False):
    with exclusive_lock('master_resume_generation.lock') as acquired:
        if not acquired:raise ValueError('Master resume generation already active')
        profile=PROFILE.read_text()
        from app.application_automation import answers as saved_answers
        markdown,provenance=render(profile,saved_answers())
        DIRECTORY.mkdir(parents=True,exist_ok=True,mode=0o700);DIRECTORY.chmod(0o700)
        token=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S_%fZ')+'_'+uuid.uuid4().hex[:8];folder=DIRECTORY/token;folder.mkdir(mode=0o700)
        md=folder/(BASENAME+'.md');md.write_text(markdown);md.chmod(0o600)
        files={kind:folder/(BASENAME+'.'+kind) for kind in ('pdf','docx')}
        pages=write_pdf(files['pdf'],markdown);write_docx(files['docx'],markdown)
        if sha(PROFILE.read_bytes())!=provenance['profile_sha256']:raise ValueError('Career profile changed during generation; regenerate from latest source')
        manifest=dict(version=token,created_at=datetime.now(timezone.utc).isoformat(),pages=pages,provenance=provenance,files={kind:dict(path=str(path.resolve()),sha256=sha(path.read_bytes())) for kind,path in files.items()},markdown=str(md.resolve()),desktop=copy_desktop(files,desktop_path(),replace_existing=replace_desktop) if copy_to_desktop else {})
        private_json(folder/'manifest.json',manifest)
        pointer=DIRECTORY/('latest_'+uuid.uuid4().hex+'.json');private_json(pointer,manifest);pointer.replace(DIRECTORY/'latest.json')
        return manifest

def latest():
    path=DIRECTORY/'latest.json'
    if not path.is_file():return None
    return json.loads(path.read_text())

def artifact(kind):
    if kind not in ('pdf','docx'):raise ValueError('Choose PDF or DOCX')
    manifest=latest()
    if not manifest:raise ValueError('Master resume has not been generated')
    entry=manifest['files'][kind];path=Path(entry['path']).resolve()
    if not path.is_relative_to(DIRECTORY.resolve()) or not path.is_file() or sha(path.read_bytes())!=entry['sha256']:raise ValueError('Master resume integrity check failed')
    return path

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--generate',action='store_true',required=True);parser.add_argument('--replace-desktop',action='store_true');args=parser.parse_args();result=generate(replace_desktop=args.replace_desktop);print(json.dumps({key:result[key] for key in ('version','pages','desktop')},indent=2))
