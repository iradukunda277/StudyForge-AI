"""Single StudyForge FastAPI application."""
from __future__ import annotations

import os
import uuid
import hmac
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Form, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import auth, chat, chat_streaming, core, jobs, providers, websearch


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
LANDING=HTML.parent/'landing.html'
app.mount('/assets',StaticFiles(directory=str(STATIC)),name='assets')
core.init()

def uid(request:Request):
    if not request.state.uid:
        raise providers.ServiceError('authentication_required','Sign in to continue.',401)
    return request.state.uid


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


def rate_limit(user,bucket='ai',maximum=30):
    auth.consume_rate(user,bucket,maximum)


def client_ip(request):
    # Forwarded headers are deliberately not used as a rate-limit identity.
    return request.client.host if request.client else 'unknown'


@app.middleware('http')
async def security_and_session(request:Request,call_next):
    request.state.request_id=uuid.uuid4().hex
    path=request.url.path
    token=request.cookies.get(auth.COOKIE,'')
    session=await run_in_threadpool(auth.load_session,token) if path=='/' or path.startswith('/api/') or path in ('/login','/register') else None
    request.state.session=session
    request.state.session_token=token if session else None
    request.state.uid=session['user_id'] if session else None
    public={'/api/auth/session','/api/auth/login','/api/auth/register'}
    try:
        if path.startswith('/api/') and path not in public and not request.state.uid:
            raise providers.ServiceError('authentication_required','Sign in to continue.',401)
        length=request.headers.get('content-length','0')
        if not length.isdigit() or len(length)>12 or int(length)>6*1024*1024:
            raise providers.ServiceError('request_too_large','Request exceeds the upload limit',413)
        if request.method not in ('GET','HEAD','OPTIONS') and path.startswith('/api/'):
            if request.headers.get('x-studyforge-request')!='1':
                raise providers.ServiceError('same_origin_required','Missing same-origin request header',403)
            if request.headers.get('origin'):
                from urllib.parse import urlsplit
                origin=urlsplit(request.headers['origin'])
                if (origin.scheme,origin.netloc)!=(request.url.scheme,request.url.netloc):
                    raise providers.ServiceError('origin_denied','Cross-origin requests are not allowed',403)
            if request.headers.get('sec-fetch-site')=='cross-site':
                raise providers.ServiceError('origin_denied','Cross-origin requests are not allowed',403)
            supplied=request.headers.get('x-csrf-token','')
            if not session or not hmac.compare_digest(supplied.encode(),auth.csrf_token(token).encode()):
                raise providers.ServiceError('csrf_failed','Your form expired. Refresh the page and try again.',403)
        if path.startswith('/api/') and request.state.uid:
            await run_in_threadpool(auth.consume_rate,client_ip(request),'api-ip',180)
            if path.endswith(('/messages','/messages/stream')) or path=='/api/v2/ai/check':
                await run_in_threadpool(auth.consume_rate,client_ip(request),'ai-ip',60)
        response=await call_next(request)
    except providers.ServiceError as exc:
        response=error_response(request,exc.code,exc.message,exc.status)
    except Exception:
        response=error_response(request,'internal_error','An unexpected server error occurred. Retry using the request ID.',500)
    if response.status_code==429:response.headers['Retry-After']='60'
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
    response.headers['Cache-Control']='private, max-age=0' if path.startswith('/assets/') else 'no-store'
    response.headers['Permissions-Policy']='camera=(), microphone=(), geolocation=()'
    if os.getenv('STUDYFORGE_HTTPS','0')=='1':
        response.headers['Strict-Transport-Security']='max-age=31536000'
    return response


@app.get('/',include_in_schema=False)
def index(request:Request):
    if not request.state.uid:return HTMLResponse(LANDING.read_text(encoding='utf-8'))
    return HTMLResponse(HTML.read_text(encoding='utf-8'))


@app.get('/login',include_in_schema=False)
@app.get('/register',include_in_schema=False)
def auth_page(request:Request):
    if request.state.uid:return RedirectResponse('/',status_code=303)
    return HTMLResponse((HTML.parent/'auth.html').read_text(encoding='utf-8'))


