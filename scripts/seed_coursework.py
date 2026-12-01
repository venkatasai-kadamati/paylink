"""Seed or clean up synthetic PayLink data without changing shared catalogs.

Local: .venv/bin/python scripts/seed_coursework.py [--cleanup]
Hosted: bind the owner DATABASE_URL, then pass --hosted-project wktoypofpksgbjwtadrn.
Use --as-of YYYY-MM-DD to anchor a fresh seed to a specific date.
"""
import argparse
from datetime import date, datetime, time, timedelta, timezone
import os
from random import Random
from secrets import token_urlsafe

from argon2 import PasswordHasher
from dotenv import dotenv_values
import psycopg
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

if __package__:
    from .synthetic_data import ROOT, identity, local_url
else:
    from synthetic_data import ROOT, identity, local_url


PROJECT = 'wktoypofpksgbjwtadrn'
PREFIX = 'syn_coursework_'
FIRST_EMAIL = PREFIX + '0@synthetic.paylink.test'
MAX_ROWS = 50_000
REFERENCE_TABLES = ('banks', 'spending_categories')
CATEGORY_CODES = ('food', 'household', 'transport', 'other')
TABLES = {
    # Key columns come first, in dependency order across tables.
    'users': (1, 'id username email phone full_name password_hash created_at'),
    'bank_accounts': (1, 'id bank_id account_number account_type label balance_cents opening_balance_cents active created_at'),
    'account_holders': (2, 'user_id account_id joined_at'),
    'account_invitations': (1, 'id account_id inviter_id invitee_id created_at expires_at decision decided_at'),
    'saved_recipients': (3, 'user_id recipient_id account_id created_at'),
    'monthly_budgets': (3, 'user_id month_start category_code limit_cents'),
    'transfers': (1, 'id initiated_by source_account_id destination_account_id amount_cents memo idempotency_key created_at reverses_transfer_id reversal_reason'),
    'transfer_postings': (2, 'transfer_id side account_id delta_cents'),
    'transfer_categories': (2, 'user_id transfer_id category_code'),
    'payment_requests': (1, 'id requester_id payer_id destination_account_id amount_cents memo status paid_transfer_id created_at'),
}


def course_id(kind, number):
    return identity(kind, number, 'coursework')


def dataset(anchor, password_hash, banks):
    rows = {table: [] for table in TABLES}
    rnd = Random(35048)
    people = [course_id('user', i) for i in range(1500)]
    accounts = [course_id('account', i) for i in range(1800)]
    memos = ('Groceries', 'Utilities split', 'Train tickets', 'Weekend outing')
    delta = [0] * len(accounts)
    outgoing = [0] * len(accounts)
    opened = anchor - timedelta(days=191)

    for i, user in enumerate(people):
        login = PREFIX + str(i)
        rows['users'].append((user, login, login + '@synthetic.paylink.test', None,
                              f'Synthetic customer {i}', password_hash, opened - timedelta(days=1)))
    for i, account in enumerate(accounts):
        rows['account_holders'].append((people[i % len(people)], account, opened))

    for i in range(400):
        invitee = people[i + 700]
        decision = ('accepted', 'declined', 'expired', None)[i % 4]
        created = anchor - timedelta(days=rnd.randint(12, 180) if decision else rnd.randint(1, 5))
        expires = created + timedelta(days=7)
        decided = expires if decision == 'expired' else created + timedelta(days=1) if decision else None
        rows['account_invitations'].append((course_id('invitation', i), accounts[i], people[i], invitee,
                                            created, expires, decision, decided))
        if decision == 'accepted':
            rows['account_holders'].append((invitee, accounts[i], decided))
    for i in range(1009):
        recipient = (i + 41) % len(people)
        age = rnd.randint(1, 180) if i < 1000 else i - 999
        rows['saved_recipients'].append((people[i], people[recipient], accounts[recipient],
                                         anchor - timedelta(days=age)))
    for i in range(450):
        month = (anchor - timedelta(days=rnd.randint(1, 180))).date().replace(day=1)
        for category in CATEGORY_CODES:
            rows['monthly_budgets'].append((people[i], month, category,
                                            rnd.randint(10, 80) * 1000))

    for i in range(10950):
        src = rnd.randrange(len(accounts))
        owner = src % len(people)
        dst = (owner + rnd.randint(1, 500)) % len(people)
        amount = rnd.randint(200, 14000)
        category = i % len(CATEGORY_CODES)
        created = anchor - timedelta(seconds=rnd.randrange(180 * 86400))
        transfer_id = course_id('transfer', i)
        request_id = course_id('request', i)
        status = ('paid', 'pending', 'declined', 'cancelled')[i % 4]
        paid = i < 3000 and status == 'paid'
        memo = memos[category]
        rows['transfers'].append((transfer_id, people[owner], accounts[src], accounts[dst],
                                  amount, memo, request_id if paid else course_id('key', i),
                                  created, None, None))
        rows['transfer_postings'].extend(((transfer_id, 'debit', accounts[src], -amount),
                                          (transfer_id, 'credit', accounts[dst], amount)))
        if i < 5500:
            rows['transfer_categories'].append((people[owner], transfer_id, CATEGORY_CODES[category]))
        if i < 3000:
            rows['payment_requests'].append((request_id, people[dst], people[owner], accounts[dst],
                                             amount, memo, status, transfer_id if paid else None,
                                             created - timedelta(hours=1)))
        outgoing[src] += amount
        delta[src] -= amount
        delta[dst] += amount
    rows['transfers'].sort(key=lambda row: row[7])

    for i, account in enumerate(accounts):
        # Every account can cover all its debits even before receiving its first credit.
        opening = outgoing[i] + rnd.randint(25000, 200000)
        kind = 'checking' if i < len(people) else 'savings'
        rows['bank_accounts'].append((account, banks[i % len(banks)], str(917000000000 + i), kind,
                                      f'Synthetic {kind}', opening + delta[i], opening, True, opened))
    return rows


