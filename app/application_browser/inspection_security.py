"""Bounded anonymous GET transport. Chromium never directly reaches the network."""
import http.client,ipaddress,re,socket,ssl,time
from urllib.parse import urlsplit,urljoin,parse_qsl,unquote,urlunsplit
from urllib.robotparser import RobotFileParser

USER_AGENT='JobApplicationCompatibilityInspector/2A (read-only)'
DANGEROUS=re.compile(r'submit|confirm|complete|finish|upload|register|sign.?in|log.?in|logout|reset.?password|delete|checkout',re.I)
class InspectionStopped(ValueError):
    def __init__(self,code):self.code=code;super().__init__(code)

def public_address(ip):
    address=ipaddress.ip_address(ip)
    if not address.is_global or address.is_multicast or address.is_reserved or address.is_unspecified:return False
    for nested in (getattr(address,'ipv4_mapped',None),getattr(address,'sixtofour',None)):
        if nested is not None and not public_address(str(nested)):return False
    return True

class URLPolicy:
    def __init__(self,fixture_origin=None):self.fixture_origin=fixture_origin
    def validate(self,url):
        try:
            if len(url)>4096 or any(ord(c)<33 for c in url) or '\\' in url:raise ValueError()
            p=urlsplit(url)
            if p.username is not None or p.password is not None:raise ValueError()
            fixture=self.fixture_origin and (p.scheme+'://'+p.netloc)==self.fixture_origin
            if fixture:
                if p.hostname!='127.0.0.1' or p.scheme!='http':raise ValueError()
            elif p.scheme!='https' or not p.hostname or p.port not in (None,443):raise ValueError()
            if re.search(r'register|sign.?in|log.?in|reset.?password',unquote(p.path),re.I):raise InspectionStopped('AUTHENTICATION_ENDPOINT_NOT_FOLLOWED')
            if DANGEROUS.search(unquote(p.path)):raise InspectionStopped('PROHIBITED_ENDPOINT')
            if p.fragment and (re.search(r'token|session|password|auth|secret',p.fragment,re.I) or '=' in p.fragment or '@' in p.fragment):raise InspectionStopped('AUTH_OR_PERSONAL_URL_REJECTED')
            for key,value in parse_qsl(p.query):
                if '@' in value:raise InspectionStopped('AUTH_OR_PERSONAL_URL_REJECTED')
                if re.search(r'token|session|password|auth|secret|email|phone',key,re.I):raise InspectionStopped('AUTH_OR_PERSONAL_URL_REJECTED')
                if key.lower() in ('action','operation','method') and re.search(r'submit|mutation|create|delete|update|upload|confirm',value,re.I):raise InspectionStopped('PROHIBITED_ENDPOINT')
            host=p.hostname
            addresses=socket.getaddrinfo(host,p.port or (80 if fixture else 443),type=socket.SOCK_STREAM)
            ips=list(dict.fromkeys(item[4][0] for item in addresses))
            if not ips or (not fixture and any(not public_address(ip) for ip in ips)):raise InspectionStopped('PRIVATE_OR_LOCAL_TARGET_REJECTED')
            if fixture and any(ip!='127.0.0.1' for ip in ips):raise InspectionStopped('PRIVATE_OR_LOCAL_TARGET_REJECTED')
            return p,ips
        except InspectionStopped:raise
        except socket.gaierror:raise InspectionStopped('DNS_LOOKUP_FAILED') from None
        except (ValueError,TypeError):raise InspectionStopped('UNSAFE_URL') from None

class PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self,host,ip,timeout):super().__init__(host,443,timeout=timeout,context=ssl.create_default_context());self.ip=ip
    def connect(self):
        raw=socket.create_connection((self.ip,self.port),self.timeout)
        try:self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except Exception:raw.close();raise

