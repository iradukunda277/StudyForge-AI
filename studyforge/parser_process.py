"""Killable, resource-limited parser processes; NOT a filesystem/network sandbox.

Windows Job Objects enforce memory, CPU and child-process limits. POSIX workers
set hard rlimits before importing a parser. Failure to install limits fails closed.
The same OS user still has filesystem/network authority: see SECURITY_REVIEW.md.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import sysconfig
import tempfile
import threading
from pathlib import Path

from .document_processing import DocumentProcessingError

MEMORY_BYTES = 384 * 1024 * 1024
CPU_SECONDS = 8
WALL_SECONDS = 15
MAX_OUTPUT = 4 * 1024 * 1024
_slots = threading.BoundedSemaphore(2)
WORKER = Path(__file__).with_name('parser_worker.py').resolve()


def clean_environment(directory):
    # No .env, provider credentials, proxy variables, PYTHONPATH or user profiles.
    clean = {key: os.environ[key] for key in ('SystemRoot', 'SYSTEMROOT', 'WINDIR', 'SystemDrive') if key in os.environ}
    clean.update(TEMP=str(directory), TMP=str(directory), TMPDIR=str(directory))
    return clean


def windows_job(process):
    """Attach a job before the worker receives its input. Returns a close callback."""
    import ctypes
    from ctypes import wintypes as w

    size = ctypes.c_size_t
    class Basic(ctypes.Structure):
        _fields_ = [('process_time', ctypes.c_int64), ('job_time', ctypes.c_int64),
                    ('flags', w.DWORD), ('min_working', size), ('max_working', size),
                    ('active_processes', w.DWORD), ('affinity', size),
                    ('priority', w.DWORD), ('scheduling', w.DWORD)]
    class IO(ctypes.Structure):
        _fields_ = [(key, ctypes.c_uint64) for key in ('reads', 'writes', 'other', 'read_bytes', 'write_bytes', 'other_bytes')]
    class Extended(ctypes.Structure):
        _fields_ = [('basic', Basic), ('io', IO), ('process_memory', size),
                    ('job_memory', size), ('peak_process', size), ('peak_job', size)]
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, w.LPCWSTR]
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    kernel.SetInformationJobObject.restype = w.BOOL
    kernel.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
    kernel.AssignProcessToJobObject.restype = w.BOOL
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise OSError(ctypes.get_last_error(), 'Cannot create parser job')
    close = lambda: kernel.CloseHandle(handle)
    limits = Extended()
    # PROCESS_TIME | ACTIVE_PROCESS | PROCESS_MEMORY | JOB_MEMORY | KILL_ON_JOB_CLOSE
    limits.basic.flags = 0x2 | 0x8 | 0x100 | 0x200 | 0x2000
    limits.basic.process_time = CPU_SECONDS * 10_000_000
    limits.basic.active_processes = 1
    limits.process_memory = MEMORY_BYTES
    limits.job_memory = MEMORY_BYTES
    if (not kernel.SetInformationJobObject(handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
            or not kernel.AssignProcessToJobObject(handle, w.HANDLE(int(process._handle)))):
        error = ctypes.get_last_error()
        close()
        raise OSError(error, 'Cannot enforce parser job limits')
    return close


def _kill(process):
    if os.name != 'nt':
        try: os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError: pass
    else:
        try: process.kill()
        except OSError: pass


def run_worker(directory, payload, *, worker=WORKER, timeout=WALL_SECONDS):
    """Internal supervisor. Only trusted callers choose the worker program."""
    # Windows venv python.exe is a launcher that can spawn the real interpreter
    # before job assignment. Start that interpreter directly so the process we
    # constrain is the process that parses; add only our installed libraries.
    bootstrap = (f'import sys,runpy;sys.path.insert(0,{sysconfig.get_path("purelib")!r});'
                 f'runpy.run_path({str(worker)!r},run_name="__main__")')
    process = subprocess.Popen(
        [sys._base_executable if os.name=='nt' else sys.executable, '-I', '-c', bootstrap],
        cwd=str(directory), env=clean_environment(directory),
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        close_fds=True, start_new_session=os.name != 'nt',
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0,
    )
    close_job = None
    output = bytearray()
    overflow = threading.Event()
    def collect():
        while True:
            block = process.stdout.read(65536)
            if not block: break
            if len(output)+len(block) > MAX_OUTPUT:
                overflow.set()
                _kill(process)
                break
            output.extend(block)
    reader = threading.Thread(target=collect, daemon=True)
    try:
        if os.name == 'nt': close_job = windows_job(process)
        reader.start()
        process.stdin.write(json.dumps(payload).encode('utf-8'))
        process.stdin.close()
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            _kill(process)
            raise DocumentProcessingError('Document processing exceeded its time limit.') from None
        reader.join(timeout=2)
        if overflow.is_set() or reader.is_alive() or process.returncode:
            raise DocumentProcessingError('Document processing exceeded safe limits or the file is invalid.')
        try: result = json.loads(output)
        except (ValueError, UnicodeError):
            raise DocumentProcessingError('Document processing returned invalid output.') from None
        if not isinstance(result, dict):
            raise DocumentProcessingError('Document processing returned invalid output.')
        return result
    except OSError:
        raise DocumentProcessingError('Document processing safety limits are unavailable on this system.') from None
    finally:
        if close_job: close_job()  # Also kills any remaining job member.
        _kill(process)
        process.wait(timeout=3)
        if reader.ident: reader.join(timeout=2)
        process.stdin.close()
        process.stdout.close()


def extract_pages(raw, extension, data_directory):
    if not raw or len(raw)>5*1024*1024:
        raise DocumentProcessingError('File must be nonempty and no larger than 5 MB.')
    if not _slots.acquire(blocking=False):
        from .providers import ServiceError
        raise ServiceError('document_busy', 'Document processing is busy. Please try again shortly.', 429)
    try:
        scratch = Path(data_directory)/'processing'
        scratch.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='sf-parse-', dir=scratch) as directory:
            path = Path(directory)/('input'+extension)
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, 'wb') as stream: stream.write(raw)
            result = run_worker(directory, {'filename': path.name})
        if result.get('error'):
            raise DocumentProcessingError(result['error'])
        parts = result.get('pages')
        if not isinstance(parts, list) or not 1 <= len(parts) <= 100:
            raise DocumentProcessingError('Invalid document page output.')
        total = 0
        for expected, item in enumerate(parts, 1):
            if not isinstance(item, list) or len(item) != 2 or item[0] != expected or not isinstance(item[1], str):
                raise DocumentProcessingError('Invalid document page output.')
            total += len(item[1])
            if total > 500000: raise DocumentProcessingError('Document exceeds 500,000 extracted characters.')
        return [(number, text) for number, text in parts]
    finally:
        _slots.release()
