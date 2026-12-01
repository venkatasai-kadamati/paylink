# PayLink — slide content

Use the text below on the slides. Speaker explanations and SQL walkthroughs are in the separate preparation PDF.

## 1. PayLink: simulated bank payments

- Open an account, share ownership, and send simulated money.
- Save recipients; create, pay, decline, or cancel requests.
- Tag spending and compare it with monthly limits.

## 2. PayLink — Chen ER diagram

**Visual:** [Full PayLink ER diagram](paylink-chen-er-diagram.png) (use the full slide).

## 3. Relationships that support payments and spending

- A saved recipient must be linked to the destination account.
- A paid request links to one transfer.
- One budget per user, month, and category.

## 4. Constraints and normalization

- Keys protect references and prevent duplicates.
- Checks protect valid amounts, dates, and statuses.
- Third normal form: store bank names, user details, and category labels once.
- A transfer and its two postings commit together.

## 5. Dataset

- Synthetic accounts and payments; no real money.
- Hosted snapshot: 49,863 rows across 12 tables.
- Key counts: 1,511 users, 1,814 accounts, 10,967 transfers, 21,934 postings.
- Reconciliation found no balance mismatches in that snapshot.

## 6. Queries worth showing

- Paid request → receipt → two postings.
- Monthly budget → tagged spending → remaining amount.
- Opening balance + net postings → balance check.

## 7. Indexes and why they exist

- Account and time: recent incoming and outgoing transfers.
- Requester and payer: payment request lists.
- Account holders and invitation participants: account access.
- Budget primary key: a user's limits for the month.

## 8. From browser to database

- Next.js forwards the payment decision to FastAPI.
- FastAPI checks who is signed in.
- PostgreSQL checks the request and funds, then commits the payment.
- Activity shows the receipt and both postings.

## 9. Live demo

- Open a shared account and show a saved recipient.
- Create two requests: cancel one and pay the other.
- Open the paid receipt, tag the transfer, and set a budget.
- Run the receipt, budget, and reconciliation queries.

## 10. Challenge and lessons

- Asking for money does not move money.
- Pay and cancel cannot both win.
- Budgets reuse the ledger; they do not move funds or block payment.
