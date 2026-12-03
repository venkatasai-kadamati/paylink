"""Integration checks on real PostgreSQL, isolated by unique fixture identities."""
from concurrent.futures import ThreadPoolExecutor
import ast
import importlib.util
from uuid import uuid4
from pathlib import Path
import pytest
import psycopg
from psycopg import errors
from dotenv import dotenv_values
C=dotenv_values(Path(__file__).resolve().parents[2]/'.env')

OLD_HISTORY_SQL = '''WITH mine AS (SELECT account_id FROM paylink.account_holders WHERE user_id=%s)
 SELECT t.id,t.amount_cents,t.memo,t.created_at,t.source_account_id,t.destination_account_id,
 CASE WHEN t.source_account_id IN(SELECT account_id FROM mine) AND t.destination_account_id IN(SELECT account_id FROM mine)
 THEN 'internal' WHEN t.source_account_id IN(SELECT account_id FROM mine) THEN 'sent' ELSE 'received' END AS direction,
 s.label AS source_label,d.label AS destination_label,
 COALESCE((SELECT u.full_name FROM paylink.account_holders h JOIN paylink.users u ON u.id=h.user_id
 WHERE h.account_id=CASE WHEN t.source_account_id IN(SELECT account_id FROM mine)
 THEN t.destination_account_id ELSE t.source_account_id END ORDER BY h.joined_at,u.id LIMIT 1),'Account') AS counterparty
 FROM paylink.transfers t JOIN paylink.bank_accounts s ON s.id=t.source_account_id
 JOIN paylink.bank_accounts d ON d.id=t.destination_account_id
 WHERE t.source_account_id IN(SELECT account_id FROM mine) OR t.destination_account_id IN(SELECT account_id FROM mine)
 ORDER BY t.created_at DESC,t.id DESC LIMIT 200'''

OLD_WEEKLY_SQL = '''WITH days AS(SELECT generate_series(current_date-6,current_date,'1 day')::date AS day),
          mine AS(SELECT account_id FROM paylink.account_holders WHERE user_id=%s)
          SELECT days.day,coalesce(sum(t.amount_cents) FILTER(WHERE t.source_account_id IN(SELECT account_id FROM mine)),0)::bigint AS sent,
          coalesce(sum(t.amount_cents) FILTER(WHERE t.destination_account_id IN(SELECT account_id FROM mine)),0)::bigint AS received
          FROM days LEFT JOIN paylink.transfers t ON t.created_at>=days.day AND t.created_at<days.day+interval '1 day'
          AND (t.source_account_id IN(SELECT account_id FROM mine) OR t.destination_account_id IN(SELECT account_id FROM mine))
          GROUP BY days.day ORDER BY days.day'''


def rewritten_queries():
    tree = ast.parse((Path(__file__).resolve().parents[1]/'app/main.py').read_text())
    history = next(node.value.value for node in tree.body if isinstance(node, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == 'HISTORY_SQL' for t in node.targets))
    weekly = next(node.value for node in ast.walk(tree) if isinstance(node, ast.Constant)
                  and isinstance(node.value, str) and node.value.startswith('WITH days AS'))
    return history, weekly


