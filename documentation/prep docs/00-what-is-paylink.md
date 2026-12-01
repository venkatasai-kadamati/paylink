# 0. What PayLink is (start here)

## The one-minute answer

PayLink is a **simulated online banking app**. A person signs up, gets a
checking account funded with **$200 of practice money**, and can then send money
to other PayLink users, move money between their own accounts, share an account
with someone (a *joint account*), request money, tag spending and set monthly
budgets.

No real bank or real money is involved. The important part for the database
course is that every money movement is recorded the way a real bank would: in
one **all-or-nothing database transaction**, with a **debit and a credit**
(double-entry bookkeeping), so balances can always be re-checked.

## The three pieces (architecture in plain words)

| Piece | Technology | Hosted on | Job |
|---|---|---|---|
| Frontend (what you see) | Next.js / React | Vercel | Screens, forms, buttons |
| Backend (the API) | Python FastAPI | Render / Vercel | Checks who you are, validates input, calls the database |
| Database | PostgreSQL | Supabase | Stores everything and enforces the money rules |

The browser **never talks to the database directly**. It talks to the backend,
the backend checks your login cookie, and only then runs SQL. The riskiest logic
(moving money) lives **inside PostgreSQL itself** as a stored function called
`paylink.execute_transfer`, so even a buggy backend cannot skip the rules.

The database has **12 tables** in a private schema called `paylink`
(see doc 1).

## Main features and how to use them in the UI

| Feature | Where in the UI | How to use it | What happens in the database |
|---|---|---|---|
| Sign up | Sign-in page -> **Create account** | Enter name, username, email, password | One transaction inserts the user, opens a $200 checking account and makes the user its holder |
| Sign in / demo profiles | Sign-in page | Type credentials, or click the **Sai** / **Siddhardth** demo cards | Password checked against an Argon2 hash; an 8-hour signed session cookie is set |
| Overview | Left menu -> **Overview** | See total balance, 7-day chart, this month in/out, accounts, recent activity | Read-only queries over accounts and transfers |
| Hide amounts | Eye icon next to the balance | Click to mask all amounts (also inside PayBot) | Nothing; display only |
| Send money | **Send money** button | Pick recipient -> amount, source account, memo -> **Review** -> confirm | `execute_transfer` runs in one transaction (doc 5) |
| Move between own accounts | **Send money** -> choose one of your own accounts as destination | Pick from/to accounts and amount | Same `execute_transfer`; shows as *internal* |
| Saved recipients | Inside Send money | Save a person + account for next time | Row in `saved_recipients` |
| Open another account | Accounts -> **Open an account** dialog (or **Make room for more**) | Choose bank, type (checking/savings), label | `open_account` function, max 4 accounts per person, $200 starting balance |
| Joint account (shared ownership) | Accounts -> **Invite a joint owner** | Enter the other person's username; they **accept** in their Accounts tab | Invitation row (expires in 7 days); on accept a new `account_holders` row |
| Payment requests | Accounts -> **Request money** | Ask a user for an amount into one of your accounts; payer clicks **Pay request** (choosing a source) or **Decline**; you can **Cancel** | `payment_requests` row; paying calls `execute_transfer` and links the receipt, all in one transaction |
| Activity | Left menu -> **Activity** | Search, filter Sent/Received/Between accounts, date range, account | Uses the transfer history indexes |
| Receipt / ledger details | Click any transaction | Shows the debit and credit postings and any historical return link | `transfer_detail` function |
| Categories and budgets | Open a transaction (details) / budgets area | Tag a payment Food/Household/Transport/Other; set a monthly limit per category | `transfer_categories` and `monthly_budgets` |
| CSV export | Activity -> export button (CSV) | Downloads your history | Read-only query |
| Insights | Left menu -> **Insights** | 7/30/90-day money in/out, by account | Aggregate queries (SUM ... FILTER) |
| Balance | Left menu -> **Balance** | Per-account breakdown of total balance | Reads `bank_accounts` |
| PayBot | **PayBot** button (sidebar) | Ask questions like "How much did I send this week?" | Answers only from *your* own data; respects hidden amounts |

## Words you will hear

- **Cents**: all money is stored as whole numbers of cents (`$12.34` = `1234`), so
  there are no rounding errors from decimals.
- **Transaction (database)**: a group of SQL statements that either *all*
  succeed (COMMIT) or *all* are undone (ROLLBACK). Half-finished payments cannot
  exist.
- **Ledger / postings**: for each transfer the database writes one *debit*
  (money leaving, negative) and one *credit* (money arriving, positive).
- **Idempotency key**: a random ID the browser attaches to a payment so that
  if the same request is sent twice (double click, retry), money moves only once.
- **Joint account**: one account, one balance, several owners.

## What is simulated / missing today (and the future plan)

| Today (simulated) | Future with real services |
|---|---|
| Bank accounts are created inside PayLink with $200 practice money | Connect real banks with aggregation APIs/SDKs (for example Plaid, Stripe Financial Connections, or Open Banking APIs) to pull real accounts, balances and transactions with the user's consent |
| Banks are a small reference list | Use real routing data from the provider |
| Transfers move numbers between PayLink rows instantly | Send real payments through a payment rail/processor (ACH, card or instant payment APIs) with pending and settled states |
| Sign-in is username/password | Add multi-factor authentication and device checks |
| Notifications are basic | Email/SMS/push alerts for received money and requests |
| No scheduled payments | Recurring payments as a separate table with per-run results |
| PayBot uses local rule-based answers (AI model access pending) | Full AI assistant over the user's own data |

Good way to say it: *"The banking connection is simulated so we could focus on a
correct database design. The schema already separates banks, accounts, owners and
ledger postings, so real bank APIs could feed the same tables later."*
