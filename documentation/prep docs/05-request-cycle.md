# 5. Request cycle - how a click becomes database rows

## First: what is a SQL transaction? (zero-knowledge version)

A **transaction** is a box of SQL statements that the database treats as **one
unit**:

- `BEGIN` - open the box.
- run statements (subtract money, add money, write receipt ...).
- `COMMIT` - make **all** of them permanent at once, **or**
- `ROLLBACK` - if anything fails, **undo all of them** as if nothing happened.

The four guarantees are called **ACID**:

| Letter | Meaning | PayLink example |
|---|---|---|
| **A**tomicity | All or nothing | Money cannot leave Sai's account without arriving in Siddhardth's |
| **C**onsistency | Every rule (constraint) holds after commit | Balance never negative; every transfer has 2 postings |
| **I**solation | Two users acting at once do not corrupt each other | Row locks make two payments from the same account wait their turn |
| **D**urability | Once committed, it survives crashes | Receipt is saved on disk by PostgreSQL |

**Locks** (simple): `SELECT ... FOR UPDATE` puts a "busy" sign on a row; another
transaction wanting the same row waits until the first commits or rolls back.

In our Python code, `with pool.connection() as c:` (psycopg connection pool)
**is the transaction boundary**: when the block finishes normally it COMMITs;
if an exception is raised it ROLLs BACK.

## The general path of every request

```
Browser (React, Next.js)
   |  fetch('/api/...')  same website, cookie paylink_session sent automatically
   v
Next.js on Vercel  -- rewrite /api/:path*  -->  BACKEND_URL
   v
FastAPI backend (backend/app/main.py)
   1. security middleware: POST from another website? -> 403
   2. Pydantic validates the JSON body          -> 422 if invalid
   3. current_user(): verify signed JWT cookie  -> 401 if missing/expired
   4. run SQL / call a stored function in PostgreSQL
   v
PostgreSQL on Supabase (schema paylink): constraints, locks, transaction
   v
JSON response -> React updates the screen
```

`frontend/next.config.ts`:
```ts
async rewrites() {
  return [{ source: "/api/:path*",
            destination: `${process.env.BACKEND_URL || "http://127.0.0.1:8000"}/api/:path*` }];
}
```
So the browser only ever talks to the PayLink website; it never sees database
credentials.

## 1. Sign up (`POST /api/auth/register`)

1. Form sends name, username, email, optional phone, password.
2. Pydantic `Register` checks the formats; password is hashed with **Argon2**.
3. **One transaction**:
   ```python
   with pool.connection() as c:
       row = c.execute('INSERT INTO paylink.users(...) VALUES(...) RETURNING id,...')
       bank = c.execute('SELECT id FROM paylink.banks ORDER BY name,id LIMIT 1')
       # The profile, funded account and first ownership row commit together.
       c.execute('SELECT paylink.open_account(%s,%s,%s,%s)', (row['id'], bank['id'], 'checking', 'Everyday checking'))
   ```
   `open_account` inserts a `bank_accounts` row ($200 default) and an
   `account_holders` row.
4. Duplicate username/email/phone -> UNIQUE index violation -> **409**.
5. Success -> session cookie set -> workspace opens.

Indexes: `users_username_key`, `users_email_key`, `users_phone_key` check
uniqueness.

## 2. Sign in and session

- `POST /api/auth/login`: looks up the user by username (unique index), verifies
  the Argon2 hash, then sets cookie `paylink_session` = signed **JWT** (HS256),
  `httponly` (JavaScript cannot read it), `samesite=strict`, expires in **8 hours**.
- Demo buttons call `POST /api/auth/demo` with `sai` or `siddhardth` only.
- Every later request: `current_user()` decodes the JWT and loads the user by
  primary key. The **user ID always comes from the cookie, never from the form**.
- Refresh/reload: Next.js route `/api/workspace` forwards the cookie to the
  backend; if valid, the workspace is restored.
- Too many attempts: 20 per minute per IP -> **429**.

## 3. Loading the workspace (`GET /api/workspace`)

One request returns user, accounts, recent transfers, invitations and insights
(instead of five separate calls). All are **read-only** queries scoped by
`WITH mine AS (SELECT account_id FROM paylink.account_holders WHERE user_id = me)`.

## 4. Send money (`POST /api/transfers`) - the most important flow

