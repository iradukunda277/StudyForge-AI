"""Standalone parser; never imports StudyForge's dotenv loader or application code."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path


def posix_limits():
    if os.name == 'nt': return  # The supervisor installs a Windows Job Object.
    import resource
    for limit, value in ((resource.RLIMIT_AS, 384*1024*1024), (resource.RLIMIT_CPU, 8),
                         (resource.RLIMIT_FSIZE, 8*1024*1024), (resource.RLIMIT_NOFILE, 32),
                         (resource.RLIMIT_NPROC, 1), (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(limit, (value, value))


def inspect_pdf_graph(reader):
    from pypdf.generic import DictionaryObject, ArrayObject, IndirectObject
    prohibited = {'/JS', '/JavaScript', '/AA', '/OpenAction', '/Launch', '/EmbeddedFiles',
                  '/EF', '/RichMedia', '/XFA'}
    actions = {'/JavaScript', '/Launch', '/GoToR', '/SubmitForm', '/ImportData', '/Rendition'}
    seen = set()
    stack = [(reader.trailer, 0)]
    count = 0
    while stack:
        value, depth = stack.pop()
        count += 1
        if depth > 64 or count > 50000: raise ValueError('PDF structure exceeds safe limits.')
        if isinstance(value, IndirectObject):
            key = (value.idnum, value.generation)
            if key in seen: continue
            seen.add(key)
            value = value.get_object()
        if isinstance(value, DictionaryObject):
            if prohibited.intersection(value.keys()) or ('/S' in value and str(value['/S']) in actions):
                raise ValueError('PDF scripts, automatic actions, forms with scripts and embedded files are not supported.')
            if '/URI' in value and not str(value['/URI']).lower().startswith(('https://', 'http://', 'mailto:')):
                raise ValueError('PDF contains an unsafe link action.')
            stack.extend((child, depth+1) for child in value.values())
        elif isinstance(value, ArrayObject):
            stack.extend((child, depth+1) for child in value)


def pdf_pages(path):
    from pypdf import PdfReader
    reader = PdfReader(str(path), strict=True)
    if reader.is_encrypted: raise ValueError('Encrypted PDFs are not supported; upload an unlocked copy.')
    if not 1 <= len(reader.pages) <= 100: raise ValueError('PDF must contain 1–100 pages.')
    inspect_pdf_graph(reader)
    parts = []
    total = 0
    for number, page in enumerate(reader.pages, 1):
        content = page.get_contents()
        if content is not None and len(content.get_data()) > 8*1024*1024:
            raise ValueError('PDF page exceeds the decompressed content limit.')
        text = (page.extract_text() or '').replace('\x00', ' ')
        total += len(text)
        if total > 500000: raise ValueError('Document exceeds 500,000 extracted characters.')
        parts.append((number, text))
    return parts


def main():
    posix_limits()
    # Wait for the supervisor's resource-limit setup before importing parsers.
    payload = json.loads(sys.stdin.buffer.read(4096))
    filename = payload['filename']
    path = (Path.cwd()/filename).resolve()
    if path.parent != Path.cwd().resolve() or not path.is_file() or path.stat().st_size > 5*1024*1024:
        raise ValueError('Invalid parser input.')
    try:
        if path.suffix == '.pdf':
            parts = pdf_pages(path)
        else:
            import importlib.util
            spec = importlib.util.spec_from_file_location('document_processing', Path(__file__).with_name('document_processing.py'))
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            parts = [(1, module.extract_text(str(path)))]
        if sum(len(value) for _, value in parts) > 500000:
            raise ValueError('Document exceeds 500,000 extracted characters.')
        result = {'pages': parts}
    except ValueError as exc:
        # Only our controlled validation messages may reach the browser.
        known = ('PDF ', 'Encrypted PDFs ', 'Document exceeds ')
        result = {'error': str(exc) if str(exc).startswith(known) else 'Cannot read this document. It may be damaged or require OCR.'}
    except Exception:
        result = {'error': 'Cannot read this document. It may be damaged or require OCR.'}
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode('utf-8'))


if __name__ == '__main__': main()
