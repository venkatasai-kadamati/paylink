# PayLink

## Description

PayLink simulates peer-to-peer banking without moving real money.<br>
Users can manage accounts, send and request payments, and track their spending.

Live demos: [Vercel](https://paylink-radiant690s-projects.vercel.app/) · [AWS](https://paylinks.me/). - aws deployment might be taken down eventually

## Main features

- Personal accounts and joint accounts with owner invitations.
- Peer-to-peer payments, transfers between your own accounts, and saved recipients.
- Payment requests that recipients can pay or decline.
- Transfer receipts with ledger entries, searchable activity, and CSV export.
- Cash flow insights, spending categories, and monthly budgets.

## Implementation architecture

```text
Browser → Next.js (TypeScript) → FastAPI (Python) → Supabase PostgreSQL
```

- **Frontend:** Renders the account dashboard and forms. Next.js forwards
  same-origin transfer requests to FastAPI.
- **Backend:** Authenticates users, validates request data, and connects to
  PostgreSQL through a connection pool.
- **Database:** Stores users, accounts, and the double-entry transfer ledger.
  The browser never connects to PostgreSQL directly.

## How input reaches the database

1. The user reviews and confirms a transfer. The frontend sends the account
   IDs, amount in integer cents, memo, and an idempotency key to
   `POST /api/transfers`.
2. FastAPI authenticates the signed, HttpOnly `paylink_session` cookie,
   validates the input, and calls `paylink.execute_transfer` in PostgreSQL.
3. PostgreSQL checks source account ownership, account status, and available
   funds. It updates both balances and records the transfer and its debit and
   credit entries in one transaction. An identical retry with the same key
   returns the existing transfer instead of moving money again.
4. FastAPI returns the transfer record. The frontend shows a confirmation
   receipt and refreshes balances and activity.