### In the browser
1. User picks recipient (search by username/email/phone), amount, source account,
   memo, clicks **Review**, then confirms.
2. The frontend creates a random **idempotency key** once per review:
   ```ts
   key.current = crypto.randomUUID();
   // POST /transfers { source_account_id, destination_account_id, amount_cents, memo, idempotency_key: key.current }
   ```
   Amount is converted to **cents** (integer).

### In FastAPI
```python
class TransferCreate(BaseModel):
    source_account_id: UUID
    destination_account_id: UUID
    amount_cents: int = Field(strict=True, ge=1, le=100000000)
    memo: str = Field(default='', max_length=140)
    idempotency_key: UUID

@app.post('/api/transfers', status_code=201)
def send(body: TransferCreate, user: User, background: BackgroundTasks):
    try:
        with pool.connection() as c:                       # transaction starts
            row = c.execute('SELECT * FROM paylink.execute_transfer(%s,%s,%s,%s,%s,%s)',
                (user['id'], body.source_account_id, body.destination_account_id,
                 body.amount_cents, body.memo, body.idempotency_key)).fetchone()
    except errors.RaiseException as e: raise HTTPException(409, e.diag.message_primary)
    except errors.CheckViolation: raise HTTPException(409, 'Transfer exceeds an account limit')
    background.add_task(notifications.enqueue, "transfer", row["id"])
    return row
```

### Inside PostgreSQL: `paylink.execute_transfer` (step by step)

| Step | SQL (simplified) | Why |
|---|---|---|
| 1 | reject NULLs, amount outside 1..100,000,000, same source/destination, memo > 140 | Validation inside the DB too |
| 2 | `pg_advisory_xact_lock(hash(user:key))` | Two copies of the **same** request run one after the other |
| 3 | `SELECT * FROM transfers WHERE initiated_by=me AND idempotency_key=key` | Uses `transfers_initiated_by_idempotency_key_key`. **Found -> return the old receipt** (no new money moves). Found with different details -> error |
| 4 | `SELECT 1 FROM account_holders WHERE user_id=me AND account_id=source` | Uses `account_holders_pkey`. Not an owner -> `You do not own the source account` |
| 5 | `SELECT id FROM bank_accounts WHERE id IN (source,dest) ORDER BY id FOR UPDATE` | **Locks both accounts**, always in the same (ID) order, which **prevents deadlocks** when A pays B while B pays A |
| 6 | both accounts active? | Else `Both accounts must exist and be active` |
| 7 | `balance_cents < amount` ? | Else `Insufficient funds` |
| 8 | `UPDATE bank_accounts SET balance_cents = balance_cents - amount WHERE id=source` | Debit |
| 9 | `UPDATE bank_accounts SET balance_cents = balance_cents + amount WHERE id=dest` | Credit |
| 10 | `INSERT INTO transfers(...)` | The receipt |
| 11 | `INSERT INTO transfer_postings ... ('debit', source, -amount), ('credit', dest, +amount)` | Double-entry ledger |
| 12 | COMMIT -> deferred triggers verify the 2 matching postings; CHECKs verify balance >= 0 | Any failure -> **everything rolls back** |

### Possible outcomes

| Situation | What the user sees | Database result |
|---|---|---|
| Success | Receipt with amount, accounts, time | 2 balance updates + 1 transfer + 2 postings committed |
| Bad input (e.g. amount 0) | Error message | Stopped by Pydantic (422) before SQL |
| Not enough money | `Insufficient funds` (409) | Rolled back; nothing changed |
| Double click / network retry with same key | Same receipt again | No second transfer (idempotency) |
| Same key, different amount | `Idempotency key already used for different details` | Rolled back |
| Server/DB crash mid-way | Error; retry is safe | Transaction never committed -> nothing changed |

After commit, a background task queues a notification; it runs **after** the
money is safely committed and cannot undo it.

## 5. Activity (`GET /api/transfers`) and receipts

- `HISTORY_SQL` finds my accounts, then for each account takes the newest 200
  outgoing (`transfers_source_time_idx`) and newest 200 incoming
  (`transfers_destination_time_idx`), merges and keeps the newest 200 overall.
- `direction` is computed: both accounts mine -> `internal`, source mine ->
  `sent`, else `received`.
