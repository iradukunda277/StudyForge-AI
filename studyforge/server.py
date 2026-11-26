"""Single StudyForge FastAPI application."""
from __future__ import annotations

import os
import secrets
import threading
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from itsdangerous import BadSignature, URLSafeSerializer
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import chat, core, jobs, providers, websearch


app=FastAPI(title='StudyForge AI',version='4.0',docs_url='/api/docs')
app.add_middleware(TrustedHostMiddleware,allowed_hosts=os.getenv(
    'STUDYFORGE_ALLOWED_HOSTS','127.0.0.1,localhost,[::1],testserver').split(','))


class RequestBodyLimit:
    def __init__(self,application):self.application=application
    async def __call__(self,scope,receive,send):
        consumed=0
        async def limited_receive():
            nonlocal consumed
            message=await receive()
            if message['type']=='http.request':
                consumed+=len(message.get('body',b''))
                if consumed>6*1024*1024:
                    raise StarletteHTTPException(status_code=413,detail='Request exceeds the upload limit')
            return message
        await self.application(scope,limited_receive,send)


app.add_middleware(RequestBodyLimit)
STATIC=Path(__file__).resolve().parent/'static'
HTML=Path(__file__).resolve().parent/'templates'/'workspace.html'
app.mount('/assets',StaticFiles(directory=str(STATIC)),name='assets')
core.init()

secret_path=core.DATA/'.studyforge_secret'
if os.environ.get('STUDYFORGE_SECRET_KEY'):
    secret=os.environ['STUDYFORGE_SECRET_KEY']
elif secret_path.exists():
    secret=secret_path.read_text().strip()
else:
    secret=secrets.token_urlsafe(42)
    try:
        secret_path.write_text(secret);secret_path.chmod(0o600)
    except OSError:pass
signer=URLSafeSerializer(secret,salt='studyforge-guest-v1')


def uid(request:Request):return request.state.uid


def error_response(request,code,message,status):
    return JSONResponse({'error':{'code':code,'message':message},
                         'request_id':getattr(request.state,'request_id',uuid.uuid4().hex)},status_code=status)


@app.exception_handler(providers.ServiceError)
async def provider_error(request,exc):return error_response(request,exc.code,exc.message,exc.status)


@app.exception_handler(ValueError)
async def value_error(request,exc):return error_response(request,'invalid_request',str(exc),400)


@app.exception_handler(core.DocumentProcessingError)
async def document_error(request,exc):return error_response(request,'document_unreadable',str(exc),422)


@app.exception_handler(RequestValidationError)
async def validation_error(request,exc):
    return error_response(request,'validation_error','Please check required fields and input limits.',422)


@app.exception_handler(StarletteHTTPException)
async def http_error(request,exc):
    return error_response(request,'request_too_large' if exc.status_code==413 else 'http_error',str(exc.detail),exc.status_code)


_limits=defaultdict(deque)
_limit_lock=threading.Lock()


def rate_limit(user,bucket='ai',maximum=30):
    now=time.monotonic()
    with _limit_lock:
        if len(_limits)>2000:
            for key in list(_limits):
                if not _limits[key] or _limits[key][-1]<now-60:_limits.pop(key,None)
        queue=_limits[(user,bucket)]
        while queue and queue[0]<now-60:queue.popleft()
        if len(queue)>=maximum:
            raise providers.ServiceError('rate_limit','Too many requests. Please wait a minute.',429)
        queue.append(now)


