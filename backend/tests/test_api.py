from fastapi.testclient import TestClient
from backend.app.main import app

def test_custom_domains_and_cloudfront_are_allowed_origins(monkeypatch):
    origins = ('https://dza8myi3womws.cloudfront.net', 'https://paylinks.me', 'https://www.paylinks.me')
    monkeypatch.setenv('APP_ORIGIN', origins[0])
    monkeypatch.setenv('APP_ADDITIONAL_ORIGINS', ','.join(origins[1:]))
    client = TestClient(app)
    for origin in origins:
        assert client.post('/api/auth/logout', headers={'Origin': origin}).status_code == 200
    assert client.post('/api/auth/logout', headers={'Origin': 'https://paylinks.me.example'}).status_code == 403
    assert client.post('/api/auth/logout', headers={'Origin': origins[1], 'Sec-Fetch-Site': 'cross-site'}).status_code == 403

def test_workspace_bootstrap_matches_scoped_endpoints_and_validates_session(monkeypatch):
    import backend.app.main as main
    import json
    main.attempts.clear()
    monkeypatch.setenv('PUBLIC_DEMO_ENABLED', 'true')
    with TestClient(app) as client:
        assert client.get('/api/workspace').status_code == 401
        for username in ('sai', 'dheeraj'):
            assert client.post('/api/auth/demo', json={'username': username}).status_code == 200
            response = client.get('/api/workspace', params={'time_zone': 'Pacific/Honolulu'})
            assert response.status_code == 200
            assert response.headers['cache-control'] == 'no-store'
            data = response.json()
            assert data['user'] == client.get('/api/me').json()
            assert data['user']['username'] == username
            assert data['accounts'] == client.get('/api/accounts').json()
            assert data['transfers'] == client.get('/api/transfers').json()
            assert data['invitations'] == client.get('/api/account-invitations').json()
            assert data['insights'] == client.get('/api/insights', params={'time_zone': 'Pacific/Honolulu'}).json()
            assert 'password_hash' not in json.dumps(data)
            assert 'account_number' not in json.dumps(data)
        assert client.get('/api/workspace', params={'time_zone': 'Unknown/Zone'}).status_code == 422
        client.post('/api/auth/logout')
        assert client.get('/api/workspace').status_code == 401
        client.cookies.set('paylink_session', 'invalid-token')
        assert client.get('/api/workspace').status_code == 401
    main.attempts.clear()

def test_quick_demo_signin_is_explicit_and_limited_to_two_profiles(monkeypatch):
    import backend.app.main as main
    main.attempts.clear()
    with TestClient(app) as client:
        monkeypatch.setenv('PUBLIC_DEMO_ENABLED', 'false')
        assert client.post('/api/auth/demo', json={'username':'sai'}).status_code==404
        assert client.get('/api/me').status_code==401
        monkeypatch.setenv('PUBLIC_DEMO_ENABLED', 'true')
        assert client.post('/api/auth/demo', json={'username':'another_user'}).status_code==422
        assert client.post('/api/auth/demo', json={'username':'siddhardth'}).status_code==422
        assert client.post('/api/auth/demo', json={'username':'sai'}, headers={'Origin':'https://evil.example'}).status_code==403
        for username in ('sai','dheeraj'):
            response=client.post('/api/auth/demo', json={'username':username})
            assert response.status_code==200
            assert response.json()['username']==username
            assert 'password_hash' not in response.json()
            assert 'HttpOnly' in response.headers['set-cookie']
            user = client.get('/api/me').json()
            assert user['username']==username
            if username == 'dheeraj':
                assert user['email'] == 'dheeraj@gmail.com'
                assert user['full_name'] == 'dheeraj reddy'
            assert client.get('/api/accounts').json()
            assert client.post('/api/auth/logout').status_code==200
            assert client.get('/api/accounts').status_code==401
        assert client.post('/api/auth/login',json={'username':'sai','password':'wrong'}).status_code==401
        assert client.post('/api/auth/login',json={'username':'siddhardth','password':'PaylinkDemo!2026'}).status_code==200
    main.attempts.clear()

