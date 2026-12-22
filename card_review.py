"""On-demand card review. Only decisions are persisted, never card transactions."""
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode

from flask import jsonify, request
from itsdangerous import BadSignature, URLSafeTimedSerializer
from pymongo.errors import DuplicateKeyError

from bank_sync import clean, classify, digest, mode_for
from pluggy_client import BankError, Passport, TZ, local_day, money


def read_item(client, item, start, today):
    if not re.fullmatch(r'[a-zA-Z0-9_-]+', item):
        raise BankError('Conexão inválida.')
    reply = client.request('/accounts?' + urlencode({'itemId': item}))
    if (reply.get('totalPages') or 1) > 1:
        raise BankError('Lista incompleta.')
    accounts = reply['results']
    names = ' '.join(clean(a.get('name') or '') for a in accounts if a.get('type') == 'BANK')
    bank = next((label for key, label in [('itau','Itaú'), ('nu pagamentos','Nubank'),
                  ('nubank','Nubank'), ('picpay','PicPay'), ('mercado pago','Mercado Pago')]
                 if key in names), 'Cartão')
    cards = []
    for a in accounts:
        if a.get('type') != 'CREDIT' or a.get('subtype') != 'CREDIT_CARD' or a.get('currencyCode') != 'BRL':
            continue
        remote = a['id']
        key = digest('live', remote)
        suffix = '?' + urlencode(dict(accountId=remote, dateFrom=start, dateTo=today))
        rows = {}
        for _ in range(100):
            page = client.request('/v2/transactions' + suffix)
            for tx in page['results']:
                if tx.get('accountId') != remote or not tx.get('id'):
                    raise BankError('Resposta incompleta.')
                day = local_day(tx['date'])
                if not start <= day <= today:
                    continue
                amount = tx.get('amountInAccountCurrency')
                if amount is None and tx.get('currencyCode') not in (None,'BRL'):
                    raise BankError('Sem conversão em reais.')
                value = abs(money(amount if amount is not None else tx['amount']))
                credit = tx.get('type') == 'CREDIT'
                if tx.get('type') not in ('CREDIT','DEBIT') or tx.get('status') not in ('POSTED','PENDING'):
                    raise BankError('Tipo de lançamento indisponível.')
                title = str(tx.get('description') or 'Movimentação')[:180]
                meta = tx.get('creditCardMetadata') or {}
                total = int(meta.get('totalInstallments') or 0)
                n = int(meta.get('installmentNumber') or 0)
                ref = digest(key, str(tx['id']), str(value), str(credit))
                rows[ref] = dict(ref=ref, identity=digest(key, str(tx['id'])), card=key, day=day.isoformat(), title=title, amount=value,
                                 pending=tx['status']=='PENDING', credit=credit, number=n, total=total)
            suffix = page.get('next')
            if not suffix:
                break
            if not isinstance(suffix, str) or not suffix.startswith('?'):
                raise BankError('Paginação inválida.')
        else:
            raise BankError('Consulta incompleta.')
        limits = a.get('creditData') or {}
        cards.append(dict(key=key, bank=bank, rows=list(rows.values()),
                          limit=limits.get('creditLimit'), available=limits.get('availableCreditLimit')))
    return cards


def compare(rows, accounts, expenses, categories, linked):
    by_amount = defaultdict(list)
    for entry in expenses:
        if entry.get('date') and entry.get('expense'):
            by_amount[money(entry['expense'])].append(entry)
    for row in rows:
        name = clean(row['title'])
        row['matches'] = []
        row['suggested'] = ''
        if row['credit']:
            row['payment'] = bool(re.search(r'\b(pagamento|pgto|pagto|fatura|payment)\b', name))
            row['bills'] = []
        for entry in by_amount[row['amount']]:
            try:
                gap = abs((date.fromisoformat(row['day']) - date.fromisoformat(entry['date'][:10])).days)
            except (TypeError, ValueError):
                continue
            account = str(entry.get('account_id') or '')
            same = account == linked.get(row['card'])
            reason = entry.get('reason') or ''
            if row['credit']:
                if gap <= 3 and re.search(r'\b(fatura|cartao)\b', clean(reason)):
                    row['bills'].append(dict(day=entry['date'][:10], title=reason,
                        account=accounts.get(account, 'Sem conta')))
                continue
            equal = bool(name and clean(reason) == name)
            if gap > 3 or (not same and gap and not equal):
                continue
            row['matches'].append(dict(id=str(entry['_id']), title=reason, day=entry['date'][:10],
                account=accounts.get(account, 'Sem conta'), exact=bool(same and equal and not gap),
                same=same, manual=not entry.get('bank_ref'), category=str(entry.get('category_id') or '')))
        if row['credit']:
            continue
        row['matches'].sort(key=lambda m: (not m['exact'], not m['same'], m['day'] != row['day']))
        row['suggested'] = classify(row['title'], categories, {})
        if len(row['matches']) == 1 and row['matches'][0]['exact']:
            row['suggested'] = row['matches'][0]['category'] or row['suggested']


