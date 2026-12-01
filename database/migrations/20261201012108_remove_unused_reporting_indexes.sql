-- Keep the indexes used by the app's account, transfer and invitation lookups.
-- Date-only analytics and full reconciliation can scan this small demo dataset.
SET LOCAL lock_timeout = '3s';
DROP INDEX IF EXISTS paylink.transfers_created_time_idx;
DROP INDEX IF EXISTS paylink.transfer_postings_account_idx;
