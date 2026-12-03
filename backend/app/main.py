from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, UUID, uuid5
import csv
import io
import os
import re
import unicodedata
import time
from collections import defaultdict, deque
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, Depends, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator
from psycopg import errors
from psycopg.rows import dict_row
from . import notifications, paybot
from psycopg_pool import ConnectionPool

ROOT = Path(__file__).resolve().parents[2]
load_dotenv(os.getenv('PAYLINK_ENV_FILE', str(ROOT / '.env')))
SECRET = os.environ['JWT_SECRET']
if len(SECRET) < 32:
    raise RuntimeError('JWT_SECRET must be at least 32 characters')
ph = PasswordHasher()
DUMMY_HASH = ph.hash('not-a-real-user-password')
pool: ConnectionPool

def configure_connection(conn):
    # Supavisor can ignore libpq startup options. Set each persistent session
    # explicitly, then leave it idle before the pool hands it to a request.
    conn.execute("SET TIME ZONE 'America/Chicago'")
    conn.execute("SET statement_timeout = '10s'")
    conn.commit()

@asynccontextmanager
async def lifespan(app):
    global pool
    pool = ConnectionPool(os.environ['DATABASE_URL'], min_size=1, max_size=8, open=False,
                          kwargs={'row_factory': dict_row}, configure=configure_connection)
    pool.open(wait=True)
    stop_notifications = notifications.start_worker()
    try:
        yield
    finally:
        stop_notifications()
        pool.close()

app = FastAPI(title='PayLink API', version='1.0.0', lifespan=lifespan)

@app.middleware('http')
async def security_headers(request: Request, call_next):
    origin = request.headers.get('origin')
    if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
        primary_origin = os.getenv('APP_ORIGIN', 'http://localhost:3000')
        additional_origins = os.getenv('APP_ADDITIONAL_ORIGINS', '').split(',')
        if origin and origin != primary_origin and origin not in additional_origins:
            return Response('Origin not permitted', status_code=403)
        if request.headers.get('sec-fetch-site') == 'cross-site':
            return Response('Cross-site request not permitted', status_code=403)
    response = await call_next(request)
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['Cache-Control'] = 'no-store'
    return response

attempts = defaultdict(deque)
def rate_limit(request: Request):
    # In-process limiter for this single-worker teaching deployment.
    key = request.client.host if request.client else 'local'
    now = time.monotonic()
    q = attempts[key]
    while q and now-q[0] > 60:
        q.popleft()
    if len(q) >= 20:
        raise HTTPException(429, 'Too many attempts. Try again in a minute.')
    q.append(now)

USERNAME_RE = re.compile(r'^[a-z][a-z0-9_]{2,29}$')
EMAIL_RE = re.compile(r"^(?=.{6,254}$)(?=.{1,64}@)[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
                      r"@(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
NAME_SHAPE_RE = re.compile(r"^a[am]*(?:(?:[ '’-]|\. ?)a[am]*)*\.?$")

def clean_text(value):
    if not isinstance(value, str): return value
    if any(unicodedata.category(ch) in ('Cc', 'Cs') for ch in value):
        raise ValueError('Remove line breaks and hidden characters')
    return re.sub(r'\s+', ' ', value).strip()

def reject_hidden(value):
    # Memos are compared on idempotent retries, so they are checked but never rewritten here.
    if isinstance(value, str) and any(unicodedata.category(ch) in ('Cc', 'Cs') for ch in value):
        raise ValueError('Remove line breaks and hidden characters')
    return value

def lower_trim(value):
    return value.strip().lower() if isinstance(value, str) else value

def valid_name(value: str) -> bool:
    shape = ''.join('a' if unicodedata.category(ch).startswith('L') else
                    'm' if unicodedata.category(ch).startswith('M') else ch for ch in value)
    return bool(NAME_SHAPE_RE.match(shape))

class Login(BaseModel):
    username: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)
    @field_validator('username', mode='before')
    @classmethod
    def normalize_login(cls, v): return lower_trim(v)

class DemoLogin(BaseModel):
    username: Literal['sai', 'dheeraj']

DHEERAJ_DEMO_ID = uuid5(NAMESPACE_URL, 'paylink.demo/dheeraj')

class Register(BaseModel):
    username: str = Field(pattern=USERNAME_RE.pattern)
    email: str = Field(max_length=254)
    phone: str | None = Field(default=None, pattern=r'^\+[1-9][0-9]{7,14}$')
    full_name: str = Field(min_length=2, max_length=80)
    password: str = Field(min_length=10, max_length=128)
    @field_validator('username', 'email', mode='before')
    @classmethod
    def normalize_identity(cls, v): return lower_trim(v)
    @field_validator('email')
    @classmethod
    def check_email(cls, v):
        if not EMAIL_RE.match(v): raise ValueError('Enter a valid email address, like name@example.com')
        return v
    @field_validator('full_name', mode='before')
    @classmethod
    def clean_name(cls, v): return clean_text(v)
    @field_validator('full_name')
    @classmethod
    def check_name(cls, v):
        if not valid_name(v): raise ValueError('Use letters, spaces, hyphens, apostrophes, or periods in your name')
        return v
    @field_validator('password')
    @classmethod
    def check_password(cls, v):
        if not any(ch.isalpha() for ch in v) or not any(ch.isdecimal() for ch in v):
            raise ValueError('Use at least one letter and one number in your password')
        return v

class AccountCreate(BaseModel):
    bank_id: UUID
    account_type: Literal['checking','savings']
    label: str = Field(min_length=1, max_length=60)
    @field_validator('label', mode='before')
    @classmethod
    def clean_label(cls, v): return clean_text(v)

class HolderCreate(BaseModel):
    username: str = Field(pattern=USERNAME_RE.pattern)
    @field_validator('username', mode='before')
    @classmethod
    def normalize_username(cls, v): return lower_trim(v)

class InvitationDecision(BaseModel):
    decision: Literal['accepted','declined','cancelled']

class SavedRecipient(BaseModel):
    recipient_id: UUID
    account_id: UUID

class PaymentRequestCreate(HolderCreate):
    id: UUID
    destination_account_id: UUID
    amount_cents: int = Field(strict=True, ge=1, le=100000000)
    memo: str = Field(default='', max_length=140)
    @field_validator('memo', mode='before')
    @classmethod
    def check_memo(cls, v): return reject_hidden(v)

