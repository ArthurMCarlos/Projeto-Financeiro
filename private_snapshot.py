"""Short-lived owner export, encrypted for an offline recipient."""
import gzip
import hashlib
import os
import subprocess
import tempfile
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from bson import BSON
from flask import request, Response
from bank_sync import mode_for, digest
from pluggy_client import Passport, normalize

RECIPIENT = """-----BEGIN CERTIFICATE-----
MIIDszCCAhugAwIBAgIJAKEz5icpP8HNMA0GCSqGSIb3DQEBCwUAMBkxFzAVBgNV
BAMTDkZsdXh5IFNuYXBzaG90MB4XDTI2MTIyMTEyNDkyMloXDTM2MTIyMjEyNDky
MlowGTEXMBUGA1UEAxMORmx1eHkgU25hcHNob3QwggGiMA0GCSqGSIb3DQEBAQUA
A4IBjwAwggGKAoIBgQC2eFX/mF+Srh2Nt8AkM91k6Z467xBTORc+tdoawi/FJwyX
WyWi7L5CobM5cqQH+75mvLhweK2OSbg8/8AXPSz/lpQzoy0wZNTgHTwwS1KaV2HM
xsVEB4smpi16+u71zPAA2tJavL+Ms5i4alW2s3aWOYrTTJAapRT0BKRTaGdPUdEz
LAOwVdlCEDPPVFeluovznF7dV4Olb4IMijoojHdcaiDML+sIz2/gqqSTiCuTDKgN
k1n6zsIqHVDJMvMkNba25kp7G08cz9FuBu7u5kh3XtwBFec+szAq6tRXy/82ywj9
K7S0NAWpq2gfqTEQS730BQJPTNp6z9j95Z6SSfZwJm4BqNhmbVqcRYwlQWGb61oz
NoK4fguEAbUU46CbVMKj1CITJR3jxm/Wtfkc9ZaJk+uTaLuxFcp6yim8N+45uNbp
I5bcv3eBDaQl75xslE7Jjy5oA9cXLWjKUFw7GmT38rVsQRzP2WP3yKq4ol5fv/bM
AldgfgmqnKarzNl8dsECAwEAATANBgkqhkiG9w0BAQsFAAOCAYEAExMKYPx1jazk
tJvwY3YQ3MQSzzVKgoGxlpfVFCjTfJUkzbYRFpufTCRrG4mAfEaHTL98dBdnwIMq
ygGlle55mO33MprpDAWk7ENPnc68U6V/tV8UXNFtJKBNqV9U/AkdvhYEEWmblLDt
xCAAWyM9AsejzY2AcW7hbk+cSYg6FplCMJ82J2brjBmnOXdLqFlyzLMcHJlPGu8l
mQzAEVCUdREiEr4mVN9nAQiJgR5lqC9B1xgUJW/SQT3VQYFRzwgtgpKocjo3kO/f
F4L2MK7fVejdRMIWHNI+cIeds0OkwLTO0RhkRmsekSdRHeseak7wKqtKZfvMISz+
pShyU3eRBP2QyTXpldjDmEl5umxN+W+qfnkbMPGSkA66yXGx1xlfmNZJVxLGsx7B
v2qL/xS1VcPfvdfGWNziLruqPvhrC7q/6xL8JVBVt62LBSHWWPpwkAeWtX0ONVne
oGCYctJ17yncnnc0S/cX6NZdqbwQKp9tkBlsbNrH9qVAbYMBORir
-----END CERTIFICATE-----
"""


def seal(payload):
    content = BSON.encode(payload)
    data = gzip.compress(hashlib.sha256(content).digest()+content)
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder,'public.pem')
        with open(path,'w') as cert:
            cert.write(RECIPIENT)
        return subprocess.run(['openssl','cms','-encrypt','-binary','-outform','DER',
                               '-aes-256-cbc',path],input=data,capture_output=True,
                               check=True,timeout=10).stdout