def test_authentication_and_csrf():
    with TestClient(app) as client:
        assert client.get('/api/health').json()['database']=='connected'
        assert client.get('/api/accounts').status_code==401
        assert client.post('/api/auth/login',json={'username':'sai','password':'wrong'}).status_code==401
        assert client.post('/api/auth/login',json={'username':'sai','password':'PaylinkDemo!2026'},headers={'Origin':'https://evil.example'}).status_code==403
        r=client.post('/api/auth/login',json={'username':'sai','password':'PaylinkDemo!2026'})
        assert r.status_code==200
        assert 'HttpOnly' in r.headers['set-cookie'] and 'SameSite=strict' in r.headers['set-cookie']
        assert client.get('/api/me').json()['username']=='sai'
        from datetime import datetime, timedelta
        from zoneinfo import ZoneInfo
        today=datetime.now(ZoneInfo('America/Chicago')).date()
        assert [d['day'] for d in client.get('/api/insights').json()['weekly']]==[
            (today-timedelta(days=i)).isoformat() for i in range(6,-1,-1)]
        browser_today=datetime.now(ZoneInfo('Pacific/Honolulu')).date()
        assert [d['day'] for d in client.get('/api/insights', params={'time_zone':'Pacific/Honolulu'}).json()['weekly']]==[
            (browser_today-timedelta(days=i)).isoformat() for i in range(6,-1,-1)]
        invalid_tz=client.get('/api/insights', params={'time_zone':'Unknown/Zone'})
        assert invalid_tz.status_code==422
        import backend.app.main as main
        with main.pool.connection() as conn:
            assert conn.execute('SHOW TimeZone').fetchone()['TimeZone']=='America/Chicago'
            assert conn.execute('SHOW statement_timeout').fetchone()['statement_timeout']=='10s'
        accounts=client.get('/api/accounts').json()
        assert len(accounts)>=3
        assert all('account_number' not in a for a in accounts)
        assert any(a['holder_count']==2 for a in accounts)
        assert client.get('/api/recipients?q=siddhardth').json()[0]['username']=='siddhardth'
        assert client.get('/api/recipients?q=si').json()==[]
        assert client.get('/api/activity.csv').headers['content-type'].startswith('text/csv')
        assert 'password_hash' not in client.get('/api/me').json()
        assert client.post('/api/auth/logout').status_code==200
        assert client.get('/api/accounts').status_code==401

def test_decimal_amounts_not_coerced():
    with TestClient(app) as c:
        c.post('/api/auth/login',json={'username':'sai','password':'PaylinkDemo!2026'})
        r=c.post('/api/transfers',json={'source_account_id':'00000000-0000-0000-0000-000000000001','destination_account_id':'00000000-0000-0000-0000-000000000002','amount_cents':1.2,'idempotency_key':'00000000-0000-0000-0000-000000000003'})
        assert r.status_code==422

