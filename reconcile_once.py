"""Single reviewed ledger repair. No remote control or public endpoint."""
import os
from datetime import datetime, timezone
import hybrid as h
import bank_sync as b

FIRST, LAST = '2026-09-24', '2026-12-22'
SOURCE = '139c22c93f6e5c10cd5c086365408417adccfaae86958cc64cf3849011de5b41'
FEED = '121b231a01abd2896fa148af789a9b8bf9b2885dbb3ebeaf6c588397eaf283d8'
RESULT = '91c9a5e7eec6015505914e75daf73abf1f1a02530db58b205a70e4db6c24d590'


def require(ok, stage):
    if not ok:
        raise ValueError(stage)


def stamp(state):
    ignored = {'bank_checked', 'bank_sync', 'bank_review', 'updated_at'}
    return h.revision({k: [{f:v for f,v in r.items() if k != 'accounts' or f not in ignored}
                           for r in sorted(state[k], key=lambda r:str(r['_id']))] for k in h.TABLES})


def active(state):
    return {a['bank_key']:str(a['_id']) for a in state['accounts']
            if a.get('bank_active') and a.get('bank_mode') == 'live'}


def entries(state):
    return [r for k in ('transactions','incomes') for r in state[k]
            if FIRST <= (r.get('date') or '') <= LAST and r.get('account_id') in active_ids(state)]


def active_ids(state):
    return set(active(state).values())


def cents(r):
    return round(100*(r.get('amount',0)+r.get('income',0)-r.get('expense',0)))


def build(uid, before, client):
    require(stamp(before) == SOURCE, 'source')
    keys = active(before)
    require(len(keys)==4, 'accounts')
    feed = {}
    catalog = client.accounts()
    for remote in catalog:
        key = b.digest('live',remote)
        if key not in keys:
            continue
        require(next(a['balance'] for a in before['accounts'] if str(a['_id'])==keys[key])==catalog[remote]['balance'],'balance')
        for e in client.transactions(remote, datetime.fromisoformat(LAST).date()):
            ref = b.digest(key,e['key'])
            require(ref not in feed and FIRST<=e['day']<=LAST, 'range')
            feed[ref] = (keys[key],e['day'],round(100*e['value']),e['name'])
    require(len(feed)==270 and h.revision(feed)==FEED, 'feed')
    box = h.Sandbox(before)
    data = box.memory_storage
    rows = entries(data)
    existing = {r['bank_ref']:r for r in rows if r.get('bank_ref')}
    require(len(existing)==176 and existing.keys() <= feed.keys(),'existing')
    manual = [r for r in rows if not r.get('bank_ref')]
    missing = sorted(feed.keys()-existing.keys(),key=lambda k:(feed[k][1],k))
    def gap(r,day):
        return abs((datetime.fromisoformat(r['date'])-datetime.fromisoformat(day)).days)
    def options(ref):
        account,day,n,_ = feed[ref]
        return sorted([r for r in manual if r['account_id']==account and cents(r)==n and gap(r,day)<=2],
                      key=lambda r:(gap(r,day),str(r['_id'])))
    # Resolve closest pairs first, never claim a manual entry twice.
    order = sorted(missing,key=lambda k:gap(options(k)[0],feed[k][1]))
    internal = []
    for ref in order:
        account,day,n,title = feed[ref]
        choices = options(ref)
        text = b.clean(title)
        own = any(text.startswith(p) and b.digest(text[len(p):])==os.getenv('PLUGGY_HOLDER_SIGNATURE')
                  for p in ('pix enviado ','pix recebido '))
        field = 'source' if n>0 else 'reason'
        if not choices or text.startswith('pagamento de pix qr code') and day==FIRST:
            r = dict(_id=h.ObjectId(b.digest(uid,ref)[:24]),user_id=uid,account_id=account,
                     reason=title,expense=-n/100,income=0,current_value=0,created_at=datetime.fromisoformat(day))
            require(n<0,'extra')
            cats = {b.clean(c['name']):str(c['_id']) for c in data['categories']}
            r['category_id'] = b.classify(title,cats,{})
            data['transactions'].append(r)
        else:
            r = choices[0]
            manual.remove(r)
            r['manual_original'] = {k:r[k] for k in (field,'date','month') if k in r}
        r.update(bank_ref=ref,date=day,month=day[:7],bank_description=title)
        if n<0:
            r['bank_category']=r.get('category_id')
        if own:
            r[field]=title
            internal.append(r)
        existing[ref]=r
    require(len(internal)==12,'holder')
    for r in internal:
        if cents(r)>0:
            continue
        matches=[s for s in existing.values() if s['date']==r['date'] and cents(s)==-cents(r)
                 and s['account_id']!=r['account_id']]
        require(len(matches)==1,'counterpart')
        other=matches[0]
        if b.clean(other['source'])=='pix recebido':
            r['hybrid_pair'],other['hybrid_pair']=other['bank_ref'],r['bank_ref']
    linked = [r for r in entries(data) if r.get('bank_ref')]
    require(len(linked)==len(feed) and all(feed[r['bank_ref']][:3]==(r['account_id'],r['date'],cents(r))
                                           for r in linked),'coverage')
    ex,inc,history,pending=b.transfer_view(uid,data['transactions'],data['incomes'],data['accounts'],data['transfers'])
    require(not any(r in ex+inc for r in internal),'transfer')
    for a in data['accounts']:
        if str(a['_id']) in keys.values():
            a['bank_review']=[q for q in a.get('bank_review',[]) if not FIRST<=q['day']<=LAST]
            a['initial_balance']=h.money(a['balance']-box.account_activity(uid,str(a['_id'])))
    require(stamp(data)==RESULT,'result')
    return data

