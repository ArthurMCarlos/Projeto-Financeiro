"""Card preview only. No ledger writes or automatic bank sync keys."""
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from urllib.parse import urlencode
import re
import unicodedata

from pluggy_client import BankError, TZ, local_day, money


def normalized(value):
    return ' '.join(re.findall('[a-z0-9]+', unicodedata.normalize(
        'NFKD', value or '').encode('ascii', 'ignore').decode().lower()))


def issuer(label):
    name = normalized(label)
    found = {bank for token, bank in [('nubank','nubank'), ('nu pagamentos','nubank'),
                                     ('picpay','picpay'), ('itau','itau'), ('mercado pago','mercado pago')]
             if f' {token} ' in f' {name} '}
    return found.pop() if len(found) == 1 else None


def catalog(client):
    result = defaultdict(list)
    for item in client.items:
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', item):
            raise BankError('Conexão inválida')
        info = client.request('/items/' + item)
        if info.get('status') != 'UPDATED':
            raise BankError('Conexão desatualizada')
        rows = client.request('/accounts?' + urlencode({'itemId': item}))
        if (rows.get('totalPages') or 1) > 1:
            raise BankError('Catálogo incompleto')
        names = [issuer(a.get('name')) for a in rows['results'] if a.get('type') == 'BANK']
        names.append(issuer((info.get('connector') or {}).get('name')))
        banks = set(filter(None, names))
        if len(banks) != 1:
            raise BankError('Instituição ambígua')
        bank = banks.pop()
        for a in rows['results']:
            if a.get('type') == 'CREDIT' and a.get('subtype') == 'CREDIT_CARD' and a.get('currencyCode') == 'BRL':
                if issuer(a.get('name')) not in (None, bank):
                    raise BankError('Emissor divergente')
                result[bank].append(a['id'])
    if set(result) != {'itau','mercado pago','nubank','picpay'} or any(len(v) != 1 for v in result.values()):
        raise BankError('Cartões ambíguos')
    return {bank: ids[0] for bank, ids in result.items()}


def preview(client, remote, expenses, local_id=None, today=None):
    today = today or datetime.now(TZ).date()
    start = today - timedelta(days=89)
    existing = defaultdict(list)
    for row in expenses:
        if row.get('date') and row.get('expense'):
            existing[money(row['expense'])].append(row)
    suffix = '?' + urlencode(dict(accountId=remote, dateFrom=start, dateTo=today))
    seen, signatures, stats = set(), set(), Counter()
    for _ in range(100):
        page = client.request('/v2/transactions' + suffix)
        for tx in page['results']:
            if tx.get('accountId') != remote or not tx.get('id'):
                raise BankError('Resposta inválida')
            if tx['id'] in seen:
                stats['repeat_id'] += 1
                continue
            seen.add(tx['id'])
            day = local_day(tx['date'])
            if not start <= day <= today:
                stats['outside'] += 1
                continue
            if tx.get('type') == 'CREDIT':
                stats['credits'] += 1
                continue
            amount = money(tx.get('amountInAccountCurrency') if tx.get('amountInAccountCurrency') is not None else tx['amount'])
            if tx.get('type') != 'DEBIT' or tx.get('status') not in ('POSTED','PENDING') or amount <= 0:
                stats['other'] += 1
                continue
            stats[tx['status']] += 1
            meta = tx.get('creditCardMetadata') or {}
            total = int(meta.get('totalInstallments') or 0)
            number = int(meta.get('installmentNumber') or 0)
            if total > 1:
                stats['installments'] += 1
                if 0 < number < total:
                    stats['unfinished'] += 1
            elif not total:
                stats['unspecified'] += 1
            title = normalized(tx.get('description'))
            signature = (day, amount, title, number, total)
            if title and signature in signatures:
                stats['repeat_signature'] += 1
            signatures.add(signature)
            candidates = []
            for row in existing[amount]:
                gap = abs((day - date.fromisoformat(row['date'][:10])).days)
                if gap > 3:
                    continue
                same = local_id and str(row.get('account_id')) == local_id
                name = normalized(row.get('reason'))
                if same and not gap and title and title == name:
                    candidates.append(0)
                elif same:
                    candidates.append(1)
                elif not gap or (title and title == name):
                    candidates.append(2)
            if candidates:
                stats[('exact','same_card','other_account')[min(candidates)]] += 1
        suffix = page.get('next')
        if not suffix:
            return dict(stats)
        if not isinstance(suffix, str) or not suffix.startswith('?'):
            break
    raise BankError('Consulta incompleta')