@app.middleware('http')
async def security_and_session(request:Request,call_next):
    request.state.request_id=uuid.uuid4().hex
    cookie=request.cookies.get('sf_guest','')
    user_id=None
    if cookie:
        try:
            candidate=signer.loads(cookie)
            if isinstance(candidate,str) and len(candidate)==32:user_id=candidate
        except BadSignature:pass
    new_user=user_id is None
    if new_user:user_id=secrets.token_hex(16)
    request.state.uid=user_id
    if request.method not in ('GET','HEAD','OPTIONS') and request.url.path.startswith('/api/') \
       and request.headers.get('x-studyforge-request')!='1':
        return error_response(request,'same_origin_required','Missing same-origin request header',403)
    if request.method not in ('GET','HEAD','OPTIONS') and request.headers.get('origin'):
        from urllib.parse import urlsplit
        if urlsplit(request.headers['origin']).netloc!=request.url.netloc:
            return error_response(request,'origin_denied','Cross-origin requests are not allowed',403)
    length=request.headers.get('content-length','0')
    if not length.isdigit() or len(length)>12 or int(length)>6*1024*1024:
        return error_response(request,'request_too_large','Request exceeds the upload limit',413)
    core.get_user(user_id)
    try:response=await call_next(request)
    except Exception:
        response=error_response(request,'internal_error','An unexpected server error occurred. Retry using the request ID.',500)
    if new_user:
        response.set_cookie('sf_guest',signer.dumps(user_id),max_age=60*60*24*180,
                            httponly=True,samesite='lax',secure=os.getenv('STUDYFORGE_HTTPS','0')=='1',path='/')
    response.headers['X-Content-Type-Options']='nosniff'
    response.headers['X-Request-ID']=request.state.request_id
    response.headers['Content-Security-Policy']=(
        "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
        "font-src 'self'; img-src 'self' data:; connect-src 'self'; frame-src 'self'; "
        "object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
    if request.url.path.startswith('/api/v2/documents/') and request.url.path.endswith('/file'):
        # The private PDF route may be embedded only by this StudyForge origin.
        # Every other application surface remains protected by frame-ancestors none.
        response.headers['Content-Security-Policy']=(
            "default-src 'none'; frame-ancestors 'self'; object-src 'none'; base-uri 'none'")
    if request.url.path=='/api/docs':
        response.headers['Content-Security-Policy']=(
          "default-src 'self'; script-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; "
          "style-src 'self' https://cdn.jsdelivr.net 'unsafe-inline'; img-src 'self' "
          "https://fastapi.tiangolo.com data:; connect-src 'self'; object-src 'none'; "
          "frame-ancestors 'none'; base-uri 'self'")
    response.headers['Referrer-Policy']='same-origin'
    response.headers['Cache-Control']='no-store' if request.url.path.startswith('/api/') else 'private, max-age=0'
    return response


@app.get('/',include_in_schema=False)
def index():return HTMLResponse(HTML.read_text(encoding='utf-8'))


@app.get('/health')
def health():return {'status':'ok','service':'studyforge','version':'4.0','mode':'local-demo'}


@app.get('/api/bootstrap')
def bootstrap(user:str=Depends(uid)):
    return {'conversations':chat.sessions(user),'documents':core.all_docs(user),
            'ai_available':providers.configured(),'ai':providers.status(),
            'web_search':websearch.status(),
            'jobs':jobs.provider_status(),'limits':{'upload_mb':5,'documents':30},
            'privacy':'Messages and selected document excerpts reach NVIDIA only after explicit consent.'}


@app.get('/api/v2/ai/status')
def ai_status(user:str=Depends(uid)):return providers.status()


@app.post('/api/v2/ai/check')
def ai_check(user:str=Depends(uid)):
    rate_limit(user,'ai-check',5);return providers.check_connection()


class ChatStart(BaseModel):
    document_ids:list[int]=Field(default_factory=list,max_length=30)
    consent:bool=False
    title:str=Field(default='New conversation',min_length=1,max_length=70)
    behavior:Literal['chat','study']='chat'
    search_mode:Literal['off','auto','on']='auto'


class ChatMessage(BaseModel):
    text:str=Field(min_length=1,max_length=4000)
    client_request_id:str=Field(min_length=8,max_length=100,pattern=r'^[a-zA-Z0-9_-]+$')
    response_mode:Literal['auto','sources','general']='auto'
    web_search:Literal['off','auto','on']|None=None


class ChatUpdate(BaseModel):
    title:str|None=Field(default=None,min_length=1,max_length=70)
    consent:bool|None=None
    behavior:Literal['chat','study']|None=None
    search_mode:Literal['off','auto','on']|None=None


class ChatDocuments(BaseModel):
    document_ids:list[int]=Field(default_factory=list,max_length=30)


@app.get('/api/v2/chat/sessions')
def list_chat(user:str=Depends(uid)):return chat.sessions(user)


@app.post('/api/v2/chat/sessions',status_code=201)
def create_chat(payload:ChatStart,user:str=Depends(uid)):
    return chat.create(user,payload.document_ids,payload.consent,payload.title,
                       payload.behavior,payload.search_mode)


@app.get('/api/v2/chat/sessions/{sid}')
def get_chat(sid:str,user:str=Depends(uid)):return chat.view(user,sid)


@app.patch('/api/v2/chat/sessions/{sid}')
def update_chat(sid:str,payload:ChatUpdate,user:str=Depends(uid)):
    return chat.update(user,sid,payload.title,payload.consent,payload.behavior,payload.search_mode)


@app.patch('/api/v2/chat/sessions/{sid}/documents')
def attach_chat_documents(sid:str,payload:ChatDocuments,user:str=Depends(uid)):
    return chat.update_documents(user,sid,payload.document_ids)


@app.delete('/api/v2/chat/sessions/{sid}')
def delete_chat(sid:str,user:str=Depends(uid)):
    chat.remove(user,sid);return {'status':'deleted'}


@app.post('/api/v2/chat/sessions/{sid}/messages')
def chat_message(sid:str,payload:ChatMessage,user:str=Depends(uid)):
    rate_limit(user);return chat.respond(user,sid,payload.text,payload.client_request_id,
                                         payload.response_mode,payload.web_search)


@app.get('/api/v2/web-search/status')
def web_search_status(user:str=Depends(uid)):return websearch.status()


@app.get('/api/v2/documents')
def documents(user:str=Depends(uid)):return core.all_docs(user)


@app.get('/api/v2/documents/{did}')
def document_detail(did:int,user:str=Depends(uid)):return core.document_detail(user,did)


@app.get('/api/v2/documents/{did}/file')
def document_file(did:int,user:str=Depends(uid)):
    path,filename,filetype=core.document_file(user,did)
    media={'.pdf':'application/pdf','.txt':'text/plain','.md':'text/markdown','.csv':'text/csv',
           '.docx':'application/vnd.openxmlformats-officedocument.wordprocessingml.document'}.get(filetype,'application/octet-stream')
    safe=filename.replace('"','').replace('\r','').replace('\n','')
    return FileResponse(path,media_type=media,headers={'Content-Disposition':f'inline; filename="{safe}"'})


@app.post('/api/v2/documents',status_code=201)
async def upload_document(file:UploadFile=File(...),course_id:int|None=Form(None),user:str=Depends(uid)):
    raw=await file.read(core.MAX_BYTES+1)
    try:return await run_in_threadpool(core.add_document,user,course_id or core.chat_course(user),file.filename or '',raw)
    finally:await file.close()


@app.get('/api/v2/documents/{did}/status')
def document_status(did:int,user:str=Depends(uid)):
    item=core.document_detail(user,did)
    return {key:item[key] for key in ('id','status','status_message','filename','pages',
                                      'readable_pages','unreadable_pages','chunks','indexed_at')}


@app.post('/api/v2/documents/{did}/reindex')
def reindex_document(did:int,user:str=Depends(uid)):return core.reindex_document(user,did)


@app.delete('/api/v2/documents/{did}')
def delete_document(did:int,user:str=Depends(uid)):
    core.delete_document(user,did);return {'status':'deleted'}


@app.get('/api/v2/workspace/export')
def export_workspace(user:str=Depends(uid)):
    documents=core.all_docs(user)
    with core.connect() as db:
        for item in documents:
            item['pages_text']=[dict(page) for page in db.execute(
                'SELECT page,text FROM doc_pages WHERE document_id=? ORDER BY page',(item['id'],))]
    return {'documents':documents,'conversations':[chat.view(user,item['id']) for item in chat.sessions(user)],
            'job_preferences':jobs.preferences(user)}


class JobPreferences(BaseModel):
    query:str=Field(default='',max_length=150)
    skills:list[str]=Field(default_factory=list,max_length=25)
    location:str=Field(default='FR',max_length=100)
    remote:Literal['remote','any','onsite']='remote'
    employment_type:Literal['internship','part-time','any']='internship'
    weekly_hours:int=Field(default=20,ge=1,le=40)
    city:str=Field(default='',max_length=100)
    provider:Literal['auto','himalayas','adzuna']='auto'
    include_unknown_hours:bool=True
    skill_match:Literal['rank','any','all']='rank'


@app.get('/api/v2/jobs/providers')
def job_provider_status(user:str=Depends(uid)):return jobs.provider_status()


@app.get('/api/v2/jobs/preferences')
def job_preferences(user:str=Depends(uid)):return jobs.preferences(user)


@app.post('/api/v2/jobs/preferences')
def save_job_preferences(payload:JobPreferences,user:str=Depends(uid)):
    if any(not skill.strip() or len(skill)>80 for skill in payload.skills):
        raise ValueError('Use skill names up to 80 characters')
    return jobs.preferences(user,payload.model_dump())


@app.get('/api/v2/jobs/search')
def job_search(query:str='',location:str='FR',remote:Literal['remote','any','onsite']='remote',
               type:Literal['internship','part-time','any']='internship',limit:int=20,
               provider:Literal['auto','himalayas','adzuna']|None=None,city:str='',max_hours:int|None=None,
               include_unknown_hours:bool|None=None,skill_match:Literal['rank','any','all']|None=None,
               user:str=Depends(uid)):
    if len(query)>150 or len(location)>100 or len(city)>100 or not 1<=limit<=20 \
       or (max_hours is not None and not 1<=max_hours<=40):
        raise ValueError('Invalid job search limits')
    rate_limit(user,'jobs',15)
    return jobs.search(user,query,location,remote,type,limit,provider,city,max_hours,include_unknown_hours,skill_match)


class MatchInput(BaseModel):external_id:str=Field(max_length=3000)


@app.post('/api/v2/jobs/explain-match')
def explain_job(payload:MatchInput,user:str=Depends(uid)):
    job=jobs.cached_listing(payload.external_id)
    return {'match_reasons':jobs.explain(job,jobs.preferences(user)),'notice':jobs.COVERAGE}


@app.post('/api/v2/jobs/check-link')
def check_job_link(payload:MatchInput,user:str=Depends(uid)):
    rate_limit(user,'job-links',10)
    job=jobs.cached_listing(payload.external_id)
    result=jobs.verify_source_link(job)
    jobs.remember_link_check(job['external_id'],result['state'])
    return {**result,'provider':job['provider'],'checked_at':core.stamp()}
