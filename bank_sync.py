"""Conciliação pessoal. Credenciais e identificadores externos ficam no servidor."""
import hashlib
import hmac
from concurrent.futures import ThreadPoolExecutor
import os
import re
import threading
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from flask import request, jsonify
from pymongo.errors import DuplicateKeyError

from pluggy_client import BankError, Demo, Passport, TZ, money


def digest(*parts):
    return hashlib.sha256('|'.join(parts).encode()).hexdigest()


def source_stamp(meta):
    for field in ('source_at', 'account_at'):
        try:
            value = datetime.fromisoformat(meta[field].replace('Z','+00:00'))
            if value.tzinfo:
                return value.astimezone(timezone.utc).isoformat()
        except (AttributeError, KeyError, ValueError):
            continue
    return None


def snapshot(meta):
    return digest(str(source_stamp(meta)), str(meta.get('account_at')),
                  str(meta.get('source_status')), str(meta['balance']))


def bank_health(account):
    return dict(name=account['name'], source=account.get('bank_source_at'),
                synced=account.get('bank_sync'), status=account.get('bank_source_status'),
                checked=account.get('bank_checked'), pending=account.get('bank_pending', []))


def clean(name):
    text = unicodedata.normalize('NFKD', name).encode('ascii', 'ignore').decode().lower()
    return ' '.join(re.findall('[a-z0-9]+', text))


def classify(name, categories, learned):
    key = clean(name)
    if key in learned and learned[key] in categories.values():
        return learned[key]
    if 'fatura' in key.split() and 'contas' in categories:
        return categories['contas']
    if 'compras presentes' in categories and re.search(r'\b(gigante da colina bs|pix marketplace|shopar placa mae)\b', key):
        return categories['compras presentes']
    if 'mercado' in categories and re.search(r'\b(supermercado|hortifruti|atacadao|mercearia|mercado salmos)\b', key):
        return categories['mercado']
    rules = {
        'contas': r'light servicos de el\w*|igua rio de janeiro',
        'alimentacao': r'kfc|burger king|saborcastelo|ifood|i food|restaurante|padaria|supermercado|lanchonete|lanche|pizzaria|hamburgueria|sorveteria|cafeteria|panificadora',
        'transporte': r'cbd bilhete digit\w*|uber|posto|99moto|99app|99taxi|99pop|onibus|combustivel|metro|estacionamento|riocard',
        'lazer': r'netflix|spotify|cinema|disney|streaming',
        'moradia': r'aluguel|energia|condominio|agua|internet',
        'educacao': r'curso|escola|faculdade|universidade',
        'saude': r'farmacia|drogasil|drogasmil|drogarias pacheco|hospital|clinica',
        'roupas': r'cinq comercio de rou\w*|renner|vestuario|roupas'
    }
    for category, pattern in rules.items():
        if category in categories and re.search(r'\b(' + pattern + r')\b', key):
            return categories[category]
    if 'transferencia pix' in categories and key.startswith(('pix enviado ', 'pagamento com pix ', 'pagamento de pix qr code ')):
        if key.startswith('pix enviado ') and digest(key[len('pix enviado '):]) == os.getenv('PLUGGY_HOLDER_SIGNATURE'):
            return categories.get('outros', '')
        return categories['transferencia pix']
    return categories.get('outros', '')


def manual_pairs(rows):
    """Only propose equal amounts. A user's decision is needed to combine entries."""
    manual = defaultdict(list)
    for r in rows:
        if not r.get('bank_ref') and r.get('expense') and r.get('date'):
            manual[r['expense']].append(r)
    for b in rows:
        if not b.get('bank_ref') or not b.get('date'):
            continue
        for m in manual.get(b.get('expense'), []):
            try:
                gap = abs((datetime.fromisoformat(b['date'][:10]) - datetime.fromisoformat(m['date'][:10])).days)
            except (TypeError, ValueError):
                continue
            if gap <= 7 and b.get('_id') and m.get('_id'):
                yield b, m


