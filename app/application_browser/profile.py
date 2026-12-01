"""Source-backed field catalog; uncertain dates and sensitive assertions stay manual."""
import hashlib,re
from app.resume_source import parse_profile

CONTACT_KEYS={'email','phone','street_address','postal_code','city','state','country','linkedin','website'}
ASSERTION_KEYS={'work_authorization','sponsorship','salary_expectation','relocation'}
SENSITIVE=re.compile(r'demograph|disabil|veteran|gender|race|ethnic|criminal|background|signature|attest|certify|consent|privacy|marketing|terms|agree|social.security|birth|citizen|nationality',re.I)

def catalog(profile):
    parsed=parse_profile(profile);name=parsed['name'].title();parts=name.split()
    fields={'full_name':{'value':name,'source':'Master profile identity'},'first_name':{'value':parts[0],'source':'Master profile identity'},'last_name':{'value':' '.join(parts[1:]),'source':'Master profile identity'}}
    for index,role in enumerate(parsed['roles']):
        for key,value in [('employer',role['employer']),('title',role['title']),('dates',role['dates'])]:fields[f'employment.{index}.{key}']={'value':value,'source':'Master profile role '+role['id']}
        # Year-only ranges cannot establish calendar dates or months.
    roles={role['id']:role for role in parsed['roles']}
    for id,fact in parsed['facts'].items():
        value=fact['text'];role=roles.get(fact['scope'])
        if fact['kind']=='experience' and role:value=role['employer']+' — '+role['title']+' ('+role['dates']+'): '+value
        elif fact['kind']=='project' and fact['scope']:value=fact['scope']+': '+value
        fields['fact.'+id]={'value':value,'source':'Master profile '+id,'kind':fact['kind'],'scope':fact['scope']}

    # Contact details can be extracted only when they are actually in the profile.
    email=re.search(r'(?im)^\s*(?:email:\s*)?([A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,})\s*$',profile)
    if email:fields['email']={'value':email[1],'source':'Master profile explicit contact'}
    phone=re.search(r'(?im)^Phone:\s*([+()0-9 .-]{7,30})\s*$',profile)
    if phone and 10<=len(re.sub(r'\D','',phone[1]))<=15:fields['phone']={'value':phone[1].strip(),'source':'Master profile explicit contact'}
    linkedin=re.search(r'(?im)^LinkedIn:\s*(https://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?)\s*$',profile)
    if linkedin:fields['linkedin']={'value':linkedin[1],'source':'Master profile explicit contact'}
    return {'sha256':hashlib.sha256(profile.encode()).hexdigest(),'fields':fields}


def confirmed_contact(profile, answers, key):
    """Return a current, explicitly authorized contact value; never infer it."""
    if key not in CONTACT_KEYS:
        return None
    source=catalog(profile)
    if key in source['fields']:
        return source['fields'][key]
    row=answers.get(key) or {}
    value=(row.get('value') or '').strip()
    if not row.get('authorized') or row.get('fact_key') or row.get('profile_sha256')!=source['sha256'] or not value:
        return None
    if key=='email' and not re.fullmatch(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}",value,re.I):
        return None
    if key=='phone' and (not re.fullmatch(r'[+()0-9 .-]{7,30}',value) or not 10<=len(re.sub(r'\D','',value))<=15):
        return None
    if key=='linkedin' and not re.fullmatch(r'https://(?:www\.)?linkedin\.com/in/[A-Za-z0-9_-]+/?',value,re.I):
        return None
    return {'value':value,'source':'Current explicitly user-confirmed application answer'}


