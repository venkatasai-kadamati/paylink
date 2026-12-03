from datetime import datetime, timezone
import json
from unittest.mock import Mock

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import main, paybot


def test_paybot_is_scoped_to_the_signed_in_user_and_cannot_write(monkeypatch):
    monkeypatch.setenv('PUBLIC_DEMO_ENABLED', 'true')
    monkeypatch.setenv('PAYBOT_PROVIDER', 'local')
    main.attempts.clear()
    try:
        with TestClient(main.app) as c:
            def ask(question, **options):
                response = c.post('/api/paybot', json={'question': question, **options})
                assert response.status_code == 200
                return response.json()['answer']

            assert c.post('/api/paybot', json={'question': 'Balances'}).status_code == 401
            assert c.post('/api/auth/demo', json={'username': 'sai'}).status_code == 200
            accounts = c.get('/api/accounts').json()
            history = c.get('/api/transfers').json()
            assert c.post('/api/paybot', json={'question': ' '}).status_code == 422
            assert c.post('/api/paybot', json={'question': 'Today totals', 'time_zone': 'Unknown/Zone'}).status_code == 422
            assert c.post('/api/paybot', json={'question': 'Balances'}, headers={'Origin': 'https://other.example'}).status_code == 403
            balance_response = c.post('/api/paybot', json={'question': 'Show my balances'})
            assert balance_response.status_code == 200
            balance_payload = balance_response.json()
            balance = balance_payload['answer']
            assert f"Total balance: {paybot.money(sum(a['balance_cents'] for a in accounts))}" in balance
            assert 'Personal:' in balance and 'Joint:' in balance
            assert 'Rainy day fund (Personal):' in ask('What is my Rainy day fund balance?')
            assert all(a['label'] in balance for a in accounts)
            assert all(a['last4'] not in balance for a in accounts)
            assert balance_payload['display']['rows'][0] == {
                'label': 'Total balance', 'value': paybot.money(sum(a['balance_cents'] for a in accounts)),
            }
            assert {row['label'] for row in balance_payload['display']['rows'][3:]} == {a['label'] for a in accounts}
            assert 'Last 7 days: sent' in ask('Totals last 7 days', time_zone='Pacific/Honolulu')
            assert 'by number of transfers' in ask('Top counterparties')
            assert ask('Recent transfers').count('\n') == min(len(history), 5) - 1
            assert 'Export CSV' in ask('How do I export CSV?')
            assert 'Add joint owner' in ask('How do I add a joint owner?')
            assert 'select Send money' in ask('How do I send money?')
            assert 'can’t make transfers' in ask('Send $1 to Siddhardth')
            assert c.get('/api/accounts').json() == accounts
            assert c.get('/api/transfers').json() == history
            assert c.post('/api/auth/login', json={'username': 'siddhardth', 'password': 'PaylinkDemo!2026'}).status_code == 200
            other_ids = {t['id'] for t in c.get('/api/transfers').json()}
            private = next(t for t in history if t['id'] not in other_ids)
            assert 'couldn’t find' in ask('Find transfer ' + private['id'])
            assert c.post('/api/auth/demo', json={'username': 'sai'}).status_code == 200
            assert paybot.money(private['amount_cents']) in ask('Find transfer ' + private['id'])
    finally:
        main.attempts.clear()


def test_paybot_spending_questions_show_the_right_period_or_recent_transfers(monkeypatch):
    monkeypatch.setenv('PUBLIC_DEMO_ENABLED', 'true')
    monkeypatch.setenv('PAYBOT_PROVIDER', 'local')
    with TestClient(main.app, client=('paybot-spending-test', 50000)) as c:
        assert c.post('/api/auth/demo', json={'username': 'sai'}).status_code == 200

        def ask(question):
            response = c.post('/api/paybot', json={'question': question})
            assert response.status_code == 200
            return response.json()

        assert ask('Show monthly spending')['display']['heading'] == 'This month'
        for interval in ('weekly', 'quarterly'):
            assert ask(f'Show {interval} spending by category') == {'answer': paybot.GUIDES['period_help']}
        recent = ask('Show my recent spending activity')
        assert len(recent['display']['rows']) == min(len(c.get('/api/transfers').json()), 5)
        assert recent == ask('Recent transfers')