@pytest.mark.parametrize('zone', ['America/Chicago', 'UTC', 'Australia/Lord_Howe'])
def test_indexed_query_rewrites_match_reference(zone):
    ids = [uuid4() for _ in range(12)]
    u,v,joint,empty,no_accounts,bank,a,b,savings,d,e,f = ids
    suffix = uuid4().hex[:12]
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute("SELECT set_config('TimeZone',%s,true)", (zone,))
        for i, uid in enumerate((u,v,joint,empty,no_accounts)):
            name = 'rewrite_'+suffix+'_'+str(i)
            c.execute('INSERT INTO paylink.users(id,username,email,full_name,password_hash) VALUES(%s,%s,%s,%s,%s)',
                      (uid,name,name+'@test.dev','Rewrite '+str(i),'unused'))
        c.execute('INSERT INTO paylink.banks(id,name,routing_number) VALUES(%s,%s,%s)',
                  (bank,'Rewrite bank',str(int(suffix,16)%1000000000).zfill(9)))
        for i, account in enumerate((a,b,savings,d,e,f)):
            c.execute('''INSERT INTO paylink.bank_accounts(id,bank_id,account_number,account_type,label,
              balance_cents,opening_balance_cents) VALUES(%s,%s,%s,'checking',%s,10000000,10000000)''',
                      (account,bank,str(900000000000+i),'Rewrite '+str(i)))
        for owner, account in ((u,a),(u,b),(u,savings),(v,d),(joint,b),(joint,e),(empty,f)):
            c.execute('INSERT INTO paylink.account_holders(user_id,account_id,joined_at) VALUES(%s,%s,current_date-10)', (owner,account))
        times = [r[0] for r in c.execute('''SELECT unnest(ARRAY[
          (current_date-6)::timestamptz-interval '1 microsecond',
          (current_date-6)::timestamptz,
          current_date::timestamptz-interval '1 microsecond',
          current_date::timestamptz,
          (current_date+1)::timestamptz-interval '1 microsecond',
          (current_date+1)::timestamptz,
          (current_date-2)::timestamptz+interval '12 hours'])''')]
        pairs = [(u,a,d),(v,d,a),(u,a,b),(joint,b,savings),(v,d,e),(joint,b,d)]
        with c.cursor().copy('''COPY paylink.transfers(id,initiated_by,source_account_id,
          destination_account_id,amount_cents,memo,idempotency_key,created_at) FROM STDIN''') as cp:
            for i in range(720):
                actor,source,destination = pairs[i%len(pairs)]
                # More than 200 relevant rows tie on timestamp at the cutoff.
                cp.write_row((uuid4(),actor,source,destination,100+i,'=rewrite,'+str(i),uuid4(),times[6] if i<360 else times[i%7]))
        for uid in (u,v,joint,empty,no_accounts,uuid4()):
            for old, new in zip((OLD_HISTORY_SQL,OLD_WEEKLY_SQL), rewritten_queries()):
                before = c.execute(old,(uid,))
                columns = [(col.name,col.type_code) for col in before.description]
                rows = before.fetchall()
                after = c.execute(new,(uid,))
                assert [(col.name,col.type_code) for col in after.description] == columns
                assert after.fetchall() == rows
        history, weekly = rewritten_queries()
        rows = c.execute(history,(u,)).fetchall()
        assert len(rows) == 200
        assert len({r[0] for r in rows}) == 200
        assert [(r[3],r[0]) for r in rows] == sorted(((r[3],r[0]) for r in rows),reverse=True)
        assert {'sent','received','internal'} <= {r[6] for r in rows}
        assert c.execute(history,(empty,)).fetchall() == []
        assert len(c.execute(weekly,(empty,)).fetchall()) == 7
        assert all(row[1:] == (0,0) for row in c.execute(weekly,(no_accounts,)))
        c.rollback()


