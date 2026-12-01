-- ============================================================================
-- PayLink Queries — Advanced Database Systems Demo Notebook
-- ============================================================================
-- Ordered Basic -> Important -> Indexes & Execution Plans (100% READ-ONLY).
-- Paste into a new Supabase SQL Editor query named "PayLink Queries", then
-- highlight any numbered block and click Run (Cmd/Ctrl + Enter).
-- ============================================================================


-- ============================================================================
-- PART 1: BASIC QUERIES (ACCOUNTS, BANKS, JOINT OWNERSHIP)
-- ============================================================================

-- 1. User's Accounts with Bank Name, Masked Last-4, and Co-Owner Count
--    (Production ACCOUNT_SQL used by FastAPI /api/accounts & /api/workspace)
SELECT
    a.id,
    a.label,
    a.account_type,
    a.balance_cents / 100.0                      AS balance_usd,
    right(a.account_number, 4)                   AS last4,
    b.name                                       AS bank_name,
    (SELECT count(*)
     FROM paylink.account_holders h2
     WHERE h2.account_id = a.id)                 AS holder_count
FROM paylink.bank_accounts a
JOIN paylink.banks b           ON b.id = a.bank_id
JOIN paylink.account_holders h ON h.account_id = a.id
JOIN paylink.users u           ON u.id = h.user_id
WHERE u.username = 'sai'
ORDER BY a.created_at, a.id;


-- 2. Many-to-Many Joint Accounts (HAVING count(*) > 1)
--    Shows shared single-balance ownership resolved via account_holders
SELECT
    a.id                                         AS account_id,
    a.label,
    a.balance_cents / 100.0                      AS shared_balance_usd,
    count(*)                                     AS owner_count,
    string_agg(u.username, ', ' ORDER BY u.username) AS owners
FROM paylink.bank_accounts a
JOIN paylink.account_holders h ON h.account_id = a.id
JOIN paylink.users u           ON u.id = h.user_id
GROUP BY a.id, a.label, a.balance_cents
HAVING count(*) > 1;


-- ============================================================================
-- PART 2: IMPORTANT APPLICATION & LEDGER QUERIES
-- ============================================================================

-- 3. Optimized Transfer History (CROSS JOIN LATERAL + UNION Top-200)
--    Production HISTORY_SQL: avoids unindexable OR; uses composite B-trees
--    2M-row benchmark: 623.38 ms -> 7.91 ms (heavy), 536.43 ms -> 1.98 ms (typical)
WITH mine AS (
    SELECT h.account_id
    FROM paylink.account_holders h
    JOIN paylink.users u ON u.id = h.user_id
    WHERE u.username = 'sai'
),
candidates AS (
    SELECT t.id, t.created_at
    FROM mine m
    CROSS JOIN LATERAL (
        SELECT id, created_at
        FROM paylink.transfers
        WHERE source_account_id = m.account_id
        ORDER BY created_at DESC, id DESC
        LIMIT 200
    ) t
    UNION
    SELECT t.id, t.created_at
    FROM mine m
    CROSS JOIN LATERAL (
        SELECT id, created_at
        FROM paylink.transfers
        WHERE destination_account_id = m.account_id
        ORDER BY created_at DESC, id DESC
        LIMIT 200
    ) t
),
recent AS (
    SELECT id, created_at
    FROM candidates
    ORDER BY created_at DESC, id DESC
    LIMIT 200
)
SELECT
    t.id,
    t.amount_cents / 100.0                       AS amount_usd,
    t.memo,
    t.created_at,
    CASE
        WHEN t.source_account_id IN (SELECT account_id FROM mine)
         AND t.destination_account_id IN (SELECT account_id FROM mine) THEN 'internal'
        WHEN t.source_account_id IN (SELECT account_id FROM mine)      THEN 'sent'
        ELSE 'received'
    END                                          AS direction,
    s.label                                      AS source_label,
    d.label                                      AS destination_label