class PaymentRequestDecision(BaseModel):
    decision: Literal['paid', 'declined', 'cancelled']
    source_account_id: UUID | None = None

CategoryCode = Literal['food', 'household', 'transport', 'other']

class TransferCategory(BaseModel):
    category_code: CategoryCode | None

class BudgetChange(BaseModel):
    category_code: CategoryCode
    month_start: date
    limit_cents: Annotated[int, Field(strict=True, ge=1, le=100000000)] | None

class TransferReturn(BaseModel):
    reason: str = Field(min_length=1, max_length=140)
    idempotency_key: UUID
    @field_validator('reason', mode='before')
    @classmethod
    def check_reason(cls, v): return clean_text(v)

class TransferCreate(BaseModel):
    source_account_id: UUID
    destination_account_id: UUID
    amount_cents: int = Field(strict=True, ge=1, le=100000000)
    memo: str = Field(default='', max_length=140)
    @field_validator('memo', mode='before')
    @classmethod
    def check_memo(cls, v): return reject_hidden(v)
    idempotency_key: UUID

FIELD_MESSAGES = {
    'username': 'Use 3–30 lowercase letters, numbers, or underscores, starting with a letter.',
    'email': 'Enter a valid email address, like name@example.com.',
    'full_name': 'Enter your full name (2–80 characters).',
    'password': 'Use 10–128 characters with at least one letter and one number.',
    'phone': 'Enter the phone number in international format, like +15551234567.',
    'label': 'Give the account a name of 1–60 characters.',
    'memo': 'Keep the note to 140 characters or fewer.',
    'reason': 'Enter a reason of 1–140 characters.',
    'amount_cents': 'Enter an amount between $0.01 and $1,000,000.',
    'limit_cents': 'Enter a budget between $0.01 and $1,000,000.',
}

def validation_message(error: dict, path: str) -> tuple[str, str]:
    field = str(error['loc'][-1]) if error.get('loc') else ''
    if path == '/api/auth/login':
        return field, 'Enter your username or email and password.'
    if error.get('type') == 'value_error':
        return field, str(error.get('msg', '')).removeprefix('Value error, ').rstrip('.') + '.'
    return field, FIELD_MESSAGES.get(field, 'Please check this field and try again.')

async def validation_error(request: Request, exc: RequestValidationError):
    fields: dict[str, str] = {}
    for error in exc.errors():
        field, message = validation_message(error, request.url.path)
        fields.setdefault(field, message)
    return JSONResponse(status_code=422, content={'detail': next(iter(fields.values()), 'Please check your details.'),
                                                  'errors': fields})

app.add_exception_handler(RequestValidationError, validation_error)

def current_user(request: Request):
    try:
        token = request.cookies.get('paylink_session', '')
        payload = jwt.decode(token, SECRET, algorithms=['HS256'], audience='paylink', issuer='paylink-api',
                             options={'require': ['exp','sub','iat','aud','iss']})
        uid = UUID(payload['sub'])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise HTTPException(401, 'Sign in to continue')
    with pool.connection() as conn:
        user = conn.execute('SELECT id,username,email,phone,full_name FROM paylink.users WHERE id=%s', (uid,)).fetchone()
    if not user: raise HTTPException(401, 'Sign in to continue')
    return user
User = Annotated[dict, Depends(current_user)]

def session(response, uid):
    now = datetime.now(timezone.utc)
    token = jwt.encode({'sub': str(uid), 'iat': now, 'exp': now+timedelta(hours=8),
                        'aud':'paylink','iss':'paylink-api'}, SECRET, algorithm='HS256')
    response.set_cookie('paylink_session', token, httponly=True, samesite='strict', max_age=28800,
                        secure=os.getenv('COOKIE_SECURE','false').lower()=='true', path='/')

@app.get('/api/health')
def health():
    with pool.connection() as c: c.execute('SELECT 1').fetchone()
    return {'status':'ok','database':'connected','simulation':True}

TAKEN_MESSAGES = {
    'username': 'That username is already taken. Try another.',
    'email': 'An account with this email already exists. Sign in instead.',
    'phone': 'That phone number is already registered.',
}

def taken_response(fields: list[str]):
    errors_by_field = {f: TAKEN_MESSAGES[f] for f in fields}
    return JSONResponse(status_code=409, content={'detail': ' '.join(errors_by_field.values()), 'errors': errors_by_field})

@app.post('/api/auth/register', status_code=201, dependencies=[Depends(rate_limit)])
def register(body: Register, response: Response):
    with pool.connection() as c:
        existing = c.execute('''SELECT bool_or(username=%(username)s) AS username, bool_or(email=%(email)s) AS email,
            bool_or(phone=%(phone)s::text) AS phone
            FROM paylink.users WHERE username=%(username)s OR email=%(email)s OR phone=%(phone)s::text''',
            {'username': body.username, 'email': body.email, 'phone': body.phone}).fetchone()
    taken = [f for f in ('username', 'email', 'phone') if existing and existing[f]]
    if taken: return taken_response(taken)
    hashed = ph.hash(body.password)
    try:
        with pool.connection() as c:
            row = c.execute('''INSERT INTO paylink.users(username,email,phone,full_name,password_hash)
                VALUES(%s,%s,%s,%s,%s) RETURNING id,username,full_name''',
                (body.username,body.email,body.phone,body.full_name,hashed)).fetchone()
            bank = c.execute('SELECT id FROM paylink.banks ORDER BY name,id LIMIT 1').fetchone()
            if not bank:
                raise HTTPException(503, 'Account setup is temporarily unavailable. Please try again later.')
            # The profile, funded account and first ownership row commit together.
            c.execute('SELECT paylink.open_account(%s,%s,%s,%s)',
                      (row['id'], bank['id'], 'checking', 'Everyday checking'))
    except errors.UniqueViolation as e:
        constraint = e.diag.constraint_name or ''
        return taken_response([f for f in ('username', 'email', 'phone') if constraint == f'users_{f}_key'] or ['username'])
    except (errors.CheckViolation, errors.RaiseException, errors.ForeignKeyViolation):
        raise HTTPException(503, 'Account setup is temporarily unavailable. Please try again later.')
    session(response,row['id'])
    return row