def test_synthetic_generator_isolated_and_deterministic():
    spec = importlib.util.spec_from_file_location('synthetic_data', Path(__file__).resolve().parents[2]/'scripts/synthetic_data.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    namespace = uuid4().hex[:10]
    prefix = 'syn_' + namespace + '_'
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        def snapshot():
            result = []
            for table, predicate in (
                ('users', 'starts_with(username,%s)'),
                ('banks', 'starts_with(name,%s)'),
                ('bank_accounts', 'starts_with(label,%s)'),
                ('account_holders', 'user_id IN(SELECT id FROM paylink.users WHERE starts_with(username,%s))'),
                ('transfers', 'starts_with(memo,%s)')):
                result.append(c.execute('SELECT md5(string_agg(row_to_json(t)::text,\'\' ORDER BY row_to_json(t)::text)) FROM paylink.'+table+' t WHERE '+predicate, (prefix,)).fetchone()[0])
            return result
        assert module.generate(c, .0002, namespace=namespace) == (10,25,20,22,400)
        first = snapshot()
        assert all(first)
        assert c.execute('''SELECT count(*) FROM (
          SELECT created_at,lag(created_at) OVER(ORDER BY ctid) previous
          FROM paylink.transfers WHERE starts_with(memo,%s)) ordered
          WHERE created_at<previous''', (prefix,)).fetchone()[0] == 0
        assert c.execute(module.RECONCILE).fetchone()[0] == 0
        assert c.execute('''SELECT max(n) FROM(SELECT count(*) n FROM paylink.account_holders
          WHERE user_id IN(SELECT id FROM paylink.users WHERE starts_with(username,%s)) GROUP BY user_id) x''', (prefix,)).fetchone()[0] <= 4
        assert c.execute('''SELECT count(*) FROM paylink.transfers t WHERE starts_with(memo,%s)
          AND NOT EXISTS(SELECT 1 FROM paylink.account_holders h WHERE h.user_id=t.initiated_by AND h.account_id=t.source_account_id)''', (prefix,)).fetchone()[0] == 0
        assert module.generate(c, .0002, reset=True, namespace=namespace) == (10,25,20,22,400)
        assert snapshot() == first
        with pytest.raises(errors.UniqueViolation):
            with c.transaction(): module.generate(c, .0002, namespace=namespace)
        for scale in (0, -1, float('nan')):
            with pytest.raises(ValueError): module.generate(c, scale, namespace=namespace)
        c.rollback()
        assert c.execute('SELECT count(*) FROM paylink.users WHERE starts_with(username,%s)', (prefix,)).fetchone()[0] == 0
    for url in ('postgresql://hosted.example/db', 'postgresql://localhost.evil/db', 'postgresql:///db', 'postgresql://localhost/db?hostaddr=8.8.8.8'):
        with pytest.raises(ValueError, match='localhost'): module.local_url(url)
    assert module.local_url('postgresql://127.0.0.1:54322/paylink')

@pytest.fixture
def case():
    actor,other,bank,a,b= [uuid4() for _ in range(5)]
    suffix=uuid4().hex[:12]
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute('INSERT INTO paylink.users(id,username,email,full_name,password_hash) VALUES(%s,%s,%s,%s,%s),(%s,%s,%s,%s,%s)',
          (actor,'t'+suffix,'t'+suffix+'@test.dev','Test','unused',other,'u'+suffix,'u'+suffix+'@test.dev','Other','unused'))
        c.execute('INSERT INTO paylink.banks(id,name,routing_number) VALUES(%s,%s,%s)',(bank,'Test Bank',str(int(suffix,16)%1000000000).zfill(9)))
        for id,num in [(a,'111111111111'),(b,'222222222222')]:
            c.execute('INSERT INTO paylink.bank_accounts(id,bank_id,account_number,account_type,label,balance_cents,opening_balance_cents) VALUES(%s,%s,%s,%s,%s,10000,10000)',(id,bank,num,'checking','Test account'))
        c.execute('INSERT INTO paylink.account_holders(user_id,account_id) VALUES(%s,%s),(%s,%s)',(actor,a,other,b))
    yield actor,other,bank,a,b
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute('DELETE FROM paylink.saved_recipients WHERE user_id IN(%s,%s)',(actor,other))
        c.execute('DELETE FROM paylink.payment_requests WHERE requester_id IN(%s,%s)',(actor,other))
        c.execute('DELETE FROM paylink.account_invitations WHERE inviter_id IN(%s,%s) OR invitee_id IN(%s,%s)',(actor,other,actor,other))
        c.execute('DELETE FROM paylink.transfer_postings WHERE transfer_id IN (SELECT id FROM paylink.transfers WHERE source_account_id IN(%s,%s) OR destination_account_id IN(%s,%s))',(a,b,a,b))
        c.execute('DELETE FROM paylink.transfers WHERE source_account_id IN(%s,%s) OR destination_account_id IN(%s,%s)',(a,b,a,b))
        c.execute('DELETE FROM paylink.account_holders WHERE user_id IN(%s,%s)',(actor,other))
        c.execute('DELETE FROM paylink.bank_accounts WHERE bank_id=%s',(bank,))
        c.execute('DELETE FROM paylink.users WHERE id IN(%s,%s)',(actor,other))
        c.execute('DELETE FROM paylink.banks WHERE id=%s',(bank,))

def transfer(actor,a,b,amount,key=None,memo='test',url=None):
    with psycopg.connect(url or C['DATABASE_URL']) as c:
        c.execute('SET statement_timeout=10000')
        return c.execute('SELECT id FROM paylink.execute_transfer(%s,%s,%s,%s,%s,%s)',(actor,a,b,amount,memo,key or uuid4())).fetchone()[0]

def balances(a,b):
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        return dict(c.execute('SELECT id,balance_cents FROM paylink.bank_accounts WHERE id IN(%s,%s)',(a,b)).fetchall())

def test_atomic_transfer_and_conservation(case):
    u,_,_,a,b=case; transfer(u,a,b,2300)
    assert balances(a,b)=={a:7700,b:12300}

def test_rollback_on_insufficient_funds(case):
    u,_,_,a,b=case
    with pytest.raises(errors.RaiseException,match='Insufficient'):transfer(u,a,b,10001)
    assert balances(a,b)=={a:10000,b:10000}
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT count(*) FROM paylink.transfers WHERE source_account_id=%s',(a,)).fetchone()[0]==0

def test_concurrent_duplicate_requests_once(case):
    u,_,_,a,b=case; key=uuid4()
    with ThreadPoolExecutor(8) as workers:
        ids=list(workers.map(lambda _:transfer(u,a,b,1200,key),range(8)))
    assert len(set(ids))==1
    assert balances(a,b)=={a:8800,b:11200}

def test_conflicting_idempotency_payload(case):
    u,_,_,a,b=case;key=uuid4();transfer(u,a,b,100,key)
    with pytest.raises(errors.RaiseException,match='different details'):transfer(u,a,b,101,key)
    assert balances(a,b)=={a:9900,b:10100}

def test_concurrent_spending_cannot_overdraw(case):
    u,_,_,a,b=case
    def attempt(_):
        try:transfer(u,a,b,7000);return True
        except errors.RaiseException:return False
    with ThreadPoolExecutor(2) as workers: result=list(workers.map(attempt,range(2)))
    assert sorted(result)==[False,True]
    assert balances(a,b)=={a:3000,b:17000}

def test_opposing_transfers_without_deadlock(case):
    u,v,_,a,b=case
    with ThreadPoolExecutor(8) as workers:
        list(workers.map(lambda i:transfer(u,a,b,100) if i%2==0 else transfer(v,b,a,100),range(20)))
    assert balances(a,b)=={a:10000,b:10000}

def test_non_owner_cannot_spend(case):
    _,v,_,a,b=case
    with pytest.raises(errors.RaiseException,match='do not own'):transfer(v,a,b,1)
    assert balances(a,b)=={a:10000,b:10000}

def test_inactive_destination(case):
    u,_,_,a,b=case
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:c.execute('UPDATE paylink.bank_accounts SET active=false WHERE id=%s',(b,))
    with pytest.raises(errors.RaiseException,match='active'):transfer(u,a,b,1)
    assert balances(a,b)=={a:10000,b:10000}

@pytest.mark.parametrize('amount',[0,-1,100000001])
def test_invalid_amount(case,amount):
    u,_,_,a,b=case
    with pytest.raises(errors.RaiseException):transfer(u,a,b,amount)

def test_no_direct_balance_updates(case):
    _,_,_,a,_=case
    with psycopg.connect(C['DATABASE_URL']) as c:
        with pytest.raises(errors.InsufficientPrivilege):c.execute('UPDATE paylink.bank_accounts SET balance_cents=999999 WHERE id=%s',(a,))

def test_foreign_key_and_balance_constraint(case):
    u,_,_,a,b=case
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        with pytest.raises(errors.CheckViolation):c.execute('UPDATE paylink.bank_accounts SET balance_cents=-1 WHERE id=%s',(a,))
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        with pytest.raises(errors.ForeignKeyViolation):c.execute('INSERT INTO paylink.account_holders(user_id,account_id) VALUES(%s,%s)',(u,uuid4()))

def test_joint_owner_can_spend(case):
    u,v,_,a,b=case
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:c.execute('INSERT INTO paylink.account_holders(user_id,account_id) VALUES(%s,%s)',(v,a))
    transfer(v,a,b,500)
    assert balances(a,b)=={a:9500,b:10500}

def test_transaction_rollback_after_debits(case):
    # An enclosing transaction fails AFTER the function updates balances; all changes must roll back.
    u,_,_,a,b=case
    with pytest.raises(errors.DivisionByZero):
        with psycopg.connect(C['DATABASE_URL']) as c:
            c.execute('SELECT paylink.execute_transfer(%s,%s,%s,%s,%s,%s)',(u,a,b,1000,'rollback',uuid4()))
            c.execute('SELECT 1/0')
    assert balances(a,b)=={a:10000,b:10000}

def test_same_account_rejected(case):
    u,_,_,a,_=case
    with pytest.raises(errors.RaiseException,match='Invalid'):transfer(u,a,a,1)

def test_credit_limit_failure_rolls_back_debit(case):
    u,_,_,a,b=case
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute('UPDATE paylink.bank_accounts SET balance_cents=900000000000000 WHERE id=%s',(b,))
    with pytest.raises(errors.CheckViolation): transfer(u,a,b,100)
    assert balances(a,b)=={a:10000,b:900000000000000}
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT count(*) FROM paylink.transfers WHERE source_account_id=%s',(a,)).fetchone()[0]==0

def username(uid):
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        return c.execute('SELECT username FROM paylink.users WHERE id=%s',(uid,)).fetchone()[0]

def test_add_joint_owner_idempotent_and_authorized(case):
    u,v,_,a,b=case
    with pytest.raises(errors.RaiseException,match='do not own'):
        invite(v,a,u)
    with ThreadPoolExecutor(6) as workers:
        ids=set(workers.map(lambda _:invite(u,a,v),range(6)))
    assert len(ids)==1
    invitation=ids.pop()
    with ThreadPoolExecutor(6) as workers:
        assert set(workers.map(lambda _:decide(v,invitation),range(6)))=={'accepted'}
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT count(*) FROM paylink.account_holders WHERE account_id=%s',(a,)).fetchone()[0]==2
    transfer(v,a,b,1)
    assert balances(a,b)=={a:9999,b:10001}

def test_joint_ownership_limit_serializes_with_account_opening(case):
    u,v,bank,a,b=case
    with psycopg.connect(C['DATABASE_URL']) as c:
        for _ in range(2):c.execute('SELECT paylink.open_account(%s,%s,%s,%s)',(v,bank,'savings','Limit fixture'))
    invitation=invite(u,a,v)
    def share():
        try:decide(v,invitation);return True
        except errors.RaiseException:return False
    def open_one():
        try:
            with psycopg.connect(C['DATABASE_URL']) as c:
                c.execute('SELECT paylink.open_account(%s,%s,%s,%s)',(v,bank,'savings','Concurrent fixture'))
            return True
        except errors.RaiseException:return False
    with ThreadPoolExecutor(2) as workers:
        results=list(workers.map(lambda fn:fn(),[share,open_one]))
    assert sorted(results)==[False,True]
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT count(*) FROM paylink.account_holders WHERE user_id=%s',(v,)).fetchone()[0]==4

def test_application_schema_and_restricted_privileges():
    with psycopg.connect(C['DATABASE_URL']) as c:
        restricted_tables={'account_invitations','transfer_postings'}
        assert {r[0] for r in c.execute("SELECT tablename FROM pg_tables WHERE schemaname='paylink'")}=={'users','banks','bank_accounts','account_holders','transfers','saved_recipients',
            'payment_requests','spending_categories','transfer_categories','monthly_budgets'} | restricted_tables
        assert all(r[0] for r in c.execute("SELECT rowsecurity FROM pg_tables WHERE schemaname='paylink'"))
        assert c.execute("""SELECT to_regclass('paylink.transfers_created_time_idx'),
                                   to_regclass('paylink.transfer_postings_account_idx')""").fetchone()==(None,None)
        assert not c.execute("SELECT has_function_privilege(current_user,'paylink.add_account_holder(uuid,uuid,text)','EXECUTE')").fetchone()[0]
        for table in restricted_tables:
            for privilege in ('SELECT','INSERT','UPDATE','DELETE'):
                assert not c.execute('SELECT has_table_privilege(current_user,%s,%s)',('paylink.'+table,privilege)).fetchone()[0]
        for table in ('bank_accounts','account_holders','transfers'):
            for privilege in ('INSERT','UPDATE','DELETE'):
                assert not c.execute('SELECT has_table_privilege(current_user,%s,%s)',('paylink.'+table,privilege)).fetchone()[0]
        for name in ('execute_transfer','open_account','add_account_holder','leave_account'):
            assert c.execute("SELECT proconfig FROM pg_proc WHERE pronamespace='paylink'::regnamespace AND proname=%s",(name,)).fetchone()[0]==['search_path=pg_catalog, paylink']

def test_idempotency_is_scoped_to_actor(case):
    u,v,_,a,b=case;key=uuid4()
    assert transfer(u,a,b,10,key)!=transfer(v,b,a,10,key)

def test_paying_and_cancelling_a_request_cannot_both_win(case):
    u,v,_,a,b=case
    request=uuid4()
    with psycopg.connect(C['DATABASE_URL']) as c:
        c.execute("""INSERT INTO paylink.payment_requests
            (id,requester_id,payer_id,destination_account_id,amount_cents,memo)
            VALUES (%s,%s,%s,%s,100,'Shared lunch')""",(request,u,v,a))

    def resolve(args):
        try:
            with psycopg.connect(C['DATABASE_URL']) as c:
                return c.execute('SELECT status FROM paylink.resolve_payment_request(%s,%s,%s,%s)',args).fetchone()[0]
        except errors.RaiseException as exc:
            assert exc.diag.message_primary=='Request is already closed'

    with ThreadPoolExecutor(2) as workers:
        outcomes=list(workers.map(resolve,[(u,request,None,'cancelled'),(v,request,b,'paid')]))
    assert outcomes.count(None)==1
    winner=next(x for x in outcomes if x)
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        status,receipt=c.execute('SELECT status,paid_transfer_id FROM paylink.payment_requests WHERE id=%s',(request,)).fetchone()
        assert status==winner
        assert bool(receipt)==(winner=='paid')
        assert c.execute('SELECT count(*) FROM paylink.transfers WHERE idempotency_key=%s',(request,)).fetchone()[0]==int(winner=='paid')
        assert balances(a,b)==({a:10100,b:9900} if receipt else {a:10000,b:10000})

def test_both_historical_transfer_receipts_keep_the_return_link(case):
    u,v,_,a,b=case
    original=transfer(u,a,b,400)
    returning=transfer(v,b,a,400)
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute('UPDATE paylink.transfers SET reverses_transfer_id=%s,reversal_reason=%s WHERE id=%s',
                  (original,'Duplicate payment',returning))
    expected={'original_transfer_id':str(original),'reversing_transfer_id':str(returning),'reason':'Duplicate payment'}
    with psycopg.connect(C['DATABASE_URL']) as c:
        for actor in (u,v):
            for receipt in (original,returning):
                postings,reversal=c.execute('SELECT postings,reversal FROM paylink.transfer_detail(%s,%s)',(actor,receipt)).fetchone()
                assert reversal==expected
                assert sorted(x['delta_cents'] for x in postings)==[-400,400]
        assert not c.execute('SELECT FROM paylink.transfer_detail(%s,%s)',(uuid4(),original)).fetchone()
    assert balances(a,b)=={a:10000,b:10000}

def test_return_transfer_sends_money_back_once(case):
    u,v,_,a,b=case
    original=transfer(u,a,b,400)
    key=uuid4()
    def give_back(actor,target,reason='Duplicate payment',k=None):
        with psycopg.connect(C['DATABASE_URL']) as c:
            return c.execute('SELECT id,reverses_transfer_id,reversal_reason FROM paylink.return_transfer(%s,%s,%s,%s)',
                             (actor,target,reason,k or key)).fetchone()
    with pytest.raises(errors.RaiseException,match='not available'):
        give_back(u,original)
    returned,link,reason=give_back(v,original)
    assert (link,reason)==(original,'Duplicate payment')
    assert give_back(v,original)[0]==returned
    assert balances(a,b)=={a:10000,b:10000}
    with pytest.raises(errors.RaiseException,match='already returned'):
        give_back(v,original,k=uuid4())
    with pytest.raises(errors.RaiseException,match='cannot be returned'):
        give_back(u,returned,k=uuid4())
    with pytest.raises(errors.RaiseException,match='reason'):
        give_back(v,transfer(u,a,b,100),reason='  ',k=uuid4())
    with psycopg.connect(C['DATABASE_URL']) as c:
        postings=c.execute('SELECT postings FROM paylink.transfer_detail(%s,%s)',(u,returned)).fetchone()[0]
    assert sorted(x['delta_cents'] for x in postings)==[-400,400]
    late=transfer(u,a,b,100)
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute("UPDATE paylink.transfers SET created_at=created_at-interval '6 minutes' WHERE id=%s",(late,))
    with pytest.raises(errors.RaiseException,match='within 5 minutes'):
        give_back(v,late,k=uuid4())

def test_owner_allocation_lock_allows_unrelated_transfer_fk_check(case):
    # Holding invitation acceptance's target-user lock must not block a transfer involving
    # other accounts by that user: INSERT transfers needs FK KEY SHARE on actor.
    u,v,bank,a,b=case
    with psycopg.connect(C['DATABASE_URL']) as c:
        third=c.execute('SELECT paylink.open_account(%s,%s,%s,%s)',(u,bank,'savings','FK lock fixture')).fetchone()[0]
    def send_while_grant_open():
        with psycopg.connect(C['DATABASE_URL']) as c:
            c.execute('SET statement_timeout=2000')
            c.execute('SELECT paylink.execute_transfer(%s,%s,%s,100,%s,%s)',(u,a,third,'FK lock compatibility',uuid4()))
    invitation=invite(v,b,u)
    with psycopg.connect(C['DATABASE_URL']) as grant:
        grant.execute("SELECT paylink.decide_account_invitation(%s,%s,'accepted')",(u,invitation))
        with ThreadPoolExecutor(1) as worker:
            worker.submit(send_while_grant_open).result(timeout=4)
    assert balances(a,b)=={a:9900,b:10000}

def invite(actor,account,target):
    with psycopg.connect(C['DATABASE_URL']) as c:
        return c.execute('SELECT id FROM paylink.send_account_invitation(%s,%s,%s)',
                         (actor,account,username(target))).fetchone()[0]

def decide(actor,invitation,decision='accepted'):
    with psycopg.connect(C['DATABASE_URL']) as c:
        return c.execute('SELECT decision FROM paylink.decide_account_invitation(%s,%s,%s)',
                         (actor,invitation,decision)).fetchone()[0]

def test_invitation_access_expiry_and_reissue(case):
    u,v,_,a,_=case
    with pytest.raises(errors.RaiseException,match='do not own'):
        invite(v,a,u)
    first=invite(u,a,v)
    assert invite(u,a,v)==first
    with pytest.raises(errors.RaiseException,match='not available'):
        decide(u,first)
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute("UPDATE paylink.account_invitations SET created_at=now()-interval '2 days', expires_at=now()-interval '1 day' WHERE id=%s",(first,))
    with psycopg.connect(C['DATABASE_URL']) as c:
        assert c.execute('SELECT status FROM paylink.list_account_invitations(%s)',(v,)).fetchone()==('expired',)
        assert c.execute('SELECT id FROM paylink.list_account_invitations(%s)',(uuid4(),)).fetchall()==[]
    with pytest.raises(errors.RaiseException,match='expired'):
        decide(v,first)
    second=invite(u,a,v)
    assert second!=first
    assert decide(v,second,'declined')=='declined'
    third=invite(u,a,v)
    assert decide(u,third,'cancelled')=='cancelled'
    fourth=invite(u,a,v)
    assert decide(v,fourth)==decide(v,fourth)=='accepted'
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute("SELECT decision FROM paylink.account_invitations WHERE id=%s",(first,)).fetchone()==('expired',)
        assert c.execute('SELECT count(*) FROM paylink.account_holders WHERE user_id=%s AND account_id=%s',(v,a)).fetchone()==(1,)

def test_invitation_acceptance_serializes_with_opening(case):
    u,v,bank,a,_=case
    invitation=invite(u,a,v)
    def open_one():
        with psycopg.connect(C['DATABASE_URL']) as c:
            return c.execute("SELECT paylink.open_account(%s,%s,'savings','Invitation race')",(v,bank)).fetchone()
    open_one(); open_one()
    def attempt(fn):
        try:
            fn()
            return True
        except errors.RaiseException as e:
            assert 'four accounts' in str(e)
            return False
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt,(open_one,lambda:decide(v,invitation))))==[False,True]
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT count(*) FROM paylink.account_holders WHERE user_id=%s',(v,)).fetchone()==(4,)

