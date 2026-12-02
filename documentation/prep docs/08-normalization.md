# 8. Normalization

## The short answer

Normalization means putting each fact where it belongs so we don't have to fix
copies of it in several places. In PayLink, a bank name lives in `banks`, and
accounts point to that bank. If the bank name changes, we update one row.

**What level?** For the table-wide dependencies below, all 12 Supabase tables
meet **3NF**. Eleven also meet **BCNF**. The exception is
`transfer_postings`: the sign of `delta_cents` tells us the `side`, but it
doesn't tell us which posting row it is.

The [professor feedback notes](../requirements/advanced%20database/feedback%20from%20professor/feedback.md)
say: “what level of normailziation is done and what speciic considerations are done”.
Give the level, show one example, and explain what we intentionally keep.

## Four terms to know

A **candidate key** is the smallest set of columns that can identify a row.
A table can have more than one; the **primary key** is the one we chose.
A key made of several columns is a **composite key**.

A **functional dependency** means one value (or set of values) fixes another.
Read `routing_number -> name` as: “If I know the routing number, I know the
bank name.” This is a rule of the design, not a coincidence in the demo data.

| Form | Plain meaning | PayLink example |
|---|---|---|
| **1NF** | One value per field, not a list or repeating group. | One `account_holders` row per owner and account, not a list of owners in `bank_accounts`. |
| **2NF** | A field outside the keys must depend on each whole candidate key, not just one part of a key. | `joined_at` describes a specific `(user_id, account_id)` membership, not the user or account by itself. |
| **3NF** | Once in 2NF, don't make a field outside the keys depend on another field or group that can't identify the row. | Don't copy a bank name into `bank_accounts`: `bank_id` tells us the name but doesn't identify one account. |
| **BCNF** | Stricter than 3NF: anything that determines another column must identify the row, even if the column it determines is part of a key. | In `banks`, both `id` and `routing_number` identify the bank. The name doesn't. |

## Walk through the 12 tables

Use the rules that hold for the whole table, not just for one app workflow or
for rows where an optional value is filled in. The first key listed for each
table is its primary key.

### People, banks, and ownership

| Table | What identifies the row and what depends on it | Level |
|---|---|---|
| `users` | `id`, `username`, or `email` identifies one user and gives us their `full_name`. `phone` can be empty, so it isn't a key for all rows. | BCNF |
| `banks` | `id` or `routing_number` identifies one bank and gives us its `name`. The name isn't copied to every account. | BCNF |
| `bank_accounts` | `id` or `(bank_id, account_number)` identifies one account and gives us its `label` and `balance_cents`. The number is only unique within its bank. | BCNF |
| `account_holders` | `(user_id, account_id) -> joined_at`. The timestamp belongs to the pair. No name or balance is copied into the membership. | BCNF |
| `account_invitations` | `id` identifies one invitation, including its `expires_at` and `decision`. `(account_id, invitee_id)` is only unique while `decision` is NULL, not across invitation history. | BCNF |

**Joint account example:** If two users share an account, there are two
`account_holders` rows with the same `account_id`, but only one
`bank_accounts` row. Updating the account's `label` once changes what both
owners see. Removing one membership doesn't remove the account or the bank.

### Transfers and requests

| Table | What identifies the row and what depends on it | Level |
|---|---|---|
| `transfers` | `id` or `(initiated_by, idempotency_key)` identifies one transfer and gives us its `source_account_id`, `destination_account_id`, and `amount_cents`. A historical return can have a `reverses_transfer_id`; that optional link isn't a key for all transfers. | BCNF |
| `transfer_postings` | `(transfer_id, side)` is the primary key. `(transfer_id, account_id)` is unique too. Both identify one posting and its `delta_cents`. See the exception below. | 3NF, not BCNF |
| `saved_recipients` | `(user_id, recipient_id, account_id) -> created_at`. It records who saved which recipient and account, not a copy of their name or bank details. | BCNF |
| `payment_requests` | `id` identifies one request, including its `requester_id`, `payer_id`, `amount_cents`, and `status`. `paid_transfer_id` identifies a request only when present. | BCNF |

