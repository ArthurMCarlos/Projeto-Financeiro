"""Read-only rolling preview. Only an explicitly enabled, revalidated plan may commit."""
import copy
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from bson import ObjectId
from flask import jsonify, request

import bank_sync as bank
from card_review import read_item
from pluggy_client import Passport, BankError, TZ, money

TABLES = ('accounts', 'transactions', 'incomes', 'transfers', 'categories', 'card_reviews')


def enabled():
    # This release cannot enable writes through environment configuration.
    return False


def revision(value):
    return bank.digest(json.dumps(value, default=str, sort_keys=True))


def snapshot(db, uid, session=None):
    return {name: list(db[name].find({'user_id': uid}, session=session).sort('_id', 1))
            for name in TABLES}


def totals(uid, state, first, last):
    accounts = state['accounts']
    included = {str(a['_id']) for a in accounts if a.get('bank_active') or a['type'] == 'cartao'}
    expenses, incomes, _, _ = bank.transfer_view(uid, state['transactions'], state['incomes'], accounts)
    visible, _ = bank.expense_view(expenses, accounts, state['categories'])

    def include(r):
        return r.get('account_id') in included and first <= (r.get('date') or '') <= last

    income = sum(round(r['amount']*100) for r in incomes if include(r))
    income += sum(round(r.get('income', 0)*100) for r in visible if include(r))
    expense = sum(round(r.get('expense', 0)*100) for r in visible if include(r))
    return dict(income=income/100, expense=expense/100, net=(income-expense)/100)


class Sandbox:
    db_manager = SimpleNamespace(db=None)

    def __init__(self, state):
        self.memory_storage = copy.deepcopy(state)

    def user_rows(self, uid, name):
        return self.memory_storage[name]

    def get_next_id(self):
        return ObjectId()

    def account_activity(self, uid, account):
        def total(table, field, key='account_id'):
            return sum(r.get(field, 0) for r in self.memory_storage[table] if r.get(key) == account)
        return round(total('incomes', 'amount') + total('transactions', 'income')
                     - total('transactions', 'expense') + total('transfers', 'amount', 'to_account_id')
                     - total('transfers', 'amount', 'from_account_id'), 2)


def nearby(a, b):
    try:
        return abs((datetime.fromisoformat(a) - datetime.fromisoformat(b)).days) <= 3
    except (TypeError, ValueError):
        return False


