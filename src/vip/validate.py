"""Evidence-to-model reconciliation, quarter/TTM calculations and comparable opportunities."""
from .engine import require, number, close, normalize, evidence

def reconcile(records, facts, as_of):
    evidence(records,as_of); by_id={r['id']:r for r in records}
    checked=[]
    for f in facts:
        r=by_id[f['evidence_id']]; raw=normalize(f['raw_value'],f['raw_unit'])
        families={'CNY_bn':('CNY','CNY_thousand','CNY_million','CNY_100m','CNY_bn'),'shares_bn':('shares','shares_100m','shares_bn'),'ratio':('ratio','percent'),'CNY/share':('CNY/share',),'GWh':('GWh',)}
        require(f['raw_unit'] in families[f['unit']],'raw/canonical dimension mismatch')
        require(f['unit']==r['unit'],'fact/evidence unit mismatch')
        require(f['period_end']==r['period_end'],'fact/evidence period mismatch')
        require(f['metric']==r['metric'] and f['scope']==r['scope'],'fact/evidence metric or scope mismatch')
        require(close(raw,r['value'],.0005) and close(f['value'],raw,.0005),'source conversion mismatch (possible 10x error)')
        require(r['grade']=='A','critical facts require primary-source evidence')
        checked.append(f['evidence_id'])
    require(bool(checked),'no reconciled facts')
    return checked

def quarter(cumulative, prior_cumulative):
    return number(cumulative,'cumulative')-number(prior_cumulative,'prior cumulative')

def ttm(last_annual,current_ytd,prior_ytd):
    return number(last_annual,'annual')+number(current_ytd,'current YTD')-number(prior_ytd,'prior YTD')

def opportunities(target, candidates, min_count=2):
    # Return comparison only. No invented probabilities, no claims about full portfolio risk.
    if len(candidates)<min_count:return {'status':'UNKNOWN','reason':'insufficient comparable alternatives'}
    for c in [target,*candidates]:
        if c.get('verified') is not True or not c.get('basis') or not all(k in c for k in ('currency','as_of','horizon','base_irr','stress_loss')):return {'status':'UNKNOWN','reason':'unverified comparable return or risk'}
        if any(c[k]!=target[k] for k in ('currency','as_of','horizon')):return {'status':'UNKNOWN','reason':'inconsistent comparison basis'}
        number(c['base_irr'],'base IRR'); require(0<=number(c['stress_loss'],'stress loss')<=1,'stress loss out of bounds')
    superior=[c.get('name','candidate') for c in candidates if c['base_irr']>target['base_irr'] and c['stress_loss']<=target['stress_loss']]
    return {'status':'FAIL' if superior else 'PASS','basis':{'dominant_candidates':superior,'method':'base return/stress loss dominance only; not a complete utility ranking'}}