def expense_view(rows, accounts, categories):
    """Keep bank entries in the account ledger, count matched bills once in reports."""
    names = {str(a['_id']):clean(a['name']) for a in accounts}
    cats = {clean(c['name']):str(c['_id']) for c in categories}
    def issuer(text):
        return next((s for s in ('nubank','picpay','mercado pago','itau')
                     if s in text), None)
    def bill_key(row, bank):
        reason = clean(row.get('reason') or '')
        if not row.get('date') or not row.get('expense'):
            return None
        if bank:
            if 'fatura' not in reason.split():
                return None
            brand = issuer(reason) or issuer(names.get(str(row.get('account_id')), ''))
        else:
            if not {'cartao','fatura'}.intersection(reason.split()):
                return None
            brand = issuer(reason)
        if brand:
            return brand, row['date'], row['expense']

    bills = defaultdict(list)
    for row in rows:
        key = bill_key(row, bool(row.get('bank_ref')))
        if key:
            bills[key].append(row)
    visible, matched = [], []
    resolved = {str(b['_id']) for b,m in manual_pairs(rows)
                if b.get('manual_match') == str(m['_id'])}
    for row in rows:
        if row.get('hybrid_bill'):
            continue
        if row.get('bank_ref'):
            if str(row.get('_id')) in resolved:
                continue
            group = bills.get(bill_key(row, True), [])
            manual = [m for m in group if not m.get('bank_ref')]
            if len(group) == 2 and len(manual) == 1:
                matched.append(dict(day=row['date'], name=manual[0]['reason'], value=row['expense']))
                continue
            if row.get('category_id') == row.get('bank_category') and (
                    not row.get('category_id') or row.get('category_id') == cats.get('outros')):
                suggestion = classify(row['reason'], cats, {})
                if suggestion:
                    row = dict(row, category_id=suggestion)
        visible.append(row)
    return visible, matched


def subscriptions(entries):
    groups = defaultdict(dict)
    for row in entries:
        if row.get('bank_ref') and row.get('expense', 0) > 0:
            key = (row['account_id'], clean(row['reason']))
            groups[key].setdefault(row['month'], []).append(row)
    result = []
    for (account, _), months in groups.items():
        history = [months[m][0] for m in sorted(months) if len(months[m]) == 1][-3:]
        if len(history) < 3:
            continue
        dates = [datetime.fromisoformat(t['date']) for t in history]
        if not all(24 <= (b-a).days <= 38 for a,b in zip(dates, dates[1:])):
            continue
        amounts = [t['expense'] for t in history]
        result.append(dict(account=account, name=history[-1]['reason'], amount=amounts[-1],
                           fixed=max(amounts)-min(amounts) <= 0.01))
    return result


def reserve_name(title, incoming):
    prefix = 'dinheiro retirado ' if incoming else 'dinheiro reservado '
    key = clean(title)
    if key in (prefix + 'economia', prefix + 'carro'):
        return key[len(prefix):].capitalize()


