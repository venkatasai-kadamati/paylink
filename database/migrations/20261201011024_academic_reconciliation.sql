-- Reconciliation view: compares each account's stored balance against opening_balance + sum(postings).
-- difference_cents should always be 0; security_invoker keeps the caller's permissions.
CREATE VIEW paylink.account_reconciliation WITH (security_invoker = true) AS
WITH posting_totals AS (
    SELECT account_id, sum(delta_cents) AS net_cents
    FROM paylink.transfer_postings
    GROUP BY account_id
)
SELECT a.id AS account_id, a.opening_balance_cents,
       coalesce(p.net_cents, 0) AS net_posting_cents,
       a.opening_balance_cents + coalesce(p.net_cents, 0) AS expected_balance_cents,
       a.balance_cents AS actual_balance_cents,
       a.balance_cents - a.opening_balance_cents - coalesce(p.net_cents, 0) AS difference_cents
FROM paylink.bank_accounts a
LEFT JOIN posting_totals p ON p.account_id = a.id;

REVOKE ALL ON paylink.account_reconciliation FROM PUBLIC;

-- The app uses invitation acceptance for every new co-owner.
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'paylink_api') THEN
        REVOKE EXECUTE ON FUNCTION paylink.add_account_holder(uuid,uuid,text) FROM paylink_api;
    END IF;
END $$;
