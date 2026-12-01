"""Conservative, explicit-city overlap between saved jobs and MakeMyMove.

Geographic overlap is NOT program eligibility; no remote-only listings are
counted as a local employment offer and no incentives are applied for.
"""
import re
from sqlalchemy import text
from app.database import engine

CITIES={
 'evansville-jobs':re.compile(r'\bEvansville\s*,?\s*(?:IN|Indiana)\b',re.I),
 'indy-jobs':re.compile(r'\bIndianapolis\s*,?\s*(?:IN|Indiana)\b',re.I),
}
BLOCK_REMOTE=re.compile(r'\b(?:fully remote|remote only|work from anywhere|nationwide remote|US remote|remote in the US)\b',re.I)

def overlap(job,program):
    if program.get('type')!='job_seeker':return False
    city=CITIES.get(program.get('id'))
    if city is None:return False
    location=str(job.get('location') or '')
    if BLOCK_REMOTE.search(location):return False
    if not city.search(location):return False
    title=str(job.get('title') or '')
    if not title.strip():return False
    return True

def find(programs,target=engine,limit=10):
    with target.connect() as db:
        rows=[dict(r) for r in db.execute(text("""SELECT id,title,company,location,status,match_score,url
              FROM jobs WHERE dismissed_at IS NULL AND status IN ('New','Interested')
              ORDER BY id DESC LIMIT 4000""")).mappings()]
    results={}
    for program in programs:
        candidates=[{'id':job['id'],'title':job['title'],'company':job['company'],
              'location':job['location'],'match_score':job['match_score']}
            for job in rows if overlap(job,program)]
        results[program['id']]=candidates[:limit]
    return results