def transfer_view(uid, expenses, incomes, accounts, transfers=()):
    """Project paired bank legs without rewriting the ledger or changing balances."""
    holder = os.getenv('PLUGGY_HOLDER_SIGNATURE')
    if uid != os.getenv('PLUGGY_OWNER_ID') or not holder:
        return expenses, incomes, list(transfers), []
    names = {str(a['_id']): a['name'] for a in accounts if a.get('bank_key')}
    groups = defaultdict(lambda: [[], []])
    excluded = set()
    history = list(transfers)
    used = set()
    credits = {r['bank_ref']:r for r in incomes if r.get('hybrid_pair')}
    for debit in expenses:
        credit = credits.get(debit.get('hybrid_pair'))
        if not credit or credit['hybrid_pair'] != debit.get('bank_ref'):
            continue
        src, dst = debit.get('account_id'), credit.get('account_id')
        if src == dst or src not in names or dst not in names or debit.get('expense') != credit.get('amount'):
            continue
        excluded.update((debit['bank_ref'], credit['bank_ref']))
        used.add(len(history))
        history.append(dict(bank_pair=True, date=debit['date'], amount=debit['expense'],
                            from_account_id=src, to_account_id=dst, from_account_name=names[src],
                            to_account_name=names[dst], description='Pix próprio conciliado'))
    for side, rows, label, field, prefixes in (
        (0, expenses, 'reason', 'expense', ('pix enviado ', 'transferencia enviada pelo pix ')),
        (1, incomes, 'source', 'amount', ('pix recebido ', 'transferencia recebida '))):
        for row in rows:
            if not row.get('bank_ref') or row['bank_ref'] in excluded or row.get('account_id') not in names or not row.get('date'):
                continue
            title = clean(row.get(label) or '')
            reserve = reserve_name(title, side)
            if reserve and row.get(field, 0) > 0:
                account = names[row['account_id']]
                pocket = 'Reserva · ' + reserve
                excluded.add(row['bank_ref'])
                used.add(len(history))
                history.append(dict(bank_pair=True, date=row['date'], amount=row[field],
                                    from_account_name=pocket if side else account,
                                    to_account_name=account if side else pocket,
                                    description='Resgate de reserva' if side else 'Depósito em reserva'))
                continue
            if any(title.startswith(p) and digest(title[len(p):]) == holder for p in prefixes) and row.get(field, 0) > 0:
                groups[row['date'], row[field]][side].append(row)
    pending = []
    confirmed = set(os.getenv('PLUGGY_CONFIRMED_LEGS','').split(','))
    for (day, amount), (outgoing, incoming) in groups.items():
        if len(outgoing) != 1 or len(incoming) != 1 or outgoing[0]['account_id'] == incoming[0]['account_id']:
            for sign, legs in ((-1, outgoing), (1, incoming)):
                if len(outgoing) + len(incoming) == 1 and digest(day, f'{sign*amount:.2f}') in confirmed and legs:
                    leg = legs[0]
                    excluded.add(leg['bank_ref'])
                    account = names[leg['account_id']]
                    history.append(dict(bank_pair=True, date=day, amount=amount,
                                        from_account_name=account if outgoing else 'Origem não identificada',
                                        to_account_name=account if incoming else 'Destino não identificado',
                                        description='Transferência própria confirmada'))
                    used.add(len(history)-1)
                else:
                    pending.extend(dict(day=day, value=sign*amount, account=names[r['account_id']]) for r in legs)
            continue
        debit, credit = outgoing[0], incoming[0]
        src, dst = debit['account_id'], credit['account_id']
        excluded.update((debit['bank_ref'], credit['bank_ref']))
        matches = [i for i,t in enumerate(history) if i not in used
                   and t.get('date') in (day, day[:7]) and t.get('amount') == amount
                   and t.get('from_account_id') == src and t.get('to_account_id') == dst]
        if len(matches) == 1:
            idx = matches[0]
            history[idx] = dict(history[idx], bank_pair=True, date=day)
        else:
            idx = len(history)
            history.append(dict(bank_pair=True, date=day, amount=amount,
                                from_account_id=src, to_account_id=dst, from_account_name=names[src],
                                to_account_name=names[dst], description='Pix entre contas próprias'))
        used.add(idx)
    if used:
        history.sort(key=lambda t:t.get('date') or '', reverse=True)
    return ([r for r in expenses if r.get('bank_ref') not in excluded],
            [r for r in incomes if r.get('bank_ref') not in excluded], history, pending)


def split_transfers(rows):
    # Só parear titularidade confirmada e pares inequívocos.
    buckets = defaultdict(list)
    for row in rows:
        if row.get('own'):
            buckets[(row['day'], abs(row['value']))].append(row)
    paired = set()
    transfers = []
    for group in buckets.values():
        if len(group) != 2:
            continue
        a,b = sorted(group, key=lambda t: t['value'])
        if a['value'] < 0 < b['value'] and a['account'] != b['account']:
            transfers.append((a,b))
            paired.update((a['ref'], b['ref']))
    return transfers, [r for r in rows if r['ref'] not in paired]