@app.post('/api/auth/login', dependencies=[Depends(rate_limit)])
def login(body: Login, response: Response):
    with pool.connection() as c:
        row = c.execute('SELECT * FROM paylink.users WHERE username=%s OR email=%s',
                        (body.username.lower().strip(),body.username.lower().strip())).fetchone()
    try: ph.verify(row['password_hash'] if row else DUMMY_HASH, body.password)
    except VerificationError: raise HTTPException(401,'Incorrect username or password')
    if not row: raise HTTPException(401,'Incorrect username or password')
    session(response,row['id'])
    return {'id':row['id'],'username':row['username'],'full_name':row['full_name']}

@app.post('/api/auth/demo', dependencies=[Depends(rate_limit)])
def demo_login(body: DemoLogin, response: Response):
    # Explicitly public synthetic profiles only. Regular users still require
    # /auth/login; passwords and existing balances are never changed here.
    if os.getenv('PUBLIC_DEMO_ENABLED', 'false').lower() != 'true':
        raise HTTPException(404, 'Quick test sign-in is not enabled')
    with pool.connection() as c:
        row = c.execute('SELECT id,username,full_name FROM paylink.users WHERE username=%s',
                        (body.username,)).fetchone()
    if not row or (body.username == 'dheeraj' and row['id'] != DHEERAJ_DEMO_ID):
        raise HTTPException(503, 'Test profile is temporarily unavailable')
    session(response, row['id'])
    return row

@app.post('/api/auth/logout')
def logout(response: Response):
    response.delete_cookie('paylink_session',path='/')
    return {'ok':True}

@app.get('/api/me')
def me(user: User): return user

ACCOUNT_SQL = '''SELECT a.id,a.label,a.account_type,a.balance_cents,a.active,
    right(a.account_number,4) AS last4,b.name AS bank_name,
    (SELECT count(*) FROM paylink.account_holders h2 WHERE h2.account_id=a.id) AS holder_count
    FROM paylink.bank_accounts a JOIN paylink.banks b ON b.id=a.bank_id
    JOIN paylink.account_holders h ON h.account_id=a.id WHERE h.user_id=%s ORDER BY a.created_at,a.id'''

@app.get('/api/accounts')
def accounts(user: User):
    with pool.connection() as c: return c.execute(ACCOUNT_SQL,(user['id'],)).fetchall()

@app.get('/api/banks')
def banks(user: User):
    with pool.connection() as c: return c.execute('SELECT id,name FROM paylink.banks ORDER BY name').fetchall()

@app.post('/api/accounts',status_code=201)
def open_account(body:AccountCreate,user:User):
    try:
        with pool.connection() as c:
            result = c.execute('SELECT paylink.open_account(%s,%s,%s,%s) AS id',
                                (user['id'],body.bank_id,body.account_type,body.label.strip())).fetchone()
        return result
    except (errors.RaiseException,errors.CheckViolation,errors.ForeignKeyViolation) as e:
        raise HTTPException(400, e.diag.message_primary if isinstance(e,errors.RaiseException) else 'Invalid account details')

@app.get('/api/recipients')
def recipients(user:User,q:Annotated[str, Query(max_length=254)]=''):
    if len(q.strip())<2: return []
    # Exact matching avoids exposing a public customer directory.
    with pool.connection() as c:
        return c.execute('''SELECT u.id,u.username,u.full_name,a.id AS account_id,b.name AS bank_name,
          right(a.account_number,4) AS last4, a.account_type,
          (SELECT count(*) FROM paylink.account_holders h2 WHERE h2.account_id=a.id) AS holder_count
          FROM paylink.users u
          JOIN paylink.account_holders h ON h.user_id=u.id JOIN paylink.bank_accounts a ON a.id=h.account_id
          JOIN paylink.banks b ON b.id=a.bank_id
          WHERE (u.username=%s OR u.email=%s OR u.phone=%s) AND u.id<>%s AND a.active
          ORDER BY a.created_at LIMIT 8''',(q.lower().strip(),q.lower().strip(),q.strip(),user['id'])).fetchall()

@app.get('/api/saved-recipients')
def saved_recipients(user: User):
    with pool.connection() as c:
        return c.execute('''SELECT u.id,u.username,u.full_name,a.id AS account_id,b.name AS bank_name,
            right(a.account_number,4) AS last4,a.account_type,
            (SELECT count(*) FROM paylink.account_holders h WHERE h.account_id=a.id) AS holder_count
            FROM paylink.saved_recipients s
            JOIN paylink.users u ON u.id=s.recipient_id
            JOIN paylink.bank_accounts a ON a.id=s.account_id
            JOIN paylink.banks b ON b.id=a.bank_id
            WHERE s.user_id=%s AND a.active ORDER BY u.full_name, u.id, a.id''', (user['id'],)).fetchall()

@app.post('/api/saved-recipients', status_code=201)
def save_recipient(body: SavedRecipient, user: User):
    with pool.connection() as c:
        available = c.execute('''SELECT 1 FROM paylink.account_holders h
            JOIN paylink.bank_accounts a ON a.id=h.account_id
            WHERE h.user_id=%s AND h.account_id=%s AND h.user_id<>%s AND a.active''',
            (body.recipient_id, body.account_id, user['id'])).fetchone()
        if available is None:
            raise HTTPException(404, 'Recipient account is unavailable')
        c.execute('''INSERT INTO paylink.saved_recipients (user_id,recipient_id,account_id)
            VALUES (%s,%s,%s) ON CONFLICT DO NOTHING''', (user['id'], body.recipient_id, body.account_id))
    return {'saved': True}

@app.delete('/api/saved-recipients/{recipient_id}/{account_id}')
def remove_saved_recipient(recipient_id: UUID, account_id: UUID, user: User):
    with pool.connection() as c:
        c.execute('DELETE FROM paylink.saved_recipients WHERE (user_id,recipient_id,account_id)=(%s,%s,%s)',
                  (user['id'], recipient_id, account_id))
    return {'saved': False}

@app.get('/api/payment-requests')
def payment_requests(user: User):
    with pool.connection() as c:
        return c.execute('''SELECT r.*, requester.full_name AS requester_name, payer.full_name AS payer_name,
            a.label AS destination_label
            FROM paylink.payment_requests r
            JOIN paylink.users requester ON requester.id=r.requester_id
            JOIN paylink.users payer ON payer.id=r.payer_id
            JOIN paylink.bank_accounts a ON a.id=r.destination_account_id
            WHERE r.requester_id=%s OR r.payer_id=%s
            ORDER BY (r.status='pending') DESC, r.created_at DESC, r.id DESC LIMIT 100''',
            (user['id'], user['id'])).fetchall()

