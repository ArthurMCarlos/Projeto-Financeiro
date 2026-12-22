"""Leitura pessoal do Pluggy Passport. O simulador nunca chama a rede."""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, date, timedelta, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode
from urllib.request import Request, build_opener, HTTPRedirectHandler
from urllib.error import HTTPError, URLError
import pytz

TZ = pytz.timezone('America/Sao_Paulo')


class BankError(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def money(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or abs(number) >= 10**14:
            raise InvalidOperation()
        return float(number.quantize(Decimal('0.01')))
    except InvalidOperation:
        raise BankError('O banco enviou um valor inválido.') from None


def local_day(value):
    if len(value) == 10:
        return date.fromisoformat(value)
    stamp = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if not stamp.tzinfo:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(TZ).date()


def normalize(row, account_id, *, status='POSTED'):
    if row.get('accountId') != account_id or row.get('status') != status:
        return None
    if row.get('currencyCode') not in ('BRL', None) or row.get('type') not in ('CREDIT', 'DEBIT'):
        return None
    amount = abs(money(row['amount']))
    if not amount or not row.get('id'):
        return None
    payment = row.get('paymentData') or {}
    def owner(side):
        doc = (payment.get(side) or {}).get('documentNumber') or {}
        return doc.get('value') if isinstance(doc, dict) else None
    payer = owner('payer')
    return dict(key=str(row.get('providerId') or row['id']), day=local_day(row['date']).isoformat(),
                value=amount if row['type'] == 'CREDIT' else -amount,
                name=str(row.get('description') or 'Movimentação bancária')[:180],
                own=bool(payer and re.fullmatch(r'\d{11}|\d{14}', str(payer)) and payer == owner('receiver')))


class Passport:
    def __init__(self):
        self.pending = {}
        self.items = list(dict.fromkeys(i.strip() for i in os.getenv('PLUGGY_ITEM_IDS', '').split(',') if i.strip()))
        client = os.getenv('PLUGGY_CLIENT_ID')
        secret = os.getenv('PLUGGY_CLIENT_SECRET')
        if not client or not secret or not self.items:
            raise BankError('Configure as credenciais e as conexões do Passport no servidor.')
        self.opener = build_opener(NoRedirect())
        self.key = self.request('/auth', {'clientId': client, 'clientSecret': secret}).get('apiKey')
        if not self.key:
            raise BankError('Autenticação recusada pelo Meu Pluggy.')

    def request(self, path, body=None):
        headers = {'Accept': 'application/json'}
        if body is not None:
            headers['Content-Type'] = 'application/json'
        else:
            headers['X-API-KEY'] = self.key
        req = Request('https://api.pluggy.ai' + path, json.dumps(body).encode() if body else None, headers)
        try:
            with self.opener.open(req, timeout=12) as response:
                return json.load(response)
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise BankError('Confira as credenciais e autorizações no Meu Pluggy.') from None
            if exc.code == 429:
                raise BankError('Limite de consultas atingido. Tente mais tarde.') from None
            raise BankError('O Meu Pluggy não conseguiu atender a consulta.') from None
        except (URLError, OSError, ValueError):
            raise BankError('Falha ao consultar o Meu Pluggy. Tente novamente.') from None

    def _institution(self, item):
        result = {}
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', item):
            raise BankError('Identificador de conexão inválido.')
        info = self.request('/items/' + item)
        if info.get('status') in ('LOGIN_ERROR', 'WAITING_USER_INPUT', 'OUTDATED'):
            raise BankError('Atualize sua autorização ou conexão no Meu Pluggy.')
        bank = (info.get('connector') or {}).get('name', 'Banco')
        for number in range(1, 101):
            page = self.request('/accounts?' + urlencode({'itemId': item, 'page': number}))
            for acc in page['results']:
                if acc.get('type') != 'BANK' or acc.get('currencyCode') != 'BRL':
                    continue
                last = re.sub(r'\D', '', str(acc.get('number') or ''))[-4:]
                label = f"{bank} · {acc.get('name') or 'Conta'}"
                result[acc['id']] = dict(name=label + (' ••' + last if last else ''),
                                         source_at=info.get('lastUpdatedAt'),
                                         account_at=acc.get('updatedAt'),
                                         source_status=info.get('status'),
                                         balance=money(acc['balance']),
                                         type='poupanca' if acc.get('subtype') == 'SAVINGS_ACCOUNT' else 'corrente')
            if number >= int(page.get('totalPages') or 1):
                return result
        raise BankError('Lista de contas incompleta.')

    def accounts(self):
        with ThreadPoolExecutor(max_workers=4) as pool:
            return {k:v for group in pool.map(self._institution, self.items) for k,v in group.items()}

    def transactions(self, account_id, today):
        suffix = '?' + urlencode({'accountId': account_id, 'dateFrom': today - timedelta(days=89), 'dateTo': today})
        rows, waiting, posted = [], {}, set()
        for _ in range(100):
            page = self.request('/v2/transactions' + suffix)
            for entry in page['results']:
                pending = entry.get('status') == 'PENDING'
                row = normalize(entry, account_id, status='PENDING' if pending else 'POSTED')
                if row:
                    if pending:
                        if (today - timedelta(days=89)).isoformat() <= row['day'] <= today.isoformat():
                            waiting[row['key']] = dict(day=row['day'], name=row['name'], value=row['value'])
                    else:
                        posted.add(row['key'])
                        rows.append(row)
            suffix = page.get('next')
            if not suffix:
                self.pending[account_id] = [v for k,v in waiting.items() if k not in posted]
                return rows
            if not isinstance(suffix, str) or not suffix.startswith('?'):
                break
        raise BankError('Consulta incompleta. Nenhuma atualização aplicada.')


class Demo:
    def accounts(self):
        return {'demo-main': dict(name='Banco Aurora · Simulação', type='corrente', balance=3850.50),
                'demo-save': dict(name='Banco Horizonte · Simulação', type='poupanca', balance=1400)}

    def transactions(self, account_id, today):
        def row(key, day, value, name, own=False):
            return dict(key=key, day=day.isoformat(), value=value, name=name, own=own)
        if account_id == 'demo-save':
            return [row('pix-in', today, 400, 'Pix entre contas', True)]
        rows = [row('pix-out', today, -400, 'Pix entre contas', True),
                row('pay', today, 4500, 'Salário'),
                row('meal', today, -54.90, 'iFood'),
                row('ride', today, -22.70, 'Uber')]
        month = today.replace(day=1)
        for n in range(3):
            rows.append(row('stream-' + str(month), month, -39.90, 'Netflix'))
            rows.append(row('energy-' + str(month), month, -110 - month.month * 3, 'Energia elétrica'))
            month = (month - timedelta(days=1)).replace(day=1)
        return rows