def test_registered_workflow_authorization_insights_csv(monkeypatch):
    import csv,io
    from uuid import uuid4
    import psycopg
    from pathlib import Path
    from dotenv import dotenv_values
    monkeypatch.setenv('PAYBOT_PROVIDER', 'local')
    C=dotenv_values(Path(__file__).resolve().parents[2]/'.env')
    suffix=uuid4().hex[:10];name='api_'+suffix;other='other_'+suffix
    ids=[];account_ids=[];starter_ids=[]
    try:
        with TestClient(app) as c, TestClient(app) as d:
            for client,username in [(c,name),(d,other)]:
                r=client.post('/api/auth/register',json={'username':username,'email':username+'@test.dev','full_name':'API Test','password':'Test!workflow2026','phone':None})
                assert r.status_code==201,r.text
                ids.append(r.json()['id'])
                starter=client.get('/api/accounts').json()
                assert len(starter)==1 and starter[0]['label']=='Everyday checking'
                assert starter[0]['balance_cents']==20000 and starter[0]['holder_count']==1
                starter_ids.append(starter[0]['id'])
            assert c.post('/api/auth/register',json={'username':name,'email':name+'@test.dev','full_name':'API Test','password':'Test!workflow2026'}).status_code==409
            bank=c.get('/api/banks').json()[0]['id']
            for client,label in [(c,'Checking'),(c,'Savings'),(d,'Recipient')]:
                r=client.post('/api/accounts',json={'bank_id':bank,'account_type':'checking','label':label})
                assert r.status_code==201,r.text
                account_ids.append(r.json()['id'])
            a,b,dest=account_ids
            assert d.post(f'/api/accounts/{a}/invitations',json={'username':name}).status_code==409
            share=c.post(f'/api/accounts/{b}/invitations',json={'username':other})
            assert share.status_code==201,share.text
            assert d.post(f"/api/account-invitations/{share.json()['id']}/decision",
                          json={'decision':'accepted'}).status_code==200
            assert any(x['id']==b and x['holder_count']==2 for x in d.get('/api/accounts').json())
            recipient_accounts=c.get('/api/recipients',params={'q':other+'@test.dev'}).json()
            by_id={row['account_id']:row for row in recipient_accounts}
            assert by_id[dest]['username']==other and by_id[dest]['holder_count']==1
            assert by_id[b]['holder_count']==2 and by_id[b]['account_type']=='checking'
            assert all('balance_cents' not in row and 'account_number' not in row for row in recipient_accounts)
            before=c.get('/api/insights').json()['monthly']
            body={'source_account_id':a,'destination_account_id':dest,'amount_cents':1234,'memo':'=1+1','idempotency_key':str(uuid4())}
            r=c.post('/api/transfers',json=body);assert r.status_code==201,r.text
            assert c.post('/api/transfers',json=body).json()['id']==r.json()['id']
            assert d.post('/api/transfers',json={**body,'idempotency_key':str(uuid4())}).status_code==409
            assert c.post('/api/transfers',json={**body,'destination_account_id':b,'amount_cents':100,'idempotency_key':str(uuid4())}).status_code==201
            monthly=c.get('/api/insights').json()['monthly']
            assert monthly['sent_cents']-before['sent_cents']==1234
            assert monthly['received_cents']==before['received_cents']
            report=c.get('/api/insights/report',params={'days':7,'time_zone':'Pacific/Honolulu'})
            assert report.status_code==200,report.text
            report=report.json()
            assert len(report['daily'])==7
            assert report['summary']=={'sent_cents':1234,'received_cents':0,'transfer_count':1}
            assert sum(day['sent_cents'] for day in report['daily'])==1234
            assert report['counterparties'][0]['name']=='Recipient'
            assert c.get('/api/insights/report',params={'days':90}).json()['period']['days']==90
            assert c.get('/api/insights/report',params={'account_id':b}).json()['summary']['transfer_count']==0
            assert c.get('/api/insights/report',params={'account_id':dest}).status_code==404
            assert c.get('/api/insights/report',params={'days':8}).status_code==422
            assert c.get('/api/insights/report',params={'time_zone':'Unknown/Zone'}).status_code==422
            assert monthly['transfer_count']-before['transfer_count']==2
            rows=c.get('/api/transfers').json()
            assert len(rows)==2 and {x['direction'] for x in rows}=={'sent','internal'}
            export=list(csv.DictReader(io.StringIO(c.get('/api/activity.csv').text)))
            assert len(export)==2 and all(x['memo']=="'=1+1" for x in export)
            assert c.post('/api/auth/logout').status_code==200
            assert c.post('/api/auth/login',json={'username':name+'@test.dev','password':'Test!workflow2026'}).status_code==200
            owners=c.get(f'/api/accounts/{a}/holders')
            assert owners.status_code==200
            assert owners.json()[0]['username']==name
            assert 'email' not in owners.json()[0]
            assert d.get(f'/api/accounts/{a}/holders').status_code==404
            invite=c.post(f'/api/accounts/{a}/invitations',json={'username':other})
            assert invite.status_code==201,invite.text
            invite_id=invite.json()['id']
            invitation=d.get('/api/account-invitations').json()[0]
            assert invitation['status']=='pending'
            assert invitation['account_label']=='Checking'
            assert invitation['inviter_username']==name
            assert invitation['invitee_username']==other
            path=f'/api/account-invitations/{invite_id}/decision'
            assert c.post(path,json={'decision':'accepted'}).status_code==409
            assert d.post(path,json={'decision':'accepted'}).json()['decision']=='accepted'
            assert any(x['id']==a for x in d.get('/api/accounts').json())
            original=r.json()['id']
            assert d.post(f'/api/transfers/{original}/reversal',json={}).status_code==404
            detail=c.get(f'/api/transfers/{original}/detail').json()
            assert detail['reversal'] is None
            assert [p['delta_cents'] for p in detail['postings']]==[-1234,1234]
            back={'reason':'  Wrong   person ','idempotency_key':str(uuid4())}
            assert c.post(f'/api/transfers/{original}/return',json=back).status_code==409
            assert d.post(f'/api/transfers/{original}/return',json={**back,'reason':' '}).status_code==422
            returned=d.post(f'/api/transfers/{original}/return',json=back)
            assert returned.status_code==201,returned.text
            assert returned.json()['reversal_reason']=='Wrong person'
            assert d.post(f'/api/transfers/{original}/return',json=back).json()['id']==returned.json()['id']
            assert d.post(f'/api/transfers/{original}/return',json={**back,'idempotency_key':str(uuid4())}).status_code==409
            link=c.get(f'/api/transfers/{original}/detail').json()['reversal']
            assert link=={'original_transfer_id':original,'reversing_transfer_id':returned.json()['id'],'reason':'Wrong person'}
            assert c.post(f'/api/transfers/{returned.json()["id"]}/return',json={**back,'idempotency_key':str(uuid4())}).status_code==409

            saved={'recipient_id':ids[1],'account_id':dest}
            assert c.post('/api/saved-recipients',json={**saved,'account_id':starter_ids[0]}).status_code==404
            for _ in range(2):
                assert c.post('/api/saved-recipients',json=saved).status_code==201
            assert [row['account_id'] for row in c.get('/api/saved-recipients').json()]==[dest]
            assert d.get('/api/saved-recipients').json()==[]
            assert c.delete(f'/api/saved-recipients/{ids[1]}/{dest}').status_code==200
            assert c.get('/api/saved-recipients').json()==[]

            assert d.post(f'/api/transfers/{original}/category',json={'category_code':'food'}).status_code==404
            question={'question':'Spending by category for the last 7 days'}
            assert c.post('/api/paybot',json=question).json()['display']['rows']==[{'label':'Uncategorized','value':'$12.34'}]
            assert c.post(f'/api/transfers/{original}/category',json={'category_code':'food'}).status_code==200
            breakdown=c.post('/api/paybot',json=question).json()['display']
            assert breakdown['rows']==[{'label':'Food','value':'$12.34'}]
            assert breakdown['heading']=='Spending by category · last 7 days'
            assert d.post('/api/paybot',json=question).json()['answer']=='Last 7 days: no outgoing payments found.'
            assert c.get(f'/api/transfers/{original}/detail').json()['category_code']=='food'
            assert d.get(f'/api/transfers/{original}/detail').json()['category_code'] is None
            assert {x['code']:x['total_cents'] for x in c.get('/api/spending-categories').json()}['food']==1234
            overview=c.get('/api/spending-budgets').json()
            assert next(x for x in overview['categories'] if x['code']=='food')['spent_cents']==1234
            budget={'category_code':'food','month_start':overview['month_start'],'limit_cents':2000}
            assert c.post('/api/spending-budgets',json={**budget,'limit_cents':0}).status_code==422
            assert c.post('/api/spending-budgets',json={**budget,'month_start':'2025-01-01'}).status_code==409
            assert c.post('/api/spending-budgets',json=budget).json()=={'limit_cents':2000}
            assert c.post('/api/spending-budgets',json={**budget,'limit_cents':1000}).json()=={'limit_cents':1000}
            own=next(x for x in c.get('/api/spending-budgets').json()['categories'] if x['code']=='food')
            assert (own['spent_cents'],own['limit_cents'])==(1234,1000)
            other_budget=next(x for x in d.get('/api/spending-budgets').json()['categories'] if x['code']=='food')
            assert (other_budget['spent_cents'],other_budget['limit_cents'])==(0,None)
            with psycopg.connect(C['ADMIN_DATABASE_URL']) as conn:
                stamp=conn.execute('SELECT created_at FROM paylink.transfers WHERE id=%s',(original,)).fetchone()[0]
                conn.execute("""UPDATE paylink.transfers SET created_at=(%s::date::timestamp AT TIME ZONE 'America/Chicago') - interval '1 microsecond'
                    WHERE id=%s""",(overview['month_start'],original))
            assert next(x for x in c.get('/api/spending-budgets').json()['categories'] if x['code']=='food')['spent_cents']==0
            with psycopg.connect(C['ADMIN_DATABASE_URL']) as conn:
                conn.execute('UPDATE paylink.transfers SET created_at=%s WHERE id=%s',(stamp,original))
            assert c.post('/api/spending-budgets',json={**budget,'limit_cents':None}).json()=={'limit_cents':None}
            assert next(x for x in c.get('/api/spending-budgets').json()['categories'] if x['code']=='food')['limit_cents'] is None

            request={'id':str(uuid4()),'username':name,'destination_account_id':dest,'amount_cents':200,'memo':'Lunch'}
            assert d.post('/api/payment-requests',json={**request,'destination_account_id':starter_ids[0]}).status_code==409
            created=d.post('/api/payment-requests',json=request)
            assert created.status_code==201,created.text
            assert d.post('/api/payment-requests',json=request).json()==created.json()
            assert c.get('/api/payment-requests').json()[0]['status']=='pending'
            decision=f"/api/payment-requests/{request['id']}/decision"
            pay={'decision':'paid','source_account_id':starter_ids[0]}
            assert d.post(decision,json=pay).status_code==409
            payment=c.post(decision,json=pay)
            assert payment.status_code==200,payment.text
            assert c.post(decision,json=pay).json()==payment.json()
            assert c.post(decision,json={'decision':'declined'}).status_code==409
            assert d.post(decision,json={'decision':'cancelled'}).status_code==409
            post=c.get(f"/api/transfers/{payment.json()['paid_transfer_id']}/detail").json()
            assert [p['delta_cents'] for p in post['postings']]==[-200,200]
            declined=d.post('/api/payment-requests',json={**request,'id':str(uuid4())}).json()
            status=c.post(f"/api/payment-requests/{declined['id']}/decision",json={'decision':'declined'})
            assert (status.json()['status'],status.json()['paid_transfer_id'])==('declined',None)
            cancelled=d.post('/api/payment-requests',json={**request,'id':str(uuid4())}).json()
            cancel_path=f"/api/payment-requests/{cancelled['id']}/decision"
            cancel={'decision':'cancelled'}
            balances_before={x['id']:x['balance_cents'] for x in c.get('/api/accounts').json()}
            assert c.post(cancel_path,json=cancel).status_code==409
            status=d.post(cancel_path,json=cancel)
            assert status.status_code==200,status.text
            assert (status.json()['status'],status.json()['paid_transfer_id'])==('cancelled',None)
            assert d.post(cancel_path,json=cancel).json()==status.json()
            assert c.post(cancel_path,json=pay).status_code==409
            assert {x['id']:x['balance_cents'] for x in c.get('/api/accounts').json()}==balances_before
    finally:
        with psycopg.connect(C['ADMIN_DATABASE_URL']) as conn:
            conn.execute('DELETE FROM paylink.saved_recipients WHERE user_id=ANY(%s::uuid[])',(ids,))
            conn.execute('DELETE FROM paylink.monthly_budgets WHERE user_id=ANY(%s::uuid[])',(ids,))
            conn.execute('DELETE FROM paylink.transfer_categories WHERE user_id=ANY(%s::uuid[])',(ids,))
            conn.execute('DELETE FROM paylink.payment_requests WHERE requester_id=ANY(%s::uuid[])',(ids,))
            conn.execute('DELETE FROM paylink.account_invitations WHERE inviter_id=ANY(%s::uuid[])',(ids,))
            conn.execute('DELETE FROM paylink.transfer_postings WHERE transfer_id IN (SELECT id FROM paylink.transfers WHERE initiated_by=ANY(%s::uuid[]))',(ids,))
            conn.execute('DELETE FROM paylink.transfers WHERE initiated_by=ANY(%s::uuid[])',(ids,))
            conn.execute('DELETE FROM paylink.account_holders WHERE user_id=ANY(%s::uuid[])',(ids,))
            conn.execute('DELETE FROM paylink.bank_accounts WHERE id=ANY(%s::uuid[])',(account_ids+starter_ids,))
            conn.execute('DELETE FROM paylink.users WHERE id=ANY(%s::uuid[])',(ids,))

