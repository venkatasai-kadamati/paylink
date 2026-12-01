# PayLink — presentation preparation

## 01 | PayLink: simulated bank payments

**What to say:** PayLink is a teaching version of a peer-to-peer banking app. A user can open a simulated account, invite a joint owner, send money, or request money from another user. Saved recipients are shortcuts for future payments. In Activity, users can categorize outgoing payments and compare this month's total with a budget.

**Why it matters:** Each feature has a database purpose. A joint account needs an ownership link, a request needs its own lifecycle, and budgets need both a limit and a way to calculate spending. No real bank is connected and all money is simulated.

**Likely question:** Can someone be paid before accepting? A request does not debit anyone. The payer has to confirm from an account they own. A direct transfer is a separate workflow.

## 02 | PayLink — Chen ER diagram

**What to say:** Start at Bank, then follow Maintains to BankAccount. AccountHolder connects User to BankAccount and records when each user joined the account. Invitations are separate because someone can be invited before becoming an owner. Follow an account's source or destination connection to Transfer, then follow Has posting to the two ledger entries.

**How to read the symbols:** Orange rectangles are entities, blue ovals are attributes, and green diamonds are relationships. Red numbers are minimum and maximum participation at that entity's end. A solid underline is a primary key. The double rectangle and diamond mark the weak TransferPosting entity and its identifying relationship. Its dashed side attribute distinguishes debit from credit within one transfer; the complete key also needs the transfer ID.

**Likely question:** Does a historical return delete the original? No. It is a separate transfer with its own postings that points back to the original. Each transfer can be linked to at most one other transfer in each of the two return roles.