**Why postings stop at 3NF:** A $12 transfer has a `debit` posting with
`delta_cents = -1200` and a `credit` posting with `delta_cents = 1200`.
The sign always determines `side`, so `delta_cents -> side`. But many
transfers can have a posting of `-1200`, so it can't identify a row by itself.
BCNF doesn't allow that; 3NF allows it because `side` is part of a candidate
key, `(transfer_id, side)`. The sign also means `(transfer_id, delta_cents)`
can identify a posting, even without a separate UNIQUE rule for that pair.

### Categories and budgets

| Table | What identifies the row and what depends on it | Level |
|---|---|---|
| `spending_categories` | `code -> label` and `label -> code`. Both are unique and required. The label is stored here, not with every tag or budget. | BCNF |
| `transfer_categories` | `(user_id, transfer_id) -> category_code`. A tag belongs to a user's view of a transfer, not to the transfer header. | BCNF |
| `monthly_budgets` | `(user_id, month_start, category_code) -> limit_cents`. The limit is for one user, one month, and one category. | BCNF |

**Budget example:** A user's Food limit can be `20000` cents in December and
`25000` in January. `monthly_budgets` stores the limits, not what the user
spent. The budget query adds up amounts from their tagged transfers for that
month and looks up the category name in `spending_categories`.

## What we intentionally store even though we can calculate it

- **Current balance.** `bank_accounts.balance_cents` is the running balance.
  It saves us from adding up every posting each time we check funds.
  `opening_balance_cents` is the original funding, not a second copy of the
  current balance. `execute_transfer` updates balances in the same transaction
  that writes the transfer and postings.
- **Transfer header and postings.** `transfers` keeps the amount and the two
  account IDs for receipts and history. `transfer_postings` records the same
  movement one row per account, with a signed amount. A CHECK keeps the sign
  and `side` in agreement, and deferred checks make sure both legs match the
  transfer when the transaction commits.
- **Invitation deadline.** The send function sets `expires_at` to 168 hours
  after `created_at`. The table records the actual deadline and only requires
  it to be later than creation. The invitation list calculates whether an
  undecided invitation is pending or expired; it doesn't store a separate
  display status.

To check the balance, use the `account_reconciliation` view. It compares
`balance_cents` with `opening_balance_cents` plus the sum of that account's
`delta_cents` values. `difference_cents` should be zero. A view is a saved
query, not a 13th table. Repeating information across tables isn't by itself
a BCNF violation; BCNF checks dependencies within a table.

## How to say it in the presentation

> PayLink's 12 tables are in third normal form. A simple example is joint
> ownership: each owner has a membership row, but the account has only one
> balance. Eleven tables also meet BCNF. Postings stop at 3NF because the
> amount's sign tells you debit or credit, but it doesn't identify the posting.
> We keep a running balance for fast checks and compare it to the ledger.

## Likely cross-questions

**Q1. Why not store the owner names in the account row?** A list of names is
a repeating group, and a name change would have to be copied to every account.
The bridge stores one row per membership and joins to `users` for the name.

**Q2. Doesn't adding a UUID make a table normalized?** No. If an account row
also copied the bank name, `bank_id` alone would tell us the name even though
it can't identify the account row.

**Q3. Could you leave `side` out?** Yes, you could derive it from the sign.
We keep it so `(transfer_id, side)` is a stable way to identify the two legs.

**Q4. Why isn't the account and invitee pair a key?** It identifies at most one
undecided invitation, but the same pair can have several invitations over time.
Each invitation has its own `id`.

**Q5. What stops stored balances from drifting?** The app writes the balance
changes and the postings together. The reconciliation view checks that the
stored balance equals the one calculated from the ledger.

For more detail, see [database design](../../docs/database-design.md) and the
[Supabase migrations](../../supabase/migrations).
