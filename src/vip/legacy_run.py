"""Archived V2.1 pipeline for regression tests only. Do not use for V3 decisions."""
import json, sys, hashlib
from pathlib import Path
from datetime import date
from .engine import forecast, decide, check_actual, require, close, risk
from .validate import reconcile, opportunities
from .audit import audit_model
from .analytics import sensitivity, portfolio_stress
from . import MODEL_VERSION

def run(case):
    as_of=case['as_of']; actual=case['actual']; check_actual(actual)
    ids=reconcile(case['evidence'],case['facts'],as_of)
    # Every critical actual must be reconciled, not just an arbitrary subset.
    for key,val in actual.items():
        if type(val) in (int,float):
            require(any(f['metric']==key and close(f['value'],val,.0005) for f in case['facts']),f'unreconciled actual: {key}')
    models=case['scenarios']; require(set(models)=={'bear','base','bull','stress'},'four scenarios required')
    base=models['base']; require(as_of[:4]==str(base['base_year']),'base year mismatch')
    require(case.get('valuation_date_basis') in ('year_end_actual','year_end_approximation'),'disclose timing convention')
    if case['valuation_date_basis']=='year_end_actual':
        require(as_of==base['valuation_date'],'year-end actual date mismatch')
        for key in ('revenue','shares','equity'):
            require(close(base['base'][key],actual[key],.0005),f'actual/base mismatch: {key}')
    else:
        gap=(date.fromisoformat(base['valuation_date'])-date.fromisoformat(as_of)).days
        require(0<=gap<=31,'year-end approximation outside one month; use exact-date model')
    known_ids={r['id'] for r in case['evidence']}
    provenance=case['baseline_provenance']
    prov_keys=list(base['base'])+['bridge.'+k for k in base['bridge']]+['price']
    for policy_key in ('cash_policy','nwc_policy'):
        if base.get(policy_key) is not None:prov_keys.append(policy_key)
    for key in prov_keys:
        p=provenance[key]
        require(p['kind'] in ('actual','estimate','judgment') and bool(p['rationale']) and bool(p['evidence_ids']) and set(p['evidence_ids'])<=known_ids,f'missing opening provenance: {key}')
    for name in models:
        require(bool(case['scenario_rationales'][name]),f'missing scenario rationale: {name}')
    for m in models.values():
        for k in ('base','bridge','base_year','valuation_date','price','unit','share_unit','required_return','margin','minimum_cash'):
            require(m[k]==base[k],f'inconsistent scenario starting point: {k}')
        for k in ('cash_policy','nwc_policy'):
            require((k in m)==(k in base) and m.get(k)==base.get(k),f'inconsistent scenario starting point: {k}')
        for k in ('valuation_policy','buyback_policy','financing_policy'):
            require(k not in m,f'legacy V2.1 entry does not support P2-03 policy: {k}')
        require(not (isinstance(m.get('terminal'),dict) and 'convergence_check' in m['terminal']),
                'legacy V2.1 entry does not support P2-03 convergence_check')
    results={k:forecast(m) for k,m in models.items()}; b=results['base']; price=base['price']
    arithmetic={k:audit_model(models[k],v) for k,v in results.items()}
    require(results['stress']['valuation']['per_share']<=results['base']['valuation']['per_share'],'stress valuation exceeds base')
    require(results['bear']['valuation']['per_share']<=b['valuation']['per_share']<=results['bull']['valuation']['per_share'],'scenario ordering failed')
    checks=dict(case['judgments']); audit=case['audit']
    for key in ('quality','fatal_risk_absent'):
        c=checks[key]
        if c['status']!='UNKNOWN':
            basis=c['basis']; require(isinstance(basis,dict) and bool(basis.get('rationale')) and bool(basis.get('evidence_ids')) and set(basis['evidence_ids'])<=known_ids,f'unsupported judgment: {key}')
    evidence_status='PASS' if case.get('primary_sources_reviewed') is True else 'UNKNOWN'
    checks['evidence']={'status':evidence_status,'basis':ids}
    # External qualitative review remains explicit: code checks arithmetic, not authenticity.
    checks['audit']={'status':'PASS' if audit.get('reviewed') is True and audit.get('reviewer') and audit.get('findings') and audit.get('unresolved_material_errors') is False else 'UNKNOWN','basis':audit}
    checks['return']={'status':'PASS' if b['investor_irr']>=base['required_return'] else 'FAIL','basis':{'irr':b['investor_irr'],'threshold':base['required_return']}}
    checks['margin']={'status':'PASS' if price<=b['buy_ceiling'] else 'FAIL','basis':{'price':price,'ceiling':b['buy_ceiling']}}
    target={'name':'target','currency':'CNY','as_of':as_of,'horizon':10,'base_irr':b['investor_irr'],'stress_loss':max(0,min(1,1-results['stress']['valuation']['per_share']/price)),'verified':checks['audit']['status']=='PASS','basis':'shared forecast; stress intrinsic value loss proxy'}
    checks['opportunity']=opportunities(target,case.get('alternatives',[]))
    decision=decide({'held':case['held'],'checks':checks,'risk_policy':case['risk_policy']})
    return {'version':MODEL_VERSION,'input_sha256':hashlib.sha256(json.dumps(case,sort_keys=True,ensure_ascii=False).encode()).hexdigest(),'scenarios':results,'arithmetic_audit':arithmetic,'sensitivity':sensitivity(base,b,[.08,.09,.10,.11,.12],[.01,.02,.025,.03]),'gates':checks,'decision':decision,'warnings':['Year-end convention; approximation is not exact-date valuation.','Source and qualitative verification require independent review.','Stress intrinsic-value loss is not a maximum market drawdown.','No automatic trading.']}

def main(argv=None):
    args=sys.argv[1:] if argv is None else list(argv)
    try:
        case=json.loads(Path(args[0]).read_text(encoding='utf-8'))
        out=run(case);out['decision']={'action':'DEFER','reason':'Legacy V2.1 diagnostic only; use V3 run.py','automatic_trade':False};print(json.dumps(out,ensure_ascii=False,indent=2,allow_nan=False));return 0
    except (KeyError,ValueError,TypeError,ArithmeticError) as e:
        print(json.dumps({'decision':{'action':'DEFER','automatic_trade':False},'error':str(e)},ensure_ascii=False));return 2
if __name__=='__main__':
    sys.exit(main())
