# 7. Likely cross-questions with answer scripts

Answers describe what the code does today. "Future" marks ideas that are not
implemented.

## Payments and transactions

**Q1. How do you prevent duplicate payments?**
Every payment carries an idempotency key (a UUID made by the browser once per
review). The table has `UNIQUE(initiated_by, idempotency_key)`. Inside
`execute_transfer` we take an advisory lock on user+key, look for an existing
transfer with that key and, if found, return the **same receipt** instead of
moving money again. Same key with different details is rejected.

**Q2. What happens if a transaction fails halfway?**
Nothing is saved. The whole payment - both balance updates, the transfer row and
both postings - runs in one transaction. Any error (insufficient funds, a broken
constraint, a crash) causes a ROLLBACK, so the database looks exactly as before.
The user sees an error and can safely retry with the same key.

**Q3. What does atomic mean here?**
All-or-nothing: money cannot leave one account without arriving in the other.

**Q4. Two people spend from the same joint account at the same time?**
Both calls lock the account row with `SELECT ... FOR UPDATE`. The second waits,
then re-reads the new balance. If money is no longer enough it gets
`Insufficient funds`. The `balance_cents >= 0` CHECK is a final guard.

**Q5. How do you avoid deadlocks?**
Both accounts are always locked in the same order (by UUID), so two opposite
payments cannot wait on each other in a circle.

**Q6. Why is the transfer logic a stored function and not Python?**
The rules live next to the data and run in one round trip; even a bug in the API
or a manual SQL session must go through the same checks. The API role can only
EXECUTE the function, not edit balances directly.

**Q7. Can someone send money from an account they do not own?**
No. The user ID comes from the signed session cookie, and `execute_transfer`
checks `account_holders` for (user, source account).

**Q8. Can a balance go negative?**
No: checked in the function (`Insufficient funds`) and by the CHECK constraint.

**Q9. Why store amounts in cents?**
Integers are exact; decimals like 0.1 can cause rounding errors.

**Q10. How do you know balances are correct?**
Double-entry postings: each transfer has a debit (-) and credit (+). The
`account_reconciliation` view compares `opening + sum(postings)` with the stored
balance. On the hosted data the mismatch count is **0**.

**Q11. Why store a balance at all if you can calculate it?**
Fast reads for every screen. It is controlled redundancy: updated only inside the
same transaction as the postings and verified by reconciliation.

**Q12. Can a transfer be edited or deleted? What about refunds?**
The app never updates or deletes transfers. A historical return is a **new**
transfer pointing to the original (`reverses_transfer_id`, unique, with a
reason). The app currently shows historical returns but no longer issues new ones.

**Q13. Payment request paid twice, or paid and cancelled at once?**
`resolve_payment_request` locks the request row; only the first valid decision
wins. Paying uses the request ID as the idempotency key, and
`paid_transfer_id` is UNIQUE, so one request = at most one transfer.

## Activity and validation

**Q14. How is activity validated?**
Only committed transfers appear; queries are scoped to accounts the user holds
(`account_holders`); direction is computed from source/destination; each receipt
shows the two postings via `transfer_detail`, which refuses transfers that do not
involve the user.

**Q15. How is input validated?**
Three layers: browser form checks, Pydantic models in FastAPI (types, ranges,
patterns -> 422), and database constraints/functions (-> 409).

**Q16. Can I see someone else's transactions by guessing an ID?**
No. Detail and holder endpoints first check that the user holds one of the
accounts; otherwise 404.

## Schema design

**Q17. How many tables and what are they?** 12: users, banks, bank_accounts,
account_holders, account_invitations, transfers, transfer_postings,
saved_recipients, spending_categories, transfer_categories, payment_requests,
monthly_budgets (doc 1).

**Q18. What is a bridge table here?** `account_holders` (users <-> accounts,
many-to-many, enables joint accounts). Also associative: `saved_recipients`,
`transfer_categories`.

**Q19. Which entity is weak and why?** `transfer_postings`: identified by
`(transfer_id, side)`; a "debit" means nothing without its transfer. Double
border in the Chen diagram.

