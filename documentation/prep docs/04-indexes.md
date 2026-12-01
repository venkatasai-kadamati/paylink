# 4. Indexes - what they are, which ones PayLink has, and why

## Indexes from zero

Imagine a 500-page textbook. To find "normalization" you could read every page
(slow) or open the **index at the back**, which lists topics alphabetically with
page numbers (fast). A database index is the same idea.

- Without an index, PostgreSQL does a **sequential scan**: it reads every row of
  the table to find matches.
- With an index, it does an **index scan**: it jumps straight to the matching rows.
- Cost: an index uses disk space, and every INSERT/UPDATE must also update the
  index. So we add indexes **only for lookups the app really does**.
- You check what PostgreSQL chose with `EXPLAIN` (or `EXPLAIN ANALYZE`).

### Index types you should know

| Type | How it works (simple) | Good for | Used in PayLink? |
|---|---|---|---|
| **B-tree** (default) | A sorted, balanced tree (like a phone book) | `=`, `<`, `>`, `BETWEEN`, `ORDER BY`, prefix of multi-column keys | **Yes - every index** |
| Hash | Hash table | Only `=` | No (B-tree already does `=`) |
| **BRIN** | Stores min/max per block of pages; tiny | Huge tables naturally ordered by time | Tried, then **removed** (see below) |
| GIN | Inverted index | Arrays, JSON, full-text search | No |
| GiST | Generalized tree | Geometry, ranges | No |

Special forms we use:
- **Composite (multi-column) index**: sorted by column 1, then column 2 ...
  Works for queries filtering on the first column(s).
- **Unique index**: also forbids duplicates (PRIMARY KEY and UNIQUE create one
  automatically).
- **Partial index**: only indexes rows matching a `WHERE` condition.
- **Descending order** in an index (`created_at DESC`): stored newest first, so
  "latest transactions" can be read straight from the index without sorting.

## Every index in the hosted database (checked live with `pg_indexes`, 1 Dec 2026)

30 indexes, all B-tree.

### A. Created automatically by PRIMARY KEY / UNIQUE (22)

| Index | Columns | Comes from |
|---|---|---|
| users_pkey / users_username_key / users_email_key / users_phone_key | id / username / email / phone | PK + UNIQUE - also makes **sign-in by username** fast |
| banks_pkey / banks_routing_number_key | id / routing_number | PK + UNIQUE |
| bank_accounts_pkey | id | PK |
| bank_accounts_bank_id_account_number_key | (bank_id, account_number) | UNIQUE |
| account_holders_pkey | (user_id, account_id) | PK - also serves "which accounts does this user own?" |
| account_invitations_pkey | id | PK |
| transfers_pkey | id | PK |
| transfers_initiated_by_idempotency_key_key | (initiated_by, idempotency_key) | UNIQUE - **duplicate-payment lookup** |
| transfers_reverses_transfer_id_key | reverses_transfer_id | UNIQUE (one return per transfer) |
| transfer_postings_pkey | (transfer_id, side) | PK - fetch a receipt's two postings |
| transfer_postings_transfer_id_account_id_key | (transfer_id, account_id) | UNIQUE |
| saved_recipients_pkey | (user_id, recipient_id, account_id) | PK - a user's saved list |
| spending_categories_pkey / _label_key | code / label | PK + UNIQUE |
| transfer_categories_pkey | (user_id, transfer_id) | PK |
| payment_requests_pkey | id | PK |
| payment_requests_paid_transfer_id_key | paid_transfer_id | UNIQUE |
| monthly_budgets_pkey | (user_id, month_start, category_code) | PK - "this user's budgets for this month" |

### B. Created on purpose (7 regular + 1 partial unique)