def test_signup_rolls_back_profile_when_account_setup_fails():
    from uuid import uuid4
    from pathlib import Path
    from dotenv import dotenv_values
    import psycopg
    from psycopg import errors
    C=dotenv_values(Path(__file__).resolve().parents[2]/'.env')
    username='rollback_'+uuid4().hex[:10]
    # A local test trigger fails for this synthetic username after account
    # creation starts, proving that user, account and holder all roll back.
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        c.execute("""CREATE FUNCTION paylink.test_signup_failure() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF EXISTS(SELECT 1 FROM paylink.users WHERE id=NEW.user_id AND username LIKE 'rollback_%') THEN
            RAISE EXCEPTION 'Test account setup failure' USING ERRCODE='23514';
          END IF;
          RETURN NEW;
        END $$""")
        c.execute('CREATE TRIGGER test_signup_failure BEFORE INSERT ON paylink.account_holders FOR EACH ROW EXECUTE FUNCTION paylink.test_signup_failure()')
        before=c.execute('SELECT count(*) FROM paylink.bank_accounts').fetchone()[0]
    try:
        with TestClient(app,raise_server_exceptions=False) as client:
            response=client.post('/api/auth/register',json={'username':username,'email':username+'@test.dev','full_name':'Rollback Test','password':'Test!workflow2026'})
            assert response.status_code==503
            assert 'paylink_session' not in response.cookies
        with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
            assert c.execute('SELECT count(*) FROM paylink.users WHERE username=%s',(username,)).fetchone()[0]==0
            assert c.execute('SELECT count(*) FROM paylink.bank_accounts').fetchone()[0]==before
    finally:
        with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
            c.execute('DROP TRIGGER test_signup_failure ON paylink.account_holders')
            c.execute('DROP FUNCTION paylink.test_signup_failure()')


