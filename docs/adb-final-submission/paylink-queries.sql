-- PayLink practical payments SQL
-- Run each statement separately in Supabase. All examples are read-only.
-- Amounts are in cents.

-- 1. Dataset size
-- Count application rows, excluding platform and migration tables.
SELECT 'users' AS table_name, count(*) AS row_count FROM paylink.users
UNION ALL SELECT 'banks' AS table_name, count(*) AS row_count FROM paylink.banks
UNION ALL SELECT 'bank_accounts' AS table_name, count(*) AS row_count FROM paylink.bank_accounts
UNION ALL SELECT 'account_holders' AS table_name, count(*) AS row_count FROM paylink.account_holders
UNION ALL SELECT 'account_invitations' AS table_name, count(*) AS row_count FROM paylink.account_invitations
UNION ALL SELECT 'transfers' AS table_name, count(*) AS row_count FROM paylink.transfers
UNION ALL SELECT 'transfer_postings' AS table_name, count(*) AS row_count FROM paylink.transfer_postings
UNION ALL SELECT 'saved_recipients' AS table_name, count(*) AS row_count FROM paylink.saved_recipients
UNION ALL SELECT 'payment_requests' AS table_name, count(*) AS row_count FROM paylink.payment_requests
UNION ALL SELECT 'spending_categories' AS table_name, count(*) AS row_count FROM paylink.spending_categories
UNION ALL SELECT 'transfer_categories' AS table_name, count(*) AS row_count FROM paylink.transfer_categories
UNION ALL SELECT 'monthly_budgets' AS table_name, count(*) AS row_count FROM paylink.monthly_budgets;

-- 2. Active accounts
-- Start with SELECT, WHERE, ORDER BY and LIMIT. The account number is masked.
SELECT label, account_type, right(account_number,4) AS last_four, balance_cents
FROM paylink.bank_accounts WHERE active
ORDER BY created_at DESC, id DESC LIMIT 5;

-- 3. Joint accounts
-- JOIN through the owner bridge. HAVING keeps accounts with multiple holders.
SELECT a.label, b.name AS bank, count(*) AS holders
FROM paylink.bank_accounts a
JOIN paylink.banks b ON b.id=a.bank_id
JOIN paylink.account_holders h ON h.account_id=a.id
GROUP BY a.id,a.label,b.name
HAVING count(*) > 1 ORDER BY a.label;

-- 4. Saved recipients
-- Load the recipient shortcuts for a user. The app takes the user identity from the signed-in session.
SELECT recipient.username AS recipient, b.name AS bank, right(a.account_number,4) AS last_four
FROM paylink.saved_recipients s
JOIN paylink.users owner ON owner.id=s.user_id
JOIN paylink.users recipient ON recipient.id=s.recipient_id
JOIN paylink.bank_accounts a ON a.id=s.account_id
JOIN paylink.banks b ON b.id=a.bank_id
WHERE owner.username='sai' AND a.active
ORDER BY recipient.username, a.id;

-- 5. Payment requests
-- Show Sai's inbox and outbox. A pending, declined, or cancelled request has no receipt.
WITH actor AS (SELECT id FROM paylink.users WHERE username='sai')
SELECT requester.full_name AS requested_by, payer.full_name AS requested_from,
       r.amount_cents, r.status, r.memo
FROM paylink.payment_requests r
JOIN paylink.users requester ON requester.id=r.requester_id
JOIN paylink.users payer ON payer.id=r.payer_id
WHERE r.requester_id=(SELECT id FROM actor) OR r.payer_id=(SELECT id FROM actor)
ORDER BY (r.status='pending') DESC,r.created_at DESC,r.id DESC LIMIT 10;

-- 6. Paid request to receipt
-- Paying a request creates an ordinary transfer. The request references the receipt and its postings balance.
SELECT r.memo, r.amount_cents, r.paid_transfer_id AS receipt_id,
       count(*) AS postings, sum(p.delta_cents) AS net_cents
FROM paylink.payment_requests r
JOIN paylink.transfer_postings p ON p.transfer_id=r.paid_transfer_id
WHERE r.status='paid'
GROUP BY r.id,r.memo,r.amount_cents,r.paid_transfer_id
ORDER BY r.created_at DESC,r.id DESC LIMIT 5;