class Ledger:
    def __init__(self, backend, uid, mode):
        self.b = backend
        self.uid = uid
        self.mode = mode
        self.db = backend.db_manager.db

    def rows(self, name):
        return list(self.b.user_rows(self.uid, name))

    def save(self, name, row, values):
        if row is None:
            row = dict(user_id=self.uid, created_at=datetime.now(timezone.utc), **values)
            if self.db is None:
                row['_id'] = self.b.get_next_id()
                self.b.memory_storage[name].append(row)
            else:
                self.db[name].insert_one(row)
        else:
            if self.db is not None:
                result = self.db[name].update_one({'user_id': self.uid, '_id':row['_id']}, {'$set':values})
                if not result.matched_count:
                    raise BankError('Dados alterados. Atualize a página e tente novamente.')
            row.update(values)
        return row

    def linked(self):
        return {a['bank_key']:a for a in self.rows('accounts')
                if a.get('bank_mode') == self.mode and a.get('bank_key')}

    def link_manual(self, bank_id, manual_id):
        rows = self.rows('transactions')
        bank = next((b for b in rows if str(b['_id']) == bank_id and b.get('bank_ref')), None)
        if not bank or (manual_id and not any(b is bank and str(m['_id']) == manual_id
                                              for b,m in manual_pairs(rows))):
            raise BankError('Par indisponível. Atualize a página.')
        if manual_id and any(r.get('manual_match') == manual_id for r in rows):
            raise BankError('O lançamento manual já está vinculado.')
        self.save('transactions', bank, dict(manual_match=manual_id))
        return dict(linked=bool(manual_id))

    def status(self):
        active = [a for a in self.linked().values() if a.get('bank_active')]
        expenses, _, _, pending = transfer_view(self.uid, self.rows('transactions'),
                                                self.rows('incomes'), self.rows('accounts')) if active else ([], [], [], [])
        visible, matched = expense_view(expenses, self.rows('accounts'),
                                        self.rows('categories')) if active else ([], [])
        names = {str(a['_id']):a['name'] for a in self.rows('accounts')} if active else {}
        shown = {r.get('bank_ref') for r in visible}
        pairs = [dict(bank=str(b['_id']), manual=str(m['_id']), value=b['expense'],
                      title=b['reason'], label=m['reason'], day=b['date'], recorded=m['date'],
                      source=names.get(b.get('account_id'),''), target=names.get(m.get('account_id'),''),
                      linked=b.get('manual_match') == str(m['_id']))
                 for b,m in manual_pairs(expenses)
                 if b['bank_ref'] in shown or b.get('manual_match') == str(m['_id'])]
        return dict(mode=self.mode, count=len(active), institutions=[bank_health(a) for a in active],
                    pairs=pairs,
                    pending_transfers=pending,
                    matched_bills=matched,
                    review=[item for a in active for item in a.get('bank_review', [])],
                    recurring=subscriptions(visible),
                    last=min((a.get('bank_sync') or '' for a in active), default=''))

    def catalog(self, client):
        namespace = 'live' if self.mode == 'preview' else self.mode
        return {digest(namespace, key):dict(meta, remote=key) for key,meta in client.accounts().items()}

    def preview(self, client):
        known = self.linked()
        return [dict(key=k, name=m['name'], balance=m['balance'], active=bool(known.get(k,{}).get('bank_active')),
                     linked=str(known[k]['_id']) if k in known else None)
                for k,m in self.catalog(client).items()]

    def sync(self, client, selections=None, *, smart=False):
        known = self.linked()
        active = {k:str(a['_id']) for k,a in known.items() if a.get('bank_active')}
        if selections is None and not active:
            raise BankError('Conecte uma conta antes de sincronizar.')
        catalog = self.catalog(client)
        manual = {str(a['_id']):a for a in self.rows('accounts')
                  if not a.get('bank_key') and a['type'] in ('corrente','poupanca')}
        if selections is not None:
            if not isinstance(selections, dict) or not selections:
                raise BankError('Selecione ao menos uma conta.')
            for key, local in selections.items():
                if key in known:
                    local = str(known[key]['_id'])
                elif not isinstance(local, str) or (local and (local not in manual or local in active.values())):
                    raise BankError('Selecione uma conta local diferente para cada conexão.')
                active[key] = local
        if not active.keys() <= catalog.keys():
            raise BankError('Uma conexão ficou indisponível. Confira a autorização no Meu Pluggy.')
        # A alteração em uma instituição exige comparar as duas pontas de transferências.
        if smart:
            checked = datetime.now(timezone.utc)
            cutoff = (checked - timedelta(hours=6)).isoformat()
            if all(known[k].get('bank_snapshot') == snapshot(catalog[k])
                   and (known[k].get('bank_sync') or '') > cutoff for k in active):
                for key in active:
                    self.save('accounts', known[key], dict(bank_checked=checked.isoformat()))
                return None
        # Ler todas as páginas antes de modificar o histórico local.
        today = datetime.now(TZ).date()
        rows = {}
        def read(key):
            return client.transactions(catalog[key]['remote'], today)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for key, entries in zip(active, pool.map(read, active)):
                for entry in entries:
                    ref = digest(key, entry['key'])
                    rows[ref] = dict(entry, account=key, ref=ref)
        accounts = {}
        for key, local in active.items():
            meta = catalog[key]
            account = known.get(key) or manual.get(local)
            fields = dict(bank_key=key, bank_mode=self.mode, bank_active=True)
            if account is None:
                fields.update(name=meta['name'], type=meta['type'], balance=meta['balance'])
            accounts[key] = self.save('accounts', account, fields)
        totals = dict(imported=0, reconciled=0, transfers=0, updated=0, unpaired=0)
        review = defaultdict(list)
        categories = {clean(c['name']):str(c['_id']) for c in self.rows('categories')}
        history = {n:self.rows(n) for n in ('transactions','incomes','transfers')}
        indexed = {r['bank_ref']:r for group in history.values() for r in group if r.get('bank_ref')}
        learned = {}
        for r in sorted(history['transactions'], key=lambda t:str(t.get('updated_at') or '')):
            if r.get('bank_ref') and r.get('bank_category') != r.get('category_id'):
                learned[clean(r['reason'])] = r.get('category_id')
        pairs, singles = split_transfers(list(rows.values()))
        for debit, credit in pairs:
            src,dst = accounts[debit['account']], accounts[credit['account']]
            ref = digest(debit['ref'], credit['ref'])
            if ref in indexed:
                continue
            if debit['ref'] in indexed or credit['ref'] in indexed:
                singles.extend((debit,credit))
                continue
            fields = dict(from_account_id=str(src['_id']), to_account_id=str(dst['_id']),
                          amount=credit['value'], date=credit['day'])
            match = next((r for r in history['transfers'] if not r.get('bank_ref')
                          and all(r.get(k)==v for k,v in fields.items())),None)
            if match is None:
                fields.update(description='Transferência entre contas', from_account_name=src['name'],
                              to_account_name=dst['name'])
            self.save('transfers', match, dict(fields, bank_ref=ref,
                      bank_legs=[debit['ref'],credit['ref']]))
            totals['transfers'] += 1
        legs = {leg for r in history['transfers'] for leg in r.get('bank_legs', [])}
        for row in singles:
            ref = row['ref']
            if ref in legs:
                continue
            if row.get('own'):
                totals['unpaired'] += 1
                continue
            income = row['value'] > 0
            table, label, amount = ('incomes','source','amount') if income else ('transactions','reason','expense')
            account_id = str(accounts[row['account']]['_id'])
            value = abs(row['value'])
            doc = indexed.get(ref)
            if doc:
                if doc.get('account_id') == account_id and amount in doc and (
                        doc[amount] != value or doc['date'] != row['day']):
                    self.save(table, doc, {amount:value, 'date':row['day'], 'month':row['day'][:7]})
                    totals['updated'] += 1
                continue
            candidates = [r for r in history[table] if not r.get('bank_ref')
                          and r.get('account_id') in (account_id, None, '')
                          and r.get(amount) == value and r.get('date')
                          and abs((datetime.fromisoformat(r['date'][:10]) -
                                   datetime.fromisoformat(row['day'])).days) <= 2]
            match = next((r for r in candidates if r.get('account_id') == account_id
                          and r['date'] == row['day'] and clean(r.get(label) or '') == clean(row['name'])), None)
            if not match and candidates:
                review[row['account']].append(dict(ref=ref, day=row['day'], name=row['name'], value=row['value'],
                    account=accounts[row['account']]['name']))
                continue
            fields = {'bank_ref':ref}
            if match is None:
                fields.update({label:row['name'], amount:value, 'account_id':account_id,
                               'date':row['day'], 'month':row['day'][:7]})
                if not income:
                    fields.update(income=0, current_value=0,
                                  category_id=classify(row['name'], categories, learned))
            if not income:
                fields['bank_category'] = (match or fields).get('category_id')
            self.save(table, match, fields)
            totals['reconciled' if match else 'imported'] += 1
        now = datetime.now(timezone.utc).isoformat()
        for key,acc in accounts.items():
            meta = catalog[key]
            balance = meta['balance']
            activity = self.b.account_activity(self.uid, str(acc['_id']))
            self.save('accounts', acc, dict(balance=balance, initial_balance=money(balance-activity),
                                           bank_snapshot=snapshot(meta), bank_source_at=source_stamp(meta),
                                           bank_source_status=meta.get('source_status'), bank_checked=now,
                                           bank_pending=getattr(client,'pending',{}).get(meta['remote'],[]),
                                           bank_review=review[key], bank_sync=now))
        return totals


