"""Live Chromium E2E. Database assertions verify UI writes; test mutations are reversed."""
import re
import json
import platform
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from browser_support import launch_chromium, choose_option
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo
from dotenv import dotenv_values
import psycopg
from playwright.sync_api import sync_playwright, expect
ROOT=Path(__file__).resolve().parents[1]
ARTIFACTS=Path(os.environ.get('BROWSER_ARTIFACT_DIR',str(ROOT/'artifacts')))
ARTIFACTS.mkdir(parents=True,exist_ok=True)
C=dotenv_values(ROOT/'.env')
from urllib.parse import urlparse
if any(urlparse(C[k]).hostname not in ('localhost','127.0.0.1') for k in ('DATABASE_URL','ADMIN_DATABASE_URL')):
    raise SystemExit('Browser fixtures are restricted to the local teaching database.')
created=[]; transfer_ids=[]; request_ids=[]; new_saves=[]; errors=[]; steps=[]; registered=[]; completed=False
def record(s): steps.append(s); print('PASS:',s)
def db(query,args=()):
    with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
        cur=c.execute(query,args)
        return cur.fetchall() if cur.description else []
try:
 with sync_playwright() as p:
    browser=launch_chromium(p)
    browser_zone='Pacific/Honolulu'
    context=browser.new_context(viewport={'width':1440,'height':1100},timezone_id=browser_zone)
    page=context.new_page();page.on('pageerror',lambda e:errors.append(str(e)))
    startup_requests=[]
    page.on('request',lambda request:startup_requests.append(urlparse(request.url).path) if '/api/' in request.url else None)
    page.goto('http://localhost:3000');page.get_by_role('button',name='Sign in as Sai').click()
    expect(page.get_by_role('heading',name='Hello, Sai.')).to_be_visible()
    expect(page.get_by_text('Everyday checking',exact=True)).to_be_visible()
    expect(page.locator('.balance-caption')).to_have_text('Across 2 personal accounts & 1 joint account')
    record('Overview balance caption counts personal and joint accounts separately')
    assert startup_requests.count('/api/workspace')==1,startup_requests
    assert not set(startup_requests)&{'/api/me','/api/health','/api/accounts','/api/transfers','/api/account-invitations','/api/insights'},startup_requests
    page.add_init_script('''window.authFlashed=false;
      new MutationObserver(()=>{if(document.querySelector('.auth-layout'))window.authFlashed=true;})
        .observe(document,{childList:true,subtree:true});''')
    page.reload()
    expect(page.get_by_role('heading',name='Hello, Sai.')).to_be_visible()
    expect(page.get_by_text('Everyday checking',exact=True)).to_be_visible()
    assert page.evaluate('window.authFlashed') is False
    record('One authenticated bootstrap; returning sessions never paint signed-out authentication')
    cookie_before=next(c['value'] for c in context.cookies() if c['name']=='paylink_session')
    page.route('**/api/workspace?*',lambda route:route.fulfill(status=503,json={'detail':'Reconnect test: temporarily unavailable'}))
    page.reload()
    expect(page.locator('.session-content [role="alert"]')).to_contain_text('Reconnect test')
    expect(page.get_by_role('heading',name='Opening your workspace')).to_be_visible()
    expect(page.get_by_role('heading',name='Welcome back')).to_have_count(0)
    assert next(c['value'] for c in context.cookies() if c['name']=='paylink_session')==cookie_before
    page.unroute('**/api/workspace?*')
    page.get_by_role('button',name='Try again',exact=True).click()
    expect(page.get_by_role('heading',name='Hello, Sai.')).to_be_visible()
    expect(page.get_by_text('Everyday checking',exact=True)).to_be_visible()
    record('Transient bootstrap failure preserves the session and recovers through Retry')
    assert page.request.post('http://localhost:3000/api/auth/logout',headers={'Origin':'https://evil.example'}).status==403
    assert page.request.post('http://localhost:3000/api/auth/logout',headers={'sec-fetch-site':'cross-site'}).status==403
    assert page.request.get('http://localhost:3000/api/auth/logout').status==405
    assert next(c['value'] for c in context.cookies() if c['name']=='paylink_session')==cookie_before
    record('Same-origin logout rejects cross-site requests and GET without clearing the session')
    expired=browser.new_context()
    expired.add_cookies([{'name':'paylink_session','value':'invalid-token','domain':'localhost','path':'/','httpOnly':True}])
    expired_page=expired.new_page()
    expired_page.goto('http://localhost:3000')
    expect(expired_page.get_by_role('heading',name='Welcome back')).to_be_visible()
    expect(expired_page.locator('.app-shell')).to_have_count(0)
    expired.close()
    record('Invalid cookie reaches real sign-in without exposing a workspace')
    source=db("SELECT a.id,a.balance_cents FROM paylink.bank_accounts a JOIN paylink.account_holders h ON h.account_id=a.id JOIN paylink.users u ON u.id=h.user_id WHERE u.username='sai' AND a.label='Everyday checking'")[0]
    recipient=db("SELECT a.id,a.balance_cents FROM paylink.bank_accounts a JOIN paylink.account_holders h ON h.account_id=a.id JOIN paylink.users u ON u.id=h.user_id WHERE u.username='siddhardth' AND a.label='Everyday checking'")[0]
    timestamp=(datetime.now(timezone.utc)-timedelta(days=2)).replace(hour=7,minute=30,second=0,microsecond=0)
    local_day=timestamp.astimezone(ZoneInfo(browser_zone)).date()
    assert local_day!=timestamp.astimezone(ZoneInfo('America/Chicago')).date()
    report_before=page.request.get('http://localhost:3000/api/insights/report',params={'days':7,'time_zone':browser_zone})
    assert report_before.ok
    sent_before=next(day['sent_cents'] for day in report_before.json()['daily'] if day['day']==local_day.isoformat())
    page.get_by_role('button',name='Send money',exact=True).click()
    dialog=page.get_by_role('dialog')
    dialog.get_by_placeholder('e.g. siddhardth').fill('siddhardth')
    dialog.get_by_role('button',name='Find',exact=True).click()
    recipient_choice=re.compile(r'Siddhardth @siddhardth · Meridian Bank')
    dialog.get_by_role('button',name=recipient_choice).click()
    if dialog.get_by_role('button',name='Save recipient',exact=True).is_visible():
        with page.expect_response(lambda r: r.url.endswith('/api/saved-recipients') and r.request.method=='POST') as saved:
            dialog.get_by_role('button',name='Save recipient',exact=True).click()
        assert saved.value.ok
        data=saved.value.request.post_data_json
        new_saves.append((data['recipient_id'],data['account_id']))
    dialog.get_by_role('button',name='Close dialog').click()
    page.get_by_role('button',name='Send money',exact=True).click()
    dialog=page.get_by_role('dialog')
    expect(dialog.get_by_role('heading',name='Saved recipients')).to_be_visible()
    dialog.get_by_role('button',name=recipient_choice).click()
    expect(dialog.get_by_role('button',name='Remove saved recipient')).to_be_visible()
    record('Saved recipient persists and can start another payment')
    removal_url='**/api/saved-recipients/*/*'
    page.route(removal_url,lambda route:route.fulfill(json={'saved':False}))
    dialog.get_by_role('button',name='Remove saved recipient').click()
    expect(dialog.get_by_role('button',name=recipient_choice)).to_have_count(0)
    expect(dialog.get_by_role('button',name='Save recipient',exact=True)).to_have_count(0)
    expect(dialog.get_by_role('button',name='Continue',exact=True)).to_be_disabled()
    page.unroute(removal_url)
    dialog.get_by_placeholder('e.g. siddhardth').fill('siddhardth')
    dialog.get_by_role('button',name='Find',exact=True).click()
    expect(dialog.get_by_role('button',name='Continue',exact=True)).to_be_disabled()
    dialog.get_by_role('button',name=recipient_choice).click()
    record('Removing the selected saved recipient requires a new selection')
    dialog.get_by_role('button',name='Continue',exact=True).click()
    choose_option(dialog.get_by_role('combobox', name='From account'), str(source[0]))
    dialog.get_by_role('textbox',name='Amount',exact=True).fill('999999')
    dialog.get_by_role('button',name='Review transfer').click()
    expect(dialog.get_by_role('alert')).to_contain_text('does not have enough funds')
    expect(dialog.get_by_role('textbox',name='Amount',exact=True)).to_be_focused()
    expect(dialog.get_by_role('textbox',name='Amount',exact=True)).to_have_attribute('aria-invalid','true')
    record('Insufficient funds blocked with visible feedback')
    for invalid_amount in ('-1', '12.345'):
        dialog.get_by_role('textbox',name='Amount',exact=True).fill(invalid_amount)
        dialog.get_by_role('button',name='Review transfer').click()
        expect(dialog.get_by_role('alert')).to_contain_text('at most two decimal places')
    dialog.get_by_role('textbox',name='Amount',exact=True).fill('.50')
    dialog.get_by_role('button',name='Review transfer').click()
    expect(dialog.locator('.review-amount')).to_have_text('$0.50')
    expect(dialog.get_by_role('heading',name='Review your transfer')).to_be_focused()
    dialog.get_by_role('button',name='Edit details').click()
    record('Amount boundaries, decimal shorthand, edit path and step focus')
    dialog.get_by_role('textbox',name='Amount',exact=True).fill('12.34')
    dialog.get_by_placeholder('e.g. Lunch').fill('Browser validation — lunch split')
    dialog.get_by_role('button',name='Review transfer').click()
    expect(dialog.get_by_role('heading',name='Review your transfer')).to_be_visible()
    page.screenshot(path=str(ARTIFACTS/'04-transfer-review.png'),full_page=False)
    transfer_attempts=[]
    def lose_first_confirmation(route):
        if route.request.method!='POST':
            route.continue_();return
        transfer_attempts.append(route.request.post_data_json)
        response=route.fetch()
        if len(transfer_attempts)==1:
            assert response.ok
            route.abort('failed')  # The transfer committed, but its response was lost.
        else:
            route.fulfill(response=response)
    page.route('**/api/transfers',lose_first_confirmation)
    dialog.get_by_role('button',name='Confirm & send').click()
    expect(dialog.get_by_role('alert')).to_contain_text('couldn’t confirm the result')
    expect(dialog.get_by_role('button',name='Edit details')).to_have_count(0)
    dialog.get_by_role('button',name='Retry confirmation').click()
    expect(dialog.get_by_role('heading',name='Transfer completed')).to_be_visible()
    page.unroute('**/api/transfers',lose_first_confirmation)
    assert len(transfer_attempts)==2 and transfer_attempts[0]==transfer_attempts[1]
    assert db('SELECT count(*) FROM paylink.transfers WHERE idempotency_key=%s',(transfer_attempts[0]['idempotency_key'],))[0][0]==1
    record('Lost response recovers with the same payment key and exactly one debit')
    row=db("SELECT id,amount_cents FROM paylink.transfers WHERE memo='Browser validation — lunch split' ORDER BY created_at DESC LIMIT 1")[0]
    transfer_ids.append(row[0]);assert row[1]==1234
    assert db('SELECT balance_cents FROM paylink.bank_accounts WHERE id=%s',(source[0],))[0][0]==source[1]-1234
    assert db('SELECT balance_cents FROM paylink.bank_accounts WHERE id=%s',(recipient[0],))[0][0]==recipient[1]+1234
    page.screenshot(path=str(ARTIFACTS/'05-transfer-success.png'),full_page=False)
    record('UI transfer committed: source −1234 cents, recipient +1234 cents, one history row')
    db('UPDATE paylink.transfers SET created_at=%s WHERE id=%s',(timestamp,row[0]))
    dialog.get_by_role('button',name='Back to overview').click()
    page.reload();expect(page.get_by_role('heading',name='Hello, Sai.')).to_be_visible()
    page.get_by_role('button',name='Activity',exact=True).click()
    page.get_by_role('textbox',name='Search activity').fill(str(row[0]))
    expect(page.locator('tbody tr')).to_have_count(1)
    page.get_by_role('button',name='Clear activity search').click()
    page.get_by_role('textbox',name='Search activity').fill('Browser validation')
    expect(page.get_by_role('button',name='Siddhardth Browser validation')).to_be_visible()
    local_date_label=f'{local_day:%b} {local_day.day}'
    expect(page.locator('.date-cell')).to_contain_text(local_date_label)
    page.get_by_role('button',name='Siddhardth Browser validation').click()
    expect(page.get_by_role('dialog')).to_contain_text(str(row[0]))
    expect(page.get_by_role('dialog').get_by_text('THE LITTLE DETAILS')).to_have_count(0)
    page.screenshot(path=str(ARTIFACTS/'06-transfer-details.png'),full_page=False)
    receipt=page.get_by_role('dialog',name='Transfer details')
    choose_option(receipt.get_by_role('combobox', name='Spending category'), 'food')
    receipt.get_by_role('button',name='Save category').click()
    expect(receipt.get_by_text('Category saved',exact=True)).to_be_visible()
    assert db('SELECT category_code FROM paylink.transfer_categories WHERE transfer_id=%s',(row[0],))[0][0]=='food'
    page.get_by_role('button',name='Close dialog').click()
    categories=page.locator('details').filter(has=page.get_by_text('Spending by category',exact=True))
    categories.locator(':scope > summary').click()
    expect(categories.locator('dl > div').filter(has_text='Food')).to_contain_text('$12.34')
    record('An outgoing payment is categorized and the spending total updates')
    with page.expect_download() as download:page.get_by_role('link',name='Export CSV').click()
    text=Path(download.value.path()).read_text();assert 'Browser validation' in text
    record('Reload persistence, activity search, details, and real CSV download')
    recipient_context=browser.new_context(viewport={'width':1440,'height':1000},timezone_id=browser_zone)
    recipient_page=recipient_context.new_page()
    recipient_page.goto('http://localhost:3000')
    recipient_page.get_by_label('Username or email').fill('siddhardth')
    recipient_page.get_by_label('Password',exact=True).fill('PaylinkDemo!2026')
    recipient_page.get_by_role('button',name='Sign in',exact=True).click()
    expect(recipient_page.get_by_role('heading',name='Hello, Siddhardth.')).to_be_visible()
    recipient_page.get_by_role('button',name='Activity',exact=True).click()
    recipient_page.get_by_role('textbox',name='Search activity').fill(str(row[0]))
    recipient_page.locator('tbody .transaction-name').first.click()
    receipt=recipient_page.get_by_role('dialog',name='Transfer details')
    expect(receipt.get_by_text('Completed transfer',exact=True)).to_be_visible()
    assert receipt.evaluate("el=>el.matches(':modal')")
    for keypress in ['Tab']*5+['Shift+Tab']*5:
        recipient_page.keyboard.press(keypress)
        assert receipt.evaluate('el=>el.contains(document.activeElement)'),keypress
    recipient_page.keyboard.press('Escape')
    expect(receipt).to_have_count(0)
    db('UPDATE paylink.transfers SET created_at=now() WHERE id=%s',(row[0],))  # returns are only allowed within 5 minutes
    recipient_page.reload()
    recipient_page.get_by_role('button',name='Activity',exact=True).click()
    recipient_page.get_by_role('textbox',name='Search activity').fill(str(row[0]))
    recipient_page.locator('tbody .transaction-name').first.click()
    receipt.get_by_role('button',name='Return this payment').click()
    receipt.get_by_role('button',name='Keep payment').click()
    expect(receipt.get_by_role('textbox',name='Reason')).to_have_count(0)
    receipt.get_by_role('button',name='Return this payment').click()
    receipt.get_by_role('textbox',name='Reason').fill('Sent to the wrong person')
    expect(receipt.get_by_role('button',name='Confirm return')).to_be_enabled()
    recipient_page.screenshot(path=str(ARTIFACTS/'06b-return-payment.png'),full_page=False)
    receipt.get_by_role('button',name='Confirm return').click()
    expect(receipt.get_by_text('Returned transfer',exact=True)).to_be_visible()
    expect(receipt.get_by_text('This payment was returned.')).to_be_visible()
    expect(receipt.get_by_role('button',name='Return this payment')).to_have_count(0)
    returned=db('SELECT id,amount_cents,reversal_reason FROM paylink.transfers WHERE reverses_transfer_id=%s',(row[0],))
    assert len(returned)==1 and returned[0][1:]==(1234,'Sent to the wrong person'),returned
    transfer_ids.insert(0,returned[0][0])
    recipient_page.screenshot(path=str(ARTIFACTS/'06c-returned-receipt.png'),full_page=False)
    recipient_page.keyboard.press('Escape')
    expect(receipt).to_have_count(0)
    record('Recipient returns a received payment once; both receipts link the return')
    db('UPDATE paylink.transfers SET created_at=%s WHERE id=%s',(timestamp,row[0]))

    recipient_page.get_by_role('button',name='Accounts',exact=True).click()
    panel=recipient_page.get_by_role('region',name='Payment requests')
    panel.get_by_text('Request money',exact=True).click()
    panel.get_by_label('Payer username').fill('sai')
    choose_option(panel.get_by_role('combobox', name='Deposit to'), str(recipient[0]))
    panel.get_by_label('Requested amount').fill('4.25')
    memo='Browser payment request '+uuid4().hex[:8]
    panel.get_by_label('Request note').fill(memo)
    with recipient_page.expect_response(lambda r: r.url.endswith('/api/payment-requests') and r.request.method=='POST') as requested:
        panel.get_by_role('button',name='Send request').click()
    assert requested.value.ok
    request_id=requested.value.json()['id']
    request_ids.append(request_id)
    expect(panel.get_by_text(memo,exact=False)).to_contain_text('pending')
    assert db('SELECT paid_transfer_id FROM paylink.payment_requests WHERE id=%s',(request_id,))[0][0] is None
    page.get_by_role('button',name='Accounts',exact=True).click()
    incoming=page.locator('.payment-request-list li').filter(has_text=memo)
    expect(incoming).to_be_visible()
    choose_option(incoming.get_by_role('combobox', name='Pay from'), str(source[0]))
    with page.expect_response(lambda r:r.url.endswith(f'/payment-requests/{request_id}/decision')) as paid:
        incoming.get_by_role('button',name='Pay request').click()
    assert paid.value.ok
    transfer_ids.append(paid.value.json()['paid_transfer_id'])
    expect(incoming.get_by_text(memo,exact=False)).to_contain_text('paid')
    assert db('SELECT status,paid_transfer_id FROM paylink.payment_requests WHERE id=%s',(request_id,))[0]==('paid',UUID(transfer_ids[-1]))
    assert db('SELECT count(*) FROM paylink.account_reconciliation WHERE difference_cents <> 0')[0][0]==0
    page.screenshot(path=str(ARTIFACTS/'payment-request-paid.png'),full_page=False)
    recipient_context.close()
    record('Two sessions request and pay $4.25 with one linked receipt and reconciled balances')
    page.reload()
    expect(page.get_by_role('heading',name='Hello, Sai.')).to_be_visible()
    page.get_by_role('button',name='Activity',exact=True).click()
    page.get_by_role('textbox',name='Search activity').fill('')
    expect(page.locator('tbody tr')).not_to_have_count(0)
    page.screenshot(path=str(ARTIFACTS/'sai-history.png'),full_page=True)
    page.get_by_role('button',name='Insights',exact=True).click()
    expect(page.get_by_role('heading',name='Cash flow over time')).to_be_visible()
    page.get_by_role('button',name='7 days',exact=True).click()
    expect(page.locator('.cashflow-day')).to_have_count(7)
    page.get_by_text('View daily amounts', exact=True).click()
    expect(page.locator('.chart-data tbody tr')).to_have_count(7)
    expect(page.locator('.chart-data').get_by_role('columnheader', name='Received')).to_be_visible()
    sent_label=f'${(sent_before+1234)/100:,.2f}'
    expect(page.locator('.chart-data tr').filter(has=page.get_by_text(local_date_label,exact=True)).locator('td').last).to_have_text(sent_label)
    expect(page.locator('.cashflow-day')).to_have_count(7)
    choose_option(page.get_by_role('combobox', name='Explore a day'), local_day.isoformat())
    expect(page.locator('.cashflow-selection')).to_contain_text(sent_label+' out')
    assert any(float(bar.evaluate('el=>el.style.height.replace("px","")'))>2 for bar in page.locator('.cashflow-out').all())
    record('Activity, Insights chart and daily amounts use the same Honolulu date at a Chicago day boundary')
    page.screenshot(path=str(ARTIFACTS/'sai-insights.png'),full_page=True)
    record('Sai history, CSV export, and seven-day insights render with data')
    page.get_by_role('button',name='30 days').click()
    expect(page.get_by_role('button',name='30 days')).to_have_attribute('aria-pressed','true')
    expect(page.locator('.chart-data tbody tr')).to_have_count(30)
    expect(page.locator('.chart-data tr').filter(has=page.get_by_text(local_date_label,exact=True)).locator('td').last).to_have_text(sent_label)
    page.get_by_role('button',name='7 days').click()
    expect(page.locator('.chart-data tbody tr')).to_have_count(7)
    record('Insights switches ranges and preserves the exact daily amount')

    paybot=page.get_by_role('button',name='PayBot',exact=True)
    paybot.click()
    bot=page.get_by_role('dialog',name='PayBot')
    expect(bot.get_by_label('Your question')).to_be_focused()
    bot.get_by_role('button',name='Show my balances').click()
    expect(bot.locator('.paybot-rows > div').filter(has_text='Total balance').locator('dd')).to_contain_text('$')
    bot.get_by_label('Your question').fill(f'Look up {row[0]}')
    bot.get_by_label('Your question').press('Enter')
    expect(bot.locator('.paybot-rows > div').filter(has_text='Sent').locator('dd')).to_have_text('$12.34')
    bot.get_by_label('Your question').press('Escape')
    expect(bot).not_to_be_visible()
    expect(paybot).to_be_focused()
    record('PayBot answers balances and a transfer lookup; keyboard opens questions and closes the panel')
    paybot.click()
    page.set_viewport_size({'width':390,'height':630})
    bot.get_by_label('Your question').fill('An unsent question')
    clear_chat=bot.get_by_role('button',name='Clear chat')
    clear_chat.press('Enter')
    expect(bot.get_by_role('log')).to_be_empty()
    expect(bot.get_by_label('Your question')).to_have_value('')
    expect(bot.get_by_label('Your question')).to_be_focused()
    expect(bot.get_by_role('button',name='Spending by category')).to_be_visible()
    expect(bot.get_by_role('heading',name='Try a question')).to_be_in_viewport()
    expect(bot.get_by_role('button',name='Show my balances')).to_be_in_viewport()
    expect(clear_chat).to_be_disabled()
    page.set_viewport_size({'width':1440,'height':1100})
    bot.get_by_role('button',name='Close PayBot').click()
    paybot.click()
    expect(bot.get_by_role('log')).to_be_empty()
    bot.get_by_label('Your question').press('Escape')
    record('PayBot clears the conversation and draft, restores suggestions, and opens again empty')

    page.get_by_role('button', name='Balance', exact=True).click()
    expect(page.get_by_role('heading', name='Balances', exact=True)).to_be_visible()
    personal, joint = db("""SELECT
      sum(a.balance_cents) FILTER (WHERE owners.n = 1),
      sum(a.balance_cents) FILTER (WHERE owners.n > 1)
      FROM paylink.bank_accounts a JOIN paylink.account_holders h ON h.account_id = a.id
      JOIN paylink.users u ON u.id = h.user_id
      CROSS JOIN LATERAL (SELECT count(*) AS n FROM paylink.account_holders WHERE account_id = a.id) owners
      WHERE u.username = 'sai'""")[0]
    expect(page.locator('.metric-card').filter(has_text='Personal accounts').locator('strong')).to_have_text(f'${personal / 100:,.2f}')
    expect(page.locator('.metric-card').filter(has_text='Joint accounts').locator('strong')).to_have_text(f'${joint / 100:,.2f}')
    page.get_by_role('button', name='Hide balance', exact=True).click()
    expect(page.locator('.metric-card').filter(has_text='Personal accounts').locator('strong')).to_have_text('••••••')
    expect(page.get_by_role('button').filter(has_text='Everyday checking').locator('.account-balance strong')).to_have_text('••••••')
    page.get_by_role('button', name='Show balance', exact=True).click()
    record('Balances match personal and joint accounts in the database; mask hides totals and rows')
    page.get_by_role('button',name='Overview',exact=True).click()
    page.get_by_role('button',name='Move between accounts').click()
    dialog=page.get_by_role('dialog');choose_option(dialog.get_by_role('combobox', name='From account'), str(source[0]))
    savings=db("SELECT id FROM paylink.bank_accounts WHERE label='Rainy day fund'")[0][0]
    choose_option(dialog.get_by_role('combobox', name='To account'), str(savings))
    dialog.get_by_role('textbox',name='Amount',exact=True).fill('1.00')
    dialog.get_by_placeholder('e.g. Lunch').fill('Browser validation — internal')
    dialog.get_by_role('button',name='Review transfer').click();dialog.get_by_role('button',name='Confirm & send').click()
    expect(dialog.get_by_role('heading',name='Transfer completed')).to_be_visible()
    transfer_ids.append(db("SELECT id FROM paylink.transfers WHERE memo='Browser validation — internal' ORDER BY created_at DESC LIMIT 1")[0][0])
    dialog.get_by_role('button',name='Back to overview').click()
    record('Own-account transfer through UI')
    page.get_by_role('button',name='Link a bank account').click()
    dialog=page.get_by_role('dialog');choose_option(dialog.get_by_role('combobox', name='Bank', exact=True), label='Meridian Bank')
    dialog.get_by_label('Give it a name').fill('Browser validation account')
    dialog.get_by_role('button',name='Create simulated account').click()
    expect(page.get_by_role('button').filter(has_text='Browser validation account')).to_be_visible()
    account=db("SELECT id,balance_cents FROM paylink.bank_accounts WHERE label='Browser validation account'")[0]
    created.append(account[0]);assert account[1]==20000
    record('Simulated account creation persisted with exactly $200 funding')
    page.get_by_role('button',name='Accounts',exact=True).click()
    page.get_by_role('button',name='Add joint owner',exact=True).click()
    dialog=page.get_by_role('dialog')
    choose_option(dialog.get_by_role('combobox', name='Account to share'), str(account[0]))
    dialog.get_by_label("New owner's username").fill('siddhardth')
    dialog.get_by_role('button',name='Send invitation').click()
    expect(page.get_by_role('dialog')).not_to_be_visible()
    assert db('SELECT count(*) FROM paylink.account_holders WHERE account_id=%s',(account[0],))[0][0]==1
    record('Joint invitation sent; no ownership granted before acceptance')
    page.get_by_role('button',name='Sign out').click()
    expect(page.get_by_role('heading',name='Welcome back')).to_be_visible()
    page.get_by_label('Username or email').fill('siddhardth')
    page.get_by_label('Password',exact=True).fill('PaylinkDemo!2026')
    page.get_by_role('button',name='Sign in',exact=True).click()
    expect(page.get_by_role('heading',name='Hello, Siddhardth.')).to_be_visible()
    page.get_by_role('button',name='Accounts',exact=True).click()
    invitation=page.locator('.invitation-card').filter(has_text='Browser validation account')
    invitation.get_by_role('button',name='Accept invitation').click()
    expect(invitation).not_to_be_visible()
    assert db('SELECT count(*) FROM paylink.account_holders WHERE account_id=%s',(account[0],))[0][0]==2
    record('Invited user accepts through UI; one account and two ownership rows')
    page.get_by_role('button',name='Activity',exact=True).click()
    page.get_by_role('textbox',name='Search activity').fill('Browser validation')
    expect(page.get_by_role('button',name='Sai Kadamati Browser validation')).to_be_visible()
    page.screenshot(path=str(ARTIFACTS/'07-recipient-receipt.png'),full_page=True)
    record('Second signed-in user sees received transfer and shared account')
    page.get_by_role('button',name='Overview',exact=True).click()
    expect(page.get_by_role('button').filter(has_text='Browser validation account')).to_be_visible()
    page.get_by_role('button',name='Move between accounts').click()
    dialog=page.get_by_role('dialog')
    choose_option(dialog.get_by_role('combobox', name='From account'), str(account[0]))
    expect(dialog.locator('.transfer-account-detail')).to_contain_text('Joint')
    expect(dialog.locator('.shared-account-note')).to_contain_text('all owners')
    choose_option(dialog.get_by_role('combobox', name='To account'), str(recipient[0]))
    expect(dialog.locator('.transfer-destination-detail')).to_contain_text('Personal')
    dialog.get_by_role('textbox',name='Amount',exact=True).fill('0.50')
    dialog.get_by_placeholder('e.g. Lunch').fill('Browser validation — joint spend')
    dialog.get_by_role('button',name='Review transfer').click()
    expect(dialog.locator('.receipt-list')).to_contain_text('Joint')
    expect(dialog.locator('.receipt-list')).to_contain_text('Personal')
    dialog.get_by_role('button',name='Confirm & send').click()
    expect(dialog.get_by_role('heading',name='Transfer completed')).to_be_visible()
    transfer_ids.append(db("SELECT id FROM paylink.transfers WHERE memo='Browser validation — joint spend' ORDER BY created_at DESC LIMIT 1")[0][0])
    assert db('SELECT balance_cents FROM paylink.bank_accounts WHERE id=%s',(account[0],))[0][0]==19950
    dialog.get_by_role('button',name='Back to overview').click()
    record('New joint owner can spend the shared balance through UI')
    page.get_by_role('button',name='Accounts',exact=True).click()
    page.get_by_role('button').filter(has_text='Everyday checking').first.click()
    dialog=page.get_by_role('dialog')
    expect(dialog.get_by_role('button',name='Leave account')).to_have_count(0)
    dialog.get_by_role('button',name='Close').click()
    page.get_by_role('button').filter(has_text='Browser validation account').click()
    dialog=page.get_by_role('dialog')
    dialog.get_by_role('button',name='Leave account').click()
    dialog.get_by_role('button',name='Confirm leave').click()
    expect(page.get_by_role('dialog')).not_to_be_visible()
    expect(page.get_by_role('button').filter(has_text='Browser validation account')).to_have_count(0)
    assert db('SELECT count(*) FROM paylink.account_holders WHERE account_id=%s',(account[0],))[0][0]==1
    record('Joint owner can leave shared account through UI while personal accounts hide Leave account')
    page.get_by_role('button',name='Insights',exact=True).click()
    expect(page.get_by_role('heading',name='Cash flow over time')).to_be_visible()
    record('SQL-driven insights render after transfers')
    page.set_viewport_size({'width':390,'height':844})
    page.get_by_role('button',name='Toggle navigation').click()
    page.get_by_role('button',name='Overview',exact=True).click()
    expect(page.get_by_role('heading',name='Hello, Siddhardth.')).to_be_visible()
    if page.get_by_role('button',name='Dismiss notification').is_visible():page.get_by_role('button',name='Dismiss notification').click()
    page.screenshot(path=str(ARTIFACTS/'08-mobile.png'),full_page=True)
    assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
    record('390px mobile layout, navigation, and no page overflow')
    page.get_by_role('button',name='Toggle navigation').click();page.get_by_role('button',name='Sign out').click()
    expect(page.get_by_role('heading',name='Welcome back')).to_be_visible()
    page.get_by_role('button',name='Create account',exact=True).click()
    suffix=uuid4().hex[:8];username='browser_'+suffix;registered.append(username)
    page.get_by_label('Full name',exact=True).fill('Browser Test')
    page.get_by_label('Username',exact=True).fill(username)
    page.get_by_label('Email address').fill(username+'@paylink.test')
    page.get_by_label('Password',exact=True).fill('Test-only!2026')
    page.get_by_role('button',name='Create account',exact=True).click()
    expect(page.get_by_role('heading',name='Hello, Browser.')).to_be_visible()
    expect(page.get_by_role('button').filter(has_text='Everyday checking')).to_be_visible()
    starter=db('''SELECT a.id,a.balance_cents,a.opening_balance_cents FROM paylink.bank_accounts a
        JOIN paylink.account_holders h ON h.account_id=a.id JOIN paylink.users u ON u.id=h.user_id WHERE u.username=%s''',(username,))
    assert len(starter)==1 and starter[0][1:]==(20000,20000)
    expect(page.locator('.balance-caption')).to_have_text('Across 1 personal account')
    page.screenshot(path=str(ARTIFACTS/'09-new-account.png'),full_page=True)
    record('Registration automatically creates exactly one $200 checking account')
    page.get_by_role('button',name='Link a bank account').click()
    dialog=page.get_by_role('dialog')
    choose_option(dialog.get_by_role('combobox',name='Bank',exact=True),label='Meridian Bank')
    dialog.get_by_label('Give it a name').fill('Second personal account')
    dialog.get_by_role('button',name='Create simulated account').click()
    expect(page.locator('.balance-caption')).to_have_text('Across 2 personal accounts')
    record('Overview balance caption counts personal-only accounts and updates after linking')
    assert not errors,errors
    record('No browser JavaScript errors')
    completed=True
    browser.close()
