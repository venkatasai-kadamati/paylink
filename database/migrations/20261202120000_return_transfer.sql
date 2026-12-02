-- Return a received payment as a new compensating transfer linked through
-- the existing transfers.reverses_transfer_id and reversal_reason columns.
-- Only the recipient can return it, once, within 5 minutes of the payment.
CREATE FUNCTION paylink.return_transfer(p_actor uuid, p_original uuid, p_reason text, p_key uuid)
RETURNS paylink.transfers LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, paylink AS $$
DECLARE original paylink.transfers; returned paylink.transfers;
BEGIN
    IF p_actor IS NULL OR p_key IS NULL OR p_reason IS NULL OR length(btrim(p_reason)) NOT BETWEEN 1 AND 140 THEN
        RAISE EXCEPTION 'Enter a reason of 1–140 characters';
    END IF;
    -- Lock the original transfer and verify the caller owns the receiving account.
    SELECT * INTO original FROM paylink.transfers WHERE id = p_original FOR NO KEY UPDATE;
    IF NOT FOUND OR NOT EXISTS (
        SELECT FROM paylink.account_holders WHERE user_id = p_actor AND account_id = original.destination_account_id
    ) THEN
        RAISE EXCEPTION 'Transfer not available for return';
    END IF;
    -- Idempotency check: return the existing receipt on an identical retry, otherwise block double-returns.
    SELECT * INTO returned FROM paylink.transfers WHERE reverses_transfer_id = p_original;
    IF FOUND THEN
        IF returned.initiated_by = p_actor AND returned.idempotency_key = p_key AND returned.reversal_reason = btrim(p_reason) THEN
            RETURN returned;
        END IF;
        RAISE EXCEPTION 'This payment was already returned';
    END IF;
    -- Enforce the 5-minute return window and disallow returning a return.
    IF original.created_at < clock_timestamp() - interval '5 minutes' THEN
        RAISE EXCEPTION 'Payments can only be returned within 5 minutes';
    END IF;
    IF original.reverses_transfer_id IS NOT NULL THEN
        RAISE EXCEPTION 'A return payment cannot be returned';
    END IF;
    IF EXISTS (SELECT FROM paylink.transfers WHERE initiated_by = p_actor AND idempotency_key = p_key) THEN
        RAISE EXCEPTION 'Idempotency key already used';
    END IF;
    -- Move funds back via execute_transfer and link the new receipt to the original transfer.
    returned := paylink.execute_transfer(p_actor, original.destination_account_id, original.source_account_id,
                                         original.amount_cents, 'Payment return', p_key);
    UPDATE paylink.transfers SET reverses_transfer_id = p_original, reversal_reason = btrim(p_reason)
    WHERE id = returned.id RETURNING * INTO returned;
    RETURN returned;
END $$;

REVOKE ALL ON FUNCTION paylink.return_transfer(uuid, uuid, text, uuid) FROM PUBLIC;
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'paylink_api') THEN
        GRANT EXECUTE ON FUNCTION paylink.return_transfer(uuid, uuid, text, uuid) TO paylink_api;
    END IF;
END $$;
