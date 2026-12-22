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

    def test_market_debit_category(self):
        from bank_sync import classify, clean, expense_view
        cats = {'mercado':'m', 'outros':'o', 'alimentacao':'a'}
        name = 'Compra débito Mercado Salmos 2 Ltda'
        self.assertEqual(classify(name,cats,{}),'m')
        self.assertEqual(classify(name,cats,{clean(name):'a'}),'a')
        for other in ['Mercado Pago', 'Mercado Livre', 'Mercado Salmosonline']:
            self.assertNotEqual(classify(other,cats,{}),'m')
        categories = [dict(name=k,_id=v) for k,v in cats.items()]
        row = dict(reason=name,bank_ref='test',category_id='o',bank_category='o')
        visible, _ = expense_view([row,dict(row,category_id='a'),dict(row,bank_ref=None)],[],categories)
        self.assertEqual([r['category_id'] for r in visible],['m','a','o'])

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

    @patch.dict(os.environ, PLUGGY_MODE='demo', RENDER='', FLASK_ENV='testing')
    def test_bank_incremental(self):
        a,b = self.api('POST','bank',action='preview')['accounts']
        first = self.api('POST','bank',action='connect',accounts={a['key']:''})
        self.assertEqual(first['unpaired'],1)
        second = self.api('POST','bank',action='connect',accounts={b['key']:''})
        self.assertEqual((second['unpaired'],second['transfers']),(0,1))
        self.assertEqual(len(self.api('GET','incomes')['incomes']),1)
        self.assertEqual(len(self.api('GET','transactions')['transactions']),8)
        self.assertFalse(any(self.api('POST','bank',action='sync').values()))

    @patch.dict(os.environ, PLUGGY_MODE='demo', RENDER='', FLASK_ENV='testing')
    def test_bank_sync(self):
        with patch('pluggy_client.build_opener', side_effect=AssertionError('Rede bloqueada')):
            options = self.api('POST','bank',action='preview')['accounts']
            self.assertEqual(len(options),2)
            selected = {a['key']:'' for a in options}
            result = self.api('POST','bank',action='connect',accounts=selected)
            self.assertEqual((result['imported'],result['transfers']),(9,1))
            again = self.api('POST','bank',action='sync')
            self.assertFalse(any(again.values()))
            self.api('POST','accounts/recalculate')
            balances = sorted(a['balance'] for a in self.api('GET','accounts')['accounts'] if a.get('bank_active'))
            self.assertEqual(balances,[1400,3850.5])
            self.assertEqual(len(self.api('GET','incomes')['incomes']),1)
            self.assertEqual(len(self.api('GET','transactions')['transactions']),8)
            self.assertEqual(len(self.api('GET','transfers')['transfers']),1)
            state = self.api('GET','bank')
            self.assertEqual({r['name']:r['fixed'] for r in state['recurring']},
                             {'Netflix':True,'Energia elétrica':False})
            for key in selected:
                self.api('POST','bank',action='disconnect',key=key)
            self.assertEqual(self.api('GET','bank')['count'],0)
            self.assertEqual(self.client.post('/api/bank',json={'action':'sync'}).status_code,409)
            self.assertFalse(any(self.api('POST','bank',action='connect',accounts=selected).values()))

    @patch.dict(os.environ, PLUGGY_MODE='demo', RENDER='', FLASK_ENV='testing')
    def test_bank_match_and_learn(self):
        from pluggy_client import Demo
        local = self.account(100)
        today = datetime.now(app.BUSINESS_TZ).date().isoformat()
        categories = {c['name']:c['_id'] for c in self.api('GET','categories')['categories']}
        self.api('POST','transactions',account_id=local,month=today[:7],date=today,
                 reason='IFOOD',expense=54.90,category_id=categories['Alimentação'])
        first = self.api('POST','bank',action='preview')['accounts'][0]['key']
        res = self.api('POST','bank',action='connect',accounts={first:local})
        self.assertEqual(res['reconciled'],1)
        self.assertEqual(self.balance(local),3850.50)
        ride = next(t for t in self.api('GET','transactions')['transactions'] if t['reason']=='Uber')
        self.assertEqual(ride['category_id'],categories['Transporte'])
        self.api('PUT','transactions/'+ride['_id'],category_id=categories['Lazer'])
        with patch.object(Demo,'transactions',return_value=[
                dict(key='ride2',day=today,value=-35,name='Uber'),
                dict(key='ride',day=today,value=-25,name='Uber')]):
            result=self.api('POST','bank',action='sync')
            self.assertEqual((result['imported'],result['updated']),(1,1))
        rides = [r for r in self.api('GET','transactions')['transactions'] if r['reason']=='Uber']
        self.assertEqual(sorted(r['expense'] for r in rides),[25,35])
        self.assertTrue(all(r['category_id']==categories['Lazer'] for r in rides))

    @patch.dict(os.environ, PLUGGY_MODE='demo', RENDER='', FLASK_ENV='testing')
    def test_review_manual_description(self):
        local = self.account(100)
        day = datetime.now(app.BUSINESS_TZ).date().isoformat()
        cat = self.api('GET','categories')['categories'][0]['_id']
        self.api('POST','transactions',account_id=local,month=day[:7],date=day,
                 reason='Lanche',expense=54.90,category_id=cat)
        first = self.api('POST','bank',action='preview')['accounts'][0]['key']
        self.api('POST','bank',action='connect',accounts={first:local})
        self.api('POST','bank',action='sync')
        self.assertEqual(len(self.api('GET','bank')['review']),1)
        self.assertEqual(sum(t['expense']==54.90 for t in self.api('GET','transactions')['transactions']),1)

    def test_merchant_categories(self):
        from bank_sync import classify
        cats = {k:k for k in ('alimentacao','saude','contas','transporte','roupas','outros')}
        for name,category in [('KFC Barra','alimentacao'),('Mp*saborcastelo','alimentacao'),
                              ('Burger King','alimentacao'),('Drogasmil','saude'),
                              ('Drogarias Pacheco','saude'),('LIGHT SERVICOS DE ELETRICIDADE','contas'),
                              ('IGUA RIO DE JANEIRO','contas'),('CBD BILHETE DIGITAL','transporte'),
                              ('Cinq Comercio De Rou','roupas'),('Pix Marketplace','outros')]:
            self.assertEqual(classify(name,cats,{}),category)

    @patch.dict(os.environ, PLUGGY_MODE='demo', RENDER='', FLASK_ENV='testing')
    def test_manual_pair_undo(self):
        from datetime import timedelta
        local = self.account(100)
        day = (datetime.now(app.BUSINESS_TZ).date()-timedelta(days=3)).isoformat()
        cat = self.api('GET','categories')['categories'][0]['_id']
        self.api('POST','transactions',account_id=local,month=day[:7],date=day,
                 reason='Lanche',expense=54.90,category_id=cat)
        first = self.api('POST','bank',action='preview')['accounts'][0]['key']
        self.api('POST','bank',action='connect',accounts={first:local})
        pair = self.api('GET','bank')['pairs'][0]
        count = lambda: sum(t['expense']==54.90 for t in self.api('GET','transactions')['transactions'])
        self.assertEqual(count(),2)
        self.api('POST','bank',action='match',bank=pair['bank'],manual=pair['manual'])
        self.api('POST','bank',action='sync')
        self.assertEqual(count(),1)
        self.assertTrue(self.api('GET','bank')['pairs'][0]['linked'])
        self.api('POST','bank',action='match',bank=pair['bank'],manual=None)
        self.assertEqual(count(),2)
        self.assertEqual(self.balance(local),3850.50)

    def test_reserves_and_pix_categories(self):
        from bank_sync import transfer_view, classify, digest
        with patch.dict(os.environ, PLUGGY_OWNER_ID='u', PLUGGY_HOLDER_SIGNATURE=digest('nome titular')):
            accounts = [dict(_id='x', name='Banco', bank_key='x')]
            out = dict(reason='Dinheiro reservado Carro',bank_ref='out',date='2026-03-01',expense=48,account_id='x')
            inc = dict(source='Dinheiro retirado Economia',bank_ref='in',date='2026-04-01',amount=8,account_id='x')
            manual = {k:v for k,v in out.items() if k!='bank_ref'}
            e,i,h,p = transfer_view('u',[out,manual],[inc],accounts)
            self.assertEqual((e,i,len(h),p),([manual],[],2,[]))
            self.assertEqual(h[0]['from_account_name'],'Reserva · Economia')
            self.assertEqual(h[1]['to_account_name'],'Reserva · Carro')
            cats = {'transferencia pix':'p','compras presentes':'c','outros':'o','contas':'b'}
            self.assertEqual(classify('Pix enviado Outra Pessoa',cats,{}),'p')
            self.assertEqual(classify('Pix enviado Nome Titular',cats,{}),'o')
            self.assertEqual(classify('Pagamento com Pix Light Servicos de El',cats,{}),'b')
            self.assertEqual(classify('Pagamento de Pix QR Code Pix Marketplace',cats,{}),'c')
            self.assertEqual(classify('Pagamento Shopar Placa Mãe',cats,{}),'c')
            self.assertEqual(classify('Compra débito Sulacap Armarinhos De',cats,{}),'o')
            self.assertEqual(classify('Pagamento Pessoa',cats,{}),'o')

    def test_transfer_projection(self):
        from bank_sync import transfer_view, digest
        accounts = [dict(_id=k, name=k, bank_key=k) for k in ('x','y')]
        day = '2026-10-03'
        out = dict(reason='Pix enviado Teste Silva',bank_ref='out',date=day,expense=42,account_id='x')
        inc = dict(source='Transferência Recebida|Teste Silva',bank_ref='in',date=day,amount=42,account_id='y')
        prior = dict(date=day[:7],amount=42,from_account_id='x',to_account_id='y')
        with patch.dict(os.environ,PLUGGY_OWNER_ID='u',PLUGGY_HOLDER_SIGNATURE=digest('teste silva'),
                        PLUGGY_CONFIRMED_LEGS=digest(day,'-42.00')):
            for existing in ([],[prior]):
                debit,credit,history,review = transfer_view('u',[out],[inc],accounts,existing)
                self.assertEqual((debit,credit,len(history),review),([],[],1,[]))
                self.assertTrue(history[0]['bank_pair'])
            self.assertEqual(transfer_view('u',[out],[],accounts)[0],[])
            self.assertEqual(transfer_view('u',[],[inc],accounts)[1],[inc])
            self.assertEqual(transfer_view('u',[out,out],[inc],accounts)[2],[])
            self.assertEqual(transfer_view('other',[out],[inc],accounts)[0],[out])
            other = dict(out,reason='Pix enviado Outra Pessoa')
            self.assertEqual(transfer_view('u',[other],[inc],accounts)[0],[other])
            self.assertEqual(transfer_view('u',[out],[dict(inc,account_id='x')],accounts)[2],[])

    def test_bill_view_cross_account(self):
        from bank_sync import expense_view
        accounts = [dict(_id='n',name='Conta NuBank')]
        cats = [dict(_id='o',name='Outros'),dict(_id='c',name='Contas')]
        m = dict(reason='cartão nubank',account_id='i',date='2026-11-06',expense=123,category_id='c')
        b = dict(m,reason='Pagamento de fatura',bank_ref='a',account_id='n',category_id='o',bank_category='o')
        rows, matches = expense_view([b,m],accounts,cats)
        self.assertEqual(rows,[m])
        self.assertEqual(len(matches),1)
        self.assertEqual(expense_view([b,m,m],accounts,cats)[1],[])
        self.assertEqual(expense_view([b,dict(m,reason='cartao picpay')],accounts,cats)[1],[])
        self.assertEqual(expense_view([b],accounts,cats)[0][0]['category_id'],'c')
        self.assertEqual(b['category_id'],'o')

    def test_preview_read_only(self):
        with patch('bank_sync.mode_for',return_value='preview'), patch('bank_sync.Passport') as client:
            client.return_value.accounts.return_value = {str(i):dict(name='Banco',balance=1,type='corrente') for i in range(4)}
            rows = self.api('POST','bank',action='preview')['accounts']
            self.assertEqual(len(rows),4)
            with patch('bank_sync.mode_for',return_value='live'):
                self.assertEqual(rows, self.api('POST','bank',action='preview')['accounts'])
            for action in ('sync','connect','disconnect'):
                self.assertEqual(self.client.post('/api/bank',json={'action':action}).status_code,403)
            client.return_value.transactions.assert_not_called()

    def test_bank_access(self):
        with patch.dict(os.environ,PLUGGY_MODE='live',PLUGGY_OWNER_ID='different'):
            with patch('bank_sync.Passport',side_effect=AssertionError('Acesso indevido')):
                self.assertEqual(self.api('GET','bank')['mode'],'off')
                self.assertEqual(self.client.post('/api/bank',json={'action':'preview'}).status_code,403)
                self.assertEqual(app.app.test_client().get('/api/bank').status_code,401)

    @patch.dict(os.environ, PLUGGY_MODE='demo', RENDER='', FLASK_ENV='testing')
    def test_bank_failure(self):
        from pluggy_client import Demo, BankError
        selected = {r['key']:'' for r in self.api('POST','bank',action='preview')['accounts']}
        with patch.object(Demo,'transactions',side_effect=[[],BankError('indisponível')]):
            self.assertEqual(self.client.post('/api/bank',json={'action':'connect','accounts':selected}).status_code,409)
        self.assertEqual(self.api('GET','bank')['count'],0)
        self.assertEqual(len(self.api('GET','accounts')['accounts']),1)

    @unittest.skipUnless(os.getenv('FLUXY_TEST_MOCK')=='1','Requires simulated Mongo')
    def test_smart_bank_check(self):
        from bank_sync import digest
        db = app.db_manager.db
        names = ['itau','mercado','nubank','picpay']
        for name in names:
            db.accounts.insert_one(dict(user_id=self.uid,type='corrente',name=name,balance=0,
                bank_key=digest('live',name),bank_mode='live',bank_active=True))
        state = {'pending':True}
        today = datetime.now(app.bank_sync.TZ).date().isoformat()
        class Fake:
            pending = {}
            def accounts(self):
                return {name:dict(name=name,balance=0,source_status='UPDATED',
                    source_at='2026-12-21T10:00:00Z' if state['pending'] else '2026-12-22T10:00:00Z')
                    for name in names}
            def transactions(self,key,day):
                if key!='itau':
                    return []
                row = dict(day=today,name='Mercado',value=-25)
                self.pending[key] = [row] if state['pending'] else []
                return [] if state['pending'] else [dict(row,key='ticket',own=False)]
        with patch.dict(os.environ, PLUGGY_MODE='live',PLUGGY_OWNER_ID=self.uid,SECRET_KEY='test',
                        MONGODB_URI='mock',PLUGGY_ITEM_IDS=','.join(names),PLUGGY_CLIENT_ID='client',
                        PLUGGY_WEBHOOK_SECRET='test-hook'), patch('bank_sync.Passport',return_value=Fake()) as provider:
            self.assertTrue(self.api('POST','bank',action='check')['refreshed'])
            self.assertFalse(self.api('POST','bank',action='check')['refreshed'])
            self.assertEqual(provider.call_count,1)
            banks = self.api('GET','bank')['institutions']
            self.assertEqual(len(banks),4)
            self.assertEqual(sum(len(b['pending']) for b in banks),1)
            self.assertFalse(self.api('GET','transactions')['transactions'])
            q = dict(user_id=self.uid,bank_active=True)
            db.accounts.update_many(q,{'$set':{'bank_checked':''}})
            self.assertFalse(self.api('POST','bank',action='check')['refreshed'])
            path = '/api/pluggy/webhook'
            event = dict(event='item/updated',itemId='itau',clientId='client',eventId='evt',amount=999)
            self.assertEqual(self.client.post(path,json=event).status_code,401)
            headers = {'X-Fluxy-Secret':'test-hook'}
            with patch.object(app._scheduler,'add_job') as job:
                self.client.post(path,json=dict(event,itemId='unknown'),headers=headers)
                job.assert_not_called()
                self.assertEqual(self.client.post(path,json=event,headers=headers).status_code,204)
                self.assertTrue(job.called)
            self.assertFalse(self.api('GET','transactions')['transactions'])
            state['pending'] = False
            db.accounts.update_many(q,{'$set':{'bank_checked':''}})
            self.assertTrue(self.api('POST','bank',action='check')['refreshed'])
            self.assertFalse(any(i['pending'] for i in self.api('GET','bank')['institutions']))
            self.assertEqual([t['expense'] for t in self.api('GET','transactions')['transactions']],[25])
            self.assertIsNone(db.bank_notifications.find_one({'_id':self.uid}))

    def test_passport_adapter(self):
        from pluggy_client import Passport
        row = dict(id='abc',accountId='x',status='POSTED',currencyCode='BRL',type='DEBIT',
                   date='2026-12-01T01:00:00Z',amount=45,description='Café')
        pages = [{'apiKey':'test'}, {'status':'UPDATED','connector':{'name':'Demo'}},
                 {'results':[dict(id='x',type='BANK',currencyCode='BRL',balance=23),
                             dict(id='y',type='CREDIT',currencyCode='BRL',balance=100)]},
                 {'results':[row],'next':'?after=abc'},
                 {'results':[dict(row,status='PENDING'),dict(row,id='def',type='CREDIT'),
                             dict(row,id='other',status='PENDING')],'next':None}]
        with patch.dict(os.environ,PLUGGY_CLIENT_ID='fake',PLUGGY_CLIENT_SECRET='fake',PLUGGY_ITEM_IDS='demo'):
            with patch.object(Passport,'request',side_effect=pages) as mock:
                provider=Passport()
                self.assertEqual(list(provider.accounts()),['x'])
                tx=provider.transactions('x',date(2026,12,2))
                self.assertEqual([t['value'] for t in tx],[-45,45])
                self.assertEqual(tx[0]['day'],'2026-11-30')
                self.assertEqual(provider.pending['x'],[dict(name='Café',day='2026-11-30',value=-45)])
                mock.assert_called_with('/v2/transactions?after=abc')
