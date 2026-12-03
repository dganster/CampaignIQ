"""Draft-scoped workflow choices; not source evidence or publication authority."""
import json
ROLE='monthly_market_selection_v1'
MARKETS=('Equities and options','Forex','Futures','Crypto')

def validate(markets):
    if not isinstance(markets,(list,tuple)) or not markets or any(type(m) is not str or m not in MARKETS for m in markets) or len(set(markets))!=len(markets):
        raise ValueError('Choose one or more supported markets')
    return [m for m in MARKETS if m in markets]

def encode(session,draft,markets):
    return json.dumps(dict(format=ROLE,account_id=session.account.account_id,draft_id=str(draft.id),
        year=draft.year,month=draft.month,markets=validate(markets)),sort_keys=True).encode()

def load(session,draft):
    try:raw=session.drafts.document(draft.id,ROLE)[2]
    except FileNotFoundError:return None
    body=json.loads(raw)
    markets=validate(body.get('markets'))
    if raw!=encode(session,draft,markets):raise ValueError('Saved market choices differ; no repair attempted')
    return markets
