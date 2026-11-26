"""Adzuna France search, using its published OpenAPI parameters and attribution terms.

Only supplied Adzuna redirect URLs are returned; no employer scraping/auto-apply.
"""
from __future__ import annotations
import html
import json
import os
import re
from datetime import datetime,timezone
from urllib.parse import urlsplit,parse_qs
import httpx
from . import core,providers


def configured():
    return bool(os.getenv('ADZUNA_APP_ID','').strip() and os.getenv('ADZUNA_APP_KEY','').strip())


def application_url_valid(url):
    from .jobs import safe_url
    if not safe_url(url):return False
    parsed=urlsplit(url)
    domains=('adzuna.fr','adzuna.com','adzuna.co.uk')
    return any(parsed.hostname==d or parsed.hostname.endswith('.'+d) for d in domains) and not ({'app_id','app_key'} & set(parse_qs(parsed.query)))


def normalize_date(value):
    if not isinstance(value,str):return None
    try:return datetime.fromisoformat(value.replace('Z','+00:00')).astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    except (ValueError,OverflowError):return None


def plain(value,limit=1800):
    return html.unescape(re.sub(r'<[^>]*>',' ',str(value or '')))[:limit].strip()


def weekly_hours(text):
    match=re.search(r'(?<!\d)(\d{1,2}(?:[.,]\d+)?)\s*(?:(?:-|à|to)\s*(\d{1,2}(?:[.,]\d+)?))?\s*(?:heures?|hours?|h)\s*(?:/|par|per)?\s*(?:semaine|week|hebdomadaires?)\b',text,re.I)
    if not match:return None
    hours=float((match.group(2) or match.group(1)).replace(',','.'))
    return hours if 0<hours<=80 else None


def remote_marker(text):
    if re.search(r'\b(?:sans|pas de|no)\s+(?:télétravail|teletravail|remote)|\b(?:présentiel|presentiel|sur site|on.?site)\b',text,re.I):return False
    if re.search(r'\b(?:télétravail|teletravail|remote|à distance)\b',text,re.I):return True
    return None


class AdzunaProvider:
    def search(self,query,location,remote,employment_type,limit):
        if not configured():
            raise providers.ServiceError('jobs_credentials_missing','Adzuna France requires ADZUNA_APP_ID and ADZUNA_APP_KEY in the server .env file.',503)
        params={'app_id':os.environ['ADZUNA_APP_ID'].strip(),'app_key':os.environ['ADZUNA_APP_KEY'].strip(),
                'results_per_page':min(50,max(limit,20)),'what':query,'sort_by':'date','max_days_old':30,'content-type':'application/json'}
        if location and location.casefold() not in ('fr','france'):params['where']=location
        if employment_type=='part-time':params['part_time']='1'
        if employment_type=='internship':params['what_or']='stage stagiaire internship'
        if remote=='remote':params['what_or']='télétravail teletravail remote'
        try:
            with httpx.Client(timeout=httpx.Timeout(20,connect=8),follow_redirects=False) as client:
                with client.stream('GET','https://api.adzuna.com/v1/api/jobs/fr/search/1',params=params,headers={'Accept':'application/json','User-Agent':'StudyForge/3.0'}) as response:
                    if response.status_code==429:raise providers.ServiceError('jobs_rate_limit','Adzuna is rate limited. Please retry later.',429)
                    if response.status_code in (401,403):raise providers.ServiceError('jobs_auth','Adzuna rejected the server credentials or API permissions.',503)
                    if response.status_code!=200:raise providers.ServiceError('jobs_unavailable','Adzuna France is unavailable. Please retry.',503)
                    raw=bytearray()
                    for block in response.iter_bytes():
                        raw.extend(block)
                        if len(raw)>6*1024*1024:raise ValueError()
                records=json.loads(raw)['results']
                if not isinstance(records,list):raise ValueError()
        except httpx.TimeoutException:raise providers.ServiceError('jobs_timeout','Adzuna timed out. Please retry.',504) from None
        except (httpx.HTTPError,ValueError,KeyError,TypeError):raise providers.ServiceError('jobs_response','Adzuna returned an unreadable response.',502) from None
        jobs=[];seen=set()
        for item in records[:100]:
            if not isinstance(item,dict):continue
            eid=str(item.get('id',''));link=item.get('redirect_url')
            if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}',eid) or eid in seen or not application_url_valid(link):continue
            if not isinstance(item.get('title'),str):continue
            title=plain(item['title'],250);summary=plain(item.get('description'));text=title+' '+summary
            internship=bool(re.search(r'\b(?:stage|stagiaire|internship|intern)\b',title,re.I))
            part_time=item.get('contract_time')=='part_time'
            if employment_type=='internship' and not internship:continue
            if employment_type=='part-time' and not part_time:continue
            work_remote=remote_marker(text)
            if remote=='remote' and work_remote is not True:continue
            if remote=='onsite' and work_remote is True:continue
            company=item.get('company',{});location_data=item.get('location',{})
            if not isinstance(company,dict) or not isinstance(location_data,dict):continue
            pay=None
            # Predicted salaries require separate Jobsworth attribution; do not
            # display them as employer pay, or infer missing currency/period.
            if str(item.get('salary_is_predicted','1'))=='0' and any(item.get(k) is not None for k in ('salary_min','salary_max')):
                pay={'min':item.get('salary_min'),'max':item.get('salary_max'),'currency':None,'period':'period not specified'}
            jobs.append({'provider':'Adzuna','external_id':'adzuna:'+eid,'title':title,'company':plain(company.get('display_name') or 'Company not supplied',200),
                         'location':plain(location_data.get('display_name') or 'Location not supplied',500),'remote':work_remote,
                         'type':'Part Time' if part_time else ('Internship (title keyword)' if internship else plain(item.get('contract_time') or item.get('contract_type') or 'Not supplied',100)),
                         'pay':pay,'date_posted':normalize_date(item.get('created')),'link':link,'source_url':link,'attribution_url':'https://www.adzuna.fr',
                         'fetched_at':core.stamp(),'expiry':None,'summary':summary,'weekly_hours':weekly_hours(text),'match_reasons':[],
                         'link_validation':'HTTPS Adzuna URL supplied by the API; vacancy status not independently confirmed'})
            seen.add(eid)
            if len(jobs)>=limit:break
        return jobs
