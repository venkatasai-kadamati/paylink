-- Remove the caller from a joint account without changing any tables or columns.
-- Blocks leaving if the caller does not hold the account or is its only remaining owner.
CREATE FUNCTION paylink.leave_account(p_actor uuid, p_account uuid)
RETURNS uuid LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, paylink AS $$
BEGIN
    IF p_actor IS NULL OR p_account IS NULL THEN
        RAISE EXCEPTION 'Account not found';
    END IF;
    -- Lock user then account to match open_account / decide_account_invitation order
    -- and serialize concurrent leaves on the same joint account.
    PERFORM id FROM paylink.users WHERE id = p_actor FOR NO KEY UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'User not found';
    END IF;
    PERFORM id FROM paylink.bank_accounts WHERE id = p_account FOR UPDATE;
    IF NOT FOUND OR NOT EXISTS (
        SELECT FROM paylink.account_holders WHERE user_id = p_actor AND account_id = p_account
    ) THEN
        RAISE EXCEPTION 'You do not hold this account';
    END IF;
    IF (SELECT count(*) FROM paylink.account_holders WHERE account_id = p_account) <= 1 THEN
        RAISE EXCEPTION 'Cannot leave an account as its only owner';
    END IF;
    DELETE FROM paylink.saved_recipients WHERE recipient_id = p_actor AND account_id = p_account;
    DELETE FROM paylink.account_holders WHERE user_id = p_actor AND account_id = p_account;
    RETURN p_account;
END $$;

REVOKE ALL ON FUNCTION paylink.leave_account(uuid, uuid) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'paylink_api') THEN
        GRANT EXECUTE ON FUNCTION paylink.leave_account(uuid, uuid) TO paylink_api;
    END IF;
END $$;