def _register(client, username, email, **extra):
    return client.post('/api/auth/register', json={'username': username, 'email': email, 'full_name': 'Validation Test',
                                                   'password': 'Valid4Signup!', **extra})

def test_signup_rejects_malformed_fields_before_saving(monkeypatch):
    from backend.app import main
    monkeypatch.setattr(main, 'attempts', main.defaultdict(main.deque))
    bad = {
        'email': ['plainaddress', 'a@b', 'a@b.c', 'a b@test.dev', 'a..b@test.dev', '.a@test.dev',
                  'a@-test.dev', 'a@test..dev', 'a@test.dev.', 'a@test.d3v'],
        'username': ['ab', '9abc', 'has space', 'x' * 31],
        'full_name': ['   ', 'A', 'R2D2', 'Line\nBreak', '--'],
        'password': ['abcdefghij', '1234567890', 'short1'],
        'phone': ['555', '+0123456789'],
    }
    valid = {'username': 'valid_case', 'email': 'valid.case@test.dev', 'full_name': 'Valid Case', 'password': 'Valid4Signup!'}
    with TestClient(app) as client:
        for field, values in bad.items():
            for value in values:
                main.attempts.clear()
                r = client.post('/api/auth/register', json={**valid, field: value})
                assert r.status_code == 422, (field, value, r.text)
                assert set(r.json()['errors']) == {field}, (field, value, r.json())
                assert r.json()['detail'] == r.json()['errors'][field]