def test_bedrock_gets_fixed_read_only_tool_data_and_falls_back(monkeypatch):
    monkeypatch.setenv('PAYBOT_PROVIDER', 'bedrock')
    monkeypatch.delenv('AWS_ACCESS_KEY_ID', raising=False)
    assert isinstance(paybot.provider(), paybot.LocalProvider)
    client = Mock()
    tool_use = {'name': 'authorized_paylink_data', 'input': {}, 'toolUseId': 'tool-1'}
    client.converse.side_effect = [
        {'stopReason': 'tool_use', 'output': {'message': {'role': 'assistant', 'content': [{'toolUse': tool_use}]}}},
        {'stopReason': 'end_turn', 'output': {'message': {'content': [{'text': 'Sent $12.34 today.'}]}}},
        {'stopReason': 'end_turn', 'output': {'message': {'content': [{'text': 'No tool grounding'}]}}},
    ]
    provider = paybot.BedrockProvider(client, 'test-model')
    facts = {'period': 'today', 'sent': '$12.34', 'received': '$0.00'}
    assert provider.answer('How much did I send today?', 'period', facts) == 'Sent $12.34 today.'
    calls = client.converse.call_args_list
    assert len(calls[0].kwargs['messages']) == 1
    result = calls[1].kwargs['messages'][-1]['content'][0]['toolResult']
    assert result['toolUseId'] == 'tool-1' and result['content'][0]['json']['facts'] == facts
    assert 'Today: sent $12.34, received $0.00' in provider.answer('Today totals', 'period', facts)
    assert not provider.used_bedrock


def groq_response(status, payload):
    return httpx.Response(status, json=payload, request=httpx.Request('POST', 'https://api.groq.com'))


def groq_completion(text):
    return groq_response(200, {'choices': [{'finish_reason': 'stop', 'message': {'content': text}}]})


def test_groq_provider_config(monkeypatch):
    monkeypatch.setenv('PAYBOT_PROVIDER', 'groq')
    monkeypatch.delenv('GROQ_API_KEY', raising=False)
    monkeypatch.delenv('GROQ_MODEL', raising=False)
    assert isinstance(paybot.provider(), paybot.LocalProvider)
    monkeypatch.setenv('GROQ_API_KEY', 'mock-key')
    engine = paybot.provider()
    assert isinstance(engine, paybot.GroqProvider)
    assert engine.model == 'openai/gpt-oss-20b'
    monkeypatch.setenv('GROQ_MODEL', 'groq-custom')
    assert paybot.provider().model == 'groq-custom'


@pytest.mark.parametrize('failure', [
    groq_response(401, {'error': {'code': 'invalid_api_key'}}),
    groq_response(429, {'error': {'code': 'rate_limit_exceeded'}}),
    groq_response(500, {}),
    groq_response(200, {'choices': [{'finish_reason': 'content_filter'}]}),
    groq_response(200, {'choices': [{'finish_reason': 'length'}]}),
    groq_completion(' '),
    httpx.ReadTimeout('test timeout'),
])
def test_groq_uses_local_fallback_when_it_cannot_answer(failure):
    client = Mock()
    client.post.return_value = groq_completion('You sent $12.34 today.')
    engine = paybot.GroqProvider(client, 'mock-model', 'mock-key')
    question = 'How much did I send today?'
    facts = {'period': 'today', 'sent': '$12.34', 'received': '$0.00'}
    assert engine.answer(question, 'period', facts) == 'You sent $12.34 today.'
    assert engine.used_groq
    assert 'reasoning_effort' not in client.post.call_args.kwargs['json']
    if isinstance(failure, Exception):
        client.post.side_effect = failure
    else:
        client.post.return_value = failure
    assert engine.answer(question, 'period', facts) == paybot.LocalProvider().answer(question, 'period', facts)
    assert not engine.used_groq