FROM recent r
JOIN paylink.transfers t     ON t.id = r.id
JOIN paylink.bank_accounts s ON s.id = t.source_account_id
JOIN paylink.bank_accounts d ON d.id = t.destination_account_id
ORDER BY t.created_at DESC, t.id DESC
LIMIT 20;


-- 4. Double-Entry Ledger Audit (Every Transfer = 1 Debit + 1 Credit, Sum = 0)
SELECT
    t.id                                         AS transfer_id,
    t.amount_cents / 100.0                       AS transfer_usd,
    count(p.side)                                AS posting_rows,
    sum(p.delta_cents)                           AS net_delta_cents,
    string_agg(p.side || ':' || (p.delta_cents / 100.0)::text, ', ' ORDER BY p.side) AS legs
FROM paylink.transfers t
JOIN paylink.transfer_postings p ON p.transfer_id = t.id
GROUP BY t.id, t.amount_cents
ORDER BY t.created_at DESC
LIMIT 15;


-- 5. Full Ledger Reconciliation (Expected vs Stored Balances = 0 Drift)
WITH posting_sums AS (
    SELECT account_id, sum(delta_cents) AS net_delta_cents
    FROM paylink.transfer_postings
    GROUP BY account_id
)
SELECT
    a.label,
    a.opening_balance_cents / 100.0              AS opening_usd,
    coalesce(p.net_delta_cents, 0) / 100.0       AS net_postings_usd,
    a.balance_cents / 100.0                      AS stored_balance_usd,
    (a.balance_cents - (a.opening_balance_cents + coalesce(p.net_delta_cents, 0))) AS drift_cents
FROM paylink.bank_accounts a
LEFT JOIN posting_sums p ON p.account_id = a.id
ORDER BY a.label;


-- 6. Deterministic Running Balance (SQL Window Function)
WITH target AS (
    SELECT a.id, a.opening_balance_cents
    FROM paylink.bank_accounts a
    JOIN paylink.account_holders h ON h.account_id = a.id
    JOIN paylink.users u           ON u.id = h.user_id
    WHERE u.username = 'sai' AND a.label = 'Everyday checking'
),
deltas AS (
    SELECT
        t.id, t.created_at, t.memo,
        CASE WHEN t.destination_account_id = a.id THEN t.amount_cents ELSE -t.amount_cents END AS change_cents,
        a.opening_balance_cents
    FROM paylink.transfers t
    JOIN target a ON t.source_account_id = a.id OR t.destination_account_id = a.id
)
SELECT
    id, created_at, memo,
    change_cents / 100.0                         AS change_usd,
    (opening_balance_cents + sum(change_cents) OVER (
        ORDER BY created_at, id ROWS UNBOUNDED PRECEDING
    )) / 100.0                                   AS running_balance_usd
FROM deltas
ORDER BY created_at, id;


-- 7. Weekly 7-Day Cashflow Series (generate_series + MATERIALIZED UNION)
--    2M-row benchmark: 2054.48 ms -> 0.47 ms (heavy), 1973.80 ms -> 0.33 ms (typical)
WITH days AS (
    SELECT generate_series(current_date - 6, current_date, '1 day')::date AS day
),
mine AS (
    SELECT h.account_id
    FROM paylink.account_holders h
    JOIN paylink.users u ON u.id = h.user_id
    WHERE u.username = 'sai'
),
relevant AS MATERIALIZED (
    SELECT t.id, t.amount_cents, t.created_at, t.source_account_id, t.destination_account_id
    FROM mine m JOIN paylink.transfers t ON t.source_account_id = m.account_id
    WHERE t.created_at >= current_date - 6 AND t.created_at < current_date + interval '1 day'
    UNION
    SELECT t.id, t.amount_cents, t.created_at, t.source_account_id, t.destination_account_id
    FROM mine m JOIN paylink.transfers t ON t.destination_account_id = m.account_id
    WHERE t.created_at >= current_date - 6 AND t.created_at < current_date + interval '1 day'
)
SELECT
    days.day,
    coalesce(sum(t.amount_cents) FILTER (WHERE t.source_account_id IN (SELECT account_id FROM mine)), 0) / 100.0 AS sent_usd,
    coalesce(sum(t.amount_cents) FILTER (WHERE t.destination_account_id IN (SELECT account_id FROM mine)), 0) / 100.0 AS received_usd