def test_payment_request_concurrency_and_insufficient_funds(case):
    requester,payer,_,destination,source=case
    valid,large=uuid4(),uuid4()
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        for key,cents in [(valid,500),(large,20000)]:
            c.execute('''INSERT INTO paylink.payment_requests
                (id,requester_id,payer_id,destination_account_id,amount_cents,memo)
                VALUES(%s,%s,%s,%s,%s,'Test request')''',(key,requester,payer,destination,cents))
        assert c.execute("SELECT to_regprocedure('paylink.reverse_transfer(uuid,uuid,text,uuid)')").fetchone()==(None,)

    def pay(request_id):
        with psycopg.connect(C['DATABASE_URL']) as c:
            return c.execute("SELECT paid_transfer_id FROM paylink.resolve_payment_request(%s,%s,%s,'paid')",
                             (payer,request_id,source)).fetchone()[0]

    with pytest.raises(errors.RaiseException,match='Insufficient funds'):
        pay(large)
    assert balances(destination,source)=={destination:10000,source:10000}
    with ThreadPoolExecutor(4) as pool:
        receipts=set(pool.map(pay,[valid]*4))
    assert len(receipts)==1
    assert balances(destination,source)=={destination:10500,source:9500}
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT status,paid_transfer_id FROM paylink.payment_requests WHERE id=%s',(large,)).fetchone()==('pending',None)
        assert c.execute('SELECT count(*) FROM paylink.account_reconciliation WHERE account_id IN(%s,%s) AND difference_cents<>0',
                         (destination,source)).fetchone()==(0,)