def test_signup_names_taken_username_and_email_separately(monkeypatch):
    from uuid import uuid4
    import psycopg
    from pathlib import Path
    from dotenv import dotenv_values
    from backend.app import main
    monkeypatch.setattr(main, 'attempts', main.defaultdict(main.deque))
    C = dotenv_values(Path(__file__).resolve().parents[2]/'.env')
    name = 'taken_' + uuid4().hex[:10]
    email = name + '@test.dev'
    ids = []; account_ids = []
    try:
        with TestClient(app) as c, TestClient(app) as other:
            r = _register(c, ' ' + name.upper() + ' ', ' ' + email.upper() + ' ')
            assert r.status_code == 201, r.text
            assert r.json()['username'] == name
            ids.append(r.json()['id'])
            account_ids += [a['id'] for a in c.get('/api/accounts').json()]
            r = _register(other, name, 'fresh_' + email)
            assert r.status_code == 409 and set(r.json()['errors']) == {'username'}
            assert 'username is already taken' in r.json()['errors']['username']
            r = _register(other, 'fresh_' + name, email.upper())
            assert r.status_code == 409 and set(r.json()['errors']) == {'email'}
            assert 'email already exists' in r.json()['errors']['email']
            r = _register(other, name, email)
            assert r.status_code == 409 and set(r.json()['errors']) == {'username', 'email'}
            assert 'paylink_session' not in r.cookies
        with psycopg.connect(C['ADMIN_DATABASE_URL']) as conn:
            assert conn.execute("SELECT count(*) FROM paylink.users WHERE username LIKE %s OR email LIKE %s",
                                ('%' + name, '%' + email)).fetchone()[0] == 1
    finally:
        with psycopg.connect(C['ADMIN_DATABASE_URL']) as conn:
            conn.execute('DELETE FROM paylink.transfer_postings WHERE transfer_id IN (SELECT id FROM paylink.transfers WHERE initiated_by=ANY(%s::uuid[]))', (ids,))
            conn.execute('DELETE FROM paylink.transfers WHERE initiated_by=ANY(%s::uuid[])', (ids,))
            conn.execute('DELETE FROM paylink.account_holders WHERE user_id=ANY(%s::uuid[])', (ids,))
            conn.execute('DELETE FROM paylink.bank_accounts WHERE id=ANY(%s::uuid[])', (account_ids,))
            conn.execute('DELETE FROM paylink.users WHERE id=ANY(%s::uuid[])', (ids,))

