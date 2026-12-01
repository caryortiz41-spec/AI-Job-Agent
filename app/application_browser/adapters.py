"""Conservative adapters: host AND observed form signatures, never host alone."""
from dataclasses import dataclass
from urllib.parse import urlsplit

@dataclass(frozen=True)
class Adapter:
    name:str
    supported:bool
    form_selector:str='form'

GREENHOUSE=Adapter('Greenhouse',True,'#application_form, form[data-ats="greenhouse"]')
GREENHOUSE_REACT_PREP=Adapter('Greenhouse (offline preparation only)',True,'form#application-form.application--form')
LEVER=Adapter('Lever',True,'form.application-form, form[data-ats="lever"]')
WORKDAY=Adapter('Workday',False)
ICIMS=Adapter('iCIMS',False)
STANDARD=Adapter('Standard HTML (review required)',False)

def identify(url,page,fixture=False,*,preparation_only=False):
    host=(urlsplit(url).hostname or '').lower()
    if host.endswith('.myworkdayjobs.com') or host.endswith('.myworkdaysite.com'):return WORKDAY
    if host.endswith('.icims.com'):return ICIMS
    if host in ('boards.greenhouse.io','job-boards.greenhouse.io','boards.eu.greenhouse.io'):
        if page.locator(GREENHOUSE.form_selector).count()==1:return GREENHOUSE
        if preparation_only and page.locator(GREENHOUSE_REACT_PREP.form_selector).count()==1:
            return GREENHOUSE_REACT_PREP
        return Adapter('Greenhouse layout unrecognized',False)
    if host in ('jobs.lever.co','jobs.eu.lever.co'):
        if page.locator(LEVER.form_selector).count()==1:return LEVER
        return Adapter('Lever layout unrecognized',False)
    if fixture:
        if preparation_only and page.locator(GREENHOUSE_REACT_PREP.form_selector).count()==1:
            return GREENHOUSE_REACT_PREP
        if page.locator('form[data-ats="greenhouse"]').count()==1:return GREENHOUSE
        if page.locator('form[data-ats="lever"]').count()==1:return LEVER
        if page.locator('form[data-ats="standard-fixture"]').count()==1:return Adapter('Standard HTML local fixture',True,'form[data-ats="standard-fixture"]')
    return STANDARD