def test_groq_payment_highlights_are_selected_from_bounded_outgoing_history():
    row = {'created_at': datetime(2026, 11, 23, tzinfo=timezone.utc), 'amount_cents': 100,
           'counterparty': 'Example recipient', 'direction': 'sent'}
    history = [row] * (paybot.GROQ_RECENT_LIMIT + 1)
    history[0] = {**row, 'amount_cents': 9500, 'direction': 'received'}
    history[1] = {**row, 'amount_cents': 5500, 'direction': 'internal'}
    history[5] = {**row, 'amount_cents': 1234, 'counterparty': 'Largest outgoing recipient'}
    history[-1] = {**row, 'amount_cents': 5000, 'counterparty': 'Outside the window'}
    context = paybot.groq_recent_activity(history, timezone.utc)
    assert len(context['transfers']) == paybot.GROQ_RECENT_LIMIT
    assert 'not all-time history' in context['scope']
    assert context['latest_outgoing_payment'] == {
        'date': '2026-11-23', 'direction': 'sent', 'amount': '$1.00', 'counterparty': 'Example recipient',
    }
    assert context['largest_outgoing_payment'] == {
        'date': '2026-11-23', 'direction': 'sent', 'amount': '$12.34', 'counterparty': 'Largest outgoing recipient',
    }


def test_groq_paybot_passes_only_authorized_facts_and_reports_actual_provider(monkeypatch):
    monkeypatch.setenv('PUBLIC_DEMO_ENABLED', 'true')
    monkeypatch.setenv('PAYBOT_PROVIDER', 'groq')
    monkeypatch.setenv('GROQ_API_KEY', 'mock-key')
    monkeypatch.delenv('GROQ_MODEL', raising=False)
    post = Mock(return_value=groq_completion('Answer from the recent payments.'))
    monkeypatch.setattr(paybot.httpx, 'post', post)

    with TestClient(main.app, client=('paybot-groq-test', 50000)) as c:
        question = 'What was my biggest payment and to whom?'
        assert c.post('/api/paybot', json={'question': question}).status_code == 401
        post.assert_not_called()
        assert c.post('/api/auth/demo', json={'username': 'sai'}).status_code == 200
        history = c.get('/api/transfers').json()
        answer = c.post('/api/paybot', json={'question': question}).json()
        assert answer['provider'] == 'groq'
        assert answer['display']['summary'] == answer['answer'] == 'Answer from the recent payments.'

        url, = post.call_args.args
        assert url == 'https://api.groq.com/openai/v1/chat/completions'
        assert post.call_args.kwargs['headers'] == {'Authorization': 'Bearer mock-key'}
        request = post.call_args.kwargs['json']
        assert request['model'] == 'openai/gpt-oss-20b' and request['reasoning_effort'] == 'low'
        assert 'tools' not in request
        message = json.loads(request['messages'][1]['content'])
        assert message['question'] == question
        data = message['authorized_paylink_data']
        assert data['intent'] == 'recent'
        transfers = data['recent_activity']['transfers']
        assert data['facts'] == transfers[:5]
        assert len(transfers) == min(len(history), paybot.GROQ_RECENT_LIMIT)
        for fact, row in zip(transfers, history):
            assert fact.keys() == {'date', 'amount', 'direction', 'counterparty'}
            assert fact['amount'] == paybot.money(row['amount_cents'])
            assert fact['direction'] == row['direction']
            assert fact['counterparty'] == ('Between your accounts' if row['direction'] == 'internal' else row['counterparty'])

        blocked = c.post('/api/paybot', json={'question': 'Send $1 to Siddhardth'}).json()
        assert blocked == {'answer': paybot.GUIDES['unsupported']}
        assert post.call_count == 1

        post.return_value = groq_response(429, {})
        fallback = c.post('/api/paybot', json={'question': question}).json()
        assert fallback['provider'] == 'local'
        assert 'summary' not in fallback['display']
        assert fallback['display']['rows'] == answer['display']['rows']
        assert c.get('/api/transfers').json() == history


