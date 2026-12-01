"""Curated relocation-incentive program discovery separate from employer jobs.

No scraping, sign-in, eligibility attestations, application POST, or
automatic relocation-incentive claims. Program amounts are marketed total
values, NOT cash awards. Read each official page before pursuing an offer.
"""
import json
from pathlib import Path
from urllib.parse import urlsplit
from datetime import date

ROOT=Path(__file__).resolve().parents[1]
CATALOG=ROOT/'data/makemymove_programs.json'

def load_catalog(path=CATALOG):
    data=json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('mode')!='curated_official_links_not_automated_scraping':
        raise ValueError('Unreviewed relocation program source')
    if not isinstance(data.get('programs'),list) or not data['programs']:
        raise ValueError('Relocation catalog must contain reviewed programs')
    ids=set();links=set()
    for item in data['programs']:
        url=urlsplit(item['url'])
        if (url.scheme!='https' or url.hostname!='www.makemymove.com'
            or url.username or url.password or url.port is not None
            or not url.path.startswith('/get-paid/') or url.query or url.fragment):
            raise ValueError('Relocation link must be an exact official program page')
        if item['type'] not in ('job_seeker','remote_worker'):
            raise ValueError('Unknown incentive program type')
        if not item.get('eligibility_note') or not item.get('name') or not item.get('location'):
            raise ValueError('Every relocation entry needs a review note and location')
        if item['id'] in ids or item['url'] in links:raise ValueError('Duplicate relocation program')
        if not isinstance(item['value_usd'],int) or item['value_usd']<0:
            raise ValueError('Program value must be a nonnegative advertised dollar amount')
        ids.add(item['id']);links.add(item['url'])
    return data

def snapshot(path=CATALOG):
    catalog=load_catalog(path)
    programs=[]
    for item in catalog['programs']:
        row=dict(item)
        # Never claim eligibility or turn an incentive into a salary estimate.
        row['eligibility_status']='Not determined — program rules require direct review'
        row['value_kind']='Advertised total package value; may include noncash perks'
        row['automatic_application_allowed']=False
        programs.append(row)
    return {'source':'MakeMyMove','source_url':catalog['source_url'],
            'catalog_reviewed_on':catalog['reviewed_on'],
            'freshness':'Curated snapshot; verify every program before taking action',
            'job_postings_imported':0,'program_applications_submitted':0,
            'programs':programs,'number_of_programs':len(programs)}