def preview(uid, state, client):
    today = datetime.now(TZ).date()
    start = today - timedelta(days=89)
    first, last = str(start), str(today)
    box = Sandbox(state)
    ledger = bank.Ledger(box, uid, 'live')
    data = box.memory_storage
    active = {k: a for k, a in ledger.linked().items() if a.get('bank_active')}
    if not active:
        raise BankError('Conecte uma conta antes de consultar.')
    summary = ledger.sync(client)
    accounts = {str(a['_id']): a for a in data['accounts']}
    categories = {str(c['_id']): c['name'] for c in data['categories']}
    cats = {bank.clean(name): key for key, name in categories.items()}
    rows, actions, issues = [], {}, []
    cards = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(read_item, client, item, start, today) for item in client.items]
        for idx, job in enumerate(jobs, 1):
            try:
                cards.extend(job.result())
            except Exception:
                issues.append(f'Cartões da conexão {idx} indisponíveis. Dados locais preservados.')

    def add(kind, key, title, value, day='', detail='', choices=None, category='', **extra):
        rows.append(dict(kind=kind, key=key, title=title, value=value, day=day,
                         detail=detail, choices=choices or {}, category=category, **extra))

    def inside(r):
        return first <= (r.get('date') or '') <= last

    expenses, incomes, _, pending = bank.transfer_view(uid, data['transactions'], data['incomes'],
                                                        data['accounts'], data['transfers'])
    visible, _ = bank.expense_view(expenses, data['accounts'], data['categories'])
    for name in ('transactions','incomes','transfers'):
        original = {r['_id']:r for r in state[name]}
        for r in data[name]:
            old = original.get(r['_id'])
            if old == r:
                continue
            if not inside(r) or (old and not inside(old)):
                raise BankError('Uma alteração ultrapassa os 90 dias. Confira o extrato.')
            label = r.get('reason') or r.get('source') or r.get('description') or 'Transferência'
            add('Sincronização', 's'+r['bank_ref'], label, r.get('amount', -r.get('expense',0)),
                r['date'], ('Atualização' if old else 'Novo lançamento')+' · '+
                accounts.get(r.get('account_id'),{}).get('name','Entre contas'))
    known = {r['card_ref'] for r in data['transactions'] if r.get('card_ref')}
    identities = {r['card_identity'] for r in data['transactions'] if r.get('card_identity')}
    saved = {r['ref']: r for r in data['card_reviews']}
    locals_ = {k: a for k, a in accounts.items() if a['type'] == 'cartao'}
    for card in cards:
        key, name = card['key'], card['bank']
        linked = [i for i, a in locals_.items() if a.get('card_preview_key') == key]
        options = {i: a['name'] for i, a in locals_.items()
                   if a.get('card_preview_key') in (None, '', key)}
        target = linked[0] if len(linked) == 1 else ''
        if not target and (card['rows'] or card.get('limit')):
            add('Vínculos', key, name, None, detail='Escolha o cartão local antes de importar.',
                choices=options)
            actions[key] = ('link', card)
        limit, available = card.get('limit'), card.get('available')
        valid = limit is not None and available is not None and 0 < money(limit) and 0 <= money(available) <= money(limit)
        limit_options = {}
        if target:
            if valid:
                limit_options['use'] = 'Usar limite e disponível'
            if accounts[target].get('hybrid_limit_at'):
                limit_options['manual'] = 'Voltar ao controle manual'
            actions['l'+key] = ('limit', accounts[target], limit, available)
        add('Limites', 'l'+key, name, money(available) if valid else None,
            detail=(f"Limite de R$ {money(limit):.2f}" if valid else 'Limite indisponível') +
                   (' · Sem compras retornadas' if not card['rows'] else '') +
                   (' · '+accounts[target]['name'] if target else ' · Sem vínculo'),
            choices=limit_options)
        for r in card['rows']:
            ref = r['ref']
            if ref in known:
                continue
            if r.get('identity') in identities:
                add('Duplicidades', ref, r['title'], r['amount'], r['day'],
                    name+' · Identificador já importado com outro valor. Confira o extrato.')
                continue
            detail = name
            if r['total'] > 1:
                detail += f" · Parcela {r['number']}/{r['total']}"
            value = r['amount']
            if r['pending'] or r['credit']:
                add('Pendentes' if r['pending'] else 'Créditos', ref, r['title'], value, r['day'],
                    detail + (' · Crédito, não é receita' if r['credit'] else ' · Aguardando efetivação'))
                continue
            matches = [s for s in visible if s.get('expense') == value and inside(s) and nearby(s.get('date'), r['day'])
                       and not s.get('card_ref') and not s.get('bank_ref')]
            match_ids = {str(s['_id']): s['reason']+' · '+s['date']+' · '+
                         accounts.get(s.get('account_id'),{}).get('name','Sem conta') for s in matches}
            old = saved.get(ref, {})
            if old.get('decision') == 'duplicate' and old.get('match') in match_ids:
                continue
            if old.get('decision') == 'ignore':
                continue
            opts = {'keep': 'Importar separadamente', **{i:'Já registrada · '+v for i,v in match_ids.items()},
                    'ignore':'Ignorar compra'} if target else {}
            category = old.get('category') or bank.classify(r['title'], cats, {})
            add('Duplicidades' if matches else 'Compras', ref, r['title'], value, r['day'],
                detail + ('' if target else ' · Vincule o cartão primeiro'), opts, category, purchase=True)
            actions[ref] = ('purchase', target, r)
    for i, a in accounts.items():
        if a['type'] == 'investimento':
            add('Investimentos', 'i'+i, a['name'], a['balance'], detail='Manual · saldo preservado')

    held = {}
    for a in active.values():
        for r in a.get('bank_pending', []):
            add('Pendentes', bank.digest(a['bank_key'], str(r)), r['name'], r['value'], r['day'], a['name'])
        for r in a.get('bank_review', []):
            income = r['value'] > 0
            group = data['incomes' if income else 'transactions']
            matches = [s for s in group if not s.get('bank_ref') and s.get('account_id') == str(a['_id'])
                       and s.get('amount' if income else 'expense') == abs(r['value']) and inside(s)
                       and nearby(s.get('date'), r['day'])]
            opts = {str(s['_id']): 'Vincular · '+s['date']+' · '+s['source' if income else 'reason'] for s in matches}
            add('Duplicidades', r['ref'], r['name'], r['value'], r['day'], a['name'],
                dict(opts, separate='Importar separadamente'), bank.classify(r['name'], cats, {}),
                purchase=not income)
            actions[r['ref']] = ('bank', a, r, matches)
            doc = dict(account_id=str(a['_id']), bank_ref=r['ref'], date=r['day'], month=r['day'][:7],
                       user_id=uid, _id=ObjectId())
            if income:
                doc.update(source=r['name'], amount=r['value'])
            else:
                doc.update(reason=r['name'], expense=-r['value'], income=0, current_value=0,
                           category_id=bank.classify(r['name'], cats, {}))
            held[r['ref']] = (doc, a, r)
    # A withheld Pix can be the missing half of an already imported credit.
    projected = [doc for doc, _, _ in held.values()]
    incoming = incomes + [r for r in projected if 'amount' in r]
    outgoing = expenses + [r for r in projected if 'expense' in r]
    holder = os.getenv('PLUGGY_HOLDER_SIGNATURE')
    for doc in projected:
        title = bank.clean(doc.get('reason') or doc.get('source'))
        if any(title.startswith(p) and bank.digest(title[len(p):]) == holder for p in
               ('pix enviado ', 'pix recebido ', 'transferencia enviada pelo pix ', 'transferencia recebida ')):
            pending.append(dict(account=accounts[doc['account_id']]['name'], day=doc['date'],
                                value=doc.get('amount',0)-doc.get('expense',0)))
    for r in pending:
        if not first <= r['day'] <= last:
            continue
        out = r['value'] < 0
        sources, targets = (outgoing, incoming) if out else (incoming, outgoing)
        amount, other = ('expense', 'amount') if out else ('amount', 'expense')
        hits = [s for s in sources if s.get('bank_ref') and inside(s) and s['date'] == r['day']
                and s.get(amount) == abs(r['value']) and accounts[s['account_id']]['name'] == r['account']]
        if len(hits) != 1:
            add('Transferências', bank.digest(str(r)), r['account'], r['value'], r['day'], 'Origem ambígua')
            continue
        src = hits[0]
        options = {s['bank_ref']: s for s in targets if s.get('bank_ref') and inside(s)
                   and s['account_id'] != src['account_id'] and nearby(s['date'], src['date'])
                   and s.get(other) == abs(r['value']) and 'pix' in bank.clean(s.get('reason') or s.get('source',''))}
        k = 't'+src['bank_ref']
        add('Transferências', k, r['account'], r['value'], r['day'], 'Possível Pix próprio',
            {h:'Parear · '+accounts[s['account_id']]['name']+' · '+s['date'] for h,s in options.items()})
        actions[k] = ('pair', src, options, held)
    shown = {r.get('bank_ref') for r in visible}
    for r in expenses:
        if not inside(r) or not r.get('bank_ref'):
            continue
        ref = r['bank_ref']
        if r.get('hybrid_bill'):
            add('Faturas', ref, r['reason'], r['expense'], r['date'], 'Somente caixa',
                {'restore':'Voltar a contar a fatura'})
            actions[ref] = ('restore', r, [s for s in expenses if s.get('hybrid_bill') == ref and inside(s)])
            continue
        if 'fatura' in bank.clean(r['reason']).split():
            nearby_bills = [s for s in visible if not s.get('bank_ref') and not s.get('card_ref')
                       and nearby(s.get('date'), r['date']) and inside(s)
                       and any(w in bank.clean(s.get('reason','')).split() for w in ('cartao','fatura'))
                       and any(w in bank.clean(s['reason']) and w in bank.clean(accounts[r['account_id']]['name'])
                               for w in ('nubank','picpay','itau','mercado pago'))]
            related = [s for s in nearby_bills if s.get('expense') == r['expense']]
            note = 'Retire do gasto apenas se as compras já estão detalhadas.'
            if not related and len(nearby_bills)==1:
                other = nearby_bills[0]
                note += f" Manual divergente de R$ {other['expense']:.2f} em {other['date']} permanece em revisão."
            if len(related) == 1:
                note += ' Também retira dos gastos o manual '+related[0]['reason']+' de '+related[0]['date']+'.'
            elif ref not in shown:
                continue
            add('Faturas', ref, r['reason'], r['expense'], r['date'], note,
                {'bill':'Só movimentação de caixa'})
            actions[ref] = ('bill', r, related[0] if len(related)==1 else None)
        elif ref in shown and r.get('category_id') in ('', None, cats.get('outros')):
            add('Categorias', ref, r['reason'], r['expense'], r['date'], 'Sem categoria específica',
                {'keep':'Recategorizar'}, purchase=True)
            actions[ref] = ('category', r)
    for r, m in bank.manual_pairs(visible):
        if inside(r) and inside(m) and not m.get('card_ref') and not r.get('manual_match'):
            k = bank.digest(r['bank_ref'], str(m['_id']))
            add('Duplicidades', k, r['reason'], r['expense'], r['date'], m['reason']+' · '+m['date'],
                {'match':'Contar apenas o manual'})
            actions[k] = ('match', r, m)
    result = dict(start=first, end=last, rows=rows, issues=issues, categories=categories,
                  current=totals(uid,state,first,last), projected=totals(uid,data,first,last),
                  summary=summary, enabled=enabled(), balances=[dict(name=a['name'], balance=a['balance'])
                  for a in active.values()])
    # Exclude generated IDs and timestamps from the feed fingerprint.
    feed = sorted((r['bank_ref'], r.get('date'), r.get('amount'), r.get('expense'), r.get('reason'), r.get('source'))
                  for name in ('transactions', 'transfers', 'incomes') for r in data[name] if r.get('bank_ref'))
    result['revision'] = revision([state, result, feed])
    return result, data, actions