def test_period_totals_do_not_silently_reinterpret_calendar_ranges():
    for question in ('How much did I send last week?', 'Totals last 90 days',
                     'How much spent in October?', 'Totals since 2026-10-01',
                     'Totals this week', 'Totals today and last 7 days',
                     'Weekly spending', 'Quarterly spending totals',
                     'Show yearly spending', 'Show annual spending'):
        assert paybot.understand(question) == ('period_help', None)
    for question, period in [('Totals today', 'today'), ('Totals past seven days', 'last 7 days'),
                             ('Totals last 30 days', 'last 30 days'), ('How much this month?', 'this month'),
                             ('How much did I send?', 'this month'), ('Show monthly spending', 'this month')]:
        assert paybot.understand(question) == ('period', period)


def test_spending_by_category_uses_the_same_supported_periods():
    assert paybot.understand('How much did I spend by category this month?') == ('category_spending', 'this month')
    assert paybot.understand('Spending by category for the last 7 days') == ('category_spending', 'last 7 days')
    assert paybot.understand('Spending by category last week') == ('period_help', None)
    assert paybot.understand('Weekly spending by category') == ('period_help', None)
    assert paybot.understand('Quarterly spending by category') == ('period_help', None)


def test_recent_spending_activity_without_an_aggregation_or_period_shows_transfers():
    assert paybot.understand('Show my recent spending activity') == ('recent', None)
    assert paybot.understand('How much did I spend recently?') == ('period', 'this month')
    assert paybot.understand('Show recent spending activity this month') == ('period', 'this month')
    assert paybot.understand('Show recent spending by category') == ('category_spending', 'this month')


def test_named_balance_matches_longest_overlaps_and_independent_accounts():
    accounts = [{'label': label, 'holder_count': 1, 'balance_cents': 10000}
                for label in ('Savings', 'Vacation Savings', 'Checking')]
    def labels(question):
        return [a['label'] for a in paybot.balance_facts(accounts, question)['accounts']]
    assert labels('What is my Vacation Savings balance?') == ['Vacation Savings']
    assert labels('Savings and Vacation Savings balances') == ['Savings', 'Vacation Savings']
    assert labels('My checking balance') == ['Checking']
    assert labels('All my balances') == ['Savings', 'Vacation Savings', 'Checking']


def test_bedrock_answers_free_form_questions_from_the_signed_in_users_rows(monkeypatch):
    from botocore.exceptions import ClientError
    monkeypatch.setenv('PUBLIC_DEMO_ENABLED', 'true')
    seen = []

    def converse(messages, **options):
        assert {spec['toolSpec']['name'] for spec in options['toolConfig']['tools']} == set(paybot.DATA_TOOLS)
        last = messages[-1]['content']
        if 'text' in last[0]:
            return {'stopReason': 'tool_use', 'output': {'message': {'role': 'assistant', 'content': [
                {'toolUse': {'toolUseId': 'a', 'name': 'get_accounts', 'input': {}}},
                {'toolUse': {'toolUseId': 'b', 'name': 'search_transfers', 'input': {'direction': 'sent', 'limit': 25}}},
                {'toolUse': {'toolUseId': 'c', 'name': 'get_period_totals', 'input': {'start_date': 'soon'}}},
                {'toolUse': {'toolUseId': 'd', 'name': 'drop_tables', 'input': {}}},
            ]}}}
        seen.append({block['toolResult']['toolUseId']: block['toolResult']['content'][0]['json'] for block in last})
        return {'stopReason': 'end_turn', 'output': {'message': {'content': [{'text': 'Answer from your records.'}]}}}

    client = Mock()
    client.converse.side_effect = converse
    monkeypatch.setattr(paybot, 'provider', lambda: paybot.BedrockProvider(client, 'test-model'))
    main.attempts.clear()
    try:
        with TestClient(main.app) as c:
            for username in ('sai', 'dheeraj'):
                assert c.post('/api/auth/demo', json={'username': username}).status_code == 200
                accounts, history = c.get('/api/accounts').json(), c.get('/api/transfers').json()
                body = c.post('/api/paybot', json={'question': 'Who did I pay and what is left?'}).json()
                assert body == {'answer': 'Answer from your records.', 'display': None, 'provider': 'bedrock',
                                'sources': ['Accounts', 'Transfers']}
                result = seen[-1]
                assert result['a']['total'] == paybot.money(sum(a['balance_cents'] for a in accounts))
                assert {a['label'] for a in result['a']['accounts']} == {a['label'] for a in accounts}
                sent = [t for t in history if t['direction'] == 'sent']
                assert result['b']['match_count'] == len(sent)
                assert [t['amount'] for t in result['b']['transfers']] == [paybot.money(t['amount_cents']) for t in sent[:25]]
                assert 'error' in result['c'] and result['d'] == {'error': 'Unknown tool'}
                assert c.get('/api/accounts').json() == accounts and c.get('/api/transfers').json() == history

            client.converse.side_effect = [{'stopReason': 'end_turn', 'output': {'message': {'content': [{'text': 'Generic advice'}]}}}]
            body = c.post('/api/paybot', json={'question': 'Show my balances'}).json()
            assert body['provider'] == 'local' and 'Total balance' in body['answer']
            client.converse.side_effect = ClientError({'Error': {'Code': 'ThrottlingException'}}, 'Converse')
            assert c.post('/api/paybot', json={'question': 'Show my balances'}).json()['provider'] == 'local'
    finally:
        main.attempts.clear()


