"""Accounts and opaque, revocable sessions. Legacy guest ownership is never adopted."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import sqlite3
import time
import threading
from contextlib import contextmanager

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError
from email_validator import EmailNotValidError, validate_email

from . import core, providers

COOKIE = 'sf_session'
SESSION_SECONDS = 12 * 60 * 60
IDLE_SECONDS = 30 * 60
ANONYMOUS_SECONDS = 15 * 60
HASHER = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=2, type=Type.ID)
_DUMMY_HASH = HASHER.hash(secrets.token_urlsafe(32))
_password_slots = threading.BoundedSemaphore(2)


@contextmanager
def password_work():
    if not _password_slots.acquire(blocking=False):
        raise providers.ServiceError('authentication_busy','Sign-in processing is busy. Please try again shortly.',429)
    try:yield
    finally:_password_slots.release()


def init(db):
    db.executescript('''
      CREATE TABLE IF NOT EXISTS accounts(
        user_id TEXT PRIMARY KEY REFERENCES users(id), email TEXT NOT NULL UNIQUE,
        password_hash TEXT NOT NULL, created_at TEXT NOT NULL,
        disabled INTEGER NOT NULL DEFAULT 0);
      CREATE TABLE IF NOT EXISTS auth_sessions(
        token_hash TEXT PRIMARY KEY, user_id TEXT REFERENCES accounts(user_id),
        created_at REAL NOT NULL, expires_at REAL NOT NULL, last_seen REAL NOT NULL);
      CREATE INDEX IF NOT EXISTS auth_session_owner ON auth_sessions(user_id);
      CREATE INDEX IF NOT EXISTS auth_session_expiry ON auth_sessions(expires_at);
      CREATE TABLE IF NOT EXISTS rate_buckets(
        bucket_key TEXT PRIMARY KEY, count INTEGER NOT NULL, expires_at REAL NOT NULL);
      CREATE INDEX IF NOT EXISTS rate_bucket_expiry ON rate_buckets(expires_at);
    ''')


def email_address(value):
    try:
        return validate_email(value.strip(), check_deliverability=False).normalized.casefold()
    except EmailNotValidError:
        raise ValueError('Enter a valid email address.') from None


def register(email, password):
    email = email_address(email)
    if not 12 <= len(password) <= 128 or '\x00' in password:
        raise ValueError('Use a password with 12–128 characters.')
    with password_work():encoded = HASHER.hash(password)
    # New random identity, independent of every legacy browser cookie and owner.
    user_id = secrets.token_hex(16)
    try:
        with core.connect() as db:
            db.execute('INSERT INTO users(id,created_at) VALUES(?,?)', (user_id, core.stamp()))
            db.execute('INSERT INTO accounts(user_id,email,password_hash,created_at) VALUES(?,?,?,?)',
                       (user_id, email, encoded, core.stamp()))
            db.execute('INSERT INTO courses(user_id,name,tag,icon,created_at) VALUES(?,?,?,?,?)',
                       (user_id, 'General Workspace', 'SYSTEM', '', core.stamp()))
    except sqlite3.IntegrityError:
        raise providers.ServiceError('account_exists', 'Unable to create this account. Try signing in with this email.', 409) from None
    return {'id': user_id, 'email': email}


def login(email, password):
    email = email_address(email)
    with core.connect() as db:
        account = db.execute('SELECT * FROM accounts WHERE email=?', (email,)).fetchone()
    with password_work():
        try:
            HASHER.verify(account['password_hash'] if account else _DUMMY_HASH, password)
            valid = account is not None and not account['disabled']
        except (VerificationError, InvalidHashError):
            valid = False
    if not valid:
        raise providers.ServiceError('invalid_credentials', 'Email or password is incorrect.', 401)
    if HASHER.check_needs_rehash(account['password_hash']):
        with password_work():replacement = HASHER.hash(password)
        with core.connect() as db:
            db.execute('UPDATE accounts SET password_hash=? WHERE user_id=? AND password_hash=?',
                       (replacement, account['user_id'], account['password_hash']))
    return {'id': account['user_id'], 'email': account['email']}


def token_hash(token):
    return hashlib.sha256(token.encode('ascii')).hexdigest()


def csrf_token(token):
    return hmac.new(token.encode('ascii'), b'studyforge-csrf-v1', hashlib.sha256).hexdigest()


def valid_token(token):
    return isinstance(token, str) and len(token) == 64 and all(c in '0123456789abcdef' for c in token)


def new_session(user_id=None, previous=None):
    token = secrets.token_hex(32)
    now = time.time()
    duration = SESSION_SECONDS if user_id else ANONYMOUS_SECONDS
    with core.connect() as db:
        db.execute('DELETE FROM auth_sessions WHERE expires_at<=? OR last_seen<=?', (now, now-IDLE_SECONDS))
        if valid_token(previous):
            db.execute('DELETE FROM auth_sessions WHERE token_hash=?', (token_hash(previous),))
        db.execute('INSERT INTO auth_sessions VALUES(?,?,?,?,?)',
                   (token_hash(token), user_id, now, now+duration, now))
    return token


def load_session(token):
    if not valid_token(token):
        return None
    now = time.time()
    with core.connect() as db:
        row = db.execute('''SELECT s.*,a.email,a.disabled FROM auth_sessions s
            LEFT JOIN accounts a ON a.user_id=s.user_id WHERE s.token_hash=?''', (token_hash(token),)).fetchone()
        if not row:
            return None
        if (row['expires_at'] <= now or row['last_seen'] <= now-IDLE_SECONDS
                or (row['user_id'] and (not row['email'] or row['disabled']))):
            db.execute('DELETE FROM auth_sessions WHERE token_hash=?', (token_hash(token),))
            return None
        if now-row['last_seen'] >= 60:
            db.execute('UPDATE auth_sessions SET last_seen=? WHERE token_hash=?', (now, token_hash(token)))
        return dict(row)


def revoke(token):
    if valid_token(token):
        with core.connect() as db:
            db.execute('DELETE FROM auth_sessions WHERE token_hash=?', (token_hash(token),))


def consume_rate(subject, bucket, maximum, window=60):
    """Shared SQLite fixed windows; account/IP keys survive process and cookie resets."""
    now = time.time()
    period = int(now // window)
    key = hashlib.sha256(f'{bucket}\0{subject}\0{period}'.encode()).hexdigest()
    with core.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        db.execute('DELETE FROM rate_buckets WHERE expires_at<=?', (now,))
        row = db.execute('SELECT count FROM rate_buckets WHERE bucket_key=?', (key,)).fetchone()
        if row and row['count'] >= maximum:
            raise providers.ServiceError('rate_limit', 'Too many requests. Please wait before trying again.', 429)
        db.execute('''INSERT INTO rate_buckets VALUES(?,1,?) ON CONFLICT(bucket_key)
            DO UPDATE SET count=count+1''', (key, (period+1)*window))