-- 7. Recent account history
-- UNION combines outgoing and incoming transfers with one row for each receipt.
WITH mine AS (
    SELECT h.account_id FROM paylink.account_holders h
    JOIN paylink.users u ON u.id=h.user_id WHERE u.username='sai'
)
SELECT t.id,t.created_at,t.amount_cents FROM paylink.transfers t
JOIN mine m ON m.account_id=t.source_account_id
UNION
SELECT t.id,t.created_at,t.amount_cents FROM paylink.transfers t
JOIN mine m ON m.account_id=t.destination_account_id
ORDER BY created_at DESC,id DESC LIMIT 5;

-- 8. Spending by category
-- Group Sai's tagged payments by category, including categories without tags.
SELECT c.label AS category, count(t.id) AS payments, coalesce(sum(t.amount_cents),0) AS total_cents
FROM paylink.spending_categories c
LEFT JOIN paylink.transfer_categories tag ON tag.category_code=c.code
    AND tag.user_id=(SELECT id FROM paylink.users WHERE username='sai')
LEFT JOIN paylink.transfers t ON t.id=tag.transfer_id
GROUP BY c.code,c.label ORDER BY total_cents DESC,c.label;

-- 9. Receipt entries
-- Debit and credit postings give the two sides of each completed payment.
WITH recent AS (
    SELECT id,created_at FROM paylink.transfers ORDER BY created_at DESC,id DESC LIMIT 3
)
SELECT t.id AS receipt_id, a.label, p.side, p.delta_cents
FROM recent t JOIN paylink.transfer_postings p ON p.transfer_id=t.id
JOIN paylink.bank_accounts a ON a.id=p.account_id
ORDER BY t.created_at DESC,t.id DESC,p.delta_cents;

-- 10. Reconcile account balances
-- Opening cents plus net postings should equal the stored balance.
SELECT count(*) AS accounts_checked,
       count(*) FILTER (WHERE difference_cents <> 0) AS mismatched_accounts
FROM paylink.account_reconciliation;

-- 11. Indexes for the app
-- These secondary indexes support looking up owners, transfer history, or a user’s payment requests.
SELECT tablename,indexname,indexdef
FROM pg_indexes WHERE schemaname='paylink'
AND indexname IN ('account_holders_account_idx','account_invitations_invitee_idx',
    'account_invitations_inviter_idx','transfers_source_time_idx',
    'transfers_destination_time_idx','payment_requests_requester_idx','payment_requests_payer_idx')
ORDER BY tablename,indexname;

-- 12. Monthly budget versus spending
-- Compare Sai's plans with tagged outgoing payments in the current Central time month.
-- A null limit or remaining amount means there is no budget for that category.
WITH actor AS (SELECT id FROM paylink.users WHERE username='sai'),
bounds AS (SELECT date_trunc('month',now() AT TIME ZONE 'America/Chicago')::date AS month_start),
spending AS (
    SELECT tag.category_code,sum(t.amount_cents) AS spent_cents
    FROM paylink.transfer_categories tag
    JOIN paylink.transfers t ON t.id=tag.transfer_id
    CROSS JOIN actor CROSS JOIN bounds
    WHERE tag.user_id=actor.id
      AND t.created_at >= bounds.month_start::timestamp AT TIME ZONE 'America/Chicago'
      AND t.created_at < (bounds.month_start + interval '1 month') AT TIME ZONE 'America/Chicago'
    GROUP BY tag.category_code
)
SELECT bounds.month_start,c.label,b.limit_cents,coalesce(s.spent_cents,0) AS spent_cents,
       b.limit_cents-coalesce(s.spent_cents,0) AS remaining_cents
FROM paylink.spending_categories c
CROSS JOIN bounds
LEFT JOIN spending s ON s.category_code=c.code
LEFT JOIN paylink.monthly_budgets b ON b.category_code=c.code
    AND b.month_start=bounds.month_start AND b.user_id=(SELECT id FROM actor)
ORDER BY c.label;

-- 13. Historical return receipts
-- The reversing transfer stores a link to the original; both ledger entries remain intact.
SELECT original.id AS original_receipt,returned.id AS returning_receipt,
       original.amount_cents,returned.reversal_reason
FROM paylink.transfers returned
JOIN paylink.transfers original ON original.id=returned.reverses_transfer_id
ORDER BY returned.created_at DESC,returned.id DESC;