_mutex = threading.Lock()


@contextmanager
def exclusive(ledger):
    message = 'Já existe uma sincronização em andamento.'
    if ledger.db is None:
        if not _mutex.acquire(blocking=False):
            raise BankError(message)
        try:
            yield
        finally:
            _mutex.release()
        return
    locks = ledger.db.bank_sync_locks
    token = ledger.b.get_next_id()
    now = datetime.now(timezone.utc)
    try:
        locks.update_one({'_id': ledger.uid, 'until': {'$lt':now}},
                         {'$set':{'until':now+timedelta(minutes=10),'token':token}}, upsert=True)
    except DuplicateKeyError:
        raise BankError(message) from None
    try:
        yield
    finally:
        locks.delete_one({'_id':ledger.uid,'token':token})


def mode_for(b, uid):
    mode = os.getenv('PLUGGY_MODE','off')
    if mode == 'demo' and not os.getenv('RENDER') and os.getenv('FLASK_ENV') != 'production':
        return 'demo'
    if (mode in ('preview','live') and uid and uid == os.getenv('PLUGGY_OWNER_ID') and b.db_manager.db is not None
            and os.getenv('SECRET_KEY') and os.getenv('MONGODB_URI')):
        return mode
    return 'off'


def automatic(ledger):
    """Coalesce refreshes across browser tabs, workers and the scheduled check."""
    active = [a for a in ledger.linked().values() if a.get('bank_active')]
    if not active:
        return False
    now = datetime.now(timezone.utc)
    queue = ledger.db.bank_notifications
    signal = queue.find_one({'_id':ledger.uid})
    last = min(a.get('bank_checked') or '' for a in active)
    interval = timedelta(seconds=45) if signal else timedelta(minutes=10)
    if last > (now - interval).isoformat():
        return False
    result = ledger.sync(Passport(), smart=not signal)
    if signal:
        queue.delete_one({'_id':ledger.uid, 'event':signal['event']})
    print('FluxyBank check accounts=%d refreshed=%s notification=%s' %
          (len(active), result is not None, bool(signal)), flush=True)
    return result is not None


