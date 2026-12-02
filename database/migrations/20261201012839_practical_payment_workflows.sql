-- Keep historical return receipts readable. The application can no longer issue a return.
DROP FUNCTION paylink.reverse_transfer(uuid, uuid, text, uuid);

-- Saved recipient shortcuts; composite FK guarantees the recipient actually owns the saved account.
CREATE TABLE paylink.saved_recipients (
    user_id uuid NOT NULL REFERENCES paylink.users(id),
    recipient_id uuid NOT NULL,
    account_id uuid NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, recipient_id, account_id),
    FOREIGN KEY (recipient_id, account_id) REFERENCES paylink.account_holders(user_id, account_id),
    CHECK (user_id <> recipient_id)
);

-- Lookup table of fixed spending categories for tagging outgoing transfers.
CREATE TABLE paylink.spending_categories (
    code text PRIMARY KEY,
    label text NOT NULL UNIQUE
);
INSERT INTO paylink.spending_categories (code, label) VALUES
    ('food', 'Food'), ('household', 'Household'), ('transport', 'Transport'), ('other', 'Other');

-- Per-user category tags on transfers (one tag per user per transfer).
CREATE TABLE paylink.transfer_categories (
    user_id uuid NOT NULL REFERENCES paylink.users(id),
    transfer_id uuid NOT NULL REFERENCES paylink.transfers(id),
    category_code text NOT NULL REFERENCES paylink.spending_categories(code),
    PRIMARY KEY (user_id, transfer_id)
);

-- Payment requests between users; CHECK guarantees paid_transfer_id is set if and only if status = 'paid'.
CREATE TABLE paylink.payment_requests (
    id uuid PRIMARY KEY,
    requester_id uuid NOT NULL REFERENCES paylink.users(id),
    payer_id uuid NOT NULL REFERENCES paylink.users(id),
    destination_account_id uuid NOT NULL REFERENCES paylink.bank_accounts(id),
    amount_cents bigint NOT NULL CHECK (amount_cents BETWEEN 1 AND 100000000),
    memo text NOT NULL CHECK (length(memo) <= 140),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'paid', 'declined')),
    paid_transfer_id uuid UNIQUE REFERENCES paylink.transfers(id),
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (requester_id <> payer_id),
    CHECK ((status = 'paid') = (paid_transfer_id IS NOT NULL))
);
CREATE INDEX payment_requests_requester_idx ON paylink.payment_requests (requester_id, created_at DESC);
CREATE INDEX payment_requests_payer_idx ON paylink.payment_requests (payer_id, created_at DESC);

ALTER TABLE paylink.saved_recipients ENABLE ROW LEVEL SECURITY;
ALTER TABLE paylink.spending_categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE paylink.transfer_categories ENABLE ROW LEVEL SECURITY;
ALTER TABLE paylink.payment_requests ENABLE ROW LEVEL SECURITY;

-- Pays or declines a pending request atomically; paying calls execute_transfer using request.id as idempotency key.
CREATE FUNCTION paylink.resolve_payment_request(
    p_actor uuid, p_request uuid, p_source uuid, p_decision text
) RETURNS paylink.payment_requests
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog, paylink AS $$
DECLARE
    request paylink.payment_requests;
    payment paylink.transfers;
BEGIN
    IF p_decision IS NULL OR p_decision NOT IN ('paid', 'declined')
       OR (p_decision = 'paid') <> (p_source IS NOT NULL) THEN
        RAISE EXCEPTION 'Invalid payment decision';
    END IF;

    -- Lock the request row so concurrent pay/decline clicks cannot double-pay.
    SELECT * INTO request FROM paylink.payment_requests
    WHERE id = p_request AND payer_id = p_actor FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Request is unavailable'; END IF;

    IF request.status = p_decision THEN
        IF p_decision = 'paid' AND NOT EXISTS (
            SELECT 1 FROM paylink.transfers WHERE id = request.paid_transfer_id AND source_account_id = p_source
        ) THEN
            RAISE EXCEPTION 'Request was already paid from another account';
        END IF;
        RETURN request;
    END IF;
    IF request.status <> 'pending' THEN RAISE EXCEPTION 'Request is already closed'; END IF;

    IF p_decision = 'paid' THEN
        IF NOT EXISTS (
            SELECT 1 FROM paylink.account_holders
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
REVOKE ALL ON FUNCTION paylink.resolve_payment_request(uuid, uuid, uuid, text) FROM PUBLIC;

DO $$
BEGIN
    -- Grant backend role access and attach RLS policies to the new tables.
    IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'paylink_api') THEN
        GRANT SELECT, INSERT, DELETE ON paylink.saved_recipients TO paylink_api;
        GRANT SELECT ON paylink.spending_categories TO paylink_api;
        GRANT SELECT, INSERT, UPDATE, DELETE ON paylink.transfer_categories TO paylink_api;
        GRANT SELECT, INSERT ON paylink.payment_requests TO paylink_api;
        GRANT EXECUTE ON FUNCTION paylink.resolve_payment_request(uuid, uuid, uuid, text) TO paylink_api;

        CREATE POLICY backend_access ON paylink.saved_recipients TO paylink_api USING (true);
        CREATE POLICY backend_read ON paylink.spending_categories FOR SELECT TO paylink_api USING (true);
        CREATE POLICY backend_access ON paylink.transfer_categories TO paylink_api USING (true);
        CREATE POLICY backend_access ON paylink.payment_requests TO paylink_api USING (true);
    END IF;
END $$;