finally:
 with psycopg.connect(C['ADMIN_DATABASE_URL']) as c:
    c.execute('DELETE FROM paylink.payment_requests WHERE id=ANY(%s::uuid[])',(request_ids,))
    for user_id,account_id in new_saves:
        c.execute("DELETE FROM paylink.saved_recipients WHERE user_id=(SELECT id FROM paylink.users WHERE username='sai') AND recipient_id=%s AND account_id=%s",(user_id,account_id))
    for username in registered:
        starter_ids=[r[0] for r in c.execute('''SELECT a.id FROM paylink.bank_accounts a JOIN paylink.account_holders h ON h.account_id=a.id
            JOIN paylink.users u ON u.id=h.user_id WHERE u.username=%s''',(username,))]
        for starter_id in starter_ids:
            c.execute('DELETE FROM paylink.account_holders WHERE account_id=%s',(starter_id,))
            c.execute('DELETE FROM paylink.bank_accounts WHERE id=%s',(starter_id,))
        c.execute('DELETE FROM paylink.users WHERE username=%s',(username,))
    for id in transfer_ids:
        c.execute('DELETE FROM paylink.transfer_categories WHERE transfer_id=%s',(id,))
        c.execute('DELETE FROM paylink.transfer_postings WHERE transfer_id=%s',(id,))
        r=c.execute('DELETE FROM paylink.transfers WHERE id=%s RETURNING source_account_id,destination_account_id,amount_cents',(id,)).fetchone()
        if r:
            c.execute('UPDATE paylink.bank_accounts SET balance_cents=balance_cents+%s WHERE id=%s',(r[2],r[0]))
            c.execute('UPDATE paylink.bank_accounts SET balance_cents=balance_cents-%s WHERE id=%s',(r[2],r[1]))
    for id in created:
        c.execute('DELETE FROM paylink.account_invitations WHERE account_id=%s',(id,))
        c.execute('DELETE FROM paylink.account_holders WHERE account_id=%s',(id,));c.execute('DELETE FROM paylink.bank_accounts WHERE id=%s',(id,))
 (ARTIFACTS/'browser-results.json').write_text(json.dumps({'completed':completed,'passed':steps,'javascript_errors':errors,'database':'local PostgreSQL 16, not hosted Supabase','platform':platform.platform(),'timestamp_utc':datetime.now(timezone.utc).isoformat(),'test_data_cleaned':True},indent=2))