@app.post('/api/payment-requests', status_code=201)
def create_payment_request(body: PaymentRequestCreate, user: User):
    with pool.connection() as c:
        row = c.execute('''INSERT INTO paylink.payment_requests
            (id, requester_id, payer_id, destination_account_id, amount_cents, memo)
            SELECT %s, h.user_id, payer.id, a.id, %s, %s
            FROM paylink.account_holders h
            JOIN paylink.bank_accounts a ON a.id=h.account_id
            JOIN paylink.users payer ON payer.username=%s AND payer.id<>h.user_id
            WHERE h.user_id=%s AND a.id=%s AND a.active
            ON CONFLICT (id) DO NOTHING RETURNING *''', (body.id, body.amount_cents, body.memo, body.username,
            user['id'], body.destination_account_id)).fetchone()
        if row is None:
            row = c.execute('''SELECT r.* FROM paylink.payment_requests r
                JOIN paylink.users payer ON payer.id=r.payer_id
                WHERE r.id=%s AND r.requester_id=%s AND payer.username=%s
                  AND r.destination_account_id=%s AND r.amount_cents=%s AND r.memo=%s''',
                (body.id, user['id'], body.username, body.destination_account_id, body.amount_cents, body.memo)).fetchone()
        if row is None:
            raise HTTPException(409, 'Choose your active account and a different registered user')
    return row

@app.post('/api/payment-requests/{request_id}/decision')
def decide_payment_request(request_id: UUID, body: PaymentRequestDecision, user: User):
    try:
        with pool.connection() as c:
            return c.execute('SELECT * FROM paylink.resolve_payment_request(%s,%s,%s,%s)',
                             (user['id'], request_id, body.source_account_id, body.decision)).fetchone()
    except errors.RaiseException as e:
        raise HTTPException(409, e.diag.message_primary)
    except errors.CheckViolation:
        raise HTTPException(409, 'Payment exceeds an account limit')

@app.get('/api/accounts/{account_id}/holders')
def account_owners(account_id:UUID,user:User):
    with pool.connection() as c:
        if not c.execute('SELECT 1 FROM paylink.account_holders WHERE account_id=%s AND user_id=%s',
                         (account_id,user['id'])).fetchone():
            raise HTTPException(404,'Account not found')
        return c.execute('''SELECT u.full_name,u.username,h.joined_at FROM paylink.account_holders h
          JOIN paylink.users u ON u.id=h.user_id WHERE h.account_id=%s ORDER BY h.joined_at,u.id''',
                         (account_id,)).fetchall()

@app.post('/api/accounts/{account_id}/leave')
def leave_account(account_id:UUID,user:User):
    try:
        with pool.connection() as c:
            c.execute('SELECT paylink.leave_account(%s,%s)', (user['id'], account_id))
    except errors.RaiseException as e:
        raise HTTPException(409, e.diag.message_primary)
    return {'left': True, 'account_id': str(account_id)}

@app.post('/api/transfers',status_code=201)
def send(body:TransferCreate,user:User,background:BackgroundTasks):
    try:
        with pool.connection() as c:
            row = c.execute('SELECT * FROM paylink.execute_transfer(%s,%s,%s,%s,%s,%s)',
                (user['id'],body.source_account_id,body.destination_account_id,body.amount_cents,body.memo,body.idempotency_key)).fetchone()
    except errors.RaiseException as e: raise HTTPException(409,e.diag.message_primary)
    except errors.CheckViolation: raise HTTPException(409,'Transfer exceeds an account limit')
    background.add_task(notifications.enqueue, "transfer", row["id"])
    return row

@app.get('/api/account-invitations')
def invitations(user:User):
    with pool.connection() as c:
        return c.execute('''SELECT i.*,a.label AS account_label,b.name AS bank_name,
          sender.full_name AS inviter_name,sender.username AS inviter_username,
          recipient.full_name AS invitee_name,recipient.username AS invitee_username
          FROM paylink.list_account_invitations(%s) i
          JOIN paylink.bank_accounts a ON a.id=i.account_id JOIN paylink.banks b ON b.id=a.bank_id
          JOIN paylink.users sender ON sender.id=i.inviter_id
          JOIN paylink.users recipient ON recipient.id=i.invitee_id''', (user['id'],)).fetchall()

@app.post('/api/accounts/{account_id}/invitations',status_code=201)
def invite(account_id:UUID,body:HolderCreate,user:User,background:BackgroundTasks):
    try:
        with pool.connection() as c:
            row = c.execute('SELECT * FROM paylink.send_account_invitation(%s,%s,%s)',
                             (user['id'],account_id,body.username)).fetchone()
    except errors.RaiseException as e: raise HTTPException(409,e.diag.message_primary)
    background.add_task(notifications.enqueue, "invitation", row["id"])
    return row

@app.post('/api/account-invitations/{invitation_id}/decision')
def decide_invitation(invitation_id:UUID,body:InvitationDecision,user:User):
    try:
        with pool.connection() as c:
            return c.execute('SELECT * FROM paylink.decide_account_invitation(%s,%s,%s)',
                             (user['id'],invitation_id,body.decision)).fetchone()
    except errors.RaiseException as e: raise HTTPException(409,e.diag.message_primary)

@app.post('/api/transfers/{transfer_id}/return',status_code=201)
def return_transfer(transfer_id:UUID,body:TransferReturn,user:User):
    try:
        with pool.connection() as c:
            return c.execute('SELECT * FROM paylink.return_transfer(%s,%s,%s,%s)',
                             (user['id'],transfer_id,body.reason,body.idempotency_key)).fetchone()
    except errors.RaiseException as e: raise HTTPException(409,e.diag.message_primary)
    except errors.CheckViolation: raise HTTPException(409,'Transfer exceeds an account limit')

@app.get('/api/transfers/{transfer_id}/detail')
def transfer_detail(transfer_id: UUID, user: User):
    with pool.connection() as c:
        row = c.execute('''SELECT detail.*, category.category_code
            FROM paylink.transfer_detail(%s,%s) detail
            LEFT JOIN paylink.transfer_categories category ON category.transfer_id=detail.transfer_id
                AND category.user_id=%s''', (user['id'], transfer_id, user['id'])).fetchone()
    if row is None:
        raise HTTPException(404, 'Transfer not found')
    return row