def set_session_cookie(response,token,request):
    response.set_cookie(auth.COOKIE,token,max_age=auth.SESSION_SECONDS,
                        httponly=True,samesite='strict',path='/',
                        secure=request.url.scheme=='https' or os.getenv('STUDYFORGE_HTTPS','0')=='1')
    if 'sf_guest' in request.cookies:response.delete_cookie('sf_guest',path='/')


@app.get('/api/auth/session')
def auth_session(request:Request):
    token=request.state.session_token
    if not token:
        auth.consume_rate(client_ip(request),'session-ip',60)
        token=auth.new_session()
    session=request.state.session
    response=JSONResponse({'authenticated':bool(request.state.uid),
                           'user':{'id':session['user_id'],'email':session['email']} if request.state.uid else None,
                           'csrf_token':auth.csrf_token(token)})
    if not request.state.session_token:set_session_cookie(response,token,request)
    return response


class Credentials(BaseModel):
    email:str=Field(min_length=3,max_length=254)
    password:str=Field(min_length=1,max_length=128)


def authenticate(request,payload,registration=False):
    ip=client_ip(request)
    auth.consume_rate(ip,'register-ip' if registration else 'login-ip',10 if registration else 30,3600 if registration else 900)
    email=auth.email_address(payload.email)
    auth.consume_rate(email,'register-email' if registration else 'login-email',5 if registration else 10,900)
    user=auth.register(email,payload.password) if registration else auth.login(email,payload.password)
    token=auth.new_session(user['id'],request.state.session_token)
    response=JSONResponse({'user':user,'csrf_token':auth.csrf_token(token)},status_code=201 if registration else 200)
    set_session_cookie(response,token,request)
    return response


@app.post('/api/auth/register',status_code=201)
def register_account(payload:Credentials,request:Request):return authenticate(request,payload,True)


@app.post('/api/auth/login')
def login_account(payload:Credentials,request:Request):return authenticate(request,payload)


@app.post('/api/auth/logout')
def logout_account(request:Request,user:str=Depends(uid)):
    auth.revoke(request.state.session_token)
    response=JSONResponse({'status':'signed_out'})
    response.delete_cookie(auth.COOKIE,path='/')
    return response


@app.get('/health')
def health():return {'status':'ok','service':'studyforge','version':'4.0','mode':'local-demo'}


@app.get('/api/bootstrap')
def bootstrap(request:Request,user:str=Depends(uid)):
    return {'conversations':chat.sessions(user),'documents':core.all_docs(user),
            'ai_available':providers.configured(),'ai':providers.status(),
            'web_search':websearch.status(),
            'jobs':jobs.provider_status(),'limits':{'upload_mb':5,'documents':30},
            'user':{'email':request.state.session['email']},
            'csrf_token':auth.csrf_token(request.state.session_token),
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


@app.post('/api/v2/chat/sessions/{sid}/messages/stream')
async def stream_message(sid:str,payload:ChatMessage,request:Request,user:str=Depends(uid)):
    await run_in_threadpool(rate_limit,user)
    events=await run_in_threadpool(chat_streaming.prepare,user,sid,payload.text,
        payload.client_request_id,payload.response_mode,payload.web_search,request.state.session_token)
    return StreamingResponse(events,media_type='text/event-stream',headers={
        'Cache-Control':'no-store','X-Accel-Buffering':'no'})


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
    return FileResponse(path,media_type=media,filename=filename,
                        content_disposition_type='inline' if filetype=='.pdf' else 'attachment')


@app.post('/api/v2/documents',status_code=201)
async def upload_document(file:UploadFile=File(...),course_id:int|None=Form(None),user:str=Depends(uid)):
    rate_limit(user,'upload',10)
    raw=await file.read(core.MAX_BYTES+1)
    try:return await run_in_threadpool(core.add_document,user,course_id or core.chat_course(user),file.filename or '',raw)
    finally:await file.close()


@app.get('/api/v2/documents/{did}/status')
def document_status(did:int,user:str=Depends(uid)):
    item=core.document_detail(user,did)
    return {key:item[key] for key in ('id','status','status_message','filename','pages',
                                      'readable_pages','unreadable_pages','chunks','indexed_at')}


@app.post('/api/v2/documents/{did}/reindex')
def reindex_document(did:int,user:str=Depends(uid)):
    rate_limit(user,'reindex',5);return core.reindex_document(user,did)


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
