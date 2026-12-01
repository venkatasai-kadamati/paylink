# 1. ER diagram and every table, explained simply

Diagram file: `docs/adb-final-submission/paylink-chen-er-diagram.excalidraw`
(PNG: `paylink-chen-er-diagram.png`). It uses **Chen notation**.
Schema source of truth: `database/migrations/*.sql`.

## How to read a Chen diagram

| Symbol | Meaning |
|---|---|
| Rectangle | **Entity** = a table (a "thing" we store) |
| Oval | **Attribute** = a column |
| Underlined oval | Part of the **primary key** |
| Dashed underline | **Partial key** of a weak entity (only unique inside its owner) |
| Diamond | **Relationship** between entities |
| `(min,max)` numbers | How many times an entity can take part, e.g. `(0,*)` = zero or many, `(1,1)` = exactly one, `(2,2)` = exactly two |
| **Double rectangle + double diamond** | **Weak entity** and its identifying relationship |

### Strong vs weak entity (simple version)

- A **strong entity** can be identified on its own. A user has its own `id`; a
  bank has its own `id`.
- A **weak entity** cannot be identified on its own; it needs its "parent".
  In PayLink, **TransferPosting** is weak: a posting is just "the debit side" or
  "the credit side" **of a specific transfer**. Its key is
  `(transfer_id, side)` - `side` alone (debit/credit) means nothing without
  knowing which transfer. That is why it is drawn with a **double border**, its
  relationship *Has posting* is a double diamond, and `side` has a dashed
  underline. Every transfer has exactly **(2,2)** postings.

### Primary key, foreign key, bridge table

- **Primary key (PK)**: the column(s) that uniquely identify a row. Never NULL,
  never duplicated.
- **Foreign key (FK)**: a column that must point at an existing row in another
  table (you cannot reference a user who does not exist).
- **Bridge (junction) table**: a table whose job is to connect two tables in a
  **many-to-many** relationship. Its PK is usually the pair of FKs.

## The 12 tables

Most IDs are `uuid` (a random 128-bit ID, e.g. `3f1c...`), generated with
`gen_random_uuid()`.

| # | Table | Primary key | Strong/weak/bridge | Purpose in one line |
|---|---|---|---|---|
| 1 | `users` | `id` | Strong | A person who can sign in |
| 2 | `banks` | `id` | Strong (reference list) | Simulated banks with a 9-digit routing number |
| 3 | `bank_accounts` | `id` | Strong | An account with one balance (checking/savings) |
| 4 | `account_holders` | `(user_id, account_id)` | **Bridge** | Who owns which account (makes joint accounts possible) |
| 5 | `account_invitations` | `id` | Strong | An invite to become a joint owner (accept/decline/cancel/expire) |
| 6 | `transfers` | `id` | Strong | One money movement from a source account to a destination account |
| 7 | `transfer_postings` | `(transfer_id, side)` | **Weak** | The debit and credit lines of a transfer (double-entry ledger) |
| 8 | `saved_recipients` | `(user_id, recipient_id, account_id)` | **Bridge** (associative) | A user's address book of people + accounts |
| 9 | `spending_categories` | `code` | Strong (lookup) | Food, Household, Transport, Other |
| 10 | `transfer_categories` | `(user_id, transfer_id)` | **Bridge** (associative) | One user's category tag on one transfer |
| 11 | `payment_requests` | `id` | Strong | "Please pay me $X" from requester to payer |
| 12 | `monthly_budgets` | `(user_id, month_start, category_code)` | Associative (composite key) | A user's limit for one category in one month |

There is also one **view** (a saved query, not a table):
`account_reconciliation`, which compares each stored balance with
`opening balance + sum of postings`.

## Each table and why it is designed that way

### 1. `users`
Columns: `id, username, email, phone, full_name, password_hash, created_at`.
- `username`, `email`, `phone` are each **UNIQUE** (no two people share them).
- Only a **password hash** (Argon2) is stored, never the real password.
- *Why*: identity is separate from money. A user can own many accounts and an
  account can have many users, so accounts are not columns on `users`.

### 2. `banks`
Columns: `id, routing_number (9 digits, UNIQUE), name`.
- *Why*: a bank name is stored once, not repeated on every account
  (normalization). Real-bank integration later would fill this from a provider.

### 3. `bank_accounts`
Columns: `id, bank_id -> banks, account_number (12 digits), account_type
(checking/savings), label, balance_cents, opening_balance_cents, active, created_at`.
- `UNIQUE(bank_id, account_number)`: account numbers are unique **within a bank**,
  like real banking.
