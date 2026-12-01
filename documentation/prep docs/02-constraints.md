# 2. Constraints - every rule the database enforces

## What is a constraint?

A **constraint** is a rule written into the table definition. PostgreSQL checks
it on **every** INSERT/UPDATE/DELETE and **rejects** the change if it breaks the
rule - no matter whether the request came from our app, a script or a person
typing SQL. That is stronger than checking only in the frontend.

PayLink checks rules in **three layers** ("defense in depth"):

1. **Frontend** (React) - friendly messages, e.g. amount must be > 0.
2. **Backend** (FastAPI + Pydantic models in `backend/app/main.py`) - rejects bad
   input with HTTP 422 before SQL runs.
3. **Database** (constraints + stored functions in `database/migrations/`) - the
   final guarantee.

## Constraint types used

| Type | Plain meaning | PayLink example |
|---|---|---|
| `PRIMARY KEY` | Unique, never empty row identity | `users.id` |
| `FOREIGN KEY` (`REFERENCES`) | Must point to a real row | `bank_accounts.bank_id -> banks.id` |
| `UNIQUE` | No duplicates | `users.email` |
| `NOT NULL` | Value required | `transfers.amount_cents` |
| `CHECK` | Custom true/false rule | `amount_cents BETWEEN 1 AND 100000000` |
| `DEFAULT` | Value used when none given | new account balance `20000` ($200) |
| Partial `UNIQUE INDEX` | Unique only for rows matching a condition | one *open* invitation per account+invitee |
| Deferred **constraint trigger** | Rule checked at COMMIT time | every transfer has its two postings |

## Full list by table

### users (`202610260001_paylink.sql`)
```sql
id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
username text NOT NULL UNIQUE CHECK (username ~ '^[a-z][a-z0-9_]{2,29}$'),
email text NOT NULL UNIQUE CHECK (email = lower(email) AND email ~ '^[^@[:space:]]+@[^@[:space:]]+\.[^@[:space:]]+$'),
phone text UNIQUE CHECK (phone IS NULL OR phone ~ '^\+[1-9][0-9]{7,14}$'),
full_name text NOT NULL CHECK (length(full_name) BETWEEN 1 AND 80),
password_hash text NOT NULL
```
| Rule | Meaning / why |
|---|---|
| username UNIQUE + pattern | 3-30 chars, starts with a letter, lowercase letters/digits/_; people find each other by username |
| email UNIQUE, lowercase, shape `x@y.z` | One account per email; lowercase stops `A@x.com` vs `a@x.com` duplicates |
| phone UNIQUE, optional, international format `+15551234567` | Optional but never shared |
| full_name 1-80 chars | No empty names |

Backend mirror (Pydantic, `main.py`):
```python
class Register(BaseModel):
    username: str = Field(pattern=r'^[a-z][a-z0-9_]{2,29}$')
    email: str = Field(max_length=254, pattern=r'^[^@\s]+@[^@\s]+\.[^@\s]+$')
    password: str = Field(min_length=10, max_length=128)
```
If the UNIQUE rule fails, the backend catches `errors.UniqueViolation` and returns
**409 "Username, email, or phone already registered"**.

### banks
- `routing_number` UNIQUE and exactly 9 digits (`^[0-9]{9}$`) like US routing numbers.

### bank_accounts
```sql
bank_id uuid NOT NULL REFERENCES paylink.banks(id),
account_number text NOT NULL CHECK (account_number ~ '^[0-9]{12}$'),
account_type text NOT NULL CHECK (account_type IN ('checking','savings')),
label text NOT NULL CHECK (length(label) BETWEEN 1 AND 60),
balance_cents bigint NOT NULL DEFAULT 100000 CHECK (balance_cents BETWEEN 0 AND 900000000000000),
UNIQUE(bank_id, account_number)
```
| Rule | Meaning / why |
|---|---|
| `balance_cents >= 0` | **An account can never go negative** - last line of defense against overdraft |
| type in checking/savings | Only valid account kinds |
| `UNIQUE(bank_id, account_number)` | Account number unique inside a bank |
| DEFAULT 20000 (changed by `20261026035554_starting_balance_200.sql`) | New accounts start with $200 |
| Max 4 accounts per person | Business rule inside `open_account`: `RAISE EXCEPTION 'Simulation limit: four accounts per person'` |

### account_holders (bridge)
- `PRIMARY KEY(user_id, account_id)` - the same person cannot be added twice.
- Both columns are FKs - no ownership of a non-existent user/account.

### account_invitations (`202611230002_invitations_and_reversals.sql`)
```sql
CHECK (inviter_id<>invitee_id),
CHECK (expires_at>created_at),
CHECK ((decision IS NULL AND decided_at IS NULL) OR
       (decision IS NOT NULL AND decided_at IS NOT NULL AND
        ((decision IN ('accepted','declined','cancelled') AND decided_at>=created_at AND decided_at<expires_at)
         OR (decision='expired' AND decided_at>=expires_at))))
CREATE UNIQUE INDEX account_invitations_open_idx
 ON paylink.account_invitations(account_id,invitee_id) WHERE decision IS NULL;
```
| Rule | Meaning |
|---|---|
| no self-invite | You cannot invite yourself |
| expiry after creation | Invitation lasts a positive time (app uses 168 h) |
| decision/decided_at check | Pending = both empty; decided = both filled; accept/decline/cancel only **before** expiry; `expired` only **after** |
| partial unique index | At most **one pending** invitation per account+person (old decided ones are kept as history) |

