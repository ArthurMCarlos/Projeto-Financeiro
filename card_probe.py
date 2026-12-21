"""Read-only inventory. Never print API responses, IDs or financial values."""
import re
import unicodedata
from urllib.parse import urlencode

from pluggy_client import Passport


def fields(data, keys):
    return ','.join(k for k in keys.split() if data.get(k) not in (None, '', [], {})) or '-'


def inventory(client):
    for index, item in enumerate(client.items, 1):
        prefix = f'CardInventory #{index}'
        try:
            if not re.fullmatch(r'[a-zA-Z0-9_-]+', item):
                raise ValueError()
            info = client.request('/items/' + item)
            accounts = []
            page = 1
            while True:
                result = client.request('/accounts?' + urlencode(dict(itemId=item, page=page)))
                accounts.extend(result['results'])
                if page >= int(result.get('totalPages') or 1):
                    break
                page += 1
            labels = [(info.get('connector') or {}).get('name')] + [a.get('name') for a in accounts]
            text = unicodedata.normalize('NFKD', ' '.join(filter(None, labels))).encode('ascii','ignore').decode().lower()
            bank = next((name for name in ('nubank','nu pagamentos','picpay','mercado pago','itau') if name in text), 'unknown')
            status = info.get('status')
            if status not in ('UPDATED','UPDATING','LOGIN_ERROR','WAITING_USER_INPUT','OUTDATED','PARTIAL_SUCCESS'):
                status = 'unknown'
            cards = [a for a in accounts if a.get('subtype') == 'CREDIT_CARD']
            other = sum(a.get('type') == 'CREDIT' and a not in cards for a in accounts)
            prefix += f' {bank} {status}'
            print(f'{prefix} accounts={len(accounts)} cards={len(cards)} other_credit={other}', flush=True)
            for n, card in enumerate(cards, 1):
                data = card.get('creditData') or {}
                available = fields(card, 'name marketingName number balance currencyCode updatedAt')
                credit = fields(data, 'brand level balanceCloseDate balanceDueDate availableCreditLimit creditLimit minimumPayment status holderType isLimitFlexible')
                bills = 'unavailable'
                try:
                    result = client.request('/bills?' + urlencode(dict(accountId=card['id'])))
                    rows = result['results']
                    present = {k: v for row in rows for k, v in row.items() if v is not None}
                    bills = 'empty' if not rows else 'present:' + fields(present, 'dueDate billClosingDate totalAmount minimumPaymentAmount allowsInstallments financeCharges payments')
                except Exception:
                    pass
                print(f'{prefix} card={n} fields={available} credit={credit} bills={bills}', flush=True)
        except Exception:
            print(prefix + ' query failed', flush=True)


def run():
    try:
        inventory(Passport())
    except Exception:
        print('CardInventory authentication/configuration unavailable', flush=True)


def once():
    import os
    import time
    if time.time() > 1797878355:
        return
    try:
        os.mkdir('/tmp/fluxy-card-inventory-1797876555', 0o700)
    except FileExistsError:
        return
    run()


if __name__ == '__main__':
    run()