- Search/filter/date range happen in the browser over those rows.
- Clicking a transaction calls `GET /api/transfers/{id}/detail` ->
  `paylink.transfer_detail(me, id)`, which returns the two postings and any return
  link **only if one of my accounts is involved** (`transfer_postings_pkey`).
- CSV export (`GET /api/activity.csv`) reuses the same history query (latest 200)
  and prefixes cells starting with `=`, `+`, `-`, `@` with `'` so a spreadsheet
  cannot run them as formulas (CSV injection protection).

"How is activity validated?" - every row shown comes from a committed transfer,
is filtered to accounts I hold, and its postings can be opened to prove debit =
credit.

## 6. Accounts

- **Open account** (`POST /api/accounts`): `open_account` locks my user row
  (`FOR NO KEY UPDATE`), counts my accounts (max 4), inserts the account and the
  holder row - one transaction.
- **Joint owner invitation** (`POST /api/accounts/{id}/invitations`):
  `send_account_invitation` checks I own the active account, the invitee is not
  already an owner, reuses an existing pending invite or expires an old one, and
  inserts a new invite valid 168 hours. The partial unique index blocks two
  pending invites.
- **Accept/decline/cancel** (`POST /api/account-invitations/{id}/decision`):
  `decide_account_invitation` locks the account and invitation rows, checks
  who may decide and expiry; accepting inserts an `account_holders` row.
- **Owners list** (`GET /api/accounts/{id}/holders`): first checks I am a holder
  (otherwise 404), then uses `account_holders_account_idx`.

## 7. Payment requests

- **Create** (`POST /api/payment-requests`): inserts a `pending` row; no money
  moves. The browser reuses the same request ID while the form is unchanged, so a
  retry does not create duplicates (PK).
- **List** (`GET /api/payment-requests`): `WHERE requester_id = me OR payer_id = me`,
  pending first (`payment_requests_requester_idx` + `payment_requests_payer_idx`).
- **Pay / decline / cancel** (`POST /api/payment-requests/{id}/decision`) ->
  `paylink.resolve_payment_request`:
  1. `SELECT ... FOR UPDATE` locks the request (so Pay and Cancel cannot both win).
  2. Only the payer may pay/decline; only the requester may cancel.
  3. Repeating the same decision returns the existing result.
  4. Paying calls `execute_transfer(..., request.id)` - the **request ID is the
     idempotency key** - then sets `status='paid'` and `paid_transfer_id`.
  5. All in one transaction: never a paid request without a receipt, never a
     receipt without the request marked paid.

## 8. Saved recipients, categories and budgets

- Saved recipients: INSERT/DELETE on `saved_recipients`; composite FK guarantees
  the account belongs to that person.
- Tag a transfer: `INSERT ... ON CONFLICT (user_id, transfer_id) DO UPDATE` on
  `transfer_categories` (an "upsert") after checking it is **my outgoing** payment
  (otherwise 404 "Only outgoing payments can be categorized").
  The transfer itself is never edited.
- Budgets (`GET/POST /api/spending-budgets`): limit stored in `monthly_budgets`;
  spent amount calculated from my tagged outgoing transfers in the month.

## 9. Insights and Balance

- `GET /api/insights`: this-month totals and a 7-day daily series using
  `SUM(amount_cents) FILTER (WHERE ...)`; transfers between my own accounts are
  excluded from sent/received. The user's time zone is applied with
  `SET LOCAL TIME ZONE` so "today" is correct.
- `GET /api/insights/report?days=7..90`: longer ranges per account.
- Balance page: reads `bank_accounts.balance_cents` for my accounts; total = sum.
- **Hide amounts** is purely in the browser.

## 10. PayBot (`POST /api/paybot`)

1. Question (max 350 chars) is classified locally (balances, period totals,
   lookup, recent, counterparties, or a how-to guide).
2. Data questions run in a **read-only transaction**:
   `conn.execute('SET TRANSACTION READ ONLY')` - PayBot cannot change anything.
3. Queries reuse the same user-scoped SQL (`ACCOUNT_SQL`, `PERIOD_SQL`,
   `HISTORY_SQL`, `LOOKUP_SQL`), so PayBot only sees **my** data.
4. A local provider writes the answer; an AWS Bedrock model can phrase it when
   enabled, otherwise local answers are used. Response says `provider: local`
   or `bedrock`. The UI masks amounts when Hide amounts is on.