### transfers
```sql
amount_cents bigint NOT NULL CHECK (amount_cents BETWEEN 1 AND 100000000),
memo text NOT NULL DEFAULT '' CHECK (length(memo) <= 140),
idempotency_key uuid NOT NULL,
CHECK (source_account_id <> destination_account_id),
UNIQUE(initiated_by, idempotency_key)
-- added in 20261201031000_monthly_budgets.sql
reverses_transfer_id uuid UNIQUE REFERENCES paylink.transfers(id),
CONSTRAINT transfers_return_details_check CHECK (
  (reverses_transfer_id IS NULL AND reversal_reason IS NULL)
  OR (reverses_transfer_id IS NOT NULL AND reverses_transfer_id <> id
      AND reversal_reason IS NOT NULL AND length(btrim(reversal_reason)) BETWEEN 1 AND 140))
```
| Rule | Meaning / why |
|---|---|
| amount 1 cent .. $1,000,000 | No zero/negative payments; caps typos |
| memo <= 140 chars | Short note only |
| source <> destination | Cannot send to the same account |
| `UNIQUE(initiated_by, idempotency_key)` | **Duplicate-payment protection**: the same user cannot create two transfers with the same key |
| return check | A return must have a reason (1-140 chars), cannot return itself; `UNIQUE` means a transfer can be returned at most once |

### transfer_postings (`202611230001_transfer_postings.sql`)
```sql
side text NOT NULL CHECK (side IN ('debit','credit')),
PRIMARY KEY (transfer_id, side),
UNIQUE (transfer_id, account_id),
CHECK ((side='debit' AND delta_cents BETWEEN -100000000 AND -1)
    OR (side='credit' AND delta_cents BETWEEN 1 AND 100000000))
```
Plus two **deferred constraint triggers**:
```sql
CREATE CONSTRAINT TRIGGER transfers_require_postings
AFTER INSERT OR UPDATE OF source_account_id,destination_account_id,amount_cents ON paylink.transfers
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION paylink.check_transfer_postings();
CREATE CONSTRAINT TRIGGER postings_match_transfer
AFTER INSERT OR UPDATE OR DELETE ON paylink.transfer_postings
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION paylink.check_transfer_postings();
```
| Rule | Meaning |
|---|---|
| one debit + one credit per transfer | PK `(transfer_id, side)` |
| debit negative, credit positive | sign CHECK |
| debit is on the source, credit on the destination, both equal to the amount | `assert_transfer_postings` |
| **Deferred** = checked at COMMIT | Inside one transaction we insert the transfer first, then postings; the check waits until the end, then fails the whole transaction if anything is missing (error code 23514) |

### saved_recipients
```sql
PRIMARY KEY (user_id, recipient_id, account_id),
FOREIGN KEY (recipient_id, account_id) REFERENCES paylink.account_holders(user_id, account_id),
CHECK (user_id <> recipient_id)
```
Composite FK: the saved account must really belong to that recipient.

### spending_categories / transfer_categories
- `code` PK, `label` UNIQUE.
- `PRIMARY KEY (user_id, transfer_id)`: each user tags a transfer at most once.
- `category_code` FK -> only the 4 real categories. Backend also restricts with
  `CategoryCode = Literal['food','household','transport','other']`.

### payment_requests
```sql
amount_cents bigint NOT NULL CHECK (amount_cents BETWEEN 1 AND 100000000),
status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','paid','declined','cancelled')),
paid_transfer_id uuid UNIQUE REFERENCES paylink.transfers(id),
CHECK (requester_id <> payer_id),
CHECK ((status = 'paid') = (paid_transfer_id IS NOT NULL))
```
| Rule | Meaning |
|---|---|
| status list | Only 4 states |
| paid <=> has receipt | A paid request **must** link a transfer; any other status **must not** |
| `paid_transfer_id` UNIQUE | One payment cannot settle two requests |
| no self-request | Cannot request from yourself |

### monthly_budgets
```sql
month_start date NOT NULL CHECK (isfinite(month_start) AND extract(day FROM month_start) = 1),
limit_cents bigint NOT NULL CHECK (limit_cents BETWEEN 1 AND 100000000),
PRIMARY KEY (user_id, month_start, category_code)
```
Month is always the 1st of the month; one limit per user/month/category.

## Business rules enforced in stored functions (not simple constraints)

| Rule | Where | Error text |
|---|---|---|
| Only an owner can send from an account | `execute_transfer` | `You do not own the source account` |
| Both accounts must exist and be active | `execute_transfer` | `Both accounts must exist and be active` |
| Enough money | `execute_transfer` | `Insufficient funds` |
| Same idempotency key, different details | `execute_transfer` | `Idempotency key already used for different details` |
| Max 4 accounts | `open_account` | `Simulation limit: four accounts per person` |
| Only payer pays/declines; only requester cancels; closed requests stay closed | `resolve_payment_request` | `Request is unavailable` / `Request is already closed` |

The backend turns these into **HTTP 409** with the message:
```python
except errors.RaiseException as e: raise HTTPException(409,e.diag.message_primary)
except errors.CheckViolation: raise HTTPException(409,'Transfer exceeds an account limit')
```

## Security-related rules

- **Row Level Security** is enabled on every table; only the backend role
  `paylink_api` has policies, and `REVOKE ALL ... FROM PUBLIC` removes default
  access. Money functions are `SECURITY DEFINER` with a fixed `search_path`.
- The backend reads the user ID from the signed session cookie, never from the
  form, so you cannot act as someone else.
- POST/DELETE requests from other websites are rejected (Origin check), and
  sign-in/sign-up are rate-limited to 20 attempts per minute per IP.