@app.get('/api/spending-categories')
def spending_categories(user: User):
    with pool.connection() as c:
        return c.execute('''SELECT category.code, category.label, coalesce(sum(t.amount_cents),0)::bigint AS total_cents
            FROM paylink.spending_categories category
            LEFT JOIN paylink.transfer_categories chosen ON chosen.category_code=category.code AND chosen.user_id=%s
            LEFT JOIN paylink.transfers t ON t.id=chosen.transfer_id
            GROUP BY category.code,category.label ORDER BY category.label''', (user['id'],)).fetchall()

def budget_month():
    return datetime.now(ZoneInfo('America/Chicago')).date().replace(day=1)

BUDGET_SQL = '''WITH bounds AS (SELECT %s::date AS month_start),
    spending AS (
        SELECT tag.category_code, sum(t.amount_cents)::bigint AS spent_cents
        FROM paylink.transfer_categories tag
        JOIN paylink.transfers t ON t.id=tag.transfer_id
        CROSS JOIN bounds
        WHERE tag.user_id=%s
          AND t.created_at >= bounds.month_start::timestamp AT TIME ZONE 'America/Chicago'
          AND t.created_at < (bounds.month_start + interval '1 month') AT TIME ZONE 'America/Chicago'
        GROUP BY tag.category_code
    )
    SELECT category.code, category.label, coalesce(spending.spent_cents, 0) AS spent_cents,
           budget.limit_cents
    FROM paylink.spending_categories category
    CROSS JOIN bounds
    LEFT JOIN spending ON spending.category_code=category.code
    LEFT JOIN paylink.monthly_budgets budget
        ON budget.user_id=%s AND budget.month_start=bounds.month_start AND budget.category_code=category.code
    ORDER BY category.label'''

@app.get('/api/spending-budgets')
def spending_budgets(user: User):
    month = budget_month()
    with pool.connection() as c:
        categories = c.execute(BUDGET_SQL, (month, user['id'], user['id'])).fetchall()
    return {'month_start': month, 'categories': categories}

@app.post('/api/spending-budgets')
def change_spending_budget(body: BudgetChange, user: User):
    if body.month_start != budget_month():
        raise HTTPException(409, 'The budget month has changed. Refresh to edit this month.')
    key = (user['id'], body.month_start, body.category_code)
    with pool.connection() as c:
        if body.limit_cents is None:
            c.execute('''DELETE FROM paylink.monthly_budgets
                WHERE (user_id, month_start, category_code)=(%s,%s,%s)''', key)
        else:
            c.execute('''INSERT INTO paylink.monthly_budgets (user_id,month_start,category_code,limit_cents)
                VALUES (%s,%s,%s,%s) ON CONFLICT (user_id,month_start,category_code)
                DO UPDATE SET limit_cents=excluded.limit_cents''', (*key, body.limit_cents))
    return {'limit_cents': body.limit_cents}

@app.post('/api/transfers/{transfer_id}/category')
def categorize_transfer(transfer_id: UUID, body: TransferCategory, user: User):
    with pool.connection() as c:
        allowed = c.execute('''SELECT 1 FROM paylink.transfers t
            WHERE t.id=%s AND EXISTS (SELECT 1 FROM paylink.account_holders
                WHERE user_id=%s AND account_id=t.source_account_id)
            AND NOT EXISTS (SELECT 1 FROM paylink.account_holders
                WHERE user_id=%s AND account_id=t.destination_account_id)''',
            (transfer_id, user['id'], user['id'])).fetchone()
        if allowed is None:
            raise HTTPException(404, 'Only outgoing payments can be categorized')
        if body.category_code is None:
            c.execute('DELETE FROM paylink.transfer_categories WHERE user_id=%s AND transfer_id=%s',
                      (user['id'], transfer_id))
        else:
            c.execute('''INSERT INTO paylink.transfer_categories (user_id,transfer_id,category_code)
                VALUES (%s,%s,%s) ON CONFLICT (user_id,transfer_id)
                DO UPDATE SET category_code=excluded.category_code''', (user['id'], transfer_id, body.category_code))
    return {'category_code': body.category_code}

HISTORY_SQL = '''WITH mine AS (SELECT account_id FROM paylink.account_holders WHERE user_id=%s),
 candidates AS (
 SELECT t.id,t.created_at FROM mine m CROSS JOIN LATERAL (
   SELECT id,created_at FROM paylink.transfers WHERE source_account_id=m.account_id
   ORDER BY created_at DESC,id DESC LIMIT 200) t
 UNION
 SELECT t.id,t.created_at FROM mine m CROSS JOIN LATERAL (
   SELECT id,created_at FROM paylink.transfers WHERE destination_account_id=m.account_id
   ORDER BY created_at DESC,id DESC LIMIT 200) t),
 recent AS (SELECT id,created_at FROM candidates ORDER BY created_at DESC,id DESC LIMIT 200)
 SELECT t.id,t.amount_cents,t.memo,t.created_at,t.source_account_id,t.destination_account_id,
 CASE WHEN t.source_account_id IN(SELECT account_id FROM mine) AND t.destination_account_id IN(SELECT account_id FROM mine)
 THEN 'internal' WHEN t.source_account_id IN(SELECT account_id FROM mine) THEN 'sent' ELSE 'received' END AS direction,
 s.label AS source_label,d.label AS destination_label,
 COALESCE((SELECT u.full_name FROM paylink.account_holders h JOIN paylink.users u ON u.id=h.user_id
 WHERE h.account_id=CASE WHEN t.source_account_id IN(SELECT account_id FROM mine)
 THEN t.destination_account_id ELSE t.source_account_id END ORDER BY h.joined_at,u.id LIMIT 1),'Account') AS counterparty
 FROM recent r JOIN paylink.transfers t ON t.id=r.id
 JOIN paylink.bank_accounts s ON s.id=t.source_account_id
 JOIN paylink.bank_accounts d ON d.id=t.destination_account_id
 ORDER BY t.created_at DESC,t.id DESC LIMIT 200'''

