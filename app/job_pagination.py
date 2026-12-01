"""Owner page-size preference and bounded SQLite pagination policies."""
from urllib.parse import urlsplit,parse_qsl,urlencode
OPTIONS=(10,25,50,100,200,300,400,500,'all')
DEFAULT=100
ALL_MATCHING_LIMIT=1000


def choice(value,*,preference=False):
    if value=='all':return 'all'
    try:
        if isinstance(value,bool):raise ValueError()
        result=int(value)
        if str(result)!=str(value) or not 1<=result<=500:raise ValueError()
    except (ValueError,TypeError):raise ValueError('Choose a valid Jobs Per Page option') from None
    if preference and result not in OPTIONS:raise ValueError('Choose a listed Jobs Per Page option')
    return result


def resolve(requested,saved,total):
    selected=choice(saved if requested in ('',None) else requested)
    size=max(1,min(total,ALL_MATCHING_LIMIT)) if selected=='all' else selected
    return selected,size,selected=='all' and total>ALL_MATCHING_LIMIT


def return_url(value,selected):
    try:
        parsed=urlsplit(value)
        if parsed.scheme or parsed.netloc or parsed.path not in ('/','/jobs') or '\\' in value or any(ord(c)<32 for c in value):raise ValueError()
        params=[(k,v) for k,v in parse_qsl(parsed.query,keep_blank_values=True) if k not in ('page','page_size')]
    except ValueError:params=[]
    return '/jobs?'+urlencode(params+[('page_size',str(selected)),('page','1')])
