"""NexTech Solutions verified official recruiter job discovery.

Reads individual technical requisitions from NexTech's public nationwide listings.
Does not invent salary or matching, submit applications, or require paid services.
"""
import re
from types import SimpleNamespace
from urllib.parse import urljoin,urlsplit
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.greenhouse_search import relevant_title,us_eligible
from app.job_dismissal import matching_imported_job

INDEX='https://www.nextech-solutions.com/job-search/'
HOST='www.nextech-solutions.com'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
MAX_CARDS=70


def suitable_title(title):
    if re.search(r'\b(?:intern|internship|machinist|marketing|trafficking)\b',title,re.I):return False
    return bool(relevant_title(title) or re.search(
        r'\b(?:it governance|it auditor|technical knowledge|knowledge management analyst|change enablement analyst|disaster recovery|data engineering manager|sap specialist|technology project manager)\b',title,re.I))


def extract_cards(html):
    soup=BeautifulSoup(html,'html.parser');results=[];seen=set()
    for anchor in soup.select('a[href*="/job/"]')[:MAX_CARDS]:
        url=urlsplit(urljoin(INDEX,anchor.get('href','')))
        if url.scheme!='https' or url.hostname!=HOST or not re.fullmatch(r'/job/\d+-[a-z0-9-]+/',url.path):continue
        h=anchor.select_one('h4.jobtitlemeta')
        locations=anchor.select('h4.joblocationmeta')
        if not h or len(locations)<2:continue
        title=h.get_text(' ',strip=True).split('Posted:',1)[0].strip()
        location=locations[0].get_text(' ',strip=True)
        if not suitable_title(title):continue
        # A blank location is not evidence of U.S. work authorization.
        if not us_eligible(location):continue
        full=urljoin(INDEX,url.path)
        if full in seen:continue
        seen.add(full)
        results.append(dict(title=title,location=location,company='NexTech Solutions (client undisclosed)',url=full))
    return results


def fetch_cards(get=requests.get):
    response=get(INDEX,headers=HEADERS,timeout=20);response.raise_for_status()
    if urlsplit(response.url).hostname!=HOST:raise ValueError('NexTech job index left employer domain')
    soup=BeautifulSoup(response.text,'html.parser')
    if not soup.select_one('a[href*="/job/"] h4.jobtitlemeta'):
        raise ValueError('NexTech job list unavailable or changed')
    return extract_cards(response.text)


def fetch_detail(card,get=requests.get):
    parts=urlsplit(card['url'])
    if parts.scheme!='https' or parts.hostname!=HOST or not re.fullmatch(r'/job/\d+-[a-z0-9-]+/',parts.path):
        raise ValueError('Invalid NexTech posting URL')
    response=get(card['url'],headers=HEADERS,timeout=20);response.raise_for_status()
    final=urlsplit(response.url)
    if final.scheme!='https' or final.hostname!=HOST or final.path!=parts.path:
        raise ValueError('NexTech detail redirected to another posting')
    soup=BeautifulSoup(response.text,'html.parser')
    title=soup.select_one('article.job_listing h1')
    body=soup.select_one('article.job_listing .fl-post-content')
    if not title or not body:raise ValueError('NexTech requisition title/body absent')
    norm=lambda x:re.sub(r'\s+',' ',x).strip().casefold()
    if norm(title.get_text(' ',strip=True))!=norm(card['title']):
        raise ValueError('NexTech job title mismatch')
    text=body.get_text(' ',strip=True)
    if len(text)<250:raise ValueError('NexTech job details too short')
    return text[:18000]


def import_jobs(*,get=requests.get,session_factory=SessionLocal):
    cards=fetch_cards(get);added=0;skipped=0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None:
                skipped+=1;continue
            if matching_imported_job(db,SimpleNamespace(**card)):
                skipped+=1;continue
            try:description=fetch_detail(card,get)
            except (requests.RequestException,ValueError) as exc:
                print('NexTech posting skipped: unverified detail',type(exc).__name__,flush=True)
                skipped+=1;continue
            db.add(Job(title=card['title'],company=card['company'],location=card['location'],
                       url=card['url'],description=description,source='NexTech Solutions official careers',
                       salary_min=None,salary_max=None,status='New'))
            added+=1
        db.commit()
    print(f'NexTech official careers: {len(cards)} verifiable U.S. technical listings; {added} new; {skipped} skipped. No applications.',flush=True)
    return len(cards),added

if __name__=='__main__':
    try:import_jobs()
    except (requests.RequestException,ValueError) as exc:
        print('NexTech discovery needs review:',type(exc).__name__,str(exc)[:120],flush=True)
        raise SystemExit(75 if isinstance(exc,requests.RequestException) else 1)