def test_bedrock_region_can_differ_from_the_stack_region(monkeypatch):
    monkeypatch.setenv('PAYBOT_PROVIDER', 'bedrock')
    monkeypatch.setenv('PAYBOT_BEDROCK_MODEL_ID', 'amazon.nova-lite-v1:0')
    monkeypatch.setenv('AWS_REGION', 'us-east-1')
    monkeypatch.setenv('PAYBOT_BEDROCK_REGION', 'us-east-2')
    assert paybot.provider().client.meta.region_name == 'us-east-2'


def test_named_counterparty():
    assert paybot.named_counterparty('How much did I send Dheeraj this month?') == 'dheeraj'
    assert paybot.named_counterparty('What did I receive from Siddhardth today?') == 'siddhardth'
    assert paybot.named_counterparty('How much did I send this month?') is None
    assert paybot.named_counterparty('Spending by category') is None


def test_local_answers_recipient_totals_and_budgets(monkeypatch):
    from zoneinfo import ZoneInfo
    monkeypatch.setenv('PUBLIC_DEMO_ENABLED', 'true')
    monkeypatch.setenv('PAYBOT_PROVIDER', 'local')
    main.attempts.clear()
    try:
        with TestClient(main.app) as c:
            assert c.post('/api/auth/demo', json={'username': 'sai'}).status_code == 200
            tz = ZoneInfo('America/Chicago')
            month = datetime.now(tz).strftime('%Y-%m')
            sent = sum(t['amount_cents'] for t in c.get('/api/transfers').json() if t['direction'] == 'sent'
                       and t['counterparty'].casefold().startswith('siddhardth')
                       and datetime.fromisoformat(t['created_at']).astimezone(tz).strftime('%Y-%m') == month)
            ask = lambda q: c.post('/api/paybot', json={'question': q, 'time_zone': 'America/Chicago'}).json()
            assert ask('How much did I send Dheeraj this month?')['answer'].startswith(
                'This month: sent $0.00 to Dheeraj, received $0.00 from Dheeraj')
            body = ask('How much did I send Siddhardth this month?')
            assert f'sent {paybot.money(sent)} to Siddhardth' in body['answer']
            assert body['display']['heading'].startswith('This month · Siddhardth')

            budgets = c.get('/api/spending-budgets').json()
            category = budgets['categories'][0]
            original = category['limit_cents']
            assert c.post('/api/spending-budgets', json={'month_start': budgets['month_start'], 'category_code': category['code'],
                                                       'limit_cents': category['spent_cents'] + 5000}).status_code == 200
            body = ask('What’s left in my budgets?')
            assert body['provider'] == 'local'
            assert f"{category['label']}: $50.00 left of {paybot.money(category['spent_cents'] + 5000)}" in body['answer']
            assert c.post('/api/spending-budgets', json={'month_start': budgets['month_start'], 'category_code': category['code'],
                                                       'limit_cents': original}).status_code == 200
    finally:
        main.attempts.clear()