def reconcile(c):
    balances = c.execute('SELECT count(*) FROM paylink.account_reconciliation WHERE difference_cents <> 0').fetchone()[0]
    transfers = c.execute("""
        SELECT count(*) FROM paylink.transfers t
        LEFT JOIN paylink.transfer_postings d ON d.transfer_id = t.id AND d.side = 'debit'
        LEFT JOIN paylink.transfer_postings cr ON cr.transfer_id = t.id AND cr.side = 'credit'
        WHERE (d.account_id, d.delta_cents, cr.account_id, cr.delta_cents)
              IS DISTINCT FROM (t.source_account_id, -t.amount_cents, t.destination_account_id, t.amount_cents)
    """).fetchone()[0]
    if balances or transfers:
        raise RuntimeError(f'Ledger mismatch: balances={balances}, transfers={transfers}')
    return {'balance_mismatches': balances, 'transfer_posting_mismatches': transfers}


def stage(c, table, columns, rows):
    live = sql.Identifier('paylink', table)
    fixture = sql.Identifier('pg_temp', 'coursework_' + table)
    fields = sql.SQL(', ').join(map(sql.Identifier, columns))
    c.execute(sql.SQL('CREATE TEMP TABLE {} ON COMMIT DROP AS SELECT {} FROM {} WITH NO DATA')
              .format(fixture, fields, live))
    with c.cursor().copy(sql.SQL('COPY {} ({}) FROM STDIN').format(fixture, fields)) as cp:
        for row in rows:
            cp.write_row(row)
    return live, fixture, fields


def snapshot(c, staged):
    sources = {table: (sql.Identifier('paylink', table), sql.SQL('TRUE')) for table in REFERENCE_TABLES}
    for table, (live, fixture, _, match) in staged.items():
        sources[table] = live, sql.SQL('NOT EXISTS (SELECT 1 FROM {} s WHERE {})').format(fixture, match)
    return {
        table: c.execute(sql.SQL("""
            SELECT count(*), md5(coalesce(string_agg(value, '' ORDER BY value), ''))
            FROM (SELECT to_jsonb(l)::text AS value FROM {} l WHERE {}) old_rows
        """).format(live, predicate)).fetchone()
        for table, (live, predicate) in sources.items()
    }


