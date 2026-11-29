(() => {
  'use strict';
  const $=id=>document.getElementById(id),H={'X-StudyForge-Request':'1'};
  const esc=value=>String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  let data={conversations:[],documents:[]},chat=null,busy=false,answerMode='auto';
  let pendingMessage='',toastTimer,lastPreview=null,pendingDocIds=[],uploadTasks=[];
  let draftBehavior='chat',draftSearch='auto';
  let activeTurn=null,failedTurn=null,following=true,lastScrollTop=0,followFrame=0,userScrollUntil=0;
  const reducedMotion=()=>matchMedia('(prefers-reduced-motion: reduce)').matches;
  function nearBottom(){const box=$('messages');return box.scrollHeight-box.clientHeight-box.scrollTop<100;}
  function updateJump(){$('jumpLatest').classList.toggle('hidden',following||nearBottom());}
  function follow(){if(followFrame)return;followFrame=requestAnimationFrame(()=>{followFrame=0;if(following){const box=$('messages');box.scrollTop=box.scrollHeight;lastScrollTop=box.scrollTop;}updateJump();});}
  function stopForNavigation(){if(activeTurn){activeTurn.controller.abort();activeTurn=null;}busy=false;$('sendButton').disabled=false;$('stopGenerating').classList.add('hidden');}


  async function api(path,options={}){
    const headers={...H,...(options.headers||{})};
    if(options.body&&!(options.body instanceof FormData))headers['Content-Type']='application/json';
    let response;
    try{response=await fetch(path,{credentials:'same-origin',...options,headers});}
    catch{throw new Error('Cannot connect to StudyForge. Check that run.py is still running.');}
    let body;try{body=await response.json();}catch{throw new Error(`Unexpected server response (${response.status}).`);}
    if(response.status===401){sessionStorage.removeItem('sf-chat');location.replace('/login');}
    if(!response.ok){const error=new Error(body.error?.message||'Request failed.');error.code=body.error?.code;error.requestId=body.request_id;throw error;}
    return body;
  }
  function notify(message,bad=false){const node=$('toast');node.textContent=message;node.className='toast show'+(bad?' error':'');clearTimeout(toastTimer);toastTimer=setTimeout(()=>node.className='toast',4400);}
  function status(message='',bad=false){$('composerStatus').textContent=message;$('composerStatus').classList.toggle('error',bad);}
  async function act(task){try{return await task();}catch(error){console.error(error);notify(error.message||'Something went wrong.',true);status(error.message+(error.requestId?` · Request ${error.requestId}`:''),true);}}
  function requestId(){return (crypto.randomUUID?.()||`${Date.now()}-${Math.random()}`).replaceAll('-','_');}
  function documentById(id){return data.documents.find(item=>item.id===Number(id));}
  function selectedIds(){return chat?.document_ids||pendingDocIds;}

  async function bootstrap(){
    data=await api('/api/bootstrap');H['X-CSRF-Token']=data.csrf_token;$('accountEmail').textContent=data.user.email;renderRecent();renderLibrary();renderSettings();
    if(chat&&!data.conversations.some(item=>item.id===chat.id))chat=null;
    if(!chat&&data.conversations.length)await openChat(data.conversations[0].id);else drawChat();
  }
  async function refreshLists(){const fresh=await api('/api/bootstrap');data={...data,...fresh};renderRecent();renderLibrary();renderSettings();}
  function renderRecent(){const query=$('chatSearch').value.trim().toLocaleLowerCase();const rows=data.conversations.filter(item=>!query||item.title.toLocaleLowerCase().includes(query));$('recentChats').innerHTML=rows.map(item=>`<button class="recent-chat ${chat?.id===item.id?'active':''}" data-chat-id="${item.id}" role="listitem" title="${esc(item.title)}">${esc(item.title)}</button>`).join('')||'<span class="sidebar-label">No conversations yet</span>';}
  async function openChat(id){stopForNavigation();following=true;failedTurn=null;chat=await api(`/api/v2/chat/sessions/${id}`);pendingDocIds=[];draftBehavior=chat.behavior;draftSearch=chat.search_mode;sessionStorage.setItem('sf-chat',id);showView('chat');drawChat();renderRecent();}
  function newChat(){stopForNavigation();following=true;failedTurn=null;chat=null;pendingDocIds=[];uploadTasks=[];draftBehavior='chat';draftSearch='auto';answerMode='auto';sessionStorage.removeItem('sf-chat');$('messageInput').value='';status('');showView('chat');drawChat();renderRecent();resizeInput();$('messageInput').focus();closeSidebar();}
  async function ensureChat(consent=false){if(chat)return chat;chat=await api('/api/v2/chat/sessions',{method:'POST',body:JSON.stringify({title:'New conversation',consent,document_ids:pendingDocIds,behavior:draftBehavior,search_mode:draftSearch})});pendingDocIds=[];await refreshLists();return chat;}

  function drawChat(){
    $('conversationTitle').textContent=chat?.title||'New conversation';renderModeControls();renderAttachments();renderMessages();$('deleteChat').disabled=!chat;
  }
  function renderModeControls(){
    const behavior=chat?.behavior||draftBehavior,search=chat?.search_mode||draftSearch;
    document.querySelectorAll('[data-behavior]').forEach(button=>{const active=button.dataset.behavior===behavior;button.classList.toggle('active',active);button.setAttribute('aria-pressed',String(active));});
    const labels={off:'Off',auto:'Auto',on:'On'},button=$('searchToggle');button.querySelector('span').textContent=`Web: ${labels[search]}`;button.title=`Web search: ${labels[search]}`;button.setAttribute('aria-pressed',String(search==='on'));button.dataset.mode=search;
  }
  function chip(doc,statusValue='ready',removable=true){
    const statusLabel=statusValue==='processing'?'Processing':statusValue==='failed'?'Failed':'Ready';
    return `<div class="attachment-chip ${statusValue}" ${doc.id?`data-preview-doc="${doc.id}"`:''}><i class="bi bi-file-earmark-text"></i><span class="chip-main"><span class="chip-title">${esc(doc.filename||doc.name)}</span><small>${statusLabel}</small></span>${removable&&doc.id?`<button type="button" data-detach-doc="${doc.id}" aria-label="Detach ${esc(doc.filename)}"><i class="bi bi-x"></i></button>`:''}</div>`;
  }
  function renderAttachments(){
    const stored=selectedIds().map(documentById).filter(Boolean).map(doc=>chip(doc,doc.status||'ready')).join('');
    const tasks=uploadTasks.map(task=>chip(task,task.status,false)).join('');$('attachmentStrip').innerHTML=stored+tasks;
  }
  function markdown(text,sources=[]){
    const template=document.createElement('template');
    template.innerHTML=DOMPurify.sanitize(marked.parse(String(text),{gfm:true,breaks:true}),{
      USE_PROFILES:{html:true},ALLOW_DATA_ATTR:false,SANITIZE_NAMED_PROPS:true,
      FORBID_TAGS:['style','form','input','button','iframe','object','embed','textarea','img','video','audio','source'],FORBID_ATTR:['style']
    });
    const labels=new Set(sources.map(source=>source.label).filter(label=>/^S[1-9]\d*$/.test(label)));
    const walker=document.createTreeWalker(template.content,NodeFilter.SHOW_TEXT),nodes=[];
    while(walker.nextNode())if(!walker.currentNode.parentElement?.closest('pre,code,a'))nodes.push(walker.currentNode);
    for(const node of nodes){
      const pieces=node.textContent.split(/(\[S\d+\])/g);if(pieces.length===1)continue;
      const fragment=document.createDocumentFragment();
      for(const piece of pieces){const label=piece.slice(1,-1);if(labels.has(label)&&piece===`[${label}]`){
        const button=document.createElement('button');button.className='citation-button';button.type='button';button.dataset.citation=label;button.textContent=label;fragment.append(button);
      }else fragment.append(document.createTextNode(piece));}node.replaceWith(fragment);
    }
    template.content.querySelectorAll('a').forEach(link=>{link.rel='noopener noreferrer';link.target='_blank';});
    return template.innerHTML;
  }
  function enhance(root){
    root.querySelectorAll('pre code').forEach(node=>hljs.highlightElement(node));
    const walker=document.createTreeWalker(root,NodeFilter.SHOW_TEXT,{acceptNode(node){return node.parentElement.closest('code,pre,.katex')?NodeFilter.FILTER_REJECT:/\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$[^$\n]+?\$/.test(node.nodeValue)?NodeFilter.FILTER_ACCEPT:NodeFilter.FILTER_SKIP;}}),nodes=[];
    while(walker.nextNode())nodes.push(walker.currentNode);
    nodes.forEach(node=>{const pattern=/(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|\$[^$\n]+?\$)/g,parts=node.nodeValue.split(pattern);if(parts.length===1)return;const fragment=document.createDocumentFragment();parts.forEach(part=>{const math=part.match(/^(\$\$)([\s\S]+)\$\$$|^\\\[([\s\S]+)\\\]$|^\\\(([\s\S]+)\\\)$|^\$([^$\n]+)\$$/);if(!math){fragment.append(document.createTextNode(part));return;}const span=document.createElement('span');try{katex.render(math[2]||math[3]||math[4]||math[5],span,{throwOnError:false,displayMode:Boolean(math[2]||math[3]),strict:'ignore'});}catch{span.textContent=part;}fragment.append(span);});node.replaceWith(fragment);});
  }
  function sourceSummary(message){
    const sources=message.sources||[];if(!sources.length)return'';
    return `<div class="source-list" aria-label="Answer sources">${sources.map(source=>source.type==='web'?`<a href="${esc(source.url)}" target="_blank" rel="noopener noreferrer"><i class="bi bi-globe2"></i>${esc(source.label)} · ${esc(source.title)}<small>${esc(source.published_at||source.retrieved_at||'Date unavailable')}</small></a>`:`<button type="button" data-source-doc="${source.document_id}" data-source-page="${source.page}"><i class="bi bi-file-earmark-text"></i>${esc(source.label)} · ${esc(source.filename)}<small>Page ${source.page}</small></button>`).join('')}</div>`;
  }
  function renderMessages(){
    const cached=new Map([...$('messages').querySelectorAll('.message[data-message-id]')].map(node=>[node.dataset.messageId,node]));
    const previousTop=$('messages').scrollTop;const messages=chat?.messages||[];$('emptyChat').classList.toggle('hidden',messages.length>0);[...$('messages').querySelectorAll('.message,.typing')].forEach(node=>node.remove());let lastUser='';
    for(const message of messages){
      if(message.role==='user')lastUser=message.content;
      const signature=JSON.stringify([message.role,message.content,message.sources,message.attachments]);
      const existing=message.id&&cached.get(String(message.id));if(existing&&existing._signature===signature){$('messages').append(existing);continue;}
      const node=document.createElement('article');node._signature=signature;node.className=`message ${message.role}`;node.dataset.messageId=message.id;
      if(message.role==='user'){
        const attached=(message.attachments||[]).map(item=>`<button class="turn-attachment" type="button" data-source-doc="${item.id}" data-source-page="1"><i class="bi bi-paperclip"></i>${esc(item.filename)} <small>${esc(item.status||'ready')}</small></button>`).join('');
        node.innerHTML=`<div class="message-body">${attached?`<div class="turn-attachments">${attached}</div>`:''}<div>${esc(message.content)}</div></div>`;
      }else node.innerHTML=`<img class="message-avatar" src="/assets/favicon.svg" alt="StudyForge"><div class="message-content"><div class="markdown">${markdown(message.content,message.sources)}</div>${sourceSummary(message)}<div class="message-actions"><button type="button" data-copy-message><i class="bi bi-copy"></i> Copy</button>${lastUser?`<button type="button" data-retry-message="${esc(lastUser)}"><i class="bi bi-arrow-clockwise"></i> Retry</button>`:''}</div></div>`;
      $('messages').append(node);if(message.role==='assistant')enhance(node);
    }
    if(!following){$('messages').scrollTop=previousTop;lastScrollTop=$('messages').scrollTop;}
    follow();
  }
  function draftNode(){
    const node=document.createElement('article');node.className='message assistant stream-draft';
    node.innerHTML='<img class="message-avatar" src="/assets/favicon.svg" alt=""><div class="message-content"><div class="generation-label"><span class="activity-dot" aria-hidden="true"></span><span>Generating · draft not yet saved</span></div><div class="markdown"></div></div>';
    $('messages').append(node);follow();return node;
  }
  async function ask(text,retry=null){
    if(busy||!text.trim())return;
    busy=true;$('sendButton').disabled=true;status('Preparing your response…');
    let turn;
    try{
      await ensureChat(true);
      turn=retry||{sid:chat.id,text,key:requestId(),mode:answerMode,search:draftSearch};
      turn.controller=new AbortController();activeTurn=turn;failedTurn=null;
      $('retryGeneration').classList.add('hidden');$('stopGenerating').classList.remove('hidden');
      chat.messages.push({role:'user',content:text,sources:[],attachments:selectedIds().map(documentById).filter(Boolean)});drawChat();
      const node=draftNode(),body=node.querySelector('.markdown');let draft='',frame=0,lastPaint=0,paintTimer=0;
      const current=()=>activeTurn===turn&&chat?.id===turn.sid;
      const paint=()=>{frame=0;if(!current())return;body.innerHTML=markdown(draft);enhance(body);lastPaint=performance.now();follow();};
      const schedule=()=>{if(frame||paintTimer)return;const delay=Math.max(0,80-(performance.now()-lastPaint));paintTimer=setTimeout(()=>{paintTimer=0;frame=requestAnimationFrame(paint);},delay);};
      status('StudyForge is generating…');$('messageInput').value='';resizeInput();
      try{
        const response=await fetch(`/api/v2/chat/sessions/${turn.sid}/messages/stream`,{method:'POST',credentials:'same-origin',headers:{...H,'Content-Type':'application/json'},signal:turn.controller.signal,body:JSON.stringify({text:turn.text,client_request_id:turn.key,response_mode:turn.mode,web_search:turn.search})});
        if(!response.ok){const error=await response.json();if(response.status===401)location.replace('/login');throw new Error(error.error?.message||'Could not start the response.');}
        await StudyForgeStream.read(response,(kind,value)=>{
          if(!current())return;
          if(kind==='delta'){draft+=value.text;schedule();}
          else if(kind==='reset'){draft='';body.replaceChildren();status(value.message);}
          else if(kind==='status')status(value.message);
          else if(kind==='error')throw new Error(value.message);
          else if(kind==='complete')draft=value.message;
        });
        if(current()){
          chat=await api(`/api/v2/chat/sessions/${turn.sid}`);draftSearch=chat.search_mode;drawChat();status('Response saved.');await refreshLists();
        }
      }finally{clearTimeout(paintTimer);cancelAnimationFrame(frame);}
    }catch(error){
      if(turn&&activeTurn===turn&&chat?.id===turn.sid){
        // A disconnect can race the final commit. Reconcile with authoritative history.
        chat=await api(`/api/v2/chat/sessions/${turn.sid}`).catch(()=>chat);drawChat();
        failedTurn=turn;$('retryGeneration').classList.remove('hidden');
        status(error.name==='AbortError'?'Generation stopped. Retry checks for a saved answer before generating again.':error.message,true);
      }else if(!turn)status(error.message,true);
    }finally{
      if(!turn||activeTurn===turn){activeTurn=null;busy=false;$('sendButton').disabled=false;if(document.activeElement===$('stopGenerating'))$('messageInput').focus();$('stopGenerating').classList.add('hidden');}
    }
  }
  async function send(text){text=text.trim();if(!text||busy)return;if(!chat||!chat.consent){pendingMessage=text;$('consentDialog').showModal();return;}await ask(text);}
  async function consentAndSend(){const text=pendingMessage;pendingMessage='';if(!text)return;if(!chat)await ensureChat(true);else if(!chat.consent)chat=await api(`/api/v2/chat/sessions/${chat.id}`,{method:'PATCH',body:JSON.stringify({consent:true})});await ask(text);}
  async function updateDocuments(ids){
    if(busy){notify('Stop generation before changing attachments.');return;}
    ids=[...new Set(ids.map(Number))];
    if(chat)chat=await api(`/api/v2/chat/sessions/${chat.id}/documents`,{method:'PATCH',body:JSON.stringify({document_ids:ids})});else pendingDocIds=ids;
    drawChat();status('Attachments saved.');
  }
  async function upload(file,attachToChat=true){
    if(!file)return;const task={name:file.name,status:'processing'};uploadTasks.push(task);renderAttachments();status(`Uploading and indexing ${file.name}…`);
    if(!attachToChat&&$('libraryStatus')){$('libraryStatus').textContent=`Uploading and indexing ${file.name}…`;$('libraryStatus').classList.remove('error');}
    const form=new FormData();form.append('file',file);
    try{const uploaded=await api('/api/v2/documents',{method:'POST',body:form});task.status='ready';await refreshLists();if(attachToChat)await updateDocuments([...selectedIds(),uploaded.id]);const message=uploaded.reused?'Existing Library copy reused.':uploaded.status_message||'Document indexed and added to Library.';notify(message);if(!attachToChat&&$('libraryStatus'))$('libraryStatus').textContent=message;uploadTasks=uploadTasks.filter(item=>item!==task);renderAttachments();}
    catch(error){task.status='failed';renderAttachments();if(!attachToChat&&$('libraryStatus')){$('libraryStatus').textContent=error.message||'The document could not be uploaded.';$('libraryStatus').classList.add('error');}throw error;}
  }

  function renderPicker(){const query=$('libraryPickerSearch').value.trim().toLocaleLowerCase(),selected=new Set(selectedIds());$('libraryPickerList').innerHTML=data.documents.filter(doc=>!query||doc.filename.toLocaleLowerCase().includes(query)).map(doc=>`<label class="picker-row"><input type="checkbox" value="${doc.id}" ${selected.has(doc.id)?'checked':''}><span><strong>${esc(doc.filename)}</strong><small>${doc.pages} page${doc.pages===1?'':'s'} · ${esc(doc.status||'ready')}</small></span></label>`).join('')||'<div class="empty-list">No matching documents.</div>';}
  function renderLibrary(){if(!$('documentList'))return;const query=$('librarySearch').value.trim().toLocaleLowerCase(),rows=data.documents.filter(doc=>!query||doc.filename.toLocaleLowerCase().includes(query));$('documentList').innerHTML=rows.map(doc=>`<article class="document-row"><div class="document-icon"><i class="bi bi-file-earmark-text"></i></div><div><div class="document-name">${esc(doc.filename)}</div><div class="document-meta"><span class="status-pill ${esc(doc.status)}">${esc(doc.status)}</span> · ${doc.pages} pages · ${doc.readable_pages} readable · ${doc.chunks} chunks · ${doc.char_count.toLocaleString()} characters${doc.status_message?`<br><span class="warning">${esc(doc.status_message)}</span>`:''}</div></div><div class="document-actions"><button type="button" data-library-preview="${doc.id}" aria-label="Preview"><i class="bi bi-eye"></i></button><button type="button" data-library-attach="${doc.id}" aria-label="Attach to chat"><i class="bi bi-paperclip"></i></button><button class="delete" type="button" data-library-delete="${doc.id}" aria-label="Delete"><i class="bi bi-trash3"></i></button></div></article>`).join('')||'<div class="empty-list">Your Library is empty. Upload a PDF, DOCX, Markdown, or text file.</div>';}
  async function previewDocument(id,page=1){const doc=documentById(id);if(!doc)return;lastPreview={id,page};$('previewPanel').classList.remove('hidden');$('previewTitle').textContent=doc.filename;$('previewPage').textContent=`Page ${page} of ${doc.pages}`;if(doc.filetype==='.pdf')$('previewContent').innerHTML=`<iframe title="${esc(doc.filename)}" src="/api/v2/documents/${doc.id}/file#page=${Number(page)}&view=FitH"></iframe>`;else{const detail=await api(`/api/v2/documents/${doc.id}`),selected=detail.page_preview.find(item=>item.page===Number(page))||detail.page_preview[0];$('previewContent').innerHTML=`<div class="preview-text">${esc(selected?.text||'No preview text is available.')}</div>`;}}
  function closePreview(){$('previewPanel').classList.add('hidden');}

  function showView(name){document.querySelectorAll('.view').forEach(node=>node.classList.toggle('active',node.id===`${name}View`));document.querySelectorAll('[data-view]').forEach(button=>button.classList.toggle('active',button.dataset.view===name));if(name!=='chat')closePreview();if(name==='library')renderLibrary();if(name==='jobs')loadJobs();if(name==='settings')renderSettings();closeSidebar();}
  function closeSidebar(){$('sidebar').classList.remove('open');$('mobileMenu').setAttribute('aria-expanded','false');}
  async function setBehavior(value){draftBehavior=value;if(chat)chat=await api(`/api/v2/chat/sessions/${chat.id}`,{method:'PATCH',body:JSON.stringify({behavior:value})});renderModeControls();}
  async function cycleSearch(){const current=chat?.search_mode||draftSearch,next={auto:'on',on:'off',off:'auto'}[current];draftSearch=next;if(chat)chat=await api(`/api/v2/chat/sessions/${chat.id}`,{method:'PATCH',body:JSON.stringify({search_mode:next})});renderModeControls();status(next==='on'?'Live web search will run for the next question.':next==='off'?'Web search is off.':'Web search will run for current-information questions.');}

  function currentTheme(){return document.documentElement.dataset.theme||'dark';}
  function setTheme(value){document.documentElement.dataset.theme=value;document.documentElement.style.colorScheme=value;localStorage.setItem('studyforge-theme',value);document.querySelector('meta[name="theme-color"]').content=value==='dark'?'#101827':'#F5F7FC';renderThemeButtons();}
  function toggleTheme(){setTheme(currentTheme()==='dark'?'light':'dark');}
  function renderThemeButtons(){const dark=currentTheme()==='dark';$('themeToggle').querySelector('i').className=`bi ${dark?'bi-sun':'bi-moon-stars'}`;$('themeToggle').querySelector('span').textContent=dark?'Light theme':'Dark theme';$('settingsThemeToggle').textContent=dark?'Use light theme':'Use dark theme';}

  async function loadJobs(){if($('jobQuery').dataset.loaded)return;const prefs=await api('/api/v2/jobs/preferences');$('jobQuery').value=prefs.query||'';$('jobSkills').value=(prefs.skills||[]).join(', ');$('jobLocation').value=prefs.location||'FR';$('jobRemote').value=prefs.remote||'remote';$('jobType').value=prefs.employment_type||'internship';$('jobQuery').dataset.loaded='1';}
  async function searchJobs(event){event.preventDefault();$('jobStatus').textContent='Searching the live jobs source…';$('jobResults').innerHTML='';const prefs={query:$('jobQuery').value.trim(),skills:$('jobSkills').value.split(',').map(value=>value.trim()).filter(Boolean),location:$('jobLocation').value.trim(),remote:$('jobRemote').value,employment_type:$('jobType').value,weekly_hours:20,city:'',provider:'himalayas',include_unknown_hours:true,skill_match:'rank'};await api('/api/v2/jobs/preferences',{method:'POST',body:JSON.stringify(prefs)});const query=new URLSearchParams({query:prefs.query,location:prefs.location,remote:prefs.remote,type:prefs.employment_type,provider:'himalayas',limit:'20',max_hours:'20',include_unknown_hours:'true',skill_match:'rank'}),result=await api('/api/v2/jobs/search?'+query);$('jobStatus').textContent=`${result.jobs.length} sourced listings · ${result.notice}`;$('jobResults').innerHTML=result.jobs.map(job=>`<article class="job-card"><h2>${esc(job.title)}</h2><strong>${esc(job.company)}</strong><p>${esc(job.location)}</p><p>${esc(job.summary)}</p><ul>${job.match_reasons.map(reason=>`<li>${esc(reason)}</li>`).join('')}</ul><div class="job-links"><a href="${esc(job.link)}" target="_blank" rel="noopener noreferrer">View listing <i class="bi bi-box-arrow-up-right"></i></a><a href="${esc(job.source_url)}" target="_blank" rel="noopener noreferrer">Source: ${esc(job.provider)}</a></div></article>`).join('')||'<div class="empty-list">No matching listings. Try broader terms.</div>';}
  function renderSettings(){const ai=data.ai||{},web=data.web_search||{};$('aiStatus').textContent=ai.chat?`${ai.chat.provider} · ${ai.chat.model} · ${ai.chat.configured?'Configured':'Not configured'}`:'AI status unavailable.';$('webSearchStatus').textContent=web.configured?`${web.provider} · ${web.mode} · Configured`:'Not configured. Live search stays disabled and errors are explicit.';renderThemeButtons();}
  async function exportWorkspace(){const payload=await api('/api/v2/workspace/export'),url=URL.createObjectURL(new Blob([JSON.stringify(payload,null,2)],{type:'application/json'})),link=document.createElement('a');link.href=url;link.download='studyforge-private-export.json';link.click();URL.revokeObjectURL(url);}
  async function renameConversation(){if(!chat)return;const name=prompt('Conversation title',chat.title);if(!name||name.trim()===chat.title)return;chat=await api(`/api/v2/chat/sessions/${chat.id}`,{method:'PATCH',body:JSON.stringify({title:name.trim()})});await refreshLists();drawChat();}
  function resizeInput(){const input=$('messageInput');input.style.height='auto';input.style.height=Math.min(180,input.scrollHeight)+'px';}

  function bind(){
    $('stopGenerating').addEventListener('click',()=>activeTurn?.controller.abort());
    $('retryGeneration').addEventListener('click',()=>{if(failedTurn&&chat?.id===failedTurn.sid)act(()=>ask(failedTurn.text,failedTurn));});
    $('jumpLatest').addEventListener('click',()=>{following=true;$('messages').scrollTo({top:$('messages').scrollHeight,behavior:reducedMotion()?'auto':'smooth'});$('jumpLatest').classList.add('hidden');});
    $('messages').addEventListener('scroll',()=>{const top=$('messages').scrollTop;if(top<lastScrollTop-2&&performance.now()<userScrollUntil)following=false;else if(nearBottom())following=true;lastScrollTop=top;updateJump();},{passive:true});
    $('messages').addEventListener('wheel',event=>{userScrollUntil=performance.now()+800;if(event.deltaY<0)following=false;},{passive:true});
    let touchY=0;$('messages').addEventListener('touchstart',event=>{touchY=event.touches[0].clientY;},{passive:true});
    $('messages').addEventListener('touchmove',event=>{userScrollUntil=performance.now()+800;if(event.touches[0].clientY>touchY+2)following=false;touchY=event.touches[0].clientY;},{passive:true});
    $('messages').addEventListener('pointerdown',()=>{userScrollUntil=performance.now()+800;},{passive:true});
    $('messages').addEventListener('pointermove',event=>{if(event.buttons)userScrollUntil=performance.now()+800;},{passive:true});
    $('messages').addEventListener('keydown',event=>{if(['ArrowUp','PageUp','Home','ArrowDown','PageDown','End',' '].includes(event.key))userScrollUntil=performance.now()+800;});
    new ResizeObserver(follow).observe($('messages'));

    $('logout').addEventListener('click',()=>act(async()=>{await api('/api/auth/logout',{method:'POST'});sessionStorage.removeItem('sf-chat');document.body.replaceChildren();location.replace('/login');}));
    $('newChat').addEventListener('click',newChat);$('chatSearch').addEventListener('input',renderRecent);$('recentChats').addEventListener('click',e=>{const button=e.target.closest('[data-chat-id]');if(button)act(()=>openChat(button.dataset.chatId));});
    document.querySelectorAll('[data-view]').forEach(button=>button.addEventListener('click',()=>showView(button.dataset.view)));
    $('chatForm').addEventListener('submit',e=>{e.preventDefault();act(()=>send($('messageInput').value));});$('messageInput').addEventListener('input',resizeInput);$('messageInput').addEventListener('keydown',e=>{if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();$('chatForm').requestSubmit();}});
    $('emptyChat').addEventListener('click',e=>{const starter=e.target.closest('[data-starter]');if(!starter)return;$('messageInput').value=starter.dataset.starter;resizeInput();$('messageInput').focus();});
    $('consentForm').addEventListener('submit',e=>{if(e.submitter?.value==='confirm')act(consentAndSend);else pendingMessage='';});
    $('attachButton').addEventListener('click',()=>{const menu=$('attachmentMenu'),hidden=menu.classList.toggle('hidden');$('attachButton').setAttribute('aria-expanded',String(!hidden));});$('chatUpload').addEventListener('change',e=>act(()=>upload(e.target.files[0],true)).finally(()=>{e.target.value='';$('attachmentMenu').classList.add('hidden');}));$('libraryUpload').addEventListener('change',e=>act(()=>upload(e.target.files[0],false)).finally(()=>e.target.value=''));
    $('chooseLibrary').addEventListener('click',()=>{renderPicker();$('libraryDialog').showModal();$('attachmentMenu').classList.add('hidden');});$('libraryPickerSearch').addEventListener('input',renderPicker);$('libraryPickerForm').addEventListener('submit',e=>{if(e.submitter?.value==='attach')act(()=>updateDocuments([...$('libraryPickerList').querySelectorAll('input:checked')].map(input=>input.value)));});
    $('groundingMode').addEventListener('click',()=>{answerMode={auto:'sources',sources:'general',general:'auto'}[answerMode];$('groundingMode').innerHTML=`<i class="bi bi-database-check"></i> Answer mode: ${answerMode[0].toUpperCase()+answerMode.slice(1)}`;});$('searchToggle').addEventListener('click',()=>act(cycleSearch));$('modeSwitch').addEventListener('click',e=>{const button=e.target.closest('[data-behavior]');if(button)act(()=>setBehavior(button.dataset.behavior));});
    $('attachmentStrip').addEventListener('click',e=>{const detach=e.target.closest('[data-detach-doc]');if(detach){e.stopPropagation();act(()=>updateDocuments(selectedIds().filter(id=>id!==Number(detach.dataset.detachDoc))));return;}const item=e.target.closest('[data-preview-doc]');if(item)act(()=>previewDocument(item.dataset.previewDoc));});
    $('messages').addEventListener('click',e=>{const source=e.target.closest('[data-source-doc]');if(source){act(()=>previewDocument(source.dataset.sourceDoc,source.dataset.sourcePage));return;}const cite=e.target.closest('[data-citation]');if(cite){const article=cite.closest('.message'),message=(chat?.messages||[]).find(item=>String(item.id)===article?.dataset.messageId),found=(message?.sources||[]).find(item=>item.label===cite.dataset.citation);if(found?.type==='web')window.open(found.url,'_blank','noopener,noreferrer');else if(found)act(()=>previewDocument(found.document_id,found.page));return;}const copy=e.target.closest('[data-copy-message]');if(copy){navigator.clipboard.writeText(copy.closest('.message').querySelector('.markdown').innerText).then(()=>notify('Response copied.'));return;}const retry=e.target.closest('[data-retry-message]');if(retry)act(()=>send(retry.dataset.retryMessage));});
    $('conversationMenu').addEventListener('click',()=> $('conversationMenuPanel').classList.toggle('hidden'));$('renameChat').addEventListener('click',()=>act(renameConversation));$('conversationTitle').addEventListener('click',()=>act(renameConversation));$('deleteChat').addEventListener('click',()=>act(async()=>{if(!chat||!confirm('Delete this conversation? Attached Library documents will be kept.'))return;await api(`/api/v2/chat/sessions/${chat.id}`,{method:'DELETE'});chat=null;await refreshLists();newChat();}));
    $('togglePreview').addEventListener('click',()=>{if(!$('previewPanel').classList.contains('hidden'))closePreview();else if(lastPreview)act(()=>previewDocument(lastPreview.id,lastPreview.page));else if(selectedIds().length)act(()=>previewDocument(selectedIds()[0]));else notify('Attach or open a document to preview it.');});$('closePreview').addEventListener('click',closePreview);
    $('librarySearch').addEventListener('input',renderLibrary);$('documentList').addEventListener('click',e=>{const preview=e.target.closest('[data-library-preview]');if(preview){showView('chat');act(()=>previewDocument(preview.dataset.libraryPreview));return;}const attach=e.target.closest('[data-library-attach]');if(attach){showView('chat');act(()=>updateDocuments([...selectedIds(),Number(attach.dataset.libraryAttach)]));return;}const remove=e.target.closest('[data-library-delete]');if(remove)act(async()=>{const doc=documentById(remove.dataset.libraryDelete);if(!confirm(`Delete ${doc.filename} from Library? It will be detached from every chat and its indexed text will be removed.`))return;await api(`/api/v2/documents/${doc.id}`,{method:'DELETE'});if(chat)chat=await api(`/api/v2/chat/sessions/${chat.id}`);pendingDocIds=pendingDocIds.filter(id=>id!==doc.id);await refreshLists();drawChat();notify('Document deleted from Library.');});});
    $('jobsForm').addEventListener('submit',e=>act(()=>searchJobs(e)));$('checkAI').addEventListener('click',()=>act(async()=>{data.ai=await api('/api/v2/ai/check',{method:'POST'});renderSettings();notify('AI connection check completed.');}));$('exportWorkspace').addEventListener('click',()=>act(exportWorkspace));
    $('themeToggle').addEventListener('click',toggleTheme);$('settingsThemeToggle').addEventListener('click',toggleTheme);$('mobileMenu').addEventListener('click',()=>{const open=$('sidebar').classList.toggle('open');$('mobileMenu').setAttribute('aria-expanded',String(open));});$('sidebarClose').addEventListener('click',closeSidebar);document.addEventListener('click',e=>{if(!e.target.closest('#conversationMenu,#conversationMenuPanel'))$('conversationMenuPanel').classList.add('hidden');});
  }

  window.addEventListener('pageshow',event=>{if(event.persisted)location.reload();});
  bind();renderThemeButtons();act(async()=>{await bootstrap();const remembered=sessionStorage.getItem('sf-chat');if(remembered&&data.conversations.some(item=>item.id===remembered))await openChat(remembered);$('messageInput').focus();});
})();