def decide(uid, plan, data, actions, decisions):
    if not isinstance(decisions, dict):
        raise BankError('Seleção inválida.')
    index = {r['key']: r for r in plan['rows']}
    used = set()
    now = datetime.now(timezone.utc)

    def claim(*keys):
        if used.intersection(keys):
            raise BankError('Um lançamento foi selecionado duas vezes.')
        used.update(keys)

    for key, selection in decisions.items():
        row = index.get(key)
        if not row or not isinstance(selection, dict):
            raise BankError('Atualize a consulta.')
        choice = selection.get('choice')
        if not isinstance(choice, str) or choice not in row['choices']:
            raise BankError('Decisão indisponível.')
        category = selection.get('category')
        if row.get('purchase') and choice in ('keep','separate') and category not in plan['categories']:
            raise BankError('Escolha uma categoria.')
        kind, *args = actions[key]
        if kind == 'link':
            claim(choice)
            next(a for a in data['accounts'] if str(a['_id']) == choice)['card_preview_key'] = key
        elif kind == 'limit':
            card, limit, available = args
            if choice == 'manual':
                card['hybrid_limit_at'] = None
            else:
                card.update(credit_limit=money(limit), balance=money(available), hybrid_limit_at=now)
        elif kind == 'purchase':
            target, r = args
            saved = next((s for s in data['card_reviews'] if s['ref'] == key), None)
            if saved is None:
                saved = dict(_id=bank.digest(uid,key), user_id=uid, ref=key)
                data['card_reviews'].append(saved)
            if choice not in ('keep','ignore'):
                claim(choice)
                if any(s != saved and s.get('match') == choice for s in data['card_reviews']):
                    raise BankError('Esse manual já foi conciliado.')
            saved.update(decision=choice if choice in ('keep','ignore') else 'duplicate',
                         match='' if choice in ('keep','ignore') else choice, category=category or '',
                         version=saved.get('version',0)+1, updated_at=now)
            if choice == 'keep':
                claim(r.get('identity', key))
                data['transactions'].append(dict(_id=ObjectId(), user_id=uid, account_id=target,
                    reason=r['title'], expense=r['amount'], income=0, current_value=0,
                    month=r['day'][:7], date=r['day'], category_id=category, created_at=now,
                    card_ref=key, card_identity=r.get('identity',key),
                    installment=r['number'], installments=r['total']))
        elif kind == 'bank':
            account, r, matches = args
            claim(key)
            income = r['value'] > 0
            if choice == 'separate':
                doc = dict(_id=ObjectId(), user_id=uid, account_id=str(account['_id']), created_at=now,
                           month=r['day'][:7], date=r['day'])
                if income:
                    doc.update(source=r['name'], amount=r['value'])
                else:
                    doc.update(reason=r['name'], expense=-r['value'], income=0, current_value=0, category_id=category)
                data['incomes' if income else 'transactions'].append(doc)
            else:
                claim(choice)
                doc = next(s for s in matches if str(s['_id']) == choice)
            doc['bank_ref'] = key
            if not income:
                doc['bank_category'] = doc.get('category_id')
            account['bank_review'].remove(r)
        elif kind == 'pair':
            src, targets, held = args
            other = targets[choice]
            claim(src['bank_ref'], choice)
            for leg in (src, other):
                if leg['bank_ref'] in held:
                    doc, account, r = held[leg['bank_ref']]
                    account['bank_review'].remove(r)
                    doc['created_at'] = now
                    data['incomes' if 'amount' in doc else 'transactions'].append(doc)
            src['hybrid_pair'], other['hybrid_pair'] = choice, src['bank_ref']
        else:
            doc = args[0]
            claim(doc['bank_ref'])
            if kind == 'match':
                manual = str(args[1]['_id'])
                claim(manual)
                if any(s.get('manual_match') == manual for s in data['transactions']):
                    raise BankError('Manual já vinculado.')
                doc['manual_match'] = manual
            elif kind == 'bill':
                doc['hybrid_bill'] = True
                if args[1]:
                    claim(str(args[1]['_id']))
                    args[1]['hybrid_bill'] = doc['bank_ref']
            elif kind == 'restore':
                doc['hybrid_bill'] = False
                for manual in args[1]:
                    manual['hybrid_bill'] = False
            elif kind == 'category':
                doc['category_id'] = category
    box = Sandbox(data)
    for a in data['accounts']:
        if a.get('bank_active') and a.get('bank_mode') == 'live':
            a['initial_balance'] = money(a['balance'] - box.account_activity(uid, str(a['_id'])))