def run(c, cleanup=False, as_of=None):
    with c.transaction():
        c.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        c.execute("SET LOCAL lock_timeout = '3s'")
        c.execute("SET LOCAL statement_timeout = '60s'")
        c.execute("SET LOCAL TIME ZONE 'UTC'")
        if not c.execute('SELECT pg_try_advisory_xact_lock(56005012)').fetchone()[0]:
            raise RuntimeError('Another coursework seed or cleanup is running')
        tables = {row[0] for row in c.execute("""
            SELECT tablename FROM pg_tables WHERE schemaname = 'paylink'
        """)}
        if tables != TABLES.keys() | set(REFERENCE_TABLES):
            raise RuntimeError(f'Unexpected PayLink table set: {sorted(tables)}')
        reconcile(c)
        marker = c.execute('SELECT email, created_at, password_hash FROM paylink.users WHERE id = %s',
                           (course_id('user', 0),)).fetchone()
        if marker and marker[0] != FIRST_EMAIL:
            raise RuntimeError('The coursework namespace collides with an existing user')
        anchor = (marker[1] + timedelta(days=192)) if marker else datetime.combine(
            as_of or datetime.now(timezone.utc).date(), time.min, timezone.utc)
        if anchor > datetime.now(timezone.utc):
            raise ValueError('The anchor date cannot be in the future')
        password_hash = marker[2] if marker else PasswordHasher().hash(token_urlsafe(48))
        banks = [row[0] for row in c.execute('SELECT id FROM paylink.banks ORDER BY id')]
        categories = {row[0] for row in c.execute('SELECT code FROM paylink.spending_categories')}
        if not banks or not set(CATEGORY_CODES) <= categories:
            raise RuntimeError('PayLink bank or spending category references are missing')
        rows = dataset(anchor, password_hash, banks)
        staged = {}
        existing = 0
        for table, (key_count, names) in TABLES.items():
            columns = names.split()
            live, fixture, fields = stage(c, table, columns, rows[table])
            match = sql.SQL(' AND ').join(sql.SQL('l.{0} = s.{0}').format(sql.Identifier(key))
                                          for key in columns[:key_count])
            found, changed = c.execute(sql.SQL("""
                SELECT count(*), count(*) FILTER (WHERE to_jsonb(l) IS DISTINCT FROM to_jsonb(s))
                FROM {} l JOIN {} s ON {}
            """).format(live, fixture, match)).fetchone()
            if changed:
                raise RuntimeError(f'{table} contains modified coursework rows or key collisions')
            existing += found
            staged[table] = live, fixture, fields, match
        expected = sum(map(len, rows.values()))
        if existing not in (0, expected):
            raise RuntimeError('The coursework dataset is incomplete; no rows were changed')
        before = snapshot(c, staged)
        if not cleanup and not existing:
            if sum(count for count, _ in before.values()) + expected > MAX_ROWS:
                raise RuntimeError(f'Seed would exceed the {MAX_ROWS:,}-row teaching dataset limit')
            for live, fixture, fields, _ in staged.values():
                c.execute(sql.SQL('INSERT INTO {} ({}) SELECT {} FROM {}').format(live, fields, fields, fixture))
        elif cleanup and existing:
            for live, fixture, _, match in reversed(tuple(staged.values())):
                c.execute(sql.SQL('DELETE FROM {} l USING {} s WHERE {}').format(live, fixture, match))
        c.execute('SET CONSTRAINTS ALL IMMEDIATE')
        if before != snapshot(c, staged):
            raise RuntimeError('Non-coursework rows changed; aborting')
        checks = reconcile(c)
        counts = {}
        for table in sorted(tables):
            live = sql.Identifier('paylink', table)
            c.execute(sql.SQL('ANALYZE {}').format(live))
            counts[table] = c.execute(sql.SQL('SELECT count(*) FROM {}').format(live)).fetchone()[0]
    return counts, checks


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--cleanup', action='store_true')
    parser.add_argument('--as-of', type=date.fromisoformat)
    parser.add_argument('--hosted-project', choices=[PROJECT])
    args = parser.parse_args()
    if args.hosted_project:
        url = os.environ['DATABASE_URL']
        params = conninfo_to_dict(url)
        host, user = params.get('host', ''), params.get('user', '')
        direct = host == f'db.{PROJECT}.supabase.co'
        pooler = host.endswith('.pooler.supabase.com') and user.endswith('.' + PROJECT)
        if not (direct or pooler) or 'hostaddr' in params or 'service' in params:
            parser.error('DATABASE_URL does not target the approved Supabase project')
    else:
        config = {**dotenv_values(ROOT / '.env'), **os.environ}
        url = local_url(config['ADMIN_DATABASE_URL'])
    with psycopg.connect(url, connect_timeout=8) as c:
        counts, checks = run(c, args.cleanup, args.as_of)
    for table, count in sorted(counts.items()):
        print(f'{table}: {count}')
    print(f'Total: {sum(counts.values())} rows across {len(counts)} tables')
    print(f'Reconciliation: {checks}; all non-coursework rows unchanged; ANALYZE completed')


if __name__ == '__main__':
    main()
