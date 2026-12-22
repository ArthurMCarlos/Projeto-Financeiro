import copy
import os
from contextlib import nullcontext
from datetime import datetime, timedelta
from unittest import TestCase, skipUnless
from unittest.mock import patch

from bson import ObjectId
import hybrid as h
from test_cards import FakeCards


class Feed(FakeCards):
    pending = {}

    def accounts(self):
        return {'checking': dict(name='Conta', type='corrente', balance=350)}

    def transactions(self, remote, today):
        return [dict(key='pay', day=str(today), name='Pagamento de fatura',
                     value=-300, own=False)]


class HybridTests(TestCase):
    def setUp(self):
        self.uid = 'owner'
        self.day = datetime.now(h.TZ).date().isoformat()
        self.state = {k: [] for k in h.TABLES}
        self.state['categories'] = [dict(_id='c', name='Mercado')]
        self.state['accounts'] = [
            dict(_id='b', bank_key=h.bank.digest('live','checking'), bank_active=True,
                 bank_mode='live', name='Conta', balance=650, type='corrente'),
            dict(_id='n', name='Nubank', type='cartao', balance=800, credit_limit=1200,
                 card_preview_key=h.bank.digest('live','remote-nubank')),
            dict(_id='i', name='Reserva', type='investimento', balance=5000)]
        self.state['transactions'] = [dict(_id='manual', expense=120.55, reason='Loja',
            date=self.day, month=self.day[:7], account_id='n', category_id='c')]
        self.env = patch.dict(os.environ, PLUGGY_OWNER_ID=self.uid,
                              PLUGGY_HOLDER_SIGNATURE=h.bank.digest('demo'), FLUXY_HYBRID_APPLY='0')
        self.env.start()
        self.addCleanup(self.env.stop)

    def preview(self):
        return h.preview(self.uid, self.state, Feed())

    def test_preview_and_repeat(self):
        before = copy.deepcopy(self.state)
        plan, data, actions = self.preview()
        self.assertEqual(before, self.state)
        self.assertEqual(plan['revision'], self.preview()[0]['revision'])
        self.assertFalse(plan['enabled'])
        self.assertFalse(plan['issues'])
        self.assertEqual(plan['summary']['imported'], 1)
        self.assertEqual(data['accounts'][0]['balance'], 350)
        self.assertEqual(data['accounts'][2]['balance'], 5000)
        purchase = next(r for r in plan['rows'] if r.get('purchase') and r['value']==120.55)
        self.assertIn('manual',purchase['choices'])
        self.assertTrue(all(not r['choices'] for r in plan['rows'] if r['kind'] in ('Pendentes','Créditos')))
        with self.assertRaises(h.BankError):
            h.decide(self.uid, plan, data, actions, {purchase['key']:dict(choice='keep',category='bad')})
        h.decide(self.uid, plan, data, actions, {purchase['key']:dict(choice='keep',category='c')})
        self.assertEqual(data['accounts'][1]['balance'], 800)
        self.state = data
        again, after, _ = self.preview()
        self.assertEqual(again['summary']['imported'], 0)
        self.assertFalse(any(r['key']==purchase['key'] for r in again['rows']))
        self.assertEqual(sum('card_ref' in t for t in after['transactions']),1)

    def test_duplicate_and_bill(self):
        plan,data,actions=self.preview()
        card = next(r for r in plan['rows'] if r['value']==120.55)
        bill = next(r for r in plan['rows'] if r['kind']=='Faturas')
        h.decide(self.uid,plan,data,actions,{card['key']:dict(choice='manual'), bill['key']:dict(choice='bill')})
        self.assertEqual(data['card_reviews'][0]['match'],'manual')
        self.assertEqual(len(data['transactions']),2)
        visible,_=h.bank.expense_view(data['transactions'],data['accounts'],data['categories'])
        self.assertEqual([s['_id'] for s in visible],['manual'])
        self.assertEqual(data['accounts'][0]['balance'],350)

    def test_pair_held_debit(self):
        class Pix(Feed):
            def accounts(self):
                return {**super().accounts(),'other':dict(name='Destino',balance=100,type='corrente')}
            def transactions(self, remote, today):
                debit = remote == 'checking'
                return [dict(key=remote, day=str(today), name='Pix enviado Demo' if debit else 'Pix recebido',
                             value=-120.55 if debit else 120.55, own=False)]
        self.state['transactions'][0]['account_id']='b'
        self.state['accounts'].append(dict(_id='d', bank_key=h.bank.digest('live','other'),bank_active=True,
                   bank_mode='live',name='Destino',balance=0,type='corrente'))
        p,d,a=h.preview(self.uid,self.state,Pix())
        pair=next(r for r in p['rows'] if r['kind']=='Transferências')
        h.decide(self.uid,p,d,a,{pair['key']:dict(choice=next(iter(pair['choices'])))})
        e,i,t,_=h.bank.transfer_view(self.uid,d['transactions'],d['incomes'],d['accounts'])
        self.assertEqual((len(e),len(i),len(t)),(1,0,1))
        self.assertEqual(t[0]['amount'],120.55)

    def test_limit_and_protected_history(self):
        old = (datetime.now(h.TZ).date()-timedelta(days=90)).isoformat()
        self.state['transactions'].append(dict(_id='old',account_id='b',expense=5,
            reason='antigo',date=old,month=old[:7]))
        with patch.object(h,'read_item',return_value=[dict(key=h.bank.digest('live','remote-nubank'),
                bank='Nubank', rows=[], limit=3000, available=2123.11)]):
            plan,data,actions=self.preview()
        limit=next(r for r in plan['rows'] if r['kind']=='Limites')
        h.decide(self.uid,plan,data,actions,{limit['key']:dict(choice='use')})
        self.assertEqual(data['accounts'][1]['balance'],2123.11)
        self.assertEqual(data['accounts'][1]['credit_limit'],3000)
        self.assertEqual(data['transactions'][1],self.state['transactions'][1])
        self.assertNotIn(old,str(plan['rows']))

    @skipUnless(os.getenv('FLUXY_TEST_MOCK')=='1','Requires mongomock')
    def test_route_permissions_and_stale_plan(self):
        from test_finance import app
        client=app.app.test_client()
        user=dict(name='Teste', email='hybrid@example.org', password='DemoOnly123!')
        client.post('/api/auth/register',json=user)
        login=client.post('/api/auth/login',json=user).json
        uid=login['user']['id']
        client.environ_base['HTTP_AUTHORIZATION']='Bearer '+login['token']
        db=app.db_manager.db
        db.accounts.insert_one(dict(self.state['accounts'][0], _id=ObjectId(),user_id=uid))
        def post(**kwargs):
            return client.post('/api/bank/hybrid',json=kwargs)
        with patch.dict(os.environ,PLUGGY_MODE='live',MONGODB_URI='mock',SECRET_KEY='test'), patch.object(h,'Passport',Feed):
            self.assertEqual(post(action='preview').status_code,403)
            with patch.dict(os.environ,PLUGGY_OWNER_ID=uid):
                original=h.snapshot(db,uid)
                plan=post(action='preview').json
                self.assertFalse(plan['enabled'])
                result=post(action='simulate',revision=plan['revision'],decisions={})
                self.assertEqual(result.json['projected'],plan['projected'])
                self.assertEqual(post(action='simulate',revision=plan['revision'],
                                      decisions={'forged':{'choice':'keep'}}).status_code,409)
                self.assertEqual(post(action='apply',confirm=True).status_code,403)
                with patch.dict(os.environ,FLUXY_HYBRID_APPLY='1'):
                    self.assertEqual(post(action='apply').status_code,403)
                    self.assertEqual(post(action='apply',confirm=True,revision=plan['revision'],decisions={}).status_code,403)
                    with patch.object(h,'enabled',return_value=True):
                        self.assertEqual(post(action='apply',confirm=True,revision='invalid').status_code,409)
                self.assertEqual(original,h.snapshot(db,uid))

    @skipUnless(os.getenv('FLUXY_TEST_MOCK')=='1','Requires mongomock')
    def test_staged_writes_and_concurrency(self):
        import mongomock
        db=mongomock.MongoClient().offline
        for name,docs in self.state.items():
            for doc in docs:
                db[name].insert_one(dict(doc,user_id=self.uid))
        original=h.snapshot(db,self.uid)
        plan,after,actions=h.preview(self.uid,original,Feed())
        purchase=next(r for r in plan['rows'] if r['value']==120.55)
        h.decide(self.uid,plan,after,actions,{purchase['key']:dict(choice='keep',category='c')})
        # mongomock lacks sessions. Exercise the actual diff, not MongoDB rollback.
        real_snapshot=h.snapshot
        class Session:
            def start_transaction(self):
                return nullcontext()
        def read(db,uid,session):
            return real_snapshot(db,uid)
        class Client:
            def start_session(self):
                return nullcontext(Session())
        class Adapter:
            client=Client()
            def __getitem__(self,name):
                class Collection:
                    def insert_one(self,doc,session):
                        db[name].insert_one(doc)
                    def update_one(self,query,fields,session):
                        db[name].update_one(query,fields)
                return Collection()
        with patch.object(h,'snapshot',side_effect=lambda _,uid,session:read(db,uid,session)):
            h.persist(Adapter(),self.uid,original,after,plan)
            with self.assertRaises(h.BankError):
                h.persist(Adapter(),self.uid,original,after,plan)
        self.assertEqual(db.transactions.count_documents({'card_ref':purchase['key']}),1)
        self.assertEqual(db.accounts.find_one({'_id':'i'})['balance'],5000)
        self.assertEqual(db.accounts.find_one({'_id':'b'})['balance'],350)