def install(b):
    app = b.app

    def validate_accounts():
        uid = os.getenv('PLUGGY_OWNER_ID')
        try:
            if mode_for(b, uid) != 'preview' or not b.users_collection.find_one(
                    {'_id': b.safe_object_id(uid)}, {'_id': 1}):
                print('FluxyCheck: owner or database unavailable', flush=True)
                return
            client = Passport()
            accounts = client.accounts()
            print(f'FluxyCheck: items={len(client.items)} bank_brl={len(accounts)}', flush=True)
        except BankError as exc:
            print(f'FluxyCheck: {exc}', flush=True)
        except Exception:
            print('FluxyCheck: invalid response or configuration', flush=True)

    if os.getenv('PLUGGY_MODE') == 'preview' and not app.testing:
        b._scheduler.add_job(validate_accounts, 'date', id='pluggy_preview')

    @app.route('/api/bank', methods=['GET','POST'])
    @b.token_required
    def bank(user):
        uid = str(user['_id'])
        mode = mode_for(b, uid)
        if mode == 'off':
            return jsonify(mode='off') if request.method == 'GET' else (jsonify(message='Integração indisponível.'),403)
        ledger = Ledger(b, uid, mode)
        if request.method == 'GET':
            response = jsonify(ledger.status())
            response.headers['Cache-Control'] = 'private, no-store'
            return response
        payload = request.get_json(silent=True) or {}
        action = payload.get('action')
        if mode == 'preview':
            if action != 'preview':
                return jsonify(message='Importação desativada durante a validação.'),403
            try:
                return jsonify(accounts=ledger.preview(Passport()))
            except BankError as exc:
                return jsonify(message=str(exc)),409
        try:
            with exclusive(ledger):
                if action == 'check' and mode == 'live':
                    return jsonify(refreshed=automatic(ledger))
                if action == 'match':
                    return jsonify(ledger.link_manual(payload.get('bank'), payload.get('manual') or None))
                if action == 'disconnect':
                    for key, account in ledger.linked().items():
                        if key == payload.get('key'):
                            ledger.save('accounts', account, {'bank_active':False})
                            return jsonify(disconnected=True)
                    return jsonify(message='Conta não encontrada.'),404
                if action not in ('preview','connect','sync'):
                    return jsonify(message='Ação inválida.'),400
                client = Demo() if mode == 'demo' else Passport()
                if action == 'preview':
                    return jsonify(accounts=ledger.preview(client))
                return jsonify(ledger.sync(client, payload.get('accounts', {}) if action=='connect' else None))
        except BankError as exc:
            return jsonify(message=str(exc)), 409
        except (KeyError, TypeError, ValueError, AttributeError):
            return jsonify(message='Resposta bancária inválida. Verifique a conexão.'),502

    def scheduled(notifications_only=False):
        uid = os.getenv('PLUGGY_OWNER_ID')
        if not uid or mode_for(b, uid) != 'live':
            return
        ledger = Ledger(b, uid, 'live')
        try:
            if notifications_only and not ledger.db.bank_notifications.find_one({'_id':uid}):
                return
            with exclusive(ledger):
                automatic(ledger)
        except Exception:
            app.logger.warning('Sincronização bancária não concluída. Confira a conexão manualmente.')

    @app.post('/api/pluggy/webhook')
    @b.limiter.limit('60 per minute')
    def pluggy_notification():
        # A notification is only a wake-up hint. No payload values enter the ledger.
        uid = os.getenv('PLUGGY_OWNER_ID')
        if not uid or mode_for(b, uid) != 'live':
            return '', 404
        secret = os.getenv('PLUGGY_WEBHOOK_SECRET')
        if secret and not hmac.compare_digest(request.headers.get('X-Fluxy-Secret','').encode(),secret.encode()):
            return '', 401
        if not request.content_length or request.content_length > 65536:
            return '', 400
        data = request.get_json(silent=True)
        if not isinstance(data,dict):
            return '',400
        if data.get('event') not in ('item/updated','transactions/created','transactions/updated'):
            return '',204
        item = data.get('itemId')
        items = [i.strip() for i in os.getenv('PLUGGY_ITEM_IDS','').split(',') if i.strip()]
        if (not isinstance(item,str) or item not in items
                or data.get('clientId') not in (None, os.getenv('PLUGGY_CLIENT_ID'))):
            return '',204
        # One durable, coalesced request per owner. Retry after a cold start or busy lock.
        event = digest(item, str(data.get('eventId') or datetime.now(timezone.utc).isoformat()))
        queue = b.db_manager.db.bank_notifications
        if queue.find_one({'_id':uid, 'event':event}):
            return '',204
        queue.update_one({'_id':uid},{'$set':{'event':event}},upsert=True)
        b._scheduler.add_job(scheduled, 'date', args=[True], id='pluggy_notify',
                             replace_existing=True, misfire_grace_time=120)
        return '',204

    b._scheduler.add_job(scheduled, 'interval', args=[True], minutes=2, id='pluggy_retry', max_instances=1)
    # A deploy or cold start for a review must not trigger a bank import.
    b._scheduler.add_job(scheduled, 'interval', minutes=30, id='pluggy_read', max_instances=1)

