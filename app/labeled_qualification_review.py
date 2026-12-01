"""Source-exact labeled qualification snippets; human review only.

Flattened ATS descriptions lack reliable section boundaries. Never use these
clues as approval decisions, verified scores, or automatic rejection.
"""
import re

LABEL = re.compile(
    r'\b(?:Licenses/Certifications|Education|Experience)\s+'
    r'(?:Required|Preferred)\s*:',re.I)
NEXT = re.compile(
    r'\b(?:Licenses/Certifications|Education|Experience)\s+(?:Required|Preferred)\s*:'
    r'|\b(?:Technical Skills(?: and Abilities)?|Physical Demands|Work Environment|Language Requirements)'
    r'\s*:',re.I)

def labeled_qualifications(description):
    if not isinstance(description,str):return []
    out=[]
    matches=list(LABEL.finditer(description))
    for hit in matches:
        next_hit=NEXT.search(description,hit.end())
        end=min(hit.end()+450,next_hit.start() if next_hit else len(description))
        quote=description[hit.end():end].strip(' \t\n:;,')
        if not quote:continue
        name=hit.group(0).split(':')[0]
        status='Required in posting; human verification needed' if re.search('Required',name,re.I) else 'Preferred only; not a rejection criterion'
        out.append({'label':name,'posting_quote':quote,'status':status})
    return out