def field_key(item):
    """Prefer actual autocomplete/known ATS controls, then exact unambiguous labels."""
    autocomplete=item.get('autocomplete','').lower().split()[-1:] or ['']
    mapped={'given-name':'first_name','family-name':'last_name','name':'full_name','email':'email','tel':'phone','address-line1':'street_address','postal-code':'postal_code','address-level2':'city','address-level1':'state','country-name':'country'}
    label=item.get('label','').strip();name=item.get('name','');id=item.get('id','')
    combined=' '.join([label,name,id,item.get('question','')])
    if SENSITIVE.search(combined):return None,'Sensitive disclosure, consent or declaration requires manual review'
    if item.get('type')=='password':return None,'Authentication must be completed manually'
    # Greenhouse's international-phone widget adds a country selector and
    # search helper that can inherit tel autocomplete. Neither is a phone
    # number field: never paste personal contact data into these controls.
    if re.fullmatch(r'iti-\d+__search-input',id):
        return None,'Auxiliary telephone-country search control'
    if id=='country' and item.get('type') in ('text','select-one'):
        return 'country',''
    explicit=item.get('mapping','')
    if explicit and (re.fullmatch(r'employment\.\d+\.(employer|title|dates|start_date|end_date)',explicit) or explicit in CONTACT_KEYS|ASSERTION_KEYS|{'first_name','last_name','full_name','skills','certifications','education','experience'}):return explicit,''
    employment=re.fullmatch(r'employment\[(\d+)\]\[(company|employer|title|dates|start_date|end_date)\]',name)
    if employment:
        part='employer' if employment[2]=='company' else employment[2]
        return 'employment.'+employment[1]+'.'+part,''
    if autocomplete[0]=='tel' and item.get('type')!='tel' and not re.search(r'\b(?:phone|telephone|mobile|tel)\b',label+' '+name+' '+id,re.I):
        return None,'Telephone autocomplete on a non-phone control is ambiguous'
    if autocomplete[0] in mapped:return mapped[autocomplete[0]],''
    aliases={'first_name':'first_name','firstName':'first_name','last_name':'last_name','lastName':'last_name','email':'email','phone':'phone','name':'full_name','resume':'resume','cover_letter':'cover_letter'}
    if name in CONTACT_KEYS|ASSERTION_KEYS|{'skills','certifications','education','experience'}:return name,''
    if name=='professional_experience':return 'experience',''
    if name in aliases:return aliases[name],''
    if id in ('first_name','last_name','email','phone','resume','cover_letter'):return id,''
    # Prefer the question/fieldset legend over individual Yes/No option labels.
    label=item.get('question') or label
    normalized=re.sub(r'\s+',' ',label.lower()).strip(' *:')
    normalized=re.sub(r'\s*\(required\)\s*$','',normalized).rstrip(' *:')
    question_aliases={
        'legal first name':'first_name','legal last name':'last_name','preferred name':'full_name',
        'your full name':'full_name','your name':'full_name','e-mail address':'email','mobile phone':'phone',
        'mobile phone number':'phone','current location':'city','location (city)':'city','city of residence':'city',
        'current company':'employment.0.employer','current employer':'employment.0.employer','current job title':'employment.0.title',
        'linkedin url':'linkedin','linkedin profile url':'linkedin','personal website':'website','website url':'website',
        'resume / cv':'resume','upload resume':'resume','attach resume':'resume','upload cover letter':'cover_letter',
        'cover letter attachment':'cover_letter','desired salary':'salary_expectation','expected salary':'salary_expectation',
        'what are your salary expectations?':'salary_expectation',
        'are you legally authorized to work in the us?':'work_authorization',
        'are you legally authorized to work in the united states?':'work_authorization',
        'are you authorized to work in the united states for any employer?':'work_authorization',
        'will you now or in the future require sponsorship for employment visa status?':'sponsorship',
        'will you now or in the future require visa sponsorship?':'sponsorship',
        'do you require visa sponsorship?':'sponsorship',
    }
    if normalized in question_aliases:return question_aliases[normalized],''
    labels={'first name':'first_name','last name':'last_name','full name':'full_name','email':'email','email address':'email','phone':'phone','phone number':'phone','resume':'resume','resume/cv':'resume','cover letter':'cover_letter','linkedin profile':'linkedin','website':'website','salary expectations':'salary_expectation','skills':'skills','certifications':'certifications','education':'education','professional experience':'experience','are you willing to relocate?':'relocation','are you legally authorized to work in the united states?':'work_authorization','are you authorized to work in the united states?':'work_authorization','will you require sponsorship?':'sponsorship'}
    return labels.get(normalized),'' if normalized in labels else 'Field mapping is not established'


def resolve(key,source,answers):
    if key in source['fields']:return source['fields'][key],''
    row=answers.get(key)
    if not row:return None,'Documented value or explicit saved answer missing'
    if row.get('profile_sha256')!=source['sha256']:return None,'Career profile changed; saved mapping needs review'
    if row.get('fact_key'):
        fact=source['fields'].get(row['fact_key'])
        if not fact:return None,'Profile evidence no longer exists'
        if key=='education':return None,'Degree/school details require explicit documented education mapping; no credential-to-degree inference'
        return fact,''
    if key in CONTACT_KEYS|ASSERTION_KEYS and row.get('authorized'):
        return {'value':row['value'],'source':'Explicit user-confirmed answer'},''
    return None,'Unsupported or unverified value; review required'
