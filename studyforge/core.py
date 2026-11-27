"""Local persistence and document lifecycle for the StudyForge chat application."""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .document_processing import DocumentProcessingError, allowed_file


ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.getenv('STUDYFORGE_DATA_DIR', str(ROOT / 'data'))).resolve()
UPLOADS = DATA / 'studyforge_uploads'
MAX_BYTES = 5 * 1024 * 1024
MAX_DOCUMENTS = 30


class ClosingConnection(sqlite3.Connection):
    """Commit/rollback and release file handles at the end of every service scope."""

    def __exit__(self, *args):
        try:
            return super().__exit__(*args)
        finally:
            self.close()


def stamp():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def connect():
    DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
    db_path=DATA/'studyforge.db'
    try:
        descriptor=os.open(db_path,os.O_RDWR|os.O_CREAT|os.O_EXCL,0o600)
        os.close(descriptor)
    except FileExistsError:pass
    connection = sqlite3.connect(db_path, timeout=20, factory=ClosingConnection)
    connection.row_factory = sqlite3.Row
    connection.execute('PRAGMA foreign_keys=ON')
    return connection


def init():
    """Initialize and migrate only the active chatbot, Library, RAG, and jobs data."""
    UPLOADS.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connect() as db:
        db.executescript('''
          CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS courses(id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL, tag TEXT NOT NULL DEFAULT 'COURSE', icon TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, user_id TEXT NOT NULL, course_id INTEGER NOT NULL, filename TEXT NOT NULL, filetype TEXT NOT NULL, stored_name TEXT NOT NULL, char_count INTEGER NOT NULL, pages INTEGER NOT NULL, created_at TEXT NOT NULL, FOREIGN KEY(course_id) REFERENCES courses(id) ON DELETE CASCADE);
          CREATE TABLE IF NOT EXISTS doc_pages(id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL, page INTEGER NOT NULL, text TEXT NOT NULL, FOREIGN KEY(document_id) REFERENCES documents(id) ON DELETE CASCADE);
          CREATE INDEX IF NOT EXISTS page_idx ON doc_pages(document_id);
          CREATE INDEX IF NOT EXISTS doc_owner_idx ON documents(user_id, course_id);
        ''')
        document_columns = {row['name'] for row in db.execute('PRAGMA table_info(documents)')}
        if 'file_hash' not in document_columns:
            db.execute("ALTER TABLE documents ADD COLUMN file_hash TEXT NOT NULL DEFAULT ''")
        additions = {
            'status': "TEXT NOT NULL DEFAULT 'ready'",
            'status_message': "TEXT NOT NULL DEFAULT ''",
            'readable_pages': 'INTEGER NOT NULL DEFAULT 0',
            'unreadable_pages': 'INTEGER NOT NULL DEFAULT 0',
            'indexed_at': "TEXT NOT NULL DEFAULT ''",
        }
        for name, definition in additions.items():
            if name not in document_columns:
                db.execute(f'ALTER TABLE documents ADD COLUMN {name} {definition}')
        db.execute("UPDATE documents SET status='ready' WHERE status IS NULL OR status='' ")
        db.execute('''UPDATE documents SET readable_pages=(
            SELECT COUNT(*) FROM doc_pages p WHERE p.document_id=documents.id AND LENGTH(TRIM(p.text))>=20)
            WHERE readable_pages=0''')
        db.execute('''UPDATE documents SET unreadable_pages=MAX(0,pages-readable_pages)
            WHERE unreadable_pages=0 AND pages>readable_pages''')
        db.execute("UPDATE documents SET indexed_at=created_at WHERE indexed_at='' ")
        db.execute('CREATE INDEX IF NOT EXISTS document_hash_owner_idx ON documents(user_id,file_hash)')
        from . import auth, chat, jobs, rag
        rag.init(db)
        chat.init(db)
        jobs.init(db)
        auth.init(db)
        db.execute('PRAGMA user_version=5')


def get_user(uid):
    with connect() as db:
        db.execute('INSERT OR IGNORE INTO users VALUES(?,?)', (uid, stamp()))
        if not db.execute('SELECT 1 FROM courses WHERE user_id=? LIMIT 1', (uid,)).fetchone():
            db.execute(
                'INSERT INTO courses(user_id,name,tag,icon,created_at) VALUES (?,?,?,?,?)',
                (uid, 'General Workspace', 'SYSTEM', '', stamp()),
            )


def chat_course(uid):
    """Return a stable internal workspace; students never have to create a course."""
    with connect() as db:
        row = db.execute(
            "SELECT id FROM courses WHERE user_id=? AND tag='SYSTEM' ORDER BY id LIMIT 1", (uid,)
        ).fetchone()
        if not row:
            row = db.execute('SELECT id FROM courses WHERE user_id=? ORDER BY id LIMIT 1', (uid,)).fetchone()
        if row:
            return row['id']
        cursor = db.execute(
            'INSERT INTO courses(user_id,name,tag,icon,created_at) VALUES (?,?,?,?,?)',
            (uid, 'General Workspace', 'SYSTEM', '', stamp()),
        )
        return cursor.lastrowid


