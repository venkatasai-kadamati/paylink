"""Exercise the bounded coursework seed against the local teaching database."""
from datetime import date
import os

from dotenv import dotenv_values
import psycopg
import pytest

from scripts.seed_coursework import FIRST_EMAIL, ROOT, TABLES, run


def test_coursework_seed_reconciles_and_round_trips():
    url = os.getenv('ADMIN_DATABASE_URL') or dotenv_values(ROOT / '.env')['ADMIN_DATABASE_URL']
    with psycopg.connect(url, autocommit=True) as conn:
        if conn.execute('SELECT 1 FROM paylink.users WHERE email = %s', (FIRST_EMAIL,)).fetchone():
            pytest.skip('Local coursework dataset is already installed')
        baseline, reconciliation = run(conn, cleanup=True)
        counts, checks = run(conn, as_of=date(2026, 1, 1))
        try:
            assert set(counts) == set(TABLES)
            assert all(counts[table] > baseline[table] for table in TABLES)
            assert sum(counts.values()) - sum(baseline.values()) == 49_759
            assert counts['transfer_postings'] - baseline['transfer_postings'] == 2 * (
                counts['transfers'] - baseline['transfers'])
            assert checks == reconciliation == {'balance_mismatches': 0, 'transfer_posting_mismatches': 0}
            assert run(conn, as_of=date(2026, 2, 1)) == (counts, checks)
        finally:
            cleaned = run(conn, cleanup=True)
        assert cleaned == (baseline, reconciliation)