def commit(db,uid,before,after):
    from bson import BSON, Binary
    with db.client.start_session() as session, session.start_transaction():
        require(h.snapshot(db,uid,session)==before,'changed')
        db.hybrid_runs.insert_one(dict(_id=b.digest(uid,FIRST,LAST,'repair'),user_id=uid,
            start=FIRST,end=LAST,original=Binary(BSON.encode(before)),result=RESULT),session=session)
        for table in ('accounts','transactions','incomes'):
            old={r['_id']:r for r in before[table]}
            for r in after[table]:
                prev=old.get(r['_id'])
                if prev==r:
                    continue
                require(r['user_id']==uid,'owner')
                if table=='accounts':
                    require(prev and str(r['_id']) in active_ids(before) and prev['balance']==r['balance'],'balance')
                else:
                    for doc in (prev,r):
                        if doc:
                            require(FIRST<=doc['date']<=LAST and doc['account_id'] in active_ids(before),'boundary')
                if not prev:
                    db[table].insert_one(r,session=session)
                else:
                    result=db[table].replace_one({'_id':r['_id'],'user_id':uid},r,session=session)
                    require(result.matched_count==1,'conflict')
        require(stamp(h.snapshot(db,uid,session))==RESULT,'verify')


def execute(app):
    uid=os.getenv('PLUGGY_OWNER_ID')
    if not os.getenv('RENDER') or b.mode_for(app,uid)!='live' or datetime.now(timezone.utc)>=datetime(2026,12,23,13,tzinfo=timezone.utc):
        return
    db=app.db_manager.db
    try:
        with b.exclusive(b.Ledger(app,uid,'live')):
            before=h.snapshot(db,uid)
            if stamp(before)==RESULT:
                print('Ledger90 already complete',flush=True)
                return
            after=build(uid,before,h.Passport())
            commit(db,uid,before,after)
            require(stamp(h.snapshot(db,uid))==RESULT,'postcommit')
            print('Ledger90 committed and verified',flush=True)
    except Exception as exc:
        stage=str(exc) if type(exc)==ValueError and str(exc) in ('feed','source','result','changed','range','verify','postcommit','balance') else type(exc).__name__
        print('Ledger90 stopped',stage,flush=True)
