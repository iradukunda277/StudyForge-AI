"""Documented Himalayas adapter; no invented vacancies or unverified FastCapper endpoints."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Protocol
from urllib.parse import urlsplit,parse_qsl,urlencode

import httpx

from . import core, providers

COVERAGE = 'Himalayas lists remote roles. Country restrictions, work authorization, weekly hours and student eligibility must be checked in the original listing.'


def init(db):
    db.executescript('''
      CREATE TABLE IF NOT EXISTS job_preferences(user_id TEXT PRIMARY KEY, preferences TEXT NOT NULL, updated_at TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS job_cache(cache_key TEXT PRIMARY KEY, jobs TEXT NOT NULL, fetched_at TEXT NOT NULL, expires_at REAL NOT NULL);
      CREATE TABLE IF NOT EXISTS job_link_checks(external_id TEXT PRIMARY KEY,state TEXT NOT NULL,checked_at TEXT NOT NULL,expires_at REAL NOT NULL);
    ''')


def safe_url(value):
    if not isinstance(value,str):return False
    if any(ord(c)<33 or c=='\\' for c in value):return False
    try:
        u=urlsplit(value)
        return u.scheme=='https' and bool(u.hostname) and not u.username and not u.password and len(value)<=3000
    except ValueError:return False


def date_string(value):
    if value is None:return None
    try:
        return datetime.fromtimestamp(float(value),timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (ValueError,TypeError,OverflowError,OSError):return None


class JobProvider(Protocol):
    def search(self, query: str, location: str, remote: str, employment_type: str, limit: int) -> list[dict]: ...


class HimalayasProvider:
    def search(self,query,location,remote,employment_type,limit):
        if remote=='onsite':return []
        params={'q':query,'sort':'recent','page':1}
        if location:params['country']=location
        if employment_type in ('part-time','internship'):
            params['employment_type']={'part-time':'Part Time','internship':'Intern'}[employment_type]
        try:
            with httpx.Client(timeout=httpx.Timeout(20,connect=8),follow_redirects=False) as client:
                with client.stream('GET','https://himalayas.app/jobs/api/search',params=params,headers={'User-Agent':'StudyForge/3.0 (student remote job search)'}) as response:
                    if response.status_code==429:raise providers.ServiceError('jobs_rate_limit','The jobs source is rate limited. Try again shortly.',429)
                    if response.status_code!=200:raise providers.ServiceError('jobs_unavailable','The jobs source is unavailable. Please retry.',503)
                    raw=bytearray()
                    for block in response.iter_bytes():
                        raw.extend(block)
                        if len(raw)>6*1024*1024:raise ValueError('oversized feed')
                payload=json.loads(raw)
            records=payload['jobs']
            if not isinstance(records,list):raise ValueError('invalid jobs')
        except httpx.TimeoutException:
            raise providers.ServiceError('jobs_timeout','The jobs source timed out. Please retry.',504) from None
        except (httpx.HTTPError,ValueError,KeyError,TypeError):
            raise providers.ServiceError('jobs_response','The jobs source returned an unreadable response.',502) from None
        jobs=[];seen=set()
        for item in records[:100]:
            if not isinstance(item,dict):continue
            guid=item.get('guid');link=item.get('applicationLink')
            posted=date_string(item.get('pubDate'));expiry=date_string(item.get('expiryDate'))
            if not safe_url(guid) or urlsplit(guid).hostname!='himalayas.app' or not safe_url(link) or guid in seen:continue
            if expiry is None or expiry<=core.stamp():continue
            if not isinstance(item.get('title'),str) or not isinstance(item.get('companyName'),str):continue
            kind=item.get('employmentType','Unknown')
            if employment_type=='internship' and kind!='Intern':continue
            if employment_type=='part-time' and kind!='Part Time':continue
            locations=item.get('locationRestrictions',[])
            if not isinstance(locations,list):locations=[]
            summary=html.unescape(re.sub(r'<[^>]*>',' ',str(item.get('excerpt',''))))[:1400]
            salary=None
            if item.get('minSalary') is not None or item.get('maxSalary') is not None:
                salary={'min':item.get('minSalary'),'max':item.get('maxSalary'),'currency':item.get('currency'),'period':item.get('salaryPeriod')}
            from .adzuna import weekly_hours
            jobs.append({'provider':'Himalayas','external_id':guid,'title':item['title'][:250],'company':item['companyName'][:200],
                         'location':', '.join(str(x) for x in locations) if locations else 'No structured country restriction supplied; verify listing',
                         'remote':True,'type':kind,'pay':salary,'date_posted':posted,'link':link,'source_url':guid,
                         'fetched_at':core.stamp(),'expiry':expiry,'summary':summary,'weekly_hours':weekly_hours(summary),'match_reasons':[],
                         'attribution_url':'https://himalayas.app','link_validation':'HTTPS application URL supplied by Himalayas'})
            seen.add(guid)
            if len(jobs)>=limit:break
        return jobs


def provider(name=None):
    name=(name or os.getenv('STUDYFORGE_JOB_PROVIDER','auto')).lower()
    if name=='auto':name='himalayas'
    if name=='himalayas':return HimalayasProvider()
    if name=='adzuna':
        from .adzuna import AdzunaProvider
        return AdzunaProvider()
    if name=='fastcapper':raise providers.ServiceError('jobs_unverified','FastCapper is disabled: official API documentation and terms have not been verified.',503)
    raise providers.ServiceError('jobs_not_configured','No supported job provider is configured.',503)


def provider_status():
    from .adzuna import configured
    return {'providers':[{'id':'himalayas','name':'Himalayas','configured':True,'coverage':'Remote roles; country restrictions supplied by source'},
                         {'id':'adzuna','name':'Adzuna France','configured':configured(),'coverage':'French location search; ADZUNA_APP_ID and ADZUNA_APP_KEY required'}],
            'default':os.getenv('STUDYFORGE_JOB_PROVIDER','auto'),'terms_url':'https://developer.adzuna.com/docs/terms_of_service'}


def active(job):
    return not job.get('expiry') or job['expiry']>core.stamp()


def preferences(uid,values=None):
    with core.connect() as db:
        if values is not None:
            db.execute('INSERT OR REPLACE INTO job_preferences VALUES(?,?,?)',(uid,json.dumps(values),core.stamp()))
            return values
        row=db.execute('SELECT preferences FROM job_preferences WHERE user_id=?',(uid,)).fetchone()
    return json.loads(row['preferences']) if row else {'skills':[],'skill_match':'rank','location':'FR','city':'','provider':'auto','remote':'remote','employment_type':'internship','weekly_hours':20,'include_unknown_hours':True,'query':''}


def explain(job,prefs):
    searchable=(job['title']+' '+job.get('summary','')).casefold()
    matched=[skill for skill in prefs.get('skills',[]) if re.search(r'(?<!\w)'+re.escape(skill.casefold())+r'(?!\w)',searchable)]
    work='Remote role according to source metadata' if job['remote'] is True else ('Onsite marker in source text' if job['remote'] is False else 'Work mode not confirmed; check source')
    reasons=[work,f"Source employment type: {job['type']}"]
    if matched:reasons.append('Skills mentioned in listing: '+', '.join(matched))
    if job.get('weekly_hours'):reasons.append(f"Source snippet states up to {job['weekly_hours']:g} hours/week; verify schedule")
    elif prefs.get('weekly_hours'):reasons.append('Weekly hours not supplied; ask the employer')
    return reasons


def _fetch(name,query,location,remote,employment_type,limit):
    adapter=provider(name)
    if name=='adzuna':
        from .adzuna import configured
        if not configured():raise providers.ServiceError('jobs_credentials_missing','Adzuna France requires ADZUNA_APP_ID and ADZUNA_APP_KEY in the server .env file.',503)
    key=hashlib.sha256(json.dumps(['v2',name,query,location,remote,employment_type,limit]).encode()).hexdigest()
    now=time.time()
    with core.connect() as db:
        row=db.execute('SELECT * FROM job_cache WHERE cache_key=? AND expires_at>?',(key,now)).fetchone()
    cached=bool(row)
    if row:items=json.loads(row['jobs']);fetched=row['fetched_at']
    else:
        items=adapter.search(query,location,remote,employment_type,limit);fetched=core.stamp()
        with core.connect() as db:
            db.execute('DELETE FROM job_cache WHERE expires_at<?',(now,))
            db.execute('INSERT OR REPLACE INTO job_cache VALUES(?,?,?,?)',(key,json.dumps(items),fetched,now+600))
    return items,fetched,cached


def deduplicate(items):
    seen=set();result=[]
    for job in items:
        url=urlsplit(job['link'])
        # Tracking parameters do not make a second application opportunity.
        canonical=(url.hostname,url.path,tuple((k,v) for k,v in parse_qsl(url.query) if not k.startswith('utm_')))
        keys=[('id',job['provider'],job['external_id']),('url',canonical)]
        if any(key in seen for key in keys):continue
        seen.update(keys);result.append(job)
    return result


def search(uid,query,location,remote,employment_type,limit=20,source=None,city='',max_hours=None,include_unknown_hours=None,skill_match=None):
    selected=source or os.getenv('STUDYFORGE_JOB_PROVIDER','auto').lower()
    if selected=='fastcapper':provider(selected)  # retain the explicit verification error
    if selected not in ('auto','himalayas','adzuna'):raise ValueError('Unknown job provider')
    names=([('himalayas' if remote=='remote' else 'adzuna')] if remote!='any' else ['himalayas','adzuna']) if selected=='auto' else [selected]
    states=[];items=[];errors=[];timestamps=[];caches=[]
    for name in names:
        try:
            if name=='adzuna' and location.casefold() not in ('','fr','france'):
                raise providers.ServiceError('jobs_coverage','Adzuna integration currently covers France only.',400)
            rows,fetched,cached=_fetch(name,query,city or location if name=='adzuna' else location,remote,employment_type,limit)
            states.append({'provider':name,'state':'ready','count':len(rows),'cached':cached,'fetched_at':fetched})
            items.extend(rows);timestamps.append(fetched);caches.append(cached)
        except providers.ServiceError as exc:
            errors.append(exc);states.append({'provider':name,'state':'unavailable','code':exc.code,'message':exc.message})
    if not timestamps and errors:raise errors[0]
    prefs=preferences(uid)
    hours=max_hours if max_hours is not None else prefs.get('weekly_hours',20)
    unknown=include_unknown_hours if include_unknown_hours is not None else prefs.get('include_unknown_hours',True)
    with core.connect() as db:
        closed={r['external_id'] for r in db.execute("SELECT external_id FROM job_link_checks WHERE state='closed' AND expires_at>?",(time.time(),))}
    items=[j for j in deduplicate(items) if j['external_id'] not in closed and active(j) and ((j.get('weekly_hours') is None and unknown) or (j.get('weekly_hours') is not None and j['weekly_hours']<=hours))]
    items=[{**j,'match_reasons':explain(j,prefs)} for j in items]
    # Transparent skill ranking over the returned provider page, not an invented
    # eligibility or hiring probability. Unknown hours are never inferred.
    def skill_matches(job):
        text=(job['title']+' '+job.get('summary','')).casefold()
        return sum(bool(re.search(r'(?<!\w)'+re.escape(s.casefold())+r'(?!\w)',text)) for s in prefs.get('skills',[]))
    skill_filter=skill_match or prefs.get('skill_match','rank')
    if prefs.get('skills') and skill_filter in ('any','all'):
        required=1 if skill_filter=='any' else len(prefs['skills'])
        items=[j for j in items if skill_matches(j)>=required]
    items.sort(key=skill_matches,reverse=True)
    items=items[:limit]
    source_name=' + '.join('Himalayas' if n=='himalayas' else 'Adzuna France' for n in names)
    notice='No matching listings. Try another location, keyword or employment type.' if not items else 'Verify restrictions, weekly availability and vacancy status before applying.'
    if selected=='himalayas' and remote=='onsite':notice='Himalayas has no onsite listings. Select Adzuna France for French local jobs.'
    if errors:notice+=' Some sources are unavailable: '+'; '.join(e.message for e in errors)
    return {'jobs':items,'provider':source_name,'source_url':'https://himalayas.app' if names==['himalayas'] else 'https://www.adzuna.fr',
            'fetched_at':min(timestamps) if timestamps else core.stamp(),'cached':all(caches),'coverage':COVERAGE+' Adzuna covers French locations; work mode and hours may be unspecified.',
            'source_statuses':states,'notice':notice,'filters':{'weekly_hours':hours,'include_unknown_hours':unknown}}


def cached_listing(external_id):
    with core.connect() as db:
        if db.execute("SELECT 1 FROM job_link_checks WHERE external_id=? AND state='closed' AND expires_at>?",(external_id,time.time())).fetchone():
            raise ValueError('This listing is closed; search for another opportunity')
        rows=db.execute('SELECT jobs FROM job_cache WHERE expires_at>?',(time.time(),)).fetchall()
    for row in rows:
        for job in json.loads(row['jobs']):
            if job['external_id']==external_id and active(job):return job
    raise ValueError('Listing not found in fresh source results; search again')


def remember_link_check(external_id,state):
    with core.connect() as db:
        db.execute('DELETE FROM job_link_checks WHERE expires_at<?',(time.time(),))
        db.execute('INSERT OR REPLACE INTO job_link_checks VALUES(?,?,?,?)',(external_id,state,core.stamp(),time.time()+(3600 if state=='closed' else 300)))


def verify_source_link(job):
    """Check only the listing provider; never follow links to employer/application forms."""
    try:
        with httpx.Client(timeout=httpx.Timeout(12,connect=5),follow_redirects=False) as client:
            if job['provider']=='Himalayas':
                path=urlsplit(job['source_url']).path
                if not re.fullmatch(r'/companies/[a-zA-Z0-9_-]+/jobs/[a-zA-Z0-9_-]+',path):
                    return {'state':'unknown','message':'Source path cannot be independently checked.'}
                result=client.get('https://himalayas.app/jobs/api'+path)
                if result.status_code in (404,410):return {'state':'closed','message':'Himalayas reports this listing is no longer available.'}
                if result.status_code==200:
                    body=result.json()
                    record=body.get('job',{}) if isinstance(body,dict) else {}
                    if not isinstance(record,dict):record={}
                    if record.get('guid')==job['source_url'] and record.get('applicationLink')==job['link']:
                        return {'state':'available','message':'Himalayas currently reports the listing open and confirms the supplied application link. Employer page not visited.'}
            elif job['provider']=='Adzuna':
                from .adzuna import application_url_valid
                if not application_url_valid(job['link']):return {'state':'invalid','message':'Unsafe or unsupported Adzuna application URL.'}
                result=client.head(job['link'])
                if result.status_code in (404,410):return {'state':'closed','message':'Adzuna reports this source link is unavailable.'}
                if result.status_code==200 or (result.status_code in (301,302,303,307,308) and result.headers.get('location')):
                    return {'state':'reachable','message':'Adzuna source link responded. Employer destination and vacancy status are not independently verified; no redirect was followed.'}
    except (httpx.HTTPError,ValueError,TypeError):pass
    return {'state':'unknown','message':'The source link could not be independently confirmed. Retry or check the original source yourself.'}