**Visual:** [Open the full ER diagram](https://github.com/venkatasai-kadamati/paylink/blob/main/docs/adb-final-submission/paylink-chen-er-diagram.png) to zoom in.

## 03 | Relationships that support payments and spending

**What to say:** Refer back to the full ER diagram. A saved recipient points to AccountHolder, not merely a username, so its destination must be a real holder-account pair. A request identifies the requester, payer, and destination. Before payment, it has no receipt; if paid, it points to one transfer. A payment receipt cannot satisfy two requests.

**How spending is modeled:** A user can classify the same transfer at most once. Category labels live in a single catalog. A monthly budget is identified by the user, the first day of the month, and the category. Saving a budget changes a limit, not the balance.

**Likely question:** Why not put a single category on Transfer? Categories describe one user's view of a transfer. Separate tags also let someone update a category without modifying the ledger record.

## 04 | Constraints and normalization

**What to say:** Primary keys identify rows. Foreign keys prevent broken links. A unique requester receipt link prevents two requests claiming one transfer. Checks require positive amounts, valid budget months, and a receipt exactly when the request status is paid. Deferred checks enforce the correctly signed debit and credit at commit. Row-level security and a restricted API role protect the private schema.

**Normalization example:** A bank name belongs to Bank and a category label belongs to SpendingCategory, not to each account or tag. A budget limit depends on the full user-month-category key. Spending is calculated, not stored with the limit. A posting is in third normal form under the stated dependencies, but not Boyce–Codd: within a posting, the sign identifies its side, and the sign alone is not a key.

**Likely question:** Why store balances if they can be calculated? The account stores its running balance for current reads. Each transfer updates it with the postings atomically. Reconciliation independently checks the two against each other.

## 05 | Dataset

**What to say:** The demo uses synthetic users, banks, accounts, and payments, including a joint account and a historical return. A verified hosted snapshot had 99 rows in 12 tables: 11 users, 14 accounts, 15 transfers, and 30 postings. The counts change as demo users create activity, so run Query 1 before presenting.

**What it proves:** The 30 postings match two postings for each of the 15 transfers. Query 10 is the stronger check: it found zero mismatched balances in the snapshot. This teaching dataset is not big enough to prove an index speedup.

**Likely question:** What did you use to check indexes? A separate local dataset added 20,000 synthetic transfers and 20,000-plus requests in a transaction that was rolled back. That let PostgreSQL show its chosen access paths without altering the hosted demo.

## 06 | Queries worth showing

**What to say:** Query 6 links a paid request to its receipt and sums its postings. Expect one result row for each returned request, two postings, and zero net cents. Query 12 totals tagged spending only within the current Central-time month and compares it with the limit. Query 10 compares stored and independently calculated balances.

**How to present:** Keep the slide short. Open the runnable SQL and point out the join from the paid receipt to the postings, the month window and grouped spending, and the filtered mismatch count. The appendix explains all 13 queries and how to interpret their output.

**Likely question:** Does a zero net payment mean no money moved? No. The debit and credit have equal magnitude and opposite signs. Each affected account still changes.

## 07 | Indexes and why they exist

**What to say:** PostgreSQL uses B-tree indexes for the recurring lookups. Sorting transfer history by newest for one account fits the source-account/time or destination-account/time index; the receipt ID resolves matching timestamps. The request list filters by either requester or payer, using one index for each participant role. The account-holder bridge index supports reverse lookups by account, and two invitation indexes cover both participant roles.

**What the plan showed:** On local synthetic data, the source-history lookup used its matching index for the first page; removing it produced a sequential scan and sort. When both request indexes were present, PostgreSQL combined them with a bitmap OR. Removing both changed the request filter to a sequential scan. Those are plan observations, not production timing claims.

**Likely question:** Why not index every column? Indexes take storage and add write work. The budget primary key already covers a user's month. There is no separate index for a field without a demonstrated lookup.

## 08 | From browser to database

**What to say:** When the payer confirms, the browser sends a request to Next.js on the same origin. Next.js forwards it to FastAPI. The API gets the payer from the session, not from a form field, then calls the PostgreSQL payment routine with the request and chosen source account.

**What happens in PostgreSQL:** It locks the request row and verifies the payer, status, and funds. It records the transfer, debit and credit, balance changes, and receipt link in one transaction. An error rolls the operation back. Activity then reads the receipt; the browser never connects to the database.

**Likely question:** What if Cancel arrives while Pay is running? The request row lock makes one decision wait. Only the first valid decision closes the pending request. Repeating a successful Pay returns the linked receipt rather than creating another transfer.

## 09 | Live demo

**Before presenting:** Use disposable demo profiles on a writable local or isolated deployment. Make sure the two profiles have active funded accounts. Open Activity and the SQL workspace in separate tabs. Check that the demo environment uses the schema and app version shown in the slides.

**Run in order:** From the first profile, show a shared account and a saved recipient. In Accounts, request two small payments from the other profile. Cancel one and show that it has no receipt. Switch profiles, pay the other, and open its Activity receipt. Show the debit and credit, tag the outgoing payment Food, and set a Food limit. The amount spent should equal tagged outgoing payments in this Central month, not all account activity.

**Close the demo:** Run Query 6 for the paid request, Query 12 for the payer used in the demo (change the example username if needed), and Query 10 for reconciliation. If a write demo is not available, use a prepared isolated run or recording; do not change the shared hosted demo just to reproduce it.

## 10 | Challenge and lessons

**What to say:** A payment request is a promise, not a financial event. Early in the flow there may be a pending record and nothing in the journal. Keeping the request separate gives cancellation a clear meaning. Joining the money movement and status in one transaction prevents a paid request with no receipt or duplicate transfers caused by retries.

**Second lesson:** A budget is an intention and a posting is a fact. By storing the limit separately and using the original transfer to calculate tagged spending, PayLink can show a useful comparison without inventing duplicate balances or changing the ledger.

**Likely question:** What would you extend? Add scheduled recurring payments as a separate workflow with explicit execution dates and per-run outcomes, rather than turning a budget or unpaid request into a recorded transfer.

## SQL reference | All runnable queries

**1. Dataset size.** Count rows in each of the 12 application tables. UNION ALL stacks the counts without removing duplicates. Use the result for the current dataset slide, not as a performance test.

**2. Active accounts.** Filter to active accounts, sort newest first, and take five. The last four account digits are enough to identify an account in class; the displayed balance is in cents.

**3. Joint accounts.** Join accounts to banks and the holder bridge. Group by account and count holder rows; HAVING keeps only groups with more than one owner. Grouping by account ID avoids conflating two accounts with the same label.

**4. Saved recipients.** Join the shortcut to its owner, recipient, bank account, and bank. Filter to Sai's active destinations and show the last four digits. If there are no rows, that user has no active saved shortcut in the current dataset.

**5. Payment requests.** Look up Sai once, then find rows where he is either requester or payer. Join User in both roles for readable names. Show pending items first and recent items before older ones; cancelled or declined items are not payments.

**6. Paid request to receipt.** Join the paid request's receipt ID to its postings, then group by request. Expect two postings and net zero cents for each result. A pending or cancelled request is intentionally absent.

**7. Recent account history.** Find Sai's accounts using AccountHolder. UNION combines outgoing and incoming receipts without duplication if Sai owns both sides. Sort the combined result once and show the most recent five.

**8. Spending by category.** Start from the category catalog, then LEFT JOIN Sai's tags and their transfers. COUNT counts matched payments, and SUM totals their cents. COALESCE shows zero for empty categories. This is all tagged spending, not limited to a month.

**9. Receipt entries.** Select the three most recent receipts before joining them to postings and account labels. Expect two rows per receipt: a negative debit and a positive credit. The row pairs show which accounts actually changed.

**10. Reconcile account balances.** The reconciliation view computes each expected balance from opening balance plus signed postings. Count all checked accounts and separately count nonzero differences. The mismatch count should be zero.

**11. Indexes for the app.** Read PostgreSQL's index catalog for the seven named secondary indexes. Check column order and sort direction in the definitions. This query proves that the indexes exist; EXPLAIN is what shows whether the planner chose them.

**12. Monthly budget versus spending.** Compute this month's Central-time boundaries, total Sai's tagged payments in that half-open interval, and join category limits. Keep all categories, even those without activity or a limit. An unset limit produces blank remaining; a negative remaining amount means over budget.

**13. Historical return receipts.** Join Transfer to itself from the reversing row to the original. Show both receipt IDs and the stored reason; neither receipt is deleted. An empty result means the selected dataset has no historical return.