def test_workspace_inputs_are_cleaned_and_validated(monkeypatch):
    from backend.app import main
    monkeypatch.setattr(main, 'attempts', main.defaultdict(main.deque))
    zero = '00000000-0000-0000-0000-00000000000'
    with TestClient(app) as c:
        assert c.post('/api/auth/login', json={'username': ' SAI ', 'password': 'PaylinkDemo!2026'}).status_code == 200
        transfer = {'source_account_id': zero + '1', 'destination_account_id': zero + '2', 'amount_cents': 100,
                    'idempotency_key': zero + '3'}
        cases = [
            ('/api/transfers', {**transfer, 'memo': 'two\nlines'}, 'memo'),
            ('/api/transfers', {**transfer, 'memo': 'x' * 141}, 'memo'),
            ('/api/transfers', {**transfer, 'amount_cents': 0}, 'amount_cents'),
            ('/api/transfers', {**transfer, 'amount_cents': '100'}, 'amount_cents'),
            ('/api/accounts', {'bank_id': zero + '1', 'account_type': 'checking', 'label': '    '}, 'label'),
            ('/api/accounts/' + zero + '1/invitations', {'username': 'not valid!'}, 'username'),
            ('/api/payment-requests', {'id': zero + '4', 'username': 'siddhardth', 'destination_account_id': zero + '1',
                                       'amount_cents': 100000001, 'memo': ''}, 'amount_cents'),
        ]
        for path, body, field in cases:
            r = c.post(path, json=body)
            assert r.status_code == 422, (path, body, r.text)
            assert field in r.json()['errors'], r.json()
        assert c.get('/api/recipients', params={'q': 'x' * 255}).status_code == 422