HISTORY_MINE = 'WITH mine AS (SELECT account_id FROM paylink.account_holders WHERE user_id=%s),'
LOOKUP_SQL = HISTORY_MINE + '''
 scoped AS (
   SELECT t.*,
          t.source_account_id IN(SELECT account_id FROM mine) AS outgoing,
          t.destination_account_id IN(SELECT account_id FROM mine) AS incoming
   FROM paylink.transfers t WHERE t.id=%s
     AND (t.source_account_id IN(SELECT account_id FROM mine)
          OR t.destination_account_id IN(SELECT account_id FROM mine)))
 SELECT t.amount_cents,t.created_at,
        CASE WHEN t.outgoing AND t.incoming THEN 'internal'
             WHEN t.outgoing THEN 'sent' ELSE 'received' END AS direction,
        COALESCE((SELECT u.full_name
          FROM paylink.account_holders h JOIN paylink.users u ON u.id=h.user_id
          WHERE h.account_id=CASE WHEN t.outgoing THEN t.destination_account_id ELSE t.source_account_id END
          ORDER BY h.joined_at,u.id LIMIT 1),'Account') AS counterparty
 FROM scoped t'''

PERIOD_SCOPE = HISTORY_MINE + '''
 relevant AS (
   SELECT t.id, t.amount_cents,
     t.source_account_id IN(SELECT account_id FROM mine) AS outgoing,
     t.destination_account_id IN(SELECT account_id FROM mine) AS incoming
   FROM paylink.transfers t WHERE t.created_at >= %s AND t.created_at <= %s
     AND (t.source_account_id IN(SELECT account_id FROM mine)
          OR t.destination_account_id IN(SELECT account_id FROM mine)))'''

PERIOD_SQL = PERIOD_SCOPE + '''
 SELECT coalesce(sum(amount_cents) FILTER(WHERE outgoing AND NOT incoming),0)::bigint AS sent,
        coalesce(sum(amount_cents) FILTER(WHERE incoming AND NOT outgoing),0)::bigint AS received
 FROM relevant'''

CATEGORY_SPENDING_SQL = PERIOD_SCOPE + '''
 SELECT coalesce(category.label, 'Uncategorized') AS label, sum(t.amount_cents)::bigint AS amount_cents
 FROM relevant t
 LEFT JOIN paylink.transfer_categories tag ON tag.transfer_id=t.id AND tag.user_id=%s
 LEFT JOIN paylink.spending_categories category ON category.code=tag.category_code
 WHERE t.outgoing AND NOT t.incoming
 GROUP BY category.label ORDER BY amount_cents DESC, label'''

TRANSFER_SEARCH_SQL = '''WITH mine AS (SELECT account_id FROM paylink.account_holders WHERE user_id=%(uid)s),
 scoped AS (
   SELECT t.id, t.amount_cents, t.memo, t.created_at, t.source_account_id, t.destination_account_id,
          t.source_account_id IN(SELECT account_id FROM mine) AS outgoing,
          t.destination_account_id IN(SELECT account_id FROM mine) AS incoming
   FROM paylink.transfers t WHERE t.created_at >= %(start)s AND t.created_at <= %(end)s
     AND (t.source_account_id IN(SELECT account_id FROM mine)
          OR t.destination_account_id IN(SELECT account_id FROM mine))),
 labeled AS (
   SELECT t.*, CASE WHEN t.outgoing AND t.incoming THEN 'internal'
                    WHEN t.outgoing THEN 'sent' ELSE 'received' END AS direction,
     COALESCE((SELECT u.full_name FROM paylink.account_holders h JOIN paylink.users u ON u.id=h.user_id
       WHERE h.account_id=CASE WHEN t.outgoing THEN t.destination_account_id ELSE t.source_account_id END
       ORDER BY h.joined_at,u.id LIMIT 1),'Account') AS counterparty,
     (SELECT c.label FROM paylink.transfer_categories tag JOIN paylink.spending_categories c ON c.code=tag.category_code
       WHERE tag.transfer_id=t.id AND tag.user_id=%(uid)s) AS category
   FROM scoped t)
 SELECT amount_cents, memo, created_at, direction, counterparty, category,
        count(*) OVER () AS match_count, sum(amount_cents) OVER ()::bigint AS match_total
 FROM labeled
 WHERE (%(direction)s::text IS NULL OR direction=%(direction)s)
   AND (%(counterparty)s::text IS NULL OR counterparty ILIKE '%%' || %(counterparty)s || '%%')
   AND (%(category)s::text IS NULL OR category ILIKE %(category)s)
 ORDER BY created_at DESC LIMIT %(limit)s'''

def paybot_data_tools(conn, uid, tz):
    """Read-only queries Bedrock may request; each one is scoped to the signed-in user."""
    today = datetime.now(tz).date()

    def day_range(start_date, end_date, default_start):
        end = date.fromisoformat(end_date) if end_date else today
        start = date.fromisoformat(start_date) if start_date else default_start
        if start > end:
            raise ValueError('start_date is after end_date')
        return (datetime.combine(start, datetime.min.time(), tz),
                datetime.combine(end + timedelta(days=1), datetime.min.time(), tz) - timedelta(microseconds=1))

    def get_accounts():
        facts = paybot.balance_facts(conn.execute(ACCOUNT_SQL, (uid,)).fetchall(), '')
        return {key: facts[key] for key in ('total', 'personal', 'joint', 'accounts')}

    def search_transfers(start_date=None, end_date=None, direction=None, counterparty=None, category=None, limit=10):
        if direction not in (None, 'sent', 'received', 'internal'):
            raise ValueError('direction must be sent, received, or internal')
        start, end = day_range(start_date, end_date, date(2000, 1, 1))
        rows = conn.execute(TRANSFER_SEARCH_SQL, {
            'uid': uid, 'start': start, 'end': end, 'direction': direction, 'limit': min(max(int(limit), 1), 25),
            'counterparty': (counterparty or '').strip() or None, 'category': (category or '').strip() or None,
        }).fetchall()
        return {'match_count': rows[0]['match_count'] if rows else 0,
                'match_total': paybot.money(rows[0]['match_total'] if rows else 0),
                'transfers': [{**paybot.transfer_facts(row, tz), 'memo': row['memo'], 'category': row['category']}
                              for row in rows]}

    def get_period_totals(start_date=None, end_date=None):
        totals = conn.execute(PERIOD_SQL, (uid, *day_range(start_date, end_date, today.replace(day=1)))).fetchone()
        return {'sent': paybot.money(totals['sent']), 'received': paybot.money(totals['received'])}

    def get_spending_by_category(start_date=None, end_date=None):
        rows = conn.execute(CATEGORY_SPENDING_SQL, (uid, *day_range(start_date, end_date, today.replace(day=1)), uid)).fetchall()
        return {'categories': [{'label': row['label'], 'amount': paybot.money(row['amount_cents'])} for row in rows],
                'note': paybot.CATEGORY_NOTE}

    def get_monthly_budgets():
        month = budget_month()
        rows = conn.execute(BUDGET_SQL, (month, uid, uid)).fetchall()
        return {'month': month.isoformat()[:7], 'categories': [
            {'label': row['label'], 'spent': paybot.money(row['spent_cents']),
             **({'limit': paybot.money(row['limit_cents']),
                 'left': paybot.money(max(row['limit_cents'] - row['spent_cents'], 0))} if row['limit_cents'] else {})}
            for row in rows if row['limit_cents'] or row['spent_cents']]}

    def get_top_counterparties():
        return {'counterparties': paybot.counterparty_facts(conn.execute(HISTORY_SQL, (uid,)).fetchall())}

    return {fn.__name__: fn for fn in (get_accounts, search_transfers, get_period_totals,
                                       get_spending_by_category, get_monthly_budgets, get_top_counterparties)}