def test_deferred_posting_checks_reject_missing_and_mismatched_legs(case):
    u,_,_,a,b=case
    sid=transfer(u,a,b,100)
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        for query,args in (
            ('DELETE FROM paylink.transfer_postings WHERE transfer_id=%s AND side=\'credit\'',(sid,)),
            ("UPDATE paylink.transfer_postings SET delta_cents=101 WHERE transfer_id=%s AND side='credit'",(sid,)),
            ('INSERT INTO paylink.transfers(initiated_by,source_account_id,destination_account_id,amount_cents,idempotency_key) VALUES(%s,%s,%s,100,%s)',(u,a,b,uuid4())),
        ):
            with pytest.raises(errors.CheckViolation,match='two matching postings'):
                with c.transaction():
                    c.execute(query,args)
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT count(*),sum(delta_cents) FROM paylink.transfer_postings WHERE transfer_id=%s',(sid,)).fetchone()==(2,0)

def leave(actor,account):
    with psycopg.connect(C['DATABASE_URL']) as c:
        return c.execute('SELECT paylink.leave_account(%s,%s)',(actor,account)).fetchone()[0]

def test_leave_account_removes_holder_blocks_last_owner_and_frees_slot(case):
    u,v,bank,a,b=case
    with pytest.raises(errors.RaiseException,match='do not hold'):
        leave(v,a)
    with pytest.raises(errors.RaiseException,match='only owner'):
        leave(u,a)
    decide(v,invite(u,a,v))
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute('INSERT INTO paylink.saved_recipients(user_id,recipient_id,account_id) VALUES(%s,%s,%s),(%s,%s,%s)',(u,v,a,u,v,b))
    with psycopg.connect(C['DATABASE_URL']) as c:
        for _ in range(2):
            c.execute("SELECT paylink.open_account(%s,%s,'savings','Slot filler')",(v,bank))
        with pytest.raises(errors.RaiseException,match='four accounts'):
            c.execute("SELECT paylink.open_account(%s,%s,'savings','Blocked fifth')",(v,bank))
    assert leave(v,a)==a
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT count(*) FROM paylink.account_holders WHERE account_id=%s',(a,)).fetchone()==(1,)
        assert c.execute('SELECT count(*) FROM paylink.saved_recipients WHERE recipient_id=%s AND account_id=%s',(v,a)).fetchone()==(0,)
        assert c.execute('SELECT count(*) FROM paylink.saved_recipients WHERE recipient_id=%s AND account_id=%s',(v,b)).fetchone()==(1,)
    with psycopg.connect(C['DATABASE_URL']) as c:
        assert c.execute("SELECT paylink.open_account(%s,%s,'savings','Freed slot')",(v,bank)).fetchone()[0]
    with pytest.raises(errors.RaiseException,match='only owner'):
        leave(u,a)

def test_concurrent_leave_account_preserves_at_least_one_owner(case):
    u,v,_,a,_=case
    decide(v,invite(u,a,v))
    def attempt(actor):
        try:
            leave(actor,a)
            return True
        except errors.RaiseException as e:
            assert 'only owner' in str(e)
            return False
    with ThreadPoolExecutor(2) as workers:
        assert sorted(workers.map(attempt,[u,v]))==[False,True]
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        assert c.execute('SELECT count(*) FROM paylink.account_holders WHERE account_id=%s',(a,)).fetchone()==(1,)