def test_leave_joint_account_api_and_last_owner_guard(monkeypatch):
    from uuid import uuid4
    from pathlib import Path
    from dotenv import dotenv_values
    import psycopg
    from backend.app import main
    monkeypatch.setattr(main, 'attempts', main.defaultdict(main.deque))
    C = dotenv_values(Path(__file__).resolve().parents[2]/'.env')
    tag = uuid4().hex[:8]
    u1, u2 = 'leave_a_' + tag, 'leave_b_' + tag
    ids = []; account_ids = []
    try:
        with TestClient(app) as c1, TestClient(app) as c2:
            r1 = _register(c1, u1, u1 + '@test.dev')
            r2 = _register(c2, u2, u2 + '@test.dev')
            assert r1.status_code == 201 and r2.status_code == 201
            ids += [r1.json()['id'], r2.json()['id']]
            a1 = c1.get('/api/accounts').json()[0]
            a2 = c2.get('/api/accounts').json()[0]
            account_ids += [a1['id'], a2['id']]
            # Sole owner and non-holder are blocked.
            solo = c1.post(f"/api/accounts/{a1['id']}/leave")
            assert solo.status_code == 409 and 'only owner' in solo.json()['detail']
            non_holder = c2.post(f"/api/accounts/{a1['id']}/leave")
            assert non_holder.status_code == 409 and 'do not hold' in non_holder.json()['detail']
            # Invite u2 and accept so the account becomes joint.
            inv = c1.post(f"/api/accounts/{a1['id']}/invitations", json={'username': u2})
            assert inv.status_code == 201
            acc = c2.post(f"/api/account-invitations/{inv.json()['id']}/decision", json={'decision': 'accepted'})
            assert acc.status_code == 200
            shared = next(x for x in c2.get('/api/accounts').json() if x['id'] == a1['id'])
            assert shared['holder_count'] == 2
            # u2 leaves the joint account.
            left = c2.post(f"/api/accounts/{a1['id']}/leave")
            assert left.status_code == 200 and left.json() == {'left': True, 'account_id': a1['id']}
            assert all(x['id'] != a1['id'] for x in c2.get('/api/accounts').json())
            assert c2.get(f"/api/accounts/{a1['id']}/holders").status_code == 404
            # u1 still holds the account with balance intact and is now blocked as last owner.
            remaining = next(x for x in c1.get('/api/accounts').json() if x['id'] == a1['id'])
            assert remaining['holder_count'] == 1 and remaining['balance_cents'] == a1['balance_cents']
            blocked = c1.post(f"/api/accounts/{a1['id']}/leave")
            assert blocked.status_code == 409 and 'only owner' in blocked.json()['detail']
    finally:
        with psycopg.connect(C['ADMIN_DATABASE_URL']) as conn:
            conn.execute('DELETE FROM paylink.account_invitations WHERE inviter_id=ANY(%s::uuid[])', (ids,))
            conn.execute('DELETE FROM paylink.account_holders WHERE user_id=ANY(%s::uuid[])', (ids,))
            conn.execute('DELETE FROM paylink.bank_accounts WHERE id=ANY(%s::uuid[])', (account_ids,))
            conn.execute('DELETE FROM paylink.users WHERE id=ANY(%s::uuid[])', (ids,))