FROM days
LEFT JOIN relevant t
  ON t.created_at >= days.day AND t.created_at < days.day + interval '1 day'
GROUP BY days.day
ORDER BY days.day;


-- 8. Monthly Cashflow Summary (BRIN-128 Time Range Filter)
--    2M-row benchmark: ~512.1 ms -> ~36.3 ms using 32 KB BRIN-128 index
WITH mine AS (
    SELECT h.account_id
    FROM paylink.account_holders h
    JOIN paylink.users u ON u.id = h.user_id
    WHERE u.username = 'sai'
)
SELECT
    count(*)                                     AS transfer_count,
    coalesce(sum(amount_cents) FILTER (
        WHERE source_account_id IN (SELECT account_id FROM mine)
          AND destination_account_id NOT IN (SELECT account_id FROM mine)
    ), 0) / 100.0                                AS external_sent_usd,
    coalesce(sum(amount_cents) FILTER (
        WHERE destination_account_id IN (SELECT account_id FROM mine)
          AND source_account_id NOT IN (SELECT account_id FROM mine)
    ), 0) / 100.0                                AS external_received_usd
FROM paylink.transfers
WHERE created_at >= date_trunc('month', now())
  AND (source_account_id IN (SELECT account_id FROM mine)
       OR destination_account_id IN (SELECT account_id FROM mine));


-- ============================================================================
-- PART 3: ALL 24 INDEXES, TRIGGERS & EXPLAIN ANALYZE PLANS
-- ============================================================================

-- 9. Complete Index Catalog (All 24 Indexes: Name, Type, Size, Definition)
SELECT
    i.tablename                                  AS table_name,
    i.indexname                                  AS index_name,
    am.amname                                    AS index_type,
    pg_size_pretty(pg_relation_size(c.oid))      AS index_size,
    i.indexdef                                   AS definition
FROM pg_indexes i
JOIN pg_class c     ON c.relname = i.indexname
JOIN pg_namespace n ON n.oid = c.relnamespace AND n.nspname = i.schemaname
JOIN pg_am am       ON am.oid = c.relam
WHERE i.schemaname = 'paylink'
ORDER BY i.tablename, i.indexname;


-- 10. Deferred Constraint Triggers & SECURITY DEFINER Routines
SELECT
    t.tgname                                     AS trigger_name,
    c.relname                                    AS table_name,
    t.tgdeferrable                               AS is_deferrable,
    t.tginitdeferred                             AS initially_deferred
FROM pg_trigger t
JOIN pg_class c     ON c.oid = t.tgrelid
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'paylink' AND NOT t.tgisinternal
ORDER BY c.relname, t.tgname;


-- 11. EXPLAIN (ANALYZE, BUFFERS) — Account History (Composite B-tree)
--     (Tiny hosted dataset uses Seq Scan; 2M-row local dataset uses Index-Only Scan)
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, amount_cents, created_at
FROM paylink.transfers
WHERE source_account_id = (
    SELECT a.id FROM paylink.bank_accounts a
    JOIN paylink.account_holders h ON h.account_id = a.id
    JOIN paylink.users u           ON u.id = h.user_id
    WHERE u.username = 'sai' AND a.label = 'Everyday checking'
)
ORDER BY created_at DESC, id DESC
LIMIT 20;


-- 12. EXPLAIN (ANALYZE, BUFFERS) — Recent Month Scan (BRIN-128)
EXPLAIN (ANALYZE, BUFFERS)
SELECT count(*), coalesce(sum(amount_cents), 0) / 100.0 AS volume_usd
FROM paylink.transfers
WHERE created_at >= date_trunc('month', now());
