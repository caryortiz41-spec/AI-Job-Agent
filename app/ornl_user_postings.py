"""Ten user-supplied official ORNL job URLs, verified individually by public GET.

No automatic scores or qualifications inferred. No employer submissions.
Repeat runs are idempotent and preserve dismissed/existing records.
"""
import re
from urllib.parse import urlsplit,urlunsplit,unquote
from types import SimpleNamespace
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.application_duplicates import normalize_url
from app.job_dismissal import matching_imported_job

IDS_SLUGS=[
 ('1450536700','Senior-Systems-ArchitectEngineer'),
 ('1436143300','Section-Head%2C-Classified-Computing'),
 ('1442663200','Senior-Project-Engineer'),
 ('1423405500','Senior-HPC-Engineer-Classified-Environment'),
 ('1424820200','Senior-HPC-Storage-Engineer'),
 ('1442805200','Senior-HPC-Storage-Engineer-Classified-Environment'),
 ('1448705500','Senior-Research-Scientist%2C-Hybrid-Quantum-HPC-Systems-Architecture-%28Technical-Lead%29'),
 ('1424823300','Senior-Linux-Engineer-%28Classified-Environment%29'),
 ('1438434900','Senior-HPC-Engineer-Classified-Environment'),
 ('1440908100','Senior-Microsoft-365-Solutions-Engineer-%28Hybrid%29'),
]
ROOT='https://jobs.ornl.gov/job/Oak-Ridge-'
END='-TN-37830/'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
HOST='jobs.ornl.gov'

def posting_url(identifier,slug):
    if not re.fullmatch(r'\d{10}',identifier):
        raise ValueError('Unexpected official ORNL posting identifier')
    return ROOT+slug+END+identifier+'/'

def details(url,get=requests.get):
    parsed=urlsplit(url)
    if parsed.scheme!='https' or parsed.hostname!=HOST or parsed.username or parsed.password or parsed.query:
        raise ValueError('Official ORNL HTTPS detail required')
    response=get(url,timeout=20,headers=HEADERS)
    response.raise_for_status()
    landed=urlsplit(response.url)
    if landed.scheme!='https' or landed.hostname!=HOST:
        raise ValueError('ORNL job detail redirected off the employer website')
    expected=re.search(r'/(\d{10})/?$',parsed.path)
    actual=re.search(r'/(\d{10})/?$',landed.path)
    if not expected or not actual or expected.group(1)!=actual.group(1):
        raise ValueError('Official ORNL requisition changed')
    soup=BeautifulSoup(response.text,'html.parser')
    shell=soup.select_one('.jobDisplayShell')
    title=(soup.title.get_text(' ',strip=True).split(' Job Details',1)[0].strip()
           if soup.title else '')
    body=shell.get_text(' ',strip=True) if shell else ''
    if not (len(body)>=600 and title and 'Basic Qualifications:' in body
            and 'Oak Ridge National Laboratory' in body):
        raise ValueError('Official ORNL role or qualifications could not be verified')
    # Avoid interpreting the entire page footer as a compensation or qualification promise.
    body=body.split('If you have difficulty using the online application system')[0].strip()
    if len(body)<600:raise ValueError('Role details unexpectedly short')
    return {'title':title,'description':body[:26000],'url':url,
            'company':'Oak Ridge National Laboratory','location':'Oak Ridge, TN, USA'}

def import_postings(*,get=requests.get,session_factory=SessionLocal):
    verified=[];errors=[]
    for identifier,slug in IDS_SLUGS:
        url=posting_url(identifier,slug)
        try:verified.append(details(url,get))
        except (ValueError,requests.RequestException) as exc:
            errors.append({'requisition':identifier,'reason':type(exc).__name__})
    imported=0;existing=0
    with session_factory() as db:
        for item in verified:
            known=db.scalar(select(Job.id).where(Job.url==item['url']))
            if known or db.scalar(select(Job.id).where(Job.url.like('%/'+item['url'].rstrip('/').split('/')[-1]+'/%'))):
                existing+=1;continue
            if matching_imported_job(db,SimpleNamespace(**item)):
                existing+=1;continue
            db.add(Job(title=item['title'],company=item['company'],
                location=item['location'],url=item['url'],
                description=item['description'],
                source='ORNL official posting (user supplied)',
                status='New',category='Needs Review',match_score=None,
                salary_min=None,salary_max=None,
                application_notes='Official ORNL posting verified. Human review required for degree/equivalency, HPC specialization, citizenship/clearance, salary and relocation. No application submitted.'))
            imported+=1
        db.commit()
    result={'requested':len(IDS_SLUGS),'verified':len(verified),
            'imported':imported,'existing':existing,'errors':errors,
            'submissions_attempted':0}
    print('ORNL verified job imports:',result)
    return result

if __name__=='__main__':import_postings()
