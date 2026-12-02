SET LOCAL lock_timeout = '5s';

-- Fold reversal links directly onto transfers (self-referencing FK) so the schema stays simpler.
ALTER TABLE paylink.transfers
    ADD COLUMN reverses_transfer_id uuid UNIQUE REFERENCES paylink.transfers(id),
    ADD COLUMN reversal_reason text,
    ADD CONSTRAINT transfers_return_details_check CHECK (
        (reverses_transfer_id IS NULL AND reversal_reason IS NULL)
        OR (reverses_transfer_id IS NOT NULL AND reverses_transfer_id <> id
            AND reversal_reason IS NOT NULL AND length(btrim(reversal_reason)) BETWEEN 1 AND 140)
    );

-- Backfill existing reversal links before dropping the old transfer_reversals table.
UPDATE paylink.transfers t
SET reverses_transfer_id = r.original_transfer_id, reversal_reason = r.reason
FROM paylink.transfer_reversals r WHERE t.id = r.reversing_transfer_id;

-- Update transfer_detail to read reversal info from the self-referencing columns on transfers.
CREATE OR REPLACE FUNCTION paylink.transfer_detail(p_actor uuid, p_transfer uuid)
RETURNS TABLE(transfer_id uuid, postings jsonb, reversal jsonb)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = pg_catalog, paylink AS $$
 SELECT t.id,
  (SELECT jsonb_agg(jsonb_build_object('side', p.side, 'account_id', p.account_id, 'delta_cents', p.delta_cents)
                    ORDER BY p.side DESC) FROM paylink.transfer_postings p WHERE p.transfer_id = t.id),
  (SELECT jsonb_build_object('original_transfer_id', r.reverses_transfer_id,
                            'reversing_transfer_id', r.id, 'reason', r.reversal_reason)
   FROM paylink.transfers r
   WHERE r.reverses_transfer_id = t.id OR (r.id = t.id AND r.reverses_transfer_id IS NOT NULL))
 FROM paylink.transfers t WHERE t.id = p_transfer AND EXISTS (
  SELECT FROM paylink.account_holders h
  WHERE h.user_id = p_actor AND h.account_id IN (t.source_account_id, t.destination_account_id)
 )
$$;

DROP TABLE paylink.transfer_reversals;

-- Per-user monthly spending caps by category; month_start is always the 1st of the month.
CREATE TABLE paylink.monthly_budgets (
    user_id uuid NOT NULL REFERENCES paylink.users(id),
    month_start date NOT NULL CHECK (isfinite(month_start) AND extract(day FROM month_start) = 1),
    category_code text NOT NULL REFERENCES paylink.spending_categories(code),
    limit_cents bigint NOT NULL CHECK (limit_cents BETWEEN 1 AND 100000000),
    PRIMARY KEY (user_id, month_start, category_code)
);
ALTER TABLE paylink.monthly_budgets ENABLE ROW LEVEL SECURITY;

-- Allow requesters to cancel their own pending payment requests.
ALTER TABLE paylink.payment_requests
    DROP CONSTRAINT payment_requests_status_check,
    ADD CONSTRAINT payment_requests_status_check
        CHECK (status IN ('pending', 'paid', 'declined', 'cancelled'));

-- The inbox filters by either actor and sorts pending requests first.
DROP INDEX paylink.payment_requests_requester_idx;
DROP INDEX paylink.payment_requests_payer_idx;
CREATE INDEX payment_requests_requester_idx ON paylink.payment_requests (requester_id);
CREATE INDEX payment_requests_payer_idx ON paylink.payment_requests (payer_id);

-- Updated resolve_payment_request: requester can cancel, payer can pay or decline.
CREATE OR REPLACE FUNCTION paylink.resolve_payment_request(
    p_actor uuid, p_request uuid, p_source uuid, p_decision text
) RETURNS paylink.payment_requests
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, paylink AS $$
DECLARE
    request paylink.payment_requests;
    payment paylink.transfers;
BEGIN
    IF p_decision IS NULL OR p_decision NOT IN ('paid', 'declined', 'cancelled')
       OR (p_decision = 'paid') <> (p_source IS NOT NULL) THEN
        RAISE EXCEPTION 'Invalid payment decision';
    END IF;

    SELECT * INTO request FROM paylink.payment_requests
    WHERE id = p_request
      AND p_actor = CASE WHEN p_decision = 'cancelled' THEN requester_id ELSE payer_id END
    FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Request is unavailable'; END IF;

    IF request.status = p_decision THEN
        IF p_decision = 'paid' AND NOT EXISTS (
            SELECT FROM paylink.transfers WHERE id = request.paid_transfer_id AND source_account_id = p_source
        ) THEN
            RAISE EXCEPTION 'Request was already paid from another account';
        END IF;
        RETURN request;
    END IF;
    IF request.status <> 'pending' THEN RAISE EXCEPTION 'Request is already closed'; END IF;

    IF p_decision = 'paid' THEN
        IF NOT EXISTS (
            SELECT FROM paylink.account_holders
            WHERE user_id = request.requester_id AND account_id = request.destination_account_id
        ) THEN
            RAISE EXCEPTION 'The receiving account is unavailable';
        END IF;
        payment := paylink.execute_transfer(p_actor, p_source, request.destination_account_id,
                                            request.amount_cents, request.memo, request.id);
    END IF;

    UPDATE paylink.payment_requests SET status = p_decision, paid_transfer_id = payment.id
    WHERE id = p_request RETURNING * INTO request;
    RETURN request;
END $$;

DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'paylink_api') THEN
        GRANT SELECT, INSERT, UPDATE, DELETE ON paylink.monthly_budgets TO paylink_api;
        CREATE POLICY backend_access ON paylink.monthly_budgets TO paylink_api USING (true);
    END IF;
END $$;
