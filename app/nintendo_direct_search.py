"""Official Nintendo of America IT careers importer, bounded and read-only to employer.

Does not apply or invent salary, work authorization, or match ratings. Jobs must
have a specific Nintendo requisition, U.S. location and substantive detail.
"""
import re
from types import SimpleNamespace
from urllib.parse import urljoin,urlsplit
import requests
from bs4 import BeautifulSoup
from sqlalchemy import select
from app.database import SessionLocal
from app.models import Job
from app.job_dismissal import matching_imported_job
from app.greenhouse_search import relevant_title

INDEX='https://careers.nintendo.com/jobs/'
HOST='careers.nintendo.com'
HEADERS={'User-Agent':'PersonalJobSearchAgent/1.0'}
MAX_CARDS=200


def relevant_nintendo_role(title,department):
    if re.search(r'\b(?:intern|internship|co-op)\b',title,re.I):return False
    if relevant_title(title):return True
    if re.search(r'\b(?:application security|devops|business systems|cloud systems|platform engineer|kubernetes|configuration support)\b',title,re.I):return True
    return department.casefold() in ('information technology','systems engineering','security engineering','database administration') and bool(re.search(r'\b(?:engineer|administrator|analyst|manager|architect|specialist)\b',title,re.I))


def extract_cards(html):
    soup=BeautifulSoup(html,'html.parser');results=[];seen=set()
    for a in soup.select('a[class*="job-card_card__"][href^="/jobs/"]')[:MAX_CARDS]:
        href=urlsplit(urljoin(INDEX,a.get('href','')))
        if href.scheme!='https' or href.hostname!=HOST or not re.fullmatch(r'/jobs/\d+/',href.path) or href.query or href.fragment:continue
        h=a.select_one('h3[class*="job-card_card__title"]')
        info=a.select('[class*="job-card_card__detail"] span')
        if not h or len(info)<2:continue
        title=h.get_text(' ',strip=True);location=info[0].get_text(' ',strip=True);department=info[1].get_text(' ',strip=True)
        if not re.search(r',\s*[A-Z]{2}\b',location):continue
        if not relevant_nintendo_role(title,department):continue
        url=urljoin(INDEX,href.path)
        if url in seen:continue
        seen.add(url)
        results.append(dict(title=title,location=location,department=department,url=url,company='Nintendo of America'))
    return results


def fetch_cards(get=requests.get):
    r=get(INDEX,timeout=20,headers=HEADERS);r.raise_for_status()
    if urlsplit(r.url).hostname!=HOST:raise ValueError('Nintendo index redirect left official domain')
    soup=BeautifulSoup(r.text,'html.parser')
    if not soup.select_one('a[class*="job-card_card__"][href^="/jobs/"]'):
        raise ValueError('Nintendo careers list unavailable or changed')
    return extract_cards(r.text)


def fetch_description(card,get=requests.get):
    parts=urlsplit(card['url'])
    if parts.scheme!='https' or parts.hostname!=HOST or not re.fullmatch(r'/jobs/\d+/',parts.path):
        raise ValueError('Refusing invalid or off-domain Nintendo job')
    r=get(card['url'],timeout=20,headers=HEADERS);r.raise_for_status()
    final=urlsplit(r.url)
    if final.scheme!='https' or final.hostname!=HOST or final.path!=parts.path:raise ValueError('Nintendo detail redirected away from original requisition')
    soup=BeautifulSoup(r.text,'html.parser')
    h=soup.select_one('main h1[class*="star-heading_root"]')
    if not h:raise ValueError('Nintendo detail title missing')
    norm=lambda value:re.sub(r'\s+',' ',value).strip().casefold()
    if norm(h.get_text(' ',strip=True))!=norm(card['title']):raise ValueError('Nintendo detail title differs from listing')
    body=soup.select_one('main')
    if not body:raise ValueError('Nintendo description missing')
    description=body.get_text(' ',strip=True)
    if len(description)<500:raise ValueError('Nintendo description too short')
    return description[:18000]


def import_jobs(*,get=requests.get,session_factory=SessionLocal):
    cards=fetch_cards(get);added=0;skipped=0
    with session_factory() as db:
        for card in cards:
            if db.scalar(select(Job.id).where(Job.url==card['url'])) is not None:
                skipped+=1;continue
            if matching_imported_job(db,SimpleNamespace(**card)):
                skipped+=1;continue
            try:description=fetch_description(card,get)
            except (requests.RequestException,ValueError) as exc:
                print('Nintendo posting skipped: detail could not be verified',type(exc).__name__,flush=True)
                skipped+=1;continue
            db.add(Job(title=card['title'],company=card['company'],location=card['location'],url=card['url'],
                       description=description,source='Nintendo official careers',salary_min=None,salary_max=None,status='New'))
            added+=1
        db.commit()
    print(f'Nintendo official careers: {len(cards)} eligible U.S. tech roles; {added} new; {skipped} skipped; salary and match pending review. No submissions.',flush=True)
    return len(cards),added

if __name__=='__main__':
    try:import_jobs()
    except (requests.RequestException,ValueError) as exc:
        print('Nintendo search needs review:',type(exc).__name__,str(exc)[:120],flush=True)
        raise SystemExit(75 if isinstance(exc,requests.RequestException) else 1)