| Index | Definition | Query it serves | Why this shape |
|---|---|---|---|
| `transfers_source_time_idx` | `(source_account_id, created_at DESC, id DESC)` | Activity: newest money **sent from** each of my accounts | Filter by account, already sorted newest-first; `id` breaks ties for equal timestamps |
| `transfers_destination_time_idx` | `(destination_account_id, created_at DESC, id DESC)` | Activity: newest money **received into** my accounts; Insights daily chart | Same, for the other role |
| `account_holders_account_idx` | `(account_id)` | "Who owns this account?" (joint owners, counterparty names) | The PK starts with `user_id`, so it cannot search by `account_id` alone |
| `account_invitations_invitee_idx` | `(invitee_id)` | Invitations sent **to** me | One index per role |
| `account_invitations_inviter_idx` | `(inviter_id)` | Invitations sent **by** me | One index per role |
| `payment_requests_requester_idx` | `(requester_id)` | Requests I made | Query is `requester_id = me OR payer_id = me` |
| `payment_requests_payer_idx` | `(payer_id)` | Requests asking me to pay | PostgreSQL can combine both with a **BitmapOr** |
| `account_invitations_open_idx` (partial UNIQUE) | `(account_id, invitee_id) WHERE decision IS NULL` | Find the pending invite; forbid two pending invites | Only pending rows are indexed; history is not restricted |

The code (from the migrations):
```sql
-- 202610260001_paylink.sql
CREATE INDEX account_holders_account_idx ON paylink.account_holders(account_id);
CREATE INDEX transfers_source_time_idx ON paylink.transfers(source_account_id, created_at DESC, id DESC);
CREATE INDEX transfers_destination_time_idx ON paylink.transfers(destination_account_id, created_at DESC, id DESC);
-- 202611230002_invitations_and_reversals.sql
CREATE UNIQUE INDEX account_invitations_open_idx
 ON paylink.account_invitations(account_id,invitee_id) WHERE decision IS NULL;
CREATE INDEX account_invitations_invitee_idx ON paylink.account_invitations(invitee_id);
CREATE INDEX account_invitations_inviter_idx ON paylink.account_invitations(inviter_id);
-- 20261201031000_monthly_budgets.sql
CREATE INDEX payment_requests_requester_idx ON paylink.payment_requests (requester_id);
CREATE INDEX payment_requests_payer_idx ON paylink.payment_requests (payer_id);
```

### How the backend query uses the transfer indexes

The Activity query (`HISTORY_SQL` in `backend/app/main.py`) is written so each
account reads its newest 200 rows **straight from the index**:
```sql
WITH mine AS (SELECT account_id FROM paylink.account_holders WHERE user_id=%s),   -- uses account_holders_pkey
candidates AS (
  SELECT t.id,t.created_at FROM mine m CROSS JOIN LATERAL (
    SELECT id,created_at FROM paylink.transfers WHERE source_account_id=m.account_id
    ORDER BY created_at DESC,id DESC LIMIT 200) t                                 -- transfers_source_time_idx
  UNION
  SELECT t.id,t.created_at FROM mine m CROSS JOIN LATERAL (
    SELECT id,created_at FROM paylink.transfers WHERE destination_account_id=m.account_id
    ORDER BY created_at DESC,id DESC LIMIT 200) t)                                -- transfers_destination_time_idx
...
```
`WHERE source_account_id = ? ORDER BY created_at DESC, id DESC LIMIT 200` matches
the index column order exactly, so PostgreSQL walks the index and stops after
200 entries - no full scan and no sort.

## Indexes we tried and removed (good discussion point)

| Index | Why created | Why dropped (`20261201012108_remove_unused_reporting_indexes.sql`) |
|---|---|---|
| `transfers_created_time_idx` **BRIN** on `created_at` | Monthly insight ranges on an append-ordered ledger | Date-only analytics can scan this small demo dataset; BRIN cannot provide `ORDER BY` for history |
| `transfer_postings_account_idx` `(account_id, transfer_id)` | Full reconciliation per account | Not used by app lookups; full reconciliation scans everything anyway |

Lesson: **each index must earn its place** - extra indexes slow every payment
write.

## Evidence (from the final report)

On local synthetic data (20,000 extra transfers and 20,000+ requests, rolled back):
- recent-history lookup **used `transfers_source_time_idx`**; dropping it gave a
  sequential scan + sort;
- the request list **combined both participant indexes with a BitmapOr**;
  dropping them gave a sequential scan.
These are query-plan observations, not production timing claims.

Try it yourself:
```sql
EXPLAIN SELECT id, created_at FROM paylink.transfers
WHERE source_account_id = '<some account id>'
ORDER BY created_at DESC, id DESC LIMIT 200;
-- look for: Index Scan using transfers_source_time_idx
```
Note: on small tables PostgreSQL may still choose a sequential scan because it is
cheaper - that is the planner being smart, not the index being broken.