def persist(db, uid, before, after, plan):
    # Read and compare again in the same transaction as all writes.
    with db.client.start_session() as session, session.start_transaction():
        if snapshot(db, uid, session) != before:
            raise BankError('Os dados mudaram. Reabra a prévia.')
        for name in TABLES:
            original = {r['_id']:r for r in before[name]}
            for row in after[name]:
                old = original.get(row['_id'])
                if old == row:
                    continue
                if name in ('incomes','transactions','transfers'):
                    for doc in (old, row):
                        if doc and not plan['start'] <= (doc.get('date') or '') <= plan['end']:
                            raise BankError('Alteração fora dos 90 dias bloqueada.')
                if old is None:
                    db[name].insert_one(row, session=session)
                else:
                    fields = {k:v for k,v in row.items() if old.get(k) != v}
                    if fields:
                        db[name].update_one({'_id': row['_id'], 'user_id':uid}, {'$set':fields}, session=session)


def install(b):
    @b.app.post('/api/bank/hybrid')
    @b.token_required
    def hybrid_center(user):
        uid = str(user['_id'])
        payload = request.get_json(silent=True)
        if bank.mode_for(b, uid) != 'live':
            return jsonify(message='Central indisponível.'), 403
        if not isinstance(payload, dict) or payload.get('action') not in ('preview','simulate','apply'):
            return jsonify(message='Ação inválida.'), 400
        apply = payload['action'] == 'apply'
        if apply and (not enabled() or payload.get('confirm') is not True):
            return jsonify(message='Aplicação bloqueada.'), 403
        db = b.db_manager.db
        try:
            before = snapshot(db, uid)
            plan, data, actions = preview(uid, before, Passport())
            if payload['action'] != 'preview':
                if plan['revision'] != payload.get('revision') or (apply and plan['issues']):
                    raise BankError('Prévia alterada ou incompleta. Consulte novamente.')
                decide(uid, plan, data, actions, payload.get('decisions'))
            if payload['action'] == 'simulate':
                plan = dict(projected=totals(uid, data, plan['start'], plan['end']))
            elif apply:
                with bank.exclusive(bank.Ledger(b, uid, 'live')):
                    persist(db, uid, before, data, plan)
                plan = dict(applied=True)
            result = jsonify(plan)
            result.headers['Cache-Control'] = 'private, no-store'
            return result
        except BankError as exc:
            return jsonify(message=str(exc)), 409
        except Exception:
            return jsonify(message='Não foi possível concluir. Atualize a central e confira os dados.'), 503
