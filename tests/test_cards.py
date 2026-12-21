import os
import unittest
from datetime import datetime
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import card_review as cr


class FakeCards:
    items = ['nubank','picpay','itau','mercado_pago']

    def request(self, url):
        query = parse_qs(urlsplit(url).query)
        if url.startswith('/accounts?'):
            item = query['itemId'][0]
            return dict(results=[dict(name=item, type='BANK'),dict(id='remote-'+item,
                type='CREDIT',subtype='CREDIT_CARD',currencyCode='BRL',number='hidden-number')])
        assert url.startswith('/v2/transactions?')
        remote = query['accountId'][0]
        row = dict(accountId=remote,id='one',date=query['dateTo'][0],amount=120.55,
                   type='DEBIT',description='Mercado Central',status='POSTED')
        if remote == 'remote-nubank':
            return dict(results=[row, row, dict(row,id='two',amount=-300,type='CREDIT',
                description='Pagamento de fatura'), dict(row,id='three',status='PENDING',
                amount=89.90,description='Livraria Horizonte',creditCardMetadata=dict(totalInstallments=6,installmentNumber=2))])
        if remote == 'remote-mercado_pago':
            return dict(results=[dict(row,id='four',amount=35,description='Cafeteria')])
        return dict(results=[])


class ReviewTests(unittest.TestCase):
    def test_payment_hint_is_not_purchase_duplicate(self):
        rows = [dict(card='key',day='2026-12-04',title='PGTO',amount=20,credit=True)]
        cr.compare(rows,{},[dict(date='2026-12-05',expense=20,reason='Fatura')],{}, {})
        self.assertTrue(rows[0]['payment'])
        self.assertEqual(len(rows[0]['bills']),1)
        self.assertEqual(rows[0]['matches'],[])

    def test_candidates(self):
        rows = [dict(card='key',day='2026-12-04',title='Loja',amount=10,credit=False)]
        expenses = [dict(_id=str(i),date='2026-12-0'+str(i),account_id='a',expense=10,reason='Loja')
                    for i in (4,6,8)]
        cr.compare(rows,{},expenses,{},dict(key='a'))
        self.assertEqual([x['id'] for x in rows[0]['matches']], ['4','6'])
        self.assertTrue(rows[0]['matches'][0]['exact'])

    def test_pagination(self):
        today = datetime.now(cr.TZ).date()
        client = FakeCards()
        original = client.request
        def pages(url):
            if url.endswith('?cursor=2'):
                return dict(results=[])
            result = original(url)
            result['next'] = '?cursor=2'
            return result
        client.request = pages
        card = cr.read_item(client,'nubank',today,today)[0]
        self.assertEqual(len(card['rows']),3)
        self.assertTrue(card['rows'][2]['pending'])
        self.assertEqual(card['rows'][2]['total'],6)
        self.assertTrue(card['rows'][1]['credit'])

    @unittest.skipUnless(os.getenv('FLUXY_TEST_MOCK')=='1','Run with mongomock')
    def test_review_only(self):
        from test_finance import app
        client, uid = fixture(app)
        db = app.db_manager.db
        def snapshot():
            return [list(db[name].find()) for name in ('transactions','accounts','incomes','transfers')]
        before = snapshot()
        def post(**data):
            return client.post('/api/bank/cards',json=data)
        with patch.dict(os.environ,PLUGGY_MODE='live',PLUGGY_OWNER_ID=uid,MONGODB_URI='mock',SECRET_KEY='test'), patch.object(cr,'Passport',FakeCards):
            result = post(action='review')
            self.assertEqual(result.status_code,200)
            self.assertNotIn(b'hidden-number',result.data)
            self.assertNotIn(b'remote-',result.data)
            self.assertEqual(len(result.json['cards']),4)
            row = next(r for r in result.json['rows'] if r['matches'])
            args = dict(action='save',token=row['token'],version=0,decision='duplicate')
            self.assertEqual(post(**args,match='invalid').status_code,409)
            args['match'] = row['matches'][0]['id']
            self.assertEqual(post(**args).status_code,200)
            self.assertEqual(post(**args).status_code,409)
            reviewed = post(action='review').json['rows']
            self.assertEqual(next(r for r in reviewed if r['matches'])['decision'],'duplicate')
            self.assertEqual(post(action='save',token=row['token'],version=1,decision='').status_code,200)
            self.assertEqual(post(action='save',token=row['token'],version=2,decision='keep',category='invalid').status_code,409)
            self.assertEqual(post(action='import').status_code,400)
            with patch.dict(os.environ, PLUGGY_OWNER_ID='different'):
                self.assertEqual(post(action='review').status_code,403)
            self.assertEqual(snapshot(),before)


def fixture(app):
    client = app.app.test_client()
    creds = dict(name='Demo',email='cards@example.com',password='DemoOnly123!')
    client.post('/api/auth/register',json=creds)
    login = client.post('/api/auth/login',json=creds).json
    client.environ_base['HTTP_AUTHORIZATION'] = 'Bearer '+login['token']
    uid = login['user']['id']
    db = app.db_manager.db
    card = db.accounts.insert_one(dict(name='Cartão Nubank',type='cartao',user_id=uid,balance=1000,
        credit_limit=2000,closing_day=5,card_preview_key=cr.digest('live','remote-nubank'))).inserted_id
    day = datetime.now(cr.TZ).date().isoformat()
    db.transactions.insert_one(dict(user_id=uid,account_id=str(card),expense=120.55,reason='Mercado Central',
        category_id=str(db.categories.find_one({'user_id':uid})['_id']),day=day,date=day,month=day[:7]))
    return client, uid
