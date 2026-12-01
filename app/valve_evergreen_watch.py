"""Read-only Valve / Steam evergreen recruiting watch.

Valve explicitly advertises ongoing interest in skills, not necessarily active
vacancies. Never create Job rows, match scores, application queue, or salary claims.
"""
import json
import re
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlsplit,parse_qs
import requests
from bs4 import BeautifulSoup

ROOT=Path(__file__).resolve().parents[1]
OUTPUT=ROOT/'data/employer_target_watch/valve_evergreen.json'
INDEX='https://www.valvesoftware.com/en/'
HOST='www.valvesoftware.com'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
# Only manually reviewed broad-fit Valve areas; programming-intensive fields excluded.
WATCH_IDS={'16':'Steam Database Administrator','21':'Steam Partner Technical Account Manager'}


def extract_index(html):
    soup=BeautifulSoup(html,'html.parser')
    found={}
    for a in soup.select('a[href*="job_id="]'):
        href=urlsplit(a.get('href',''))
        if href.scheme!='https' or href.hostname!=HOST or href.path!='/en/jobs':continue
        qs=parse_qs(href.query)
        ids=qs.get('job_id',[])
        if len(ids)!=1 or ids[0] not in WATCH_IDS:continue
        found[ids[0]]=dict(id=ids[0],name=WATCH_IDS[ids[0]],url=f'https://{HOST}/en/jobs?job_id={ids[0]}')
    return [found[k] for k in WATCH_IDS if k in found]


def detail(record,get=requests.get):
    url=urlsplit(record['url'])
    if url.scheme!='https' or url.hostname!=HOST or url.path!='/en/jobs' or parse_qs(url.query).get('job_id')!=[record['id']]:
        raise ValueError('Invalid Valve career detail URL')
    response=get(record['url'],headers=HEADERS,timeout=15);response.raise_for_status()
    final=urlsplit(response.url)
    if final.hostname!=HOST or final.path!='/en/jobs' or parse_qs(final.query).get('job_id')!=[record['id']]:
        raise ValueError('Valve job details redirect to different posting')
    soup=BeautifulSoup(response.text,'html.parser')
    h=soup.select_one('h1');intro=soup.select_one('.job_description_intro')
    if not h or not intro or re.sub(r'\s+',' ',h.get_text(' ',strip=True)).casefold()!=record['name'].casefold():
        raise ValueError('Valve posting missing or title mismatch')
    description=intro.get_text(' ',strip=True)
    if len(description)<200:raise ValueError('Valve job detail too short to verify')
    where=soup.select_one('.job_opening_location')
    record=dict(record)
    record['location']=where.get_text(' ',strip=True) if where else 'Location not stated'
    record['description_excerpt']=description[:900]
    record['recruiting_type']='evergreen_interest_not_verified_active_vacancy'
    record['is_confirmed_open_vacancy']=False
    record['application_status']='not_contacted_or_applied'
    return record


def run(*,get=requests.get,output=OUTPUT):
    r=get(INDEX,headers=HEADERS,timeout=15);r.raise_for_status()
    if urlsplit(r.url).hostname!=HOST:raise ValueError('Valve careers index redirect outside source domain')
    records=extract_index(r.text)
    if not records:raise ValueError('Valve watch roles missing from official careers index')
    verified=[]
    for record in records:
        try:verified.append(detail(record,get=get))
        except (requests.RequestException,ValueError) as exc:
            print('Valve watch detail not verified:',record['name'],type(exc).__name__,flush=True)
    if not verified:raise ValueError('No Valve evergreen roles verified')
    result={'checked_at':datetime.now(timezone.utc).isoformat(),
            'company':'Valve Corporation / Steam',
            'classification':'evergreen_recruiting_interest_not_confirmed_vacancies',
            'notes':'These are public Valve recruiting-interest areas, not validated live openings. Do not submit applications or import into jobs table.',
            'roles':verified}
    path=Path(output);path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp');temp.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n',encoding='utf-8');temp.replace(path)
    print(f'Valve evergreen watch: {len(verified)} official opportunities recorded; 0 active vacancies claimed; 0 applications.',flush=True)
    return result

if __name__=='__main__':
    try:run()
    except (requests.RequestException,ValueError) as exc:
        print('Valve evergreen watch needs review:',type(exc).__name__,str(exc)[:120],flush=True)
        raise SystemExit(75 if isinstance(exc,requests.RequestException) else 1)