def capture(db, owner):
    uid = str(owner)
    names = [name for name in db.list_collection_names() if not name.startswith('system.')]
    docs = {}
    with db.client.start_session(snapshot=True) as session:
        for name in sorted(names):
            if name == 'users':
                query = {'_id':owner}
            elif name in ('bank_notifications','bank_sync_locks'):
                query = {'_id':uid}
            else:
                query = {'user_id':{'$in':[uid,owner]}}
            docs[name] = list(db[name].find(query, session=session))
            if len(docs[name]) != db[name].count_documents(query,session=session):
                raise ValueError('Count mismatch')
    if len(docs['users']) != 1 or not docs['accounts']:
        raise ValueError('Snapshot unavailable')
    return dict(collections=docs, rules={k:os.getenv(k,'') for k in
                ('PLUGGY_HOLDER_SIGNATURE','PLUGGY_CONFIRMED_LEGS')})


def history(db, uid, idx):
    client = Passport()
    item = client.items[idx]
    linked = {a['bank_key'] for a in db.accounts.find({'user_id':uid,'bank_active':True,'bank_mode':'live'})}
    catalog = client._institution(item)
    remote, meta = [(a,meta) for a,meta in catalog.items() if digest('live',a) in linked][0]
    suffix = '?' + urlencode(dict(accountId=remote))
    rows = []
    for _ in range(250):
        page = client.request('/v2/transactions'+suffix)
        for row in page['results']:
            if row.get('accountId') != remote:
                raise ValueError('Account mismatch')
            rows.append(dict(status=row.get('status'), entry=normalize(row,remote)))
        suffix = page.get('next')
        if not suffix:
            return dict(remote=remote,meta=meta,rows=rows)
        if not isinstance(suffix,str) or not suffix.startswith('?'):
            break
    raise ValueError('Incomplete history')


def extras(uid, idx):
    from datetime import timedelta
    from card_review import read_item
    from pluggy_client import TZ
    from urllib.parse import quote
    client=Passport()
    item=client.items[idx]
    today=datetime.now(TZ).date()
    start=today-timedelta(days=89)
    errors=[]
    def pages(path,params,kind):
        rows=[]
        try:
            for n in range(1,101):
                page=client.request(path+'?'+urlencode(dict(params,page=n)))
                rows.extend(page['results'])
                if n>=int(page.get('totalPages') or 1):
                    return rows
        except Exception as exc:
            errors.append(kind+' '+type(exc).__name__)
            return []
        errors.append(kind+' incomplete')
        return []
    try:
        cards=read_item(client,item,start,today)
    except Exception as exc:
        errors.append('cards '+type(exc).__name__)
        cards=[]
    accounts=pages('/accounts',dict(itemId=item),'limits')
    for card in cards:
        for acc in accounts:
            if digest('live',acc['id'])==card['key']:
                meta=acc.get('creditData') or {}
                card['limits']={k:meta.get(k) for k in ('creditLimit','availableCreditLimit','balanceDueDate')}
                card['bills']=pages('/bills',dict(accountId=acc['id']),'bills')
    investments=pages('/investments',dict(itemId=item),'investments')
    for inv in investments:
        path='/v2/investments/'+quote(inv['id'],safe='')+'/transactions'
        suffix='?'+urlencode(dict(dateFrom=start,dateTo=today))
        inv['movements']=[]
        try:
            for _ in range(50):
                part=client.request(path+suffix)
                inv['movements'].extend(part['results'])
                suffix=part.get('next')
                if not suffix:
                    break
                if not suffix.startswith('?'):
                    raise ValueError()
            else:
                errors.append('incomplete')
        except Exception as exc:
            errors.append('movements '+str(getattr(exc.__context__,'code',type(exc).__name__)))
    return dict(cards=cards, investments=investments, errors=errors,start=str(start),end=str(today))


def install(b):
    @b.app.post('/api/owner-snapshot/<int:index>')
    @b.token_required
    def export(user,index):
        uid = str(user['_id'])
        if time.time()>1797972360 or uid!=os.getenv('PLUGGY_OWNER_ID') or mode_for(b,uid)!='live' or index not in range(9):
            return '',403
        try:
            db=b.db_manager.db
            data = capture(db,user['_id']) if index==0 else history(db,uid,index-1) if index<=4 else extras(uid,index-5)
            blob = seal(dict(data,uid=uid,index=index,at=datetime.now(timezone.utc).isoformat()))
            return Response(blob,mimetype='application/octet-stream',headers={'Cache-Control':'private,no-store'})
        except Exception as exc:
            print('Snapshot unavailable', index, type(exc).__name__,flush=True)
            return '',503
