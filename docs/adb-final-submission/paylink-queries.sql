-- PayLink coursework SQL
-- Run each statement separately in Supabase. All examples are read-only.
-- Amounts are in cents.

-- 1. Dataset size
-- Count the rows in each application table before presenting.
SELECT 'users' AS table_name, count(*) AS rows FROM paylink.users
UNION ALL SELECT 'banks', count(*) FROM paylink.banks
UNION ALL SELECT 'bank_accounts', count(*) FROM paylink.bank_accounts
UNION ALL SELECT 'account_holders', count(*) FROM paylink.account_holders
UNION ALL SELECT 'account_invitations', count(*) FROM paylink.account_invitations
UNION ALL SELECT 'transfers', count(*) FROM paylink.transfers
UNION ALL SELECT 'transfer_postings', count(*) FROM paylink.transfer_postings
UNION ALL SELECT 'transfer_reversals', count(*) FROM paylink.transfer_reversals;

-- 2. Find active accounts
-- Practice SELECT, WHERE, ORDER BY, and LIMIT using masked account numbers.
SELECT label, right(account_number, 4) AS last_four, balance_cents
FROM paylink.bank_accounts
WHERE active
ORDER BY balance_cents DESC, id
LIMIT 8;

-- 3. Account ownership
-- The bridge table gives each account one row per owner. Group and count the holders to find shared accounts.
SELECT a.label, b.name AS bank, count(*) AS holders
FROM paylink.bank_accounts a
JOIN paylink.banks b ON b.id = a.bank_id
JOIN paylink.account_holders h ON h.account_id = a.id
GROUP BY a.id, a.label, b.name
HAVING count(*) > 1
ORDER BY a.label;

-- 4. Recent account activity
-- Filter by account ownership and use UNION so transfers between a user's own accounts appear once.
WITH mine AS (
    SELECT h.account_id
    FROM paylink.account_holders h
    JOIN paylink.users u ON u.id = h.user_id
    WHERE u.username = 'sai'
)
SELECT t.id, t.created_at, t.amount_cents FROM paylink.transfers t
JOIN mine m ON m.account_id = t.source_account_id
UNION
SELECT t.id, t.created_at, t.amount_cents FROM paylink.transfers t
JOIN mine m ON m.account_id = t.destination_account_id
ORDER BY created_at DESC, id DESC
LIMIT 10;

-- 5. Invitation and ownership
-- An invitation records the request. The holder row grants access after acceptance.
SELECT a.label, i.decision, h.user_id IS NOT NULL AS now_holds_account
FROM paylink.account_invitations i
JOIN paylink.bank_accounts a ON a.id = i.account_id
LEFT JOIN paylink.account_holders h
  ON h.account_id = i.account_id AND h.user_id = i.invitee_id
ORDER BY i.created_at DESC, i.id DESC LIMIT 10;

-- 6. Receipt and return
-- Each receipt has debit and credit postings. A returned payment preserves the original receipt and links a second transfer.
WITH recent AS (
    SELECT id, created_at FROM paylink.transfers
    ORDER BY created_at DESC, id DESC LIMIT 5
)
SELECT t.id AS receipt_id, p.side, p.delta_cents, r.reversing_transfer_id
FROM recent t
JOIN paylink.transfer_postings p ON p.transfer_id = t.id
LEFT JOIN paylink.transfer_reversals r ON r.original_transfer_id = t.id
ORDER BY t.created_at DESC, t.id DESC, p.delta_cents;

-- 7. Check account balances
-- Expected balance is opening balance plus net postings. The mismatch count should be zero.
SELECT count(*) AS accounts_checked,
       count(*) FILTER (WHERE difference_cents <> 0) AS mismatched_accounts
FROM paylink.account_reconciliation;

-- 8. One query plan
-- The source-account index matches this filter and sort order. PostgreSQL can choose a sequential scan when the table is small.
EXPLAIN
SELECT id, created_at, amount_cents
FROM paylink.transfers
WHERE source_account_id = (
    SELECT h.account_id FROM paylink.account_holders h
    JOIN paylink.users u ON u.id = h.user_id
    WHERE u.username = 'sai'
    ORDER BY h.joined_at, h.account_id LIMIT 1
)
ORDER BY created_at DESC, id DESC LIMIT 10;