@app.get('/api/transfers')
def history(user:User):
    with pool.connection() as c: return c.execute(HISTORY_SQL,(user['id'],)).fetchall()

@app.post('/api/paybot', dependencies=[Depends(rate_limit)])
def ask_paybot(body: paybot.PayBotQuestion, user: User):
    try:
        tz = ZoneInfo(body.time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        raise HTTPException(422, 'Unrecognized time zone') from None
    kind, value = paybot.understand(body.question)
    engine = paybot.provider()
    if isinstance(engine, paybot.BedrockProvider) and kind not in paybot.HOW_TO and kind != 'lookup':
        with pool.connection() as conn:
            conn.execute('SET TRANSACTION READ ONLY')
            result = paybot.ask_with_data_tools(engine.client, engine.model, body.question,
                                                paybot_data_tools(conn, user['id'], tz), datetime.now(tz).date().isoformat())
        if result:
            return {'answer': result[0], 'display': None, 'provider': 'bedrock', 'sources': result[1]}
        engine = paybot.LocalProvider()
    if kind in paybot.GUIDES or (kind == 'lookup' and value is None):
        return {'answer': paybot.LocalProvider().answer(body.question, 'lookup_help' if kind == 'lookup' else kind, None)}
    recent_activity = None
    with pool.connection() as conn:
        conn.execute('SET TRANSACTION READ ONLY')
        uid = user['id']
        if kind == 'balances':
            facts = paybot.balance_facts(conn.execute(ACCOUNT_SQL, (uid,)).fetchall(), value)
        elif kind == 'lookup':
            facts = [paybot.transfer_facts(row, tz) for row in conn.execute(LOOKUP_SQL, (uid, value)).fetchall()]
        elif kind in ('period', 'category_spending'):
            now = datetime.now(tz)
            bounds = (uid, paybot.period_start(now, value), now)
            person = paybot.named_counterparty(body.question) if kind == 'period' else None
            if person:
                def total(direction):
                    row = conn.execute(TRANSFER_SEARCH_SQL, {'uid': uid, 'start': bounds[1], 'end': now, 'direction': direction,
                                                             'counterparty': person, 'category': None, 'limit': 1}).fetchone()
                    return (row['match_total'], row['counterparty']) if row else (0, None)
                (sent, to), (received, sender) = total('sent'), total('received')
                facts = {'period': value, 'sent': paybot.money(sent), 'received': paybot.money(received),
                         'counterparty': to or sender or person.title()}
            elif kind == 'period':
                totals = conn.execute(PERIOD_SQL, bounds).fetchone()
                facts = {'period': value, 'sent': paybot.money(totals['sent']), 'received': paybot.money(totals['received'])}
            else:
                rows = conn.execute(CATEGORY_SPENDING_SQL, (*bounds, uid)).fetchall()
                facts = {'period': value, 'categories': [
                    {'label': row['label'], 'amount': paybot.money(row['amount_cents'])} for row in rows
                ]}
        elif kind == 'budgets':
            budgets = paybot_data_tools(conn, uid, tz)['get_monthly_budgets']()
            facts = {'month': datetime.strptime(budgets['month'], '%Y-%m').strftime('%B %Y'),
                     'categories': [row for row in budgets['categories'] if 'limit' in row]}
        else:
            rows = conn.execute(HISTORY_SQL, (uid,)).fetchall()
            facts = paybot.counterparty_facts(rows) if kind == 'counterparties' else [paybot.transfer_facts(row, tz) for row in rows[:5]]
            if kind == 'recent' and isinstance(engine, paybot.GroqProvider):
                recent_activity = paybot.groq_recent_activity(rows, tz)
    answer = (engine.answer(body.question, kind, facts, recent_activity=recent_activity)
              if isinstance(engine, paybot.GroqProvider) else engine.answer(body.question, kind, facts))
    display = paybot.answer_display(kind, facts)
    if display and answer != paybot.LocalProvider().answer(body.question, kind, facts):
        display['summary'] = answer
    return {'answer': answer, 'display': display, 'provider': (
        'groq' if getattr(engine, 'used_groq', False)
        else 'bedrock' if getattr(engine, 'used_bedrock', False) else 'local')}

@app.get('/api/activity.csv')
def export(user:User):
    rows=history(user)
    output=io.StringIO()
    writer=csv.writer(output)
    writer.writerow(['id','date','direction','amount_usd','counterparty','memo'])
    def safe(v):
        s=str(v)
        return "'"+s if s.startswith(('=','+','-','@','\t','\r')) else s
    for r in rows:
        writer.writerow([r['id'],r['created_at'],r['direction'],f"{r['amount_cents']//100}.{r['amount_cents']%100:02d}",safe(r['counterparty']),safe(r['memo'])])
    return StreamingResponse(iter([output.getvalue()]),media_type='text/csv',
        headers={'Content-Disposition':'attachment; filename="paylink-activity.csv"'})

SET_LOCAL_TIME_ZONE = "SELECT set_config('TimeZone', %s, true)"

@app.get('/api/insights/report')
def insight_report(user:User, days:Annotated[int,Query(ge=7,le=90)]=30, account_id:UUID|None=None,
                   time_zone: Annotated[str | None, Query(min_length=1,max_length=100)] = None):
    """Complete scoped cash-flow aggregates, independent of the history page limit."""
    if days not in (7,30,90): raise HTTPException(422,'Choose 7, 30 or 90 days')
    with pool.connection() as c:
        if time_zone is not None:
            try: c.execute(SET_LOCAL_TIME_ZONE,(time_zone,))
            except errors.InvalidParameterValue:
                raise HTTPException(422,'Unrecognized time zone') from None
        if account_id and not c.execute('SELECT 1 FROM paylink.account_holders WHERE user_id=%s AND account_id=%s',(user['id'],account_id)).fetchone():
            raise HTTPException(404,'Account not found')
        bounds=c.execute("SELECT current_date AS today, current_date-(%s-1) AS start",(days,)).fetchone()
        scoped='''WITH mine AS (SELECT account_id FROM paylink.account_holders WHERE user_id=%s),
          scoped AS MATERIALIZED (
            SELECT t.amount_cents,t.created_at::date AS day,
              CASE WHEN t.source_account_id IN (SELECT account_id FROM mine) THEN 'sent' ELSE 'received' END AS direction,
              CASE WHEN t.source_account_id IN (SELECT account_id FROM mine) THEN t.destination_account_id ELSE t.source_account_id END AS other
            FROM paylink.transfers t
            WHERE t.created_at>=current_date-(%s*2-1) AND t.created_at<current_date+interval '1 day'
            AND ((t.source_account_id IN (SELECT account_id FROM mine)) <> (t.destination_account_id IN (SELECT account_id FROM mine)))
            AND (%s::uuid IS NULL OR t.source_account_id=%s OR t.destination_account_id=%s)) '''
        params=(user['id'],days,account_id,account_id,account_id)
        rows=c.execute(scoped+'''SELECT day,count(*) AS transfer_count,
          coalesce(sum(amount_cents) FILTER(WHERE direction='sent'),0)::bigint AS sent_cents,
          coalesce(sum(amount_cents) FILTER(WHERE direction='received'),0)::bigint AS received_cents
          FROM scoped GROUP BY day ORDER BY day''',params).fetchall()
        people=c.execute(scoped+'''SELECT a.label AS name,s.direction,count(*) AS transfer_count,
          sum(s.amount_cents)::bigint AS amount_cents FROM scoped s JOIN paylink.bank_accounts a ON a.id=s.other
          WHERE s.day>=current_date-(%s-1) GROUP BY a.id,a.label,s.direction ORDER BY amount_cents DESC,a.id LIMIT 6''',params+(days,)).fetchall()
    by_day={row['day']:row for row in rows}
    daily=[by_day.get(bounds['start']+timedelta(days=i),{'day':bounds['start']+timedelta(days=i),'transfer_count':0,'sent_cents':0,'received_cents':0}) for i in range(days)]
    def totals(items):
        items=list(items)
        return {key:sum(int(r[key]) for r in items) for key in ('transfer_count','sent_cents','received_cents')}
    return {'period':{'start':bounds['start'],'end':bounds['today'],'days':days},'daily':daily,
            'summary':totals(daily),'previous':totals(r for r in rows if r['day']<bounds['start']),
            'counterparties':people}

@app.get('/api/insights')
def insights(user:User, time_zone: Annotated[str | None, Query(min_length=1, max_length=100)] = None):
    with pool.connection() as c:
        if time_zone is not None:
            try:
                c.execute(SET_LOCAL_TIME_ZONE, (time_zone,))
            except errors.InvalidParameterValue:
                raise HTTPException(422, 'Unrecognized time zone') from None
        monthly=c.execute('''WITH mine AS(SELECT account_id FROM paylink.account_holders WHERE user_id=%s)
          SELECT count(*) AS transfer_count,
          coalesce(sum(amount_cents) FILTER(WHERE source_account_id IN(SELECT account_id FROM mine)
           AND destination_account_id NOT IN(SELECT account_id FROM mine)),0)::bigint AS sent_cents,
          coalesce(sum(amount_cents) FILTER(WHERE destination_account_id IN(SELECT account_id FROM mine)
           AND source_account_id NOT IN(SELECT account_id FROM mine)),0)::bigint AS received_cents
          FROM paylink.transfers WHERE created_at>=date_trunc('month',now())
          AND (source_account_id IN(SELECT account_id FROM mine) OR destination_account_id IN(SELECT account_id FROM mine))''',(user['id'],)).fetchone()
        weekly=c.execute('''WITH days AS(SELECT generate_series(current_date-6,current_date,'1 day')::date AS day),
          mine AS(SELECT account_id FROM paylink.account_holders WHERE user_id=%s),
          relevant AS MATERIALIZED (
            SELECT t.id,t.amount_cents,t.created_at,t.source_account_id,t.destination_account_id
            FROM mine m JOIN paylink.transfers t ON t.source_account_id=m.account_id
            WHERE t.created_at>=current_date-6 AND t.created_at<current_date+interval '1 day'
            UNION
            SELECT t.id,t.amount_cents,t.created_at,t.source_account_id,t.destination_account_id
            FROM mine m JOIN paylink.transfers t ON t.destination_account_id=m.account_id
            WHERE t.created_at>=current_date-6 AND t.created_at<current_date+interval '1 day')
          SELECT days.day,coalesce(sum(t.amount_cents) FILTER(WHERE t.source_account_id IN(SELECT account_id FROM mine)),0)::bigint AS sent,
          coalesce(sum(t.amount_cents) FILTER(WHERE t.destination_account_id IN(SELECT account_id FROM mine)),0)::bigint AS received
          FROM days LEFT JOIN relevant t ON t.created_at>=days.day AND t.created_at<days.day+interval '1 day'
          GROUP BY days.day ORDER BY days.day''',(user['id'],)).fetchall()
    return {'monthly':monthly,'weekly':weekly}

@app.get('/api/workspace')
def workspace(user: User, time_zone: Annotated[str | None, Query(min_length=1, max_length=100)] = None):
    # Bootstrap once, rather than /me followed by four authenticated requests.
    # Reuse the existing user-scoped queries; no client balance/identity cache.
    return {
        'user': user,
        'accounts': accounts(user),
        'transfers': history(user),
        'invitations': invitations(user),
        'insights': insights(user, time_zone),
    }