def review(b, uid, signer):
    today = datetime.now(TZ).date()
    start = today - timedelta(days=89)
    client = Passport()
    cards, errors = [], []
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(read_item, client, item, start, today) for item in client.items]
        for i, job in enumerate(jobs, 1):
            try:
                result = job.result()
                if not result:
                    errors.append(f'Conexão {i} sem cartão em reais.')
                cards.extend(result)
            except Exception:
                errors.append(f'Não foi possível consultar a conexão {i}. Tente novamente.')
    accounts = list(b.user_rows(uid, 'accounts'))
    names = {str(a['_id']):a['name'] for a in accounts}
    linked = {a['card_preview_key']:str(a['_id']) for a in accounts
              if a.get('card_preview_key') and a.get('type') == 'cartao'}
    choices = {str(c['_id']):c['name'] for c in b.user_rows(uid, 'categories')}
    rows = []
    for card in cards:
        card['local'] = names.get(linked.get(card['key']))
        rows.extend(card.pop('rows'))
    compare(rows, names, b.user_rows(uid,'transactions'), {clean(v):k for k,v in choices.items()}, linked)
    saved = {r['ref']:r for r in b.user_rows(uid,'card_reviews',ref={'$in':[r['ref'] for r in rows]})}
    for row in rows:
        old = saved.get(row['ref'], {})
        ids = [m['id'] for m in row['matches']]
        row['token'] = signer.dumps([uid, row['ref'], row['credit'], ids])
        row['version'] = old.get('version', 0)
        decision = old.get('decision', '')
        if decision == 'duplicate' and old.get('match') not in ids:
            decision = ''
        if decision == 'keep' and old.get('category') not in choices:
            decision = ''
        row.update(decision=decision, match=old.get('match',''), category=old.get('category',row['suggested']))
    return dict(cards=cards, rows=sorted(rows,key=lambda r:r['day'],reverse=True), categories=choices,
                start=start.isoformat(), end=today.isoformat(), errors=errors)


def save(b, uid, signer, data):
    try:
        owner, ref, credit, ids = signer.loads(data.get('token') or '', max_age=86400)
    except (BadSignature, TypeError, ValueError, AttributeError):
        raise BankError('Reabra a Central para atualizar a consulta.')
    if owner != uid:
        raise BankError('Revisão indisponível.')
    action = data.get('decision')
    allowed = ('', 'payment', 'refund', 'other') if credit else ('', 'duplicate', 'keep', 'ignore')
    if action not in allowed:
        raise BankError('Decisão inválida.')
    match = data.get('match') if action == 'duplicate' else ''
    category = data.get('category') if action == 'keep' else ''
    if action == 'duplicate' and (match not in ids or not any(str(e['_id']) == match for e in b.user_rows(uid,'transactions'))):
        raise BankError('Escolha uma despesa correspondente.')
    if action == 'keep' and not any(str(c['_id']) == category for c in b.user_rows(uid,'categories')):
        raise BankError('Escolha uma categoria válida.')
    version = data.get('version')
    if type(version) is not int or version < 0:
        raise BankError('Versão inválida.')
    coll = b.db_manager.db.card_reviews
    try:
        result = coll.update_one(dict(_id=digest(uid,ref), user_id=uid, version=version),
            {'$set':dict(ref=ref, decision=action, match=match, category=category,
                         updated_at=datetime.now(timezone.utc)), '$inc':{'version':1}}, upsert=version==0)
    except DuplicateKeyError:
        raise BankError('Conflito de revisão. Atualize a consulta e confira se a despesa já foi vinculada.')
    if result is None or not (result.matched_count or result.upserted_id):
        raise BankError('Revisão alterada em outra aba. Atualize a consulta.')
    return dict(version=version+1)


def install(b):
    signer = URLSafeTimedSerializer(b.app.config['SECRET_KEY'],salt='fluxy-card-review')
    @b.app.route('/api/bank/cards', methods=['POST'])
    @b.token_required
    def card_center(user):
        uid = str(user['_id'])
        if mode_for(b,uid) != 'live':
            return jsonify(message='Central indisponível.'),403
        data = request.get_json(silent=True)
        if not isinstance(data,dict) or data.get('action') not in ('review','save'):
            return jsonify(message='Ação inválida.'),400
        try:
            response = jsonify(review(b,uid,signer) if data['action']=='review' else save(b,uid,signer,data))
            response.headers['Cache-Control'] = 'private, no-store'
            return response
        except BankError as exc:
            return jsonify(message=str(exc)),409
        except Exception:
            return jsonify(message='Não foi possível concluir a revisão. Tente novamente.'),503
