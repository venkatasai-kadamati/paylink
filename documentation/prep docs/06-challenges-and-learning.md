# 6. Challenges and what we learned

Each item below is visible in the repository (migrations, scripts, docs).
Where something is an interpretation, it says so.

## Database challenges

### 1. Moving money safely (atomicity and concurrency)
- **Problem**: a payment changes two balances and writes a receipt. If the server
  dies in the middle, or two payments hit the same account at the same moment,
  money could vanish or an account could go negative.
- **Solution**: one stored function `execute_transfer` doing everything in one
  transaction; `SELECT ... FOR UPDATE` row locks; `balance_cents >= 0` CHECK.
- **Learning**: put critical rules **in the database**, not only in app code.

### 2. Deadlocks between opposite payments
- **Problem**: A pays B while B pays A. Each transaction locks one account and
  waits for the other forever (a *deadlock*).
- **Solution**: always lock both accounts **in UUID order**
  (`ORDER BY id FOR UPDATE`). Later, `open_account`/joint-owner functions were
  changed from `FOR UPDATE` to `FOR NO KEY UPDATE` on users
  (`20261026034709_ownership_lock_compatibility.sql`) to avoid a user/account
  lock cycle.
- **Learning**: consistent lock order is a classic, simple deadlock cure.

### 3. Duplicate payments
- **Problem**: double clicks, slow networks and retries can send the same payment
  twice.
- **Solution**: browser-generated idempotency key + `UNIQUE(initiated_by,
  idempotency_key)` + advisory lock + "return the existing receipt".
- **Learning**: retries are normal on the internet; design for them.

### 4. Proving balances are correct (double-entry)
- **Problem**: a stored balance can drift if any bug updates it wrongly.
- **Solution**: `transfer_postings` table added later
  (`202611230001_transfer_postings.sql`). The migration **backfilled** postings
  for all old transfers and **refused to finish** unless every balance reconciled.
  Deferred constraint triggers require 2 matching postings per transfer. The
  `account_reconciliation` view checks it any time (0 mismatches on the hosted data).
- **Learning**: store the fast value *and* the auditable history, and verify one
  against the other.

### 5. Evolving the schema without breaking data
- Returns started as a separate `transfer_reversals` table, then were folded into
  `transfers.reverses_transfer_id` and the table dropped
  (`20261201031000_monthly_budgets.sql`) - fewer tables, same information.
- Direct "add joint owner" was replaced by **invitations with consent and expiry**
  (`add_account_holder` permission revoked in `20261201011024_academic_reconciliation.sql`).
- Migrations use `SET LOCAL lock_timeout` so a schema change fails fast instead
  of freezing the live app.
- **Learning**: schema design is iterative; migrations must be safe on live data.

### 6. Choosing indexes with evidence
- A BRIN index and a postings index were created, then **dropped** when the app
  did not use them (`20261201012108_remove_unused_reporting_indexes.sql`).
- Kept indexes were justified with `EXPLAIN` on local synthetic data.
- **Learning**: more indexes is not better; every index slows writes.

### 7. Realistic data without real people
- 50,000-row synthetic dataset generated deterministically, balances computed so
  nothing goes negative, idempotent and removable (`scripts/seed_coursework.py`).
- **Learning**: test data must obey the same rules as production data.

### 8. Modelling things that are "not money yet"
- Payment requests and budgets are intentions, not ledger events. Keeping them in
  separate tables, and linking a request to a transfer only when paid, keeps the
  ledger clean (from `docs/adb-final-submission/paylink-presentation-prep.md`).

## Engineering / hosting challenges

| Challenge | What we did | Learning |
|---|---|---|
| Free Render API sleeps when idle, slow first load | Tested a free Vercel serverless API preview as an alternative | Free tiers have trade-offs; measure cold starts |
| Production broke after a merge because the API was older than the frontend | Redeployed the API from `main` after checking the hosted schema | Deploy frontend, backend and schema together |
| AWS Bedrock (AI model for PayBot) daily quota is 0 | PayBot answers locally from the user's data; AI is optional | Always have a fallback for external services |
| UI readability and accessibility at 100% zoom | Several redesign rounds with screenshot tests at 5 screen widths | Visual quality needs repeatable checks, not opinions |
| Security of a banking-style app | httpOnly signed cookie, Origin check, rate limiting, RLS, `SECURITY DEFINER` functions | Never trust input from the browser |

## One-sentence summary

*"The hardest part was not the screens but making money movement correct under
retries, crashes and concurrent users - we solved it with one database
transaction, ordered row locks, idempotency keys and a double-entry ledger that
we can reconcile at any time."*
