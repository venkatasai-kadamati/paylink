-- Lightweight BRIN index on append-only created_at for time-range analytics scans.
CREATE INDEX transfers_created_time_idx ON paylink.transfers USING brin(created_at)
WITH (pages_per_range=128);