- `balance_cents` is the **running balance** for fast reads;
  `opening_balance_cents` lets us recompute the balance from postings and check it.
- *Why no `owner_id` column?* Because of joint accounts: ownership lives in the
  bridge table instead.

### 4. `account_holders` (bridge: users <-> bank_accounts)
Columns: `user_id -> users, account_id -> bank_accounts, joined_at`.
PK `(user_id, account_id)`.
- Many-to-many: one user has up to 4 accounts; one account can have several
  owners (joint). One balance no matter how many owners.
- The composite PK prevents adding the same owner twice.

### 5. `account_invitations`
Columns: `id, account_id, inviter_id, invitee_id, created_at, expires_at,
decision, decided_at`.
- Separate from `account_holders` because an **invited** person is not yet an
  **owner**. Invite expires after 168 hours (7 days).
- `decision` is NULL while pending, then `accepted | declined | cancelled |
  expired`. Two FKs to `users` (inviter and invitee) = two *roles*.

### 6. `transfers`
Columns: `id, initiated_by -> users, source_account_id, destination_account_id,
amount_cents, memo, idempotency_key, created_at, reverses_transfer_id,
reversal_reason`.
- Two FKs to `bank_accounts` (source and destination roles).
- `UNIQUE(initiated_by, idempotency_key)` blocks duplicate payments.
- `reverses_transfer_id` is a **self-reference** (a transfer pointing to another
  transfer) used for historical returns. A return is a new transfer, the original
  is never edited or deleted.

### 7. `transfer_postings` (weak entity)
Columns: `transfer_id -> transfers, side (debit/credit), account_id, delta_cents`.
PK `(transfer_id, side)`, also `UNIQUE(transfer_id, account_id)`.
- Debit has a negative `delta_cents`, credit positive, equal size.
- *Why keep postings when transfers already have source/destination?* It is the
  accountant's double-entry ledger: summing an account's postings must equal
  its balance change. This is how we **prove** balances are right.

### 8. `saved_recipients`
Columns: `user_id -> users, recipient_id, account_id, created_at`.
- `(recipient_id, account_id)` is a **composite FK to `account_holders`**, so you
  can only save a person together with an account that person really owns.
- `CHECK (user_id <> recipient_id)`: you cannot save yourself.

### 9. `spending_categories`
Columns: `code (PK, e.g. 'food'), label (UNIQUE, e.g. 'Food')`.
- Lookup table so labels are stored once.

### 10. `transfer_categories`
Columns: `user_id, transfer_id, category_code`. PK `(user_id, transfer_id)`.
- A category is **one user's label** for their own outgoing payment, so it is
  not a column on `transfers` (a joint account has several owners). This also
  keeps the ledger record unchanged when someone re-tags. The API only allows
  tagging **outgoing** payments.

### 11. `payment_requests`
Columns: `id, requester_id, payer_id, destination_account_id, amount_cents, memo,
status (pending/paid/declined/cancelled), paid_transfer_id (UNIQUE), created_at`.
- A request is a **promise, not money**. Only when paid does it link to exactly
  one transfer (`paid_transfer_id`), and one transfer cannot pay two requests.

### 12. `monthly_budgets`
Columns: `user_id, month_start (must be day 1), category_code, limit_cents`.
PK `(user_id, month_start, category_code)`.
- One limit per user per month per category. Spending is **calculated** from
  tagged transfers, not stored, so it can never drift.

## Relationships on the diagram (presentation script)

"Start at **Bank** -> *Maintains* -> **BankAccount**. **AccountHolder** connects
**User** and **BankAccount** and records when each person joined. **Invitations**
are separate because someone can be invited before being an owner. A
**Transfer** has a *Source* and a *Destination* account and is *Initiated by* a
user. Each transfer *Has posting* exactly two **TransferPostings** - the weak
entity with the double border. **SavedRecipient**, **TransferCategory** and
**MonthlyBudget** support daily use. A **PaymentRequest** links requester, payer
and destination account, and when paid points to one transfer."

## Normalization (if asked)

- Bank names and category labels are stored once (no repeating data) -> 3NF.
- Budget limit depends on the whole key (user + month + category).
- Honest nuance: `transfer_postings` is in **3NF but not BCNF**, because within a
  posting the sign of `delta_cents` determines `side`, and the sign alone is not
  a key. This is intentional and protected by a CHECK constraint.
- The stored `balance_cents` is a deliberate, controlled redundancy for speed;
  the reconciliation view proves it matches the postings.