def owned_course(db, uid, cid):
    row = db.execute('SELECT * FROM courses WHERE id=? AND user_id=?', (cid, uid)).fetchone()
    if not row:
        raise ValueError('Workspace not found')
    return row


def all_docs(uid, cid=None):
    with connect() as db:
        args = [uid]
        sql = '''SELECT d.id,d.course_id,d.filename,d.filetype,d.char_count,d.pages,d.created_at,
                 d.status,d.status_message,d.readable_pages,d.unreadable_pages,d.indexed_at,
                 (SELECT COUNT(*) FROM chunks ch WHERE ch.document_id=d.id) AS chunks,
                 c.name AS course FROM documents d JOIN courses c ON c.id=d.course_id
                 WHERE d.user_id=?'''
        if cid is not None:
            owned_course(db, uid, cid)
            sql += ' AND d.course_id=?'
            args.append(cid)
        sql += ' ORDER BY d.id DESC'
        return [dict(row) for row in db.execute(sql, args)]


def pdf_pages(path):
    from .parser_process import extract_pages
    with open(path, 'rb') as stream: raw=stream.read(MAX_BYTES+1)
    return extract_pages(raw,'.pdf',DATA)


def add_document(uid, cid, filename, raw):
    name = Path(filename.replace('\\', '/')).name.strip()
    if len(name)>180 or any(ord(c)<32 or ord(c)==127 for c in name):
        raise ValueError('Use a filename up to 180 characters without control characters.')
    if not name or not allowed_file(name):
        raise ValueError('Unsupported file type. Choose PDF, TXT, MD, DOCX, CSV, or another supported text format.')
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError('File must be nonempty and no larger than 5 MB')
    extension = Path(name).suffix.lower()
    if extension == '.pdf' and (not re.match(rb'%PDF-[12]\.\d[\r\n]',raw) or not raw.rstrip().endswith(b'%%EOF')):
        raise ValueError('Invalid PDF header or end-of-file signature')
    if extension != '.pdf' and raw.startswith(b'%PDF-'):
        raise ValueError('PDF content requires a .pdf filename.')
    if extension == '.docx' and not raw.startswith(b'PK'):
        raise ValueError('Invalid DOCX file signature')
    if extension == '.docx':
        import io
        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                info = archive.infolist()
                if (len(info) > 2000 or sum(item.file_size for item in info) > 20 * 1024 * 1024
                        or 'word/document.xml' not in archive.namelist()):
                    raise ValueError('DOCX archive exceeds safe extraction limits or is invalid')
        except zipfile.BadZipFile:
            raise ValueError('Invalid DOCX archive') from None
    digest = hashlib.sha256(raw).hexdigest()
    with connect() as db:
        owned_course(db, uid, cid)
        existing = db.execute(
            '''SELECT id,filename,pages,char_count,status,status_message,readable_pages,
                      unreadable_pages,indexed_at FROM documents
               WHERE user_id=? AND file_hash=? ORDER BY id LIMIT 1''', (uid, digest)
        ).fetchone()
        if existing:
            return {
                'id': existing['id'], 'filename': existing['filename'], 'pages': existing['pages'],
                'chars': existing['char_count'], 'status': existing['status'], 'reused': True,
                'status_message': existing['status_message'],
                'readable_pages': existing['readable_pages'],
                'unreadable_pages': existing['unreadable_pages'],
                'index': 'Existing library document reused; no duplicate file was stored',
            }
        if db.execute('SELECT COUNT(*) FROM documents WHERE user_id=?', (uid,)).fetchone()[0] >= MAX_DOCUMENTS:
            raise ValueError('Limit reached: 30 documents per workspace')
        stored = secrets.token_hex(20) + extension
        path = UPLOADS / stored
        descriptor=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(descriptor,'wb') as stream:stream.write(raw)
        try:
            from .parser_process import extract_pages
            parts = extract_pages(raw,extension,DATA)
            text = '\n'.join(value for _,value in parts)
            readable_pages=sum(1 for _,value in parts if len(value.strip())>=20)
            unreadable_pages=len(parts)-readable_pages
            if not parts or readable_pages == 0 or len(text.strip()) < 20:
                raise DocumentProcessingError('No readable text found; scanned PDFs require OCR, which is not included')
            if sum(len(value) for _, value in parts) > 500000:
                raise ValueError('Document too large after text extraction (limit 500,000 characters)')
            now=stamp()
            # Parsing runs without a database write lock. Recheck quota/owner
            # under the shared write lock before persisting its result.
            db.execute('BEGIN IMMEDIATE')
            owned_course(db,uid,cid)
            if db.execute('SELECT COUNT(*) FROM documents WHERE user_id=?',(uid,)).fetchone()[0]>=MAX_DOCUMENTS:
                raise ValueError('Limit reached: 30 documents per workspace')
            warning=(f'{unreadable_pages} page(s) had no usable text layer; OCR may be required.'
                     if unreadable_pages else '')
            cursor = db.execute(
                '''INSERT INTO documents(user_id,course_id,filename,filetype,stored_name,char_count,pages,
                   created_at,file_hash,status,status_message,readable_pages,unreadable_pages,indexed_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                (uid,cid,name[:180],extension,stored,len(text),len(parts),now,digest,'ready',warning,
                 readable_pages,unreadable_pages,now),
            )
            document_id = cursor.lastrowid
            for page, value in parts:
                db.execute('INSERT INTO doc_pages(document_id,page,text) VALUES (?,?,?)', (document_id, page, value))
            from . import rag
            rag.index_pages(db, document_id, parts)
            return {
                'id': document_id, 'filename': name, 'pages': len(parts), 'chars': len(text),
                'status': 'ready', 'reused': False, 'status_message': warning,
                'readable_pages': readable_pages, 'unreadable_pages': unreadable_pages,
                'index': 'local lexical vectors; semantic indexing on consented AI use',
            }
        except Exception:
            path.unlink(missing_ok=True)
            raise


def delete_document(uid, did):
    with connect() as db:
        row = db.execute('SELECT * FROM documents WHERE id=? AND user_id=?', (did, uid)).fetchone()
        if not row:
            raise ValueError('Document not found')
        for session in db.execute('SELECT id,document_ids FROM chat_sessions WHERE user_id=?', (uid,)).fetchall():
            ids = [value for value in json.loads(session['document_ids'] or '[]') if value != did]
            db.execute(
                "UPDATE chat_sessions SET document_ids=?,state='READY',version=version+1,updated_at=? WHERE id=?",
                (json.dumps(ids), stamp(), session['id']),
            )
        db.execute('DELETE FROM chat_documents WHERE document_id=?', (did,))
        for message in db.execute(
            '''SELECT m.id,m.sources,m.response,m.provenance,m.attachments FROM chat_messages m
               JOIN chat_sessions s ON s.id=m.session_id WHERE s.user_id=?''', (uid,)
        ).fetchall():
            sources = [source for source in json.loads(message['sources'] or '[]') if source.get('document_id') != did]
            attachments = [item for item in json.loads(message['attachments'] or '[]') if item.get('id') != did]
            provenance = json.loads(message['provenance'] or '{}')
            provenance['sources'] = [source for source in provenance.get('sources', []) if source.get('document_id') != did]
            response = message['response']
            if response:
                payload = json.loads(response)
                payload['sources'] = [source for source in payload.get('sources', []) if source.get('document_id') != did]
                if payload.get('provenance'):
                    payload['provenance']['sources'] = [source for source in payload['provenance'].get('sources', []) if source.get('document_id') != did]
                response = json.dumps(payload)
            db.execute('''UPDATE chat_messages SET sources=?,response=?,provenance=?,attachments=?
                WHERE id=?''',(json.dumps(sources),response,json.dumps(provenance),json.dumps(attachments),message['id']))
        db.execute('DELETE FROM documents WHERE id=?', (did,))
        stored_name = row['stored_name']
    (UPLOADS / stored_name).unlink(missing_ok=True)


def document_detail(uid, did):
    with connect() as db:
        row = db.execute(
            '''SELECT id,filename,filetype,course_id,pages,char_count,status,status_message,
                      readable_pages,unreadable_pages,indexed_at,
                      (SELECT COUNT(*) FROM chunks WHERE document_id=documents.id) AS chunks
               FROM documents WHERE id=? AND user_id=?''',
            (did, uid),
        ).fetchone()
        if not row:
            raise ValueError('Document not found')
        pages = [dict(page) for page in db.execute(
            'SELECT page,substr(text,1,7000) AS text FROM doc_pages WHERE document_id=? ORDER BY page LIMIT 12',
            (did,),
        )]
        return {**dict(row), 'page_preview': pages}


def document_file(uid, did):
    with connect() as db:
        row = db.execute(
            'SELECT filename,filetype,stored_name FROM documents WHERE id=? AND user_id=?', (did, uid)
        ).fetchone()
        if not row:
            raise ValueError('Document not found')
    path = (UPLOADS / row['stored_name']).resolve()
    if path.parent != UPLOADS.resolve() or not path.is_file():
        raise ValueError('Document file is unavailable')
    return path, row['filename'], row['filetype']


def reindex_document(uid, did):
    with connect() as db:
        row = db.execute(
            'SELECT id,course_id,filename FROM documents WHERE id=? AND user_id=?', (did, uid)
        ).fetchone()
        if not row:
            raise ValueError('Document not found')
        pages = [(item['page'], item['text']) for item in db.execute(
            'SELECT page,text FROM doc_pages WHERE document_id=? ORDER BY page', (did,)
        )]
        from . import rag
        rag.index_pages(db, did, pages, force=True)
        chunks = db.execute('SELECT COUNT(*) FROM chunks WHERE document_id=?', (did,)).fetchone()[0]
        db.execute("UPDATE documents SET status='ready',indexed_at=? WHERE id=?",(stamp(),did))
        return {
            'id': did, 'status': 'ready', 'chunks': chunks,
            'index': 'local lexical vectors ready; semantic vectors refresh on the next consented query',
        }