class SafeReader:
    def __init__(self,policy=None,deadline_seconds=25,min_interval=1.0,cancelled=lambda:False):
        self.policy=policy or URLPolicy();self.deadline=time.monotonic()+deadline_seconds;self.interval=min_interval;self.cancelled=cancelled
        self.robots={};self.last={};self.delays={};self.request_count=0;self.max_delay=min_interval
    def check(self):
        if self.cancelled():raise InspectionStopped('CANCELLED')
        if time.monotonic()>=self.deadline:raise InspectionStopped('INSPECTION_TIMEOUT')
        if self.request_count>=24:raise InspectionStopped('REQUEST_LIMIT')
    def raw_get(self,url,limit=2*1024*1024):
        self.check();p,ips=self.policy.validate(url);origin=p.scheme+'://'+p.netloc
        wait=self.last.get(origin,0)+self.delays.get(origin,self.interval)-time.monotonic()
        while wait>0:
            self.check();time.sleep(min(wait,.05));wait=self.last.get(origin,0)+self.delays.get(origin,self.interval)-time.monotonic()
        self.check();remaining=max(.1,min(4,self.deadline-time.monotonic()));connection=None
        try:
            if self.policy.fixture_origin==origin:
                connection=http.client.HTTPConnection(ips[0],p.port,timeout=remaining)
            else:connection=PinnedHTTPSConnection(p.hostname,ips[0],remaining)
            # Never forward Chromium headers: no cookies, referrers, auth or caller identity.
            connection.request('GET',urlunsplit(('','',p.path or '/',p.query,'')),headers={'Host':p.netloc,'User-Agent':USER_AGENT,'Accept':'text/html,application/javascript,text/css,application/json;q=0.8,*/*;q=0.1','Accept-Encoding':'identity','Connection':'close'})
            self.request_count+=1;self.last[origin]=time.monotonic()
            response=connection.getresponse();body=response.read(limit+1)
            if len(body)>limit:raise InspectionStopped('RESPONSE_LIMIT')
            headers={key.lower():value for key,value in response.getheaders() if key.lower() in ('content-type','content-encoding','location','content-security-policy','x-frame-options','referrer-policy','x-content-type-options')}
            return response.status,headers,body
        except InspectionStopped:raise
        except ssl.SSLError:raise InspectionStopped('TLS_VALIDATION_FAILED') from None
        except (TimeoutError,socket.timeout):raise InspectionStopped('NETWORK_TIMEOUT') from None
        except (OSError,http.client.HTTPException):raise InspectionStopped('NETWORK_UNAVAILABLE') from None
        finally:
            if connection:connection.close()
    def permission(self,url):
        p,_=self.policy.validate(url);origin=p.scheme+'://'+p.netloc
        if origin not in self.robots:
            status,headers,body=self.raw_get(origin+'/robots.txt',128*1024)
            if status in (401,403,429):raise InspectionStopped('ROBOTS_OR_ACCESS_RESTRICTED')
            if status not in (200,404,410):raise InspectionStopped('ROBOTS_PERMISSION_UNKNOWN')
            robot=RobotFileParser();robot.set_url(origin+'/robots.txt');robot.parse(body.decode('utf-8',errors='replace').splitlines() if status==200 else [])
            delay=robot.crawl_delay(USER_AGENT) or robot.crawl_delay('*') or 0
            rate=robot.request_rate(USER_AGENT) or robot.request_rate('*')
            if rate and rate.requests:delay=max(delay,rate.seconds/rate.requests)
            self.delays[origin]=max(self.interval,float(delay));self.max_delay=max(self.max_delay,self.delays[origin]);self.robots[origin]=robot
        if not self.robots[origin].can_fetch(USER_AGENT,url):raise InspectionStopped('ROBOTS_DISALLOWED')
    def get(self,url):
        self.permission(url);status,headers,body=self.raw_get(url)
        if status in (401,403,429):raise InspectionStopped('ACCESS_RESTRICTED')
        if status>=400:raise InspectionStopped('HTTP_PAGE_UNAVAILABLE')
        if 300<=status<400:
            target=urljoin(url,headers.get('location',''))
            if target==url:raise InspectionStopped('INVALID_REDIRECT')
            self.policy.validate(target) # Validate BEFORE Chromium receives the redirect.
            headers['location']=target
        return status,headers,body
