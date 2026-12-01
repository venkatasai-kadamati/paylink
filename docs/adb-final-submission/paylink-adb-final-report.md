# PayLink

**Simulated peer-to-peer banking · CS 5600 Advanced Database Systems · Fall 2026**

Venkata Sai Kadamati and Siddhardth

## 1. Project overview

PayLink lets users open simulated bank accounts, share an account, save recipients, and send or request money. Recipients can pay or decline a request; the requester can cancel it while it is unpaid. In Activity, users can tag outgoing payments and set monthly category budgets. Budgets help users compare spending with their plans; they do not block payments. No money moves outside the simulation.

Next.js runs on Vercel, FastAPI on Render, and PostgreSQL on Supabase. The browser sends requests to the application, not to the database. The backend verifies the signed-in user before it reads or changes that user's data.

[Open the PayLink website](https://paylink-radiant690s-projects.vercel.app/).

## 2. Database design

The private database schema contains 12 tables. Users, banks, accounts, holders, and invitations describe profiles and account access. Transfers and postings record money movement. Saved recipients, payment requests, spending categories, transfer categories, and monthly budgets support the day-to-day payment workflows.

The holders table connects users to accounts. A joint account still has one balance, no matter how many people own it. Each transfer has one debit and one credit. A paid request links to exactly one receipt; a cancelled request has no receipt. Historical returns link two transfers without a separate table or a new return action.

![Core banking Chen diagram](paylink-chen-er-diagram.png)

![Payment and spending workflows Chen diagram](paylink-chen-workflows.png)

The diagrams use orange entities, blue attributes, green relationships, and red participation limits. Solid underlines mark primary keys. Double borders show that TransferPosting depends on a transfer; its dashed side key distinguishes debit from credit for that transfer. User, BankAccount, and Transfer appear in both views but are stored only once.

## 3. Constraints, normalization, and transactions

Primary keys identify rows and foreign keys protect references. Unique constraints prevent duplicate memberships, duplicate transfer retries, and two requests sharing one paid receipt. Checks require a positive payment or budget, a first-of-month budget date, and a receipt only when the request is paid. Deferred triggers require both matching postings before a transfer commits.

The design reaches third normal form under its stated dependencies. Bank names, user profiles, and category labels are stored once. A monthly limit depends on the full combination of user, month, and category. Posting side and signed amount are kept together for clear receipts and simple reconciliation; this relation is in third normal form but not Boyce–Codd normal form.

The payment routine locks the request, verifies the payer and funds, and commits the transfer, both postings, balance updates, and paid status together. If a payment and cancellation arrive together, only one closes the request. The database also uses row-level security and a restricted application role; money writes occur through database routines.

## 4. Dataset, queries, and indexes

The hosted teaching data is synthetic. A verified snapshot contained 99 rows, including 11 users, 14 accounts, 15 transfers, and 30 postings. The dataset-size query reports current counts rather than assuming that demo activity stays fixed. The reconciliation query found no mismatched balances in that snapshot.

The request inbox filters by requester or payer. Transfer history combines transfers from and to the user's accounts. The monthly report groups tagged outgoing payments, joins category limits, and retains categories with no spending. Reconciliation compares each stored balance with its opening balance plus signed postings.

Seven non-unique B-tree indexes support these recurring lookups: one for account holders by account, two for invitation participants, two for transfer history by account and time, and two for payment request participants. Primary and unique keys supply the other lookup paths. The budget key supports finding limits for one user and month.

In a separate local experiment, PostgreSQL used the outgoing account-and-time index for recent transfers and combined both participant indexes for requests. Removing those indexes changed the lookups to sequential scans. The experiment used synthetic data and was rolled back; it shows which access paths the database chose, not hosted response times.

## 5. Demo and lessons learned

Create two requests from one demo user. Cancel the first, then use the other profile to pay the second. Open the paid receipt in Activity to show both postings. Tag the outgoing payment as Food and set a budget. Show how spent and remaining amounts change without affecting either account balance.

Run the paid-request receipt, monthly budget, and reconciliation queries in the submission SQL. The first joins a request to its postings; the second combines category totals and monthly limits; the last checks that every stored balance matches the independent journal calculation.

The main lesson was to keep a request separate from a transfer: asking for money does not move funds. Keeping status changes and postings together makes payment safe, and reusing the ledger and category data makes budgeting possible without adding duplicate balances or totals.
