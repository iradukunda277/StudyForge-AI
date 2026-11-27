"""Page-aware bounded chunks, persistent versioned vectors and owner-scoped retrieval.

The offline feature-hash index is lexical, not a semantic model. Semantic embeddings
use the configured API only when the caller has explicitly consented.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from collections import Counter

from . import core, providers

LOCAL_MODEL = 'local-lexical-hash-v1:512'
STOP = set('the a an and or of to in is are was were be been for on with by as at it this that from your my me you i what how why can do does explain please help learn course notes'.split())
OUTLINE_STOP = STOP | set('entire whole chapter document documents pdf material materials step main key concept concepts summary summarize summarise create learning plan page pages'.split())


def init(db):
    db.executescript('''
      CREATE TABLE IF NOT EXISTS chunks(
        id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER NOT NULL,
        page INTEGER NOT NULL, ordinal INTEGER NOT NULL, text TEXT NOT NULL, checksum TEXT NOT NULL,
        start_offset INTEGER NOT NULL DEFAULT 0, end_offset INTEGER NOT NULL DEFAULT 0,
        content_hash TEXT NOT NULL DEFAULT '',
        UNIQUE(document_id,page,ordinal), FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE);
      CREATE TABLE IF NOT EXISTS embeddings(
        chunk_id INTEGER NOT NULL, model TEXT NOT NULL, dimensions INTEGER NOT NULL, vector TEXT NOT NULL,
        PRIMARY KEY(chunk_id,model), FOREIGN KEY(chunk_id) REFERENCES chunks(id) ON DELETE CASCADE);
      CREATE INDEX IF NOT EXISTS chunk_document ON chunks(document_id);
    ''')
    columns={r['name'] for r in db.execute('PRAGMA table_info(chunks)')}
    if 'start_offset' not in columns:db.execute('ALTER TABLE chunks ADD COLUMN start_offset INTEGER NOT NULL DEFAULT 0')
    if 'end_offset' not in columns:db.execute('ALTER TABLE chunks ADD COLUMN end_offset INTEGER NOT NULL DEFAULT 0')
    if 'content_hash' not in columns:db.execute("ALTER TABLE chunks ADD COLUMN content_hash TEXT NOT NULL DEFAULT ''")
    db.execute("UPDATE chunks SET content_hash=checksum WHERE content_hash='' ")


def chunk_page_spans(text, size=650, overlap=100):
    """Yield exact page substrings and character offsets; chunks never cross pages."""
    tokens = list(re.finditer(r'\w{1,32}|[^\w\s]', text, re.UNICODE))
    start = 0
    while start < len(tokens):
        end = min(start + size, len(tokens))
        # Byte bound also handles long unbroken words and non-Latin scripts.
        while end > start + 1 and len(text[tokens[start].start():tokens[end-1].end()].encode('utf-8')) > 6000:
            end = start + max(1, (end-start)//2)
        # Prefer ending at a nearby paragraph/sentence without making tiny chunks.
        if end < len(tokens):
            for idx in range(end - 1, max(start + size // 2, end - 80), -1):
                if tokens[idx].group() in ('.', '!', '?'):
                    end = idx + 1
                    break
        first,last=tokens[start].start(),tokens[end - 1].end()
        yield text[first:last],first,last
        if end == len(tokens):
            break
        start = end - min(overlap, max(1,(end-start)//4))


def chunk_page(text, size=650, overlap=100):
    """Backward-compatible text-only iterator used by existing callers/tests."""
    for chunk,_,_ in chunk_page_spans(text,size,overlap):yield chunk


def terms(text):
    return [w for w in re.findall(r'\w+', text.casefold()) if w not in STOP and len(w) > 1]


def local_vector(text):
    vector = [0.0] * 512
    for word, count in Counter(terms(text)).items():
        digest = hashlib.blake2b(word.encode(), digest_size=8).digest()
        vector[int.from_bytes(digest[:4], 'little') % 512] += (1 + math.log(count)) * (1 if digest[4] % 2 else -1)
    norm = math.sqrt(sum(v*v for v in vector)) or 1
    return [v / norm for v in vector]


def index_pages(db, document_id, pages, force=False):
    present=set()
    for page, text in pages:
        ordinals=[]
        for ordinal, (chunk,start_offset,end_offset) in enumerate(chunk_page_spans(text)):
            checksum=hashlib.sha256(chunk.encode()).hexdigest()
            previous=db.execute('SELECT id,checksum FROM chunks WHERE document_id=? AND page=? AND ordinal=?',
                                (document_id,page,ordinal)).fetchone()
            db.execute('''INSERT INTO chunks(document_id,page,ordinal,text,checksum,start_offset,end_offset,content_hash)
                VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(document_id,page,ordinal) DO UPDATE SET
                text=excluded.text,checksum=excluded.checksum,start_offset=excluded.start_offset,
                end_offset=excluded.end_offset,content_hash=excluded.content_hash''',
                (document_id,page,ordinal,chunk,checksum,start_offset,end_offset,checksum))
            row=db.execute('SELECT id FROM chunks WHERE document_id=? AND page=? AND ordinal=?',
                           (document_id,page,ordinal)).fetchone()
            chunk_id=row['id'];present.add(chunk_id);ordinals.append(ordinal)
            if force or not previous or previous['checksum']!=checksum:
                db.execute('DELETE FROM embeddings WHERE chunk_id=?',(chunk_id,))
                vector = local_vector(chunk)
                db.execute('INSERT INTO embeddings VALUES(?,?,?,?)', (chunk_id, LOCAL_MODEL, len(vector), json.dumps(vector)))
        if ordinals:
            placeholders=','.join('?' for _ in ordinals)
            db.execute(f'DELETE FROM chunks WHERE document_id=? AND page=? AND ordinal NOT IN ({placeholders})',
                       (document_id,page,*ordinals))
        else:
            db.execute('DELETE FROM chunks WHERE document_id=? AND page=?',(document_id,page))
    page_numbers=[page for page,_ in pages]
    if page_numbers:
        placeholders=','.join('?' for _ in page_numbers)
        db.execute(f'DELETE FROM chunks WHERE document_id=? AND page NOT IN ({placeholders})',(document_id,*page_numbers))
    else:db.execute('DELETE FROM chunks WHERE document_id=?',(document_id,))


def scope(db, uid, cid, document_ids):
    core.owned_course(db, uid, cid)
    explicit=document_ids is not None
    ids = list(dict.fromkeys(document_ids or []))
    rows = db.execute('SELECT id FROM documents WHERE user_id=? ORDER BY id', (uid,)).fetchall()
    allowed = {r['id'] for r in rows}
    if ids and not set(ids) <= allowed:
        raise ValueError('Selected document not found in your library')
    if explicit:return ids
    primary=db.execute('SELECT id FROM documents WHERE user_id=? AND course_id=? ORDER BY id',(uid,cid)).fetchall()
    return [r['id'] for r in primary]


def rows_for(uid, cid, document_ids):
    with core.connect() as db:
        ids = scope(db, uid, cid, document_ids)
        if not ids:
            return []
        # Backfill pre-v3 uploads in the requested workspace only.
        for did in ids:
            if not db.execute('SELECT 1 FROM chunks WHERE document_id=? AND end_offset>0 LIMIT 1', (did,)).fetchone():
                pages = [(r['page'], r['text']) for r in db.execute('SELECT page,text FROM doc_pages WHERE document_id=? ORDER BY page', (did,))]
                index_pages(db, did, pages)
        placeholders = ','.join('?' for _ in ids)
        return [dict(r) for r in db.execute(f'''SELECT ch.*,d.filename FROM chunks ch JOIN documents d ON d.id=ch.document_id
            WHERE d.user_id=? AND d.id IN ({placeholders}) ORDER BY d.id,ch.page,ch.ordinal''', (uid, *ids))]


def _outline_candidates(rows, limit=5):
    """Derive evidence-owned topic labels from headings, page order and page terms."""
    groups={}
    for row in rows:
        groups.setdefault((row['document_id'],row['filename'],row['page']),[]).append(row)
    pages=[];heading_counts=Counter()
    for key,items in groups.items():
        seen=set();lines=[]
        for row in items:
            for line in row['text'].splitlines():
                clean=' '.join(line.split()).strip(' -–—:')
                normalized=clean.casefold()
                if not clean or normalized in seen:continue
                seen.add(normalized);lines.append(clean)
        headings=[]
        for line in lines[:18]:
            words=re.findall(r'[A-Za-zÀ-ÿ][A-Za-zÀ-ÿ0-9-]*',line)
            letters=sum(ch.isalpha() for ch in line)
            if (4<=len(line)<=90 and 1<=len(words)<=12 and letters/max(1,len(line))>=.55
                    and not re.fullmatch(r'(?:page\s*)?\d+',line,flags=re.I)
                    and not line.endswith(('.', '!', '?', ';'))):
                headings.append(line)
                heading_counts[line.casefold()]+=1
        counter=Counter(w for row in items for w in terms(row['text'])
                        if w not in OUTLINE_STOP and not w.isdigit() and len(w)>2)
        pages.append({'key':key,'rows':items,'headings':headings,'counter':counter})
    if not pages:return []
    document_frequency=Counter()
    for page in pages:
        document_frequency.update(page['counter'].keys())
    candidates=[]
    for page in pages:
        heading=next((h for h in page['headings'] if heading_counts[h.casefold()]==1),None)
        if heading:
            label=heading
        else:
            ranked=sorted(page['counter'],key=lambda word:(-(1+math.log(page['counter'][word]))*(1+math.log((len(pages)+1)/(document_frequency[word]+1))),word))
            label=' · '.join(word.replace('_',' ').title() for word in ranked[:3])
        if not label:continue
        did,filename,page_number=page['key']
        candidates.append({'topic':label[:100],'document_id':did,'filename':filename,
                           'page':page_number,'row':page['rows'][0]})
    if len(candidates)>limit:
        positions=sorted({round(i*(len(candidates)-1)/(limit-1)) for i in range(limit)})
        candidates=[candidates[i] for i in positions]
    return candidates


def outline_sources(uid, cid, document_ids=None, consent=False, limit=5):
    """Build a multi-page outline and retrieve one grounded passage per topic."""
    rows=rows_for(uid,cid,document_ids)
    if not rows:return [],[],'local lexical vectors (offline)'
    candidates=_outline_candidates(rows,limit)
    sources=[];outline=[];modes=[];seen=set()
    for candidate in candidates:
        hits,mode=retrieve(uid,cid,candidate['topic'],document_ids,consent,limit=max(5,limit))
        modes.append(mode)
        available=[hit for hit in hits if hit['chunk_id'] not in seen]
        chosen=next((hit for hit in available if hit['document_id']==candidate['document_id'] and hit['page']==candidate['page']),None)
        chosen=chosen or (available[0] if available else None)
        if chosen is None:
            row=candidate['row']
            chosen={'chunk_id':row['id'],'document_id':row['document_id'],'filename':row['filename'],
                    'page':row['page'],'ordinal':row['ordinal'],'quote':row['text'],
                    'start_offset':row['start_offset'],'end_offset':row['end_offset'],
                    'content_hash':row['content_hash'],'excerpt':row['text'][:2400],
                    'score':0.0,'embedding_model':LOCAL_MODEL}
        seen.add(chosen['chunk_id']);sources.append(chosen)
        outline.append({'topic':candidate['topic'],'document_id':chosen['document_id'],
                        'filename':chosen['filename'],'page':chosen['page'],'source_number':len(sources)})
    if not sources:return [],[],'local lexical vectors (offline)'
    if any(mode.startswith('semantic API') for mode in modes):
        mode='semantic API embeddings · multi-topic outline retrieval'
    elif any('fallback' in mode for mode in modes):
        mode=next(mode for mode in modes if 'fallback' in mode)+' · multi-topic outline'
    else:mode='local lexical vectors (offline) · multi-topic outline'
    return outline,sources,mode


def retrieve(uid, cid, query, document_ids=None, consent=False, overview=False, limit=5):
    rows = rows_for(uid, cid, document_ids)
    if not rows:
        return [], 'local lexical vectors'
    semantic = consent and providers.embeddings_configured()
    model = LOCAL_MODEL
    fallback_code=None
    if semantic:
        try:
            model = providers.embedding_namespace()
            with core.connect() as db:
                # Only load vectors belonging to the selected owner-scoped chunks.
                selected_ids=[row['id'] for row in rows]
                placeholders=','.join('?' for _ in selected_ids)
                stored = {r['chunk_id']: json.loads(r['vector']) for r in db.execute(f'''SELECT e.* FROM embeddings e JOIN chunks ch ON ch.id=e.chunk_id
                    JOIN documents d ON d.id=ch.document_id WHERE d.user_id=? AND ch.id IN ({placeholders}) AND e.model=?''', (uid,*selected_ids,model))}
            missing = [r for r in rows if r['id'] not in stored]
            for start in range(0, len(missing), 24):
                batch = missing[start:start+24]
                vectors = providers.embeddings([r['text'] for r in batch])
                with core.connect() as db:
                    scope(db, uid, cid, document_ids)
                    for row, vector in zip(batch, vectors):
                        # A concurrently deleted source must never be resurrected.
                        if not db.execute('''SELECT 1 FROM chunks ch JOIN documents d ON d.id=ch.document_id
                            WHERE ch.id=? AND d.user_id=?''',(row['id'],uid)).fetchone():
                            raise ValueError('A selected document was deleted; start a new conversation')
                        db.execute('INSERT OR REPLACE INTO embeddings VALUES(?,?,?,?)', (row['id'], model, len(vector), json.dumps(vector)))
                        stored[row['id']] = vector
            qvector = providers.query_embedding(query)
            if any(len(stored[r['id']]) != len(qvector) for r in rows):
                raise providers.ServiceError('embedding_dimension', 'Embedding dimensions changed. Reindex with one configured dimension.', 502)
        except providers.ServiceError as exc:
            # Availability failures must not break the tutor: retrieval remains
            # honest and local, while provider status retains the precise reason.
            fallback_code=exc.code;semantic=False;model=LOCAL_MODEL
    if not semantic:
        stored = {r['id']: local_vector(r['text']) for r in rows}
        qvector = local_vector(query)
    qterms = set(terms(query))
    ranked = []
    for row in rows:
        overlap = len(qterms & set(terms(row['text']))) / max(1, len(qterms))
        similarity = sum(a*b for a, b in zip(qvector, stored[row['id']]))
        score = .85 * similarity + .15 * overlap
        if overview or (semantic and score >= .25) or (not semantic and overlap > 0 and score >= .11):
            ranked.append((score, row))
    if not overview:
        ranked.sort(key=lambda hit: hit[0], reverse=True)
    sources = []
    for score, row in ranked:
        if len(sources) >= limit:
            break
        # Avoid near-identical overlap excerpts dominating the result set.
        if any(s['document_id'] == row['document_id'] and s['page'] == row['page'] and abs(s['ordinal'] - row['ordinal']) <= 1 for s in sources):
            continue
        sources.append({'chunk_id': row['id'], 'document_id': row['document_id'], 'filename': row['filename'],
                        'page': row['page'], 'ordinal': row['ordinal'], 'quote': row['text'],
                        'start_offset':row['start_offset'],'end_offset':row['end_offset'],
                        'content_hash':row['content_hash'],'excerpt': row['text'][:2400],
                        'score': round(score, 4), 'embedding_model':model})
    if semantic:return sources, 'semantic API embeddings · hybrid semantic/lexical ranking'
    if fallback_code:return sources, f'local lexical fallback (semantic embeddings unavailable: {fallback_code})'
    return sources, 'local lexical vectors (offline)'