**Q20. Why not put owner_id on bank_accounts?** Joint accounts need many owners
with one balance.

**Q21. Why is category not a column on transfers?** It is a user's own label for
an outgoing payment; keeping it separate leaves the ledger untouched.

**Q22. What normal form?** 3NF. Postings are 3NF but not BCNF (the sign of
`delta_cents` determines `side`) - deliberate and CHECK-enforced.

**Q23. Why UUIDs instead of 1,2,3?** Not guessable, can be generated anywhere
(the browser creates request IDs and keys) and safe to merge.

**Q24. Why invitations instead of directly adding an owner?** Consent: the other
person must accept; invites expire after 7 days; one pending invite at a time.

## Constraints and indexes

**Q25. Name some constraints and why.** Amount 1..100,000,000 cents; source <>
destination; balance >= 0; unique email/username; paid <=> has receipt; budget
month is day 1; one debit + one credit per transfer (deferred trigger) (doc 2).

**Q26. What is a deferred constraint?** Checked at COMMIT instead of after each
statement, so we can insert the transfer and then its postings in the same
transaction.

**Q27. What indexes did you create and why?** Transfer history by
source/destination account + time (DESC), account_holders by account,
invitations by inviter/invitee, requests by requester/payer, plus a partial
unique index for one pending invitation (doc 4).

**Q28. Why B-tree?** Supports equality, ranges and ORDER BY; our queries are
"this account, newest first". Hash only does equality; GIN/GiST are for
JSON/text/geometry.

**Q29. How did you prove an index is used?** `EXPLAIN` on local synthetic data:
history used `transfers_source_time_idx`; requests combined both participant
indexes with BitmapOr; dropping them gave sequential scans.

**Q30. Why not index everything?** Each index costs storage and slows every
write; we dropped two unused ones.

## Data

**Q31. How big is the dataset?** ~49,900 rows over 12 tables (1,511 users, 1,814
accounts, 10,968 transfers, 21,936 postings), checked live.

**Q32. Is it real? Realistic?** Synthetic, deterministic, internally accurate
(all constraints hold, 0 reconciliation mismatches). Not real people or real
spending patterns.

**Q33. How was it loaded?** `scripts/seed_coursework.py`: one transaction, guarded,
idempotent, removable with `--cleanup`, capped at 50,000 rows.

## Security and auth

**Q34. How do sessions work?** Argon2 password hash; on sign-in an 8-hour signed
JWT in an httpOnly, SameSite=Strict cookie; every request verifies it.

**Q35. Other protections?** Origin check for writes (CSRF), rate limiting (20/min),
Row Level Security and a restricted API role, `SECURITY DEFINER` functions with a
fixed search_path, CSV formula-injection escaping, no DB credentials in the
browser.

**Q36. What does "Hide amounts" do?** Masks money values on screen and in PayBot;
it is display-only, data is unchanged.

**Q37. Can PayBot change data or leak others' data?** No: it runs in a
`READ ONLY` transaction and reuses queries scoped to the signed-in user.

## Architecture and future

**Q38. Walk through what happens when I click Send.** Browser -> Next.js
`/api/transfers` -> FastAPI (validate, identify user) -> `execute_transfer` in
PostgreSQL (lock, check, update, insert, commit) -> receipt JSON -> screen (doc 5).

**Q39. Is this connected to real banks?** No, accounts are simulated with $200
practice money. **Future**: Plaid / Open Banking style APIs to read real accounts
with consent, and a payment processor for real transfers with pending/settled states.

**Q40. What would you add next?** (Future) multi-factor auth, scheduled recurring
payments table, real notifications, pending/settled statuses, fraud limits per day,
statement exports.

**Q41. What if the backend server restarts during a payment?** The open
transaction is never committed, PostgreSQL rolls it back; the retry with the same
idempotency key either creates the payment once or returns the existing receipt.

**Q42. How does it scale?** Indexed per-account lookups with LIMIT, connection
pooling, stateless API (session in cookie). (Future) read replicas, partitioning
transfers by month.

## If you do not know

Say: *"I'd check that in the migration file - the schema is defined in
`database/migrations`, and the money rules are in `execute_transfer`."*
