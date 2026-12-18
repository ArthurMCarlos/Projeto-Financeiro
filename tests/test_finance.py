"""Run with python -B -m unittest discover -s tests. No live database required."""
import os
import unittest
from unittest.mock import patch
from datetime import datetime, date
from pymongo.errors import ConnectionFailure

with patch.dict(os.environ, MONGODB_URI='', RENDER='', FLASK_ENV='testing'):
    if os.getenv('FLUXY_TEST_MOCK') == '1':
        import mongomock
        os.environ['MONGODB_URI'] = 'mongodb://localhost'
        with patch('pymongo.MongoClient', mongomock.MongoClient):
            import app
    else:
        import app

app._scheduler.shutdown()
app.app.testing = True
app.limiter.enabled = False


class FinanceTests(unittest.TestCase):
    def setUp(self):
        self.client = app.app.test_client()
        creds = dict(name='Test', email=self._testMethodName + '@example.com', password='OnlyTest123!')
        reg = self.client.post('/api/auth/register', json=creds)
        assert reg.status_code == 201, reg.json
        login = self.client.post('/api/auth/login', json=creds)
        self.client.environ_base['HTTP_AUTHORIZATION'] = 'Bearer ' + login.json['token']
        self.uid = login.json['user']['id']

    def api(self, method, path, **body):
        response = self.client.open('/api/' + path, method=method, json=body)
        self.assertIn(response.status_code, (200, 201), response.json)
        return response.json

    def balance(self, key):
        return next(a['balance'] for a in self.api('GET','accounts')['accounts'] if a['_id'] == key)

    def account(self, amount):
        return self.api('POST','accounts',name='Banco',type='corrente',balance=amount)['id']

    def spend(self, key, amount):
        category = self.api('GET','categories')['categories'][0]
        return self.api('POST','transactions', account_id=key, month='2026-12',
                        category_id=category['_id'], reason='Mercado', expense=amount)

    def test_opening_and_transfers(self):
        a, b = self.account(950), self.account(20)
        self.api('POST','incomes', account_id=a, source='Teste', amount=50, month='2026-12')
        self.spend(a, 25)
        tr = self.api('POST','transfers', from_account_id=a, to_account_id=b, amount=100)
        for _ in range(2):
            self.api('POST','accounts/recalculate')
            self.assertEqual((self.balance(a), self.balance(b)), (875,120))
        self.api('DELETE','transfers/'+tr['transfer_id'])
        self.assertEqual((self.balance(a),self.balance(b)), (975,20))
        self.api('PUT','accounts/'+a, balance=444)
        self.api('POST','accounts/recalculate')
        self.assertEqual(self.balance(a),444)

    def test_legacy(self):
        key = self.account(950)
        self.spend(key, 20)
        if app.db_manager.db is None:
            app.find_account(self.uid,key).pop('initial_balance')
        else:
            app.accounts_collection.update_one({'_id':app.safe_object_id(key)}, {'$unset':{'initial_balance':''}})
        self.api('POST','accounts/recalculate')
        self.assertEqual(self.balance(key),930)
        self.assertEqual(app.find_account(self.uid,key)['initial_balance'],950)

    def test_credit(self):
        k = self.api('POST','accounts',name='Card', type='cartao',credit_limit=3000,closing_day=15)['id']
        self.spend(k, 350)
        self.api('PUT','accounts/'+k, name='Renamed', balance=3000, credit_limit=3000)
        self.assertEqual(self.balance(k),2650)
        self.api('PUT','accounts/'+k, credit_limit=4000)
        self.api('POST','accounts/recalculate')
        self.assertEqual(self.balance(k),3650)

    def test_icons(self):
        k = self.api('POST','categories',name='Teste',icon='car')['id']
        for icon in ('car','food','auto'):
            items = self.api('GET','categories')['categories']
            if icon != 'car':
                self.api('PUT','categories/'+k, icon=icon)
                items = self.api('GET','categories')['categories']
            self.assertEqual(next(c['icon'] for c in items if c['_id']==k),icon)
        self.assertEqual(self.client.put('/api/categories/'+k,json={'icon':'bad'}).status_code,400)

    def test_date(self):
        self.assertEqual(app.business_date(datetime(2027,1,1,1)),date(2026,12,31))

    def test_recovery(self):
        with patch.object(app.db_manager,'db',object()), patch.object(app.db_manager,'client') as client:
            client.admin.command.side_effect = [ConnectionFailure(),{'ok':1}]
            self.assertEqual(self.client.get('/health').status_code,503)
            self.assertEqual(self.client.get('/health').json['database'],'connected')
            client.close.assert_not_called()

    def test_short_month(self):
        from datetime import timezone

        class February(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 2, 28, 15, tzinfo=timezone.utc).astimezone(tz)

        k = self.api('POST','accounts',name='Fechamento',type='cartao',
                     credit_limit=500,closing_day=31)['id']
        self.spend(k, 100)
        with patch.object(app, 'datetime', February):
            app.check_and_reset_credit_cards(self.uid)
            self.assertEqual(self.balance(k),500)
            self.spend(k, 15)
            app.check_and_reset_credit_cards(self.uid)
            self.assertEqual(self.balance(k),485)

    def test_connection_retry(self):
        from unittest.mock import Mock
        with app.app.test_request_context('/',method='GET'):
            read = Mock(side_effect=[ConnectionFailure(), 'ok'])
            self.assertEqual(app.with_connection_retry(delay=0)(read)(), 'ok')
            self.assertEqual(read.call_count,2)
        with app.app.test_request_context('/',method='POST'):
            write = Mock(side_effect=ConnectionFailure())
            with self.assertRaises(ConnectionFailure):
                app.with_connection_retry(delay=0)(write)()
            write.assert_called_once()

    def test_edit_entries_and_move(self):
        a, b = self.account(100), self.account(100)
        self.spend(a,20)
        expense = next(r for r in self.api('GET','transactions')['transactions'] if r['account_id']==a)
        url = 'transactions/' + expense['_id']
        self.api('PUT',url,expense=45)
        self.assertEqual(self.balance(a),55)
        self.api('PUT',url,account_id=b,expense=25)
        self.assertEqual((self.balance(a),self.balance(b)),(100,75))
        self.api('DELETE',url)
        self.api('POST','incomes',account_id=b,source='Teste',month='2026-12',amount=30)
        inc = next(r for r in self.api('GET','incomes')['incomes'] if r['account_id']==b)
        url = 'incomes/'+inc['_id']
        self.api('PUT',url,amount=60)
        self.assertEqual(self.balance(b),160)
        self.api('PUT',url,amount=40,account_id=a)
        self.assertEqual((self.balance(a),self.balance(b)),(140,100))
        self.api('DELETE',url)
        self.assertEqual(self.balance(a),100)

    def test_closed_card(self):
        k = self.api('POST','accounts',name='Card',type='cartao',credit_limit=100,closing_day=12)['id']
        self.spend(k,30)
        old = next(r for r in self.api('GET','transactions')['transactions'] if r['account_id']==k)
        self.api('POST','accounts/'+k+'/reset')
        self.spend(k,15)
        self.api('PUT','transactions/'+old['_id'],expense=40)
        self.assertEqual(self.balance(k),85)
        self.api('DELETE','transactions/'+old['_id'])
        self.assertEqual(self.balance(k),85)
        new = next(r for r in self.api('GET','transactions')['transactions'] if r['account_id']==k)
        self.api('DELETE','transactions/'+new['_id'])
        self.assertEqual(self.balance(k),100)

    def test_linked_accounts(self):
        a,b = self.account(100),self.account(0)
        tr = self.api('POST','transfers',from_account_id=a,to_account_id=b,amount=40)
        for k in (a,b):
            self.assertEqual(self.client.delete('/api/accounts/'+k).status_code,409)
        self.api('DELETE','transfers/'+tr['transfer_id'])
        self.api('DELETE','accounts/'+b)
        self.spend(a,10)
        self.assertEqual(self.client.delete('/api/accounts/'+a).status_code,409)
        c=self.account(0)
        self.api('POST','incomes',account_id=c,source='Teste',month='2026-12',amount=10)
        self.assertEqual(self.client.delete('/api/accounts/'+c).status_code,409)

    def test_goals(self):
        month=datetime.now(app.BUSINESS_TZ).strftime('%Y-%m')
        a=self.account(50)
        cat=self.api('POST','categories',name='Meta despesas')['id']
        def goals():
            return {g['_id']:g for g in self.api('GET','goals')['goals']}
        args=dict(name='Viagem',target_amount=800,deadline='2030-01-01',description='Teste')
        manual=self.api('POST','goals',**args,current_amount=123)['id']
        k=self.api('POST','goals',**args,goal_type='income',automatic=True)['id']
        before=goals()[k]['current_amount']
        self.api('POST','incomes',account_id=a,source='Renda',month=month,amount=90)
        self.api('POST','transactions',account_id=a,category_id=cat,month=month,reason='Hotel',expense=30,income=5)
        self.assertEqual(goals()[k]['current_amount'],before+95)
        self.assertEqual(goals()[k]['description'],'Teste')
        self.api('PUT','goals/'+k,goal_type='expense_limit',category_id=cat,description='Nova')
        g=goals()[k]
        self.assertEqual((g['current_amount'],g['category_id'],g['description']),(30,cat,'Nova'))
        self.api('PUT','goals/'+k,goal_type='savings',category_id=None)
        savings=goals()[k]['current_amount']
        self.api('POST','transactions',account_id=a,category_id=cat,month=month,reason='Hotel',expense=10)
        self.assertEqual(goals()[k]['current_amount'],savings-10)
        self.api('PUT','goals/'+k,status='concluida')
        self.api('POST','incomes',account_id=a,month=month,amount=50,source='Extra')
        self.assertEqual(goals()[k]['current_amount'],savings-10)
        self.assertEqual(goals()[manual]['current_amount'],123)

    def test_exports(self):
        import io
        import pandas as pd
        a=self.account(100)
        self.spend(a,15)
        self.api('POST','incomes',source='Receita única',month='2026-12',amount=80,account_id=a)
        self.api('POST','incomes',source='Receita única',month='2026-12',amount=80,account_id=a)
        files=[]
        for mode,ext,reader in [('csv','csv',pd.read_csv),('excel','xlsx',pd.read_excel)]:
            response=self.client.get('/api/export/'+mode)
            self.assertEqual(response.status_code,200)
            df=reader(io.BytesIO(response.data))
            inc=df[df.Motivo=='Receita única']
            self.assertEqual(inc['Valor Recebido (R$)'].tolist(),[80,80])
            self.assertIn('Mercado',df.Motivo.tolist())
            files.append((ext,response.data))
        b=self.account(0)
        for ext,data in files:
            response=self.client.post('/api/import',data={'account_id':b,'file':(io.BytesIO(data),'teste.'+ext)})
            self.assertEqual(response.status_code,200,response.json)
            self.assertEqual(response.json['errors'],0)
        imported=[r for r in self.api('GET','incomes')['incomes'] if r['account_id']==b]
        self.assertEqual([r['source'] for r in imported],['Receita única','Receita única'])
        self.assertEqual(self.balance(b),145)
