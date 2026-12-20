"""V3 production pipeline. Never trust booleans embedded in an LLM-generated case."""
import math
import re
from datetime import date
from .store import need,sha,canonical,day
from .providers import symbol_ok
from .data import snapshot,metrics,base_accounting_scope_errors
from .primary import verify_claim
from .independent import reconstruct
from .. import API_VERSION
from .. import engine as model_engine
from .. import audit as audit_module
from . import data as data_module
from . import providers as providers_module
from . import independent as independent_module
from ..engine import forecast,check_actual,close,decide
from ..audit import audit_model
from ..analytics import sensitivity,portfolio_stress,nwc_sensitivity,nwc_classification_sensitivity

ACTUAL=('revenue','cost','ocf','capex','assets','liabilities','equity','shares','net_income_parent','eps_basis_shares','eps')
SPLIT_NONOP_FIELDS=('cash_interest_income','dividend_received','equity_method_income',
                    'fair_value_change','disposal_gain','disposal_proceeds')
POLICY_KEYS=('cash_policy','nwc_policy','valuation_policy','buyback_policy','financing_policy')
NEGATIVE_DECLARATION_PHRASES=('not a financial','not financial','not a bank','non-financial','nonfinancial',
                              'non financial','non_financial','non-bank','nonbank','非金融','非银行')
PLACEHOLDER_DECLARATIONS={'unknown','n/a','na','none','null','other','其他','未知','不确定','待定',
                          '未披露','无','待确认','tbd'}
BENIGN_ZH_COMPOUNDS=('保险箱','保险柜','重组蛋白','重组人','重组疫苗','重组药物','重组质粒','重组DNA')
EXCLUDED_TERMS_ZH=('银行','保险','证券','券商','信托','金融','融资租赁','资产管理','基金管理','期货',
                   '基金','重组','重整','清算','清盘','破产','衍生品','复杂金融工具','资产证券化',
                   '小额贷款','典当','交易所')
EXCLUDED_TERMS_EN=re.compile(
    r'(?<![a-z])(?:'
    r'investment\s+banks?|commercial\s+banks?|banks?|banking|bankrupt\w*|'
    r'insurers?|insurance|reinsurance|securities|brokerages?|brokers?|broker-dealers?|'
    r'trusts?|financials?|financing|finance|fintech|'
    r'restructur\w*|reorganiz\w*|liquidat\w*|insolven\w*|'
    r'derivatives?|asset\s+managers?|asset\s+management|wealth\s+management|fund\s+management|'
    r'hedge\s+funds?|private\s+equity(?:\s+funds?)?|mutual\s+funds?|reits?|'
    r'financial\s+institutions?|credit\s+institutions?|lenders?|lending|pawnshops?|'
    r'stock\s+exchanges?|futures\s+exchanges?|payment\s+institutions?'
    r')(?![a-z])')


def model_applicability(case):
    """Explicit applicability for the going-concern non-financial 10-year FCFF model."""
    need(isinstance(case,dict),'case must be an object')
    parts=[];declared={}
    for key in ('company_type','industry'):
        if key in case and case[key] is not None:
            need(isinstance(case[key],str),key+' must be a string')
            value=case[key].strip()
            if value:
                parts.append(value);declared[key]=value
    if not parts:
        return {'status':'UNKNOWN','model':'ten_year_enterprise_fcff_dcf','declared':None,
                'declared_fields':{},'excluded_terms':[],
                'basis':'No company_type or industry declared; applicability to going-concern non-financial operating companies cannot be verified.'}
    meaningful=[]
    for value in parts:
        compact=re.sub(r'[^a-z0-9\u4e00-\u9fff]+','',value.lower())
        if compact not in PLACEHOLDER_DECLARATIONS:
            meaningful.append(value)
    if not meaningful:
        return {'status':'UNKNOWN','model':'ten_year_enterprise_fcff_dcf','declared':' ; '.join(parts),
                'declared_fields':declared,'excluded_terms':[],
                'basis':'Placeholder company_type/industry declaration; applicability cannot be verified.'}
    raw=' ; '.join(meaningful)
    probe=raw.lower().replace('\u2013','-').replace('\u2014','-').replace('\u2212','-').replace('\u00a0',' ')
    for compound in BENIGN_ZH_COMPOUNDS:
        probe=probe.replace(compound.lower(),' ')
    # Remove negated scopes such as "不涉及金融业务", "无银行、保险业务", "not a bank or insurance company".
    neg='不涉及|不从事|未涉及|没有|不含|不包括|无|not\b|no\b|without\b|excluding\b|except\b|非'
    probe=re.sub(r'\([^)]*(?:'+neg+r')[^)]*\)',' ',probe)
    probe=re.sub(r'（[^）]*(?:'+neg+r')[^）]*）',' ',probe)
    for pattern in (
        r'(?:不涉及|不从事|未涉及|没有|不含|不包括|无)(?:银行|保险|证券|信托|金融|融资|期货|基金)[^,，;；。]*',
        r'(?:不涉及|不从事|未涉及)[^,，;；。]*',
        r'\bnot\s+(?:a|an)?\s*[^,;.]*',
        r'\b(?:no|without|excluding|except)\s+[^,;.]*',
        r'\bnon[-\s_]?financials?\b', r'\bnon[-\s_]?banks?\b'):
        probe=re.sub(pattern,' ',probe)
    probe=probe.replace('非金融',' ').replace('非银行',' ')
    matched=[term for term in EXCLUDED_TERMS_ZH if term in probe]
    m=EXCLUDED_TERMS_EN.search(probe)
    if m:matched.append(m.group(0))
    if matched:
        return {'status':'NOT_APPLICABLE','model':'ten_year_enterprise_fcff_dcf','declared':raw,
                'declared_fields':declared,'excluded_terms':sorted(set(matched)),
                'basis':'Model supports going-concern non-financial operating companies only; declared financial, restructuring or complex-financial business is not applicable.'}
    return {'status':'APPLICABLE','model':'ten_year_enterprise_fcff_dcf','declared':raw,
            'declared_fields':declared,'excluded_terms':[],
            'basis':'Declared non-financial operating company; standard ten-year enterprise FCFF model applies subject to data and economic review.'}


def validate_falsification_conditions(value):
    if value is None:return []
    need(isinstance(value,list),'falsification_conditions must be a list')
    need(len(value)<=50,'too many falsification_conditions')
    out=[]
    for i,item in enumerate(value):
        need(isinstance(item,str) and item.strip(),f'falsification_conditions[{i}] must be a non-empty string')
        out.append(item.strip())
    return out


def _effective_debt_cap(policy):
    if not isinstance(policy,dict):return None
    allow=policy.get('allow_new_debt')
    if allow is False:return 0.0
    if allow is not True:return None
    limit=policy.get('max_annual_debt_increase')
    if limit is None:return math.inf
    if type(limit) not in (int,float) or not math.isfinite(limit) or limit<0:return None
    return float(limit)


def validate_scenario_policies(models,base_model):
    shared_keys=('base','bridge','base_year','valuation_date','price','unit','share_unit','required_return','margin','minimum_cash','terminal','wacc','exit_pe')
    base_fp=base_model.get('financing_policy')
    if base_fp is not None:need(isinstance(base_fp,dict),'financing_policy must be an object')
    base_cap=_effective_debt_cap(base_fp) if base_fp is not None else math.inf
    for name,model in models.items():
        for key in shared_keys:
            need(model.get(key)==base_model.get(key),'scenario starting point differs: '+key)
        for key in ('cash_policy','nwc_policy','valuation_policy','buyback_policy'):
            need((key in model)==(key in base_model) and model.get(key)==base_model.get(key),'scenario starting point differs: '+key)
        if name!='base' and base_fp is not None:
            sfp=model.get('financing_policy')
            need(isinstance(sfp,dict),'scenario financing_policy must be at least as restrictive as base: '+name)
            if base_cap is not None:
                sc=_effective_debt_cap(sfp)
                need(sc is not None and sc<=base_cap+1e-12,'scenario financing_policy must be at least as restrictive as base: '+name)


def required_provenance_keys(base_model,models=None):
    keys=list(base_model['base'])+['bridge.'+x for x in base_model['bridge']]+['price','wacc','terminal.growth','terminal.incremental_roic']
    terminal=base_model.get('terminal') or {}
    if 'convergence_check' in terminal:keys.append('terminal.convergence_check')
    vp=base_model.get('valuation_policy')
    mode=vp.get('mode') if isinstance(vp,dict) else 'parent_eps_pe'
    if mode=='parent_eps_pe':keys.append('exit_pe')
    for policy_key in POLICY_KEYS:
        if base_model.get(policy_key) is not None:keys.append(policy_key)
    if models is not None:
        base_fp=base_model.get('financing_policy')
        for name,model in models.items():
            if name!='base' and model.get('financing_policy')!=base_fp:
                keys.append('financing_policy.'+name)
    return list(dict.fromkeys(keys))


def missing_provenance_keys(case,bundle):
    provenance=case.get('baseline_provenance') or {}
    base_model=case['scenarios']['base'];models=case['scenarios'];known_ids=set(bundle.get('source_ids') or [])
    missing=[]
    for key in required_provenance_keys(base_model,models):
        entry=provenance.get(key,{}) if isinstance(provenance,dict) else {}
        if (not isinstance(entry,dict) or entry.get('kind') not in ('actual','estimate','judgment')
                or not entry.get('rationale') or not entry.get('evidence_ids')
                or not set(entry['evidence_ids'])<=known_ids):
            missing.append(key)
    return missing


def review_context(case,bundle):
    return {'case_sha256':sha(canonical(case)),'bundle_sha256':bundle['digest'],
            'model_formula_version':model_engine.MODEL_FORMULA_VERSION,
            'formula_versions':{'model':model_engine.MODEL_FORMULA_VERSION,
                                'nwc':model_engine.NWC_MAPPING_VERSION,
                                'cash':model_engine.CASH_POLICY_VERSION,
                                'buyback':model_engine.BUYBACK_POLICY_VERSION,
                                'valuation':model_engine.VALUATION_POLICY_VERSION,
                                'financing':model_engine.FINANCING_POLICY_VERSION},
            'audit_versions':{'decimal_reconstruction':independent_module.MODEL_FORMULA_VERSION,
                              'arithmetic_reconciliation':audit_module.FORMULA_VERSION},
            'data_versions':{'mapping':providers_module.MAPPING_VERSION,
                             'selection_policy':data_module.SELECTION_POLICY_VERSION,
                             'metrics':data_module.METRICS_VERSION,
                             'p2_fields':data_module.P2_FIELDS_VERSION},
            'api_version':API_VERSION}


def _nonop_cash_and_pretax(year):
    split=any(k in year for k in SPLIT_NONOP_FIELDS)
    if not split:
        ci=year.get('investment_income',0.0)
        return ci,ci
    ci=year.get('cash_interest_income',0.0);div=year.get('dividend_received',0.0)
    eq=year.get('equity_method_income',0.0);fv=year.get('fair_value_change',0.0)
    dg=year.get('disposal_gain',0.0);dp=year.get('disposal_proceeds',0.0)
    if 'cash_interest_income' not in year and 'investment_income' in year:
        ci=year.get('investment_income',0.0)-(eq+fv+dg)
    return ci+eq+fv+dg,ci+div+dp


def validate_stress(models,results):
    base_model=models['base'];stress_model=models['stress']
    base_years=base_model['years'];stress_years=stress_model['years']
    base_comp=all('nwc_components' in y for y in base_years)
    stress_comp=all('nwc_components' in y for y in stress_years)
    need(base_comp==stress_comp,'stress scenario must use the same NWC projection method as base')
    for b_y,s_y in zip(base_years,stress_years):
        year=s_y['year']
        msg=f'stress scenario must not be more optimistic than base in {year}'
        for key in ('volume_growth','price_growth','ebit_margin','da','payout','buyback','debt_change'):
            need(s_y.get(key,0.0)<=b_y.get(key,0.0)+1e-12,msg)
        for key in ('tax_rate','interest_rate','capex'):
            need(s_y.get(key,0.0)>=b_y.get(key,0.0)-1e-12,msg)
        b_pre,b_cash=_nonop_cash_and_pretax(b_y);s_pre,s_cash=_nonop_cash_and_pretax(s_y)
        need(s_pre<=b_pre+1e-12 and s_cash<=b_cash+1e-12,msg)
        if base_comp:
            classes=base_model['nwc_policy']['classification']
            def op_nwc(comps):return sum(comps[k] for k in comps if classes[k]=='operating')
            need(op_nwc(s_y['nwc_components'])>=op_nwc(b_y['nwc_components'])-1e-12,
                 f'stress scenario working capital must not be more optimistic than base in {year}')
        else:
            need(s_y['nwc_ratio']>=b_y['nwc_ratio']-1e-12,
                 f'stress scenario working capital must not be more optimistic than base in {year}')


def stress_diagnostics(base_model,stress_model,base_result,stress_result):
    stress_years=stress_model['years'];stress_rows=stress_result['rows']
    minimum_cash=base_model['minimum_cash']
    return {'min_revenue_growth':min((1+y['volume_growth'])*(1+y['price_growth'])-1 for y in stress_years),
            'min_ebit_margin':min(y['ebit_margin'] for y in stress_years),
            'max_nwc_intensity':max(r['nwc']/r['revenue'] for r in stress_rows),
            'min_tax_rate':min(y['tax_rate'] for y in stress_years),
            'max_interest_rate':max(y['interest_rate'] for y in stress_years),
            'min_capex':min(y['capex'] for y in stress_years),
            'max_da':max(y['da'] for y in stress_years),
            'min_payout':min(y['payout'] for y in stress_years),
            'max_buyback':max(y['buyback'] for y in stress_years),
            'max_debt_change':max(y['debt_change'] for y in stress_years),
            'wacc':stress_model.get('wacc'),'terminal_growth':stress_model['terminal']['growth'],
            'exit_pe':stress_model.get('exit_pe'),
            'financing_policy':stress_result.get('financing_policy'),
            'base_financing_policy':base_result.get('financing_policy'),
            'minimum_cash':minimum_cash,'min_cash':min(r['cash'] for r in stress_rows),
            'min_excess_cash':min(r['excess_cash'] for r in stress_rows),
            'liquidity_ok':all(r['cash']>=max(minimum_cash,r['operating_cash']+r['restricted_cash'])-1e-9 for r in stress_rows),
            'stress_per_share':stress_result['valuation']['per_share'],
            'downside_vs_base':(1-stress_result['valuation']['per_share']/base_result['valuation']['per_share'])
                                if base_result['valuation']['per_share']>0 else None,
            'stress_warnings':list(stress_result.get('warnings',[]))}


def materialize(store,case,snapshot_id=None):
    symbol=symbol_ok(case['symbol']);cutoff=day(case['as_of']);period=day(case['actual_period']);need(period<=cutoff,'future actual period');persist=getattr(store,'schema_version',0)>=2;snap=snapshot(store,symbol,cutoff,snapshot_id=snapshot_id,persist=persist);fs=[r for r in snap['facts'] if r['period']==period];by_metric={};proofs={};errors=base_accounting_scope_errors(fs)
    for row in fs:
        key=row['metric']
        if key in by_metric:errors.append('ambiguous scope: '+key)
        by_metric[key]=row
    for claim in case.get('primary_claims',[]):
        try:
            need(claim['symbol']==symbol and claim['period']==period and claim['metric'] in ACTUAL,'primary binding scope/period mismatch');need(claim['metric'] not in proofs,'duplicate primary metric');p=verify_claim(store,claim,cutoff);p['period']=period;p['claimed_scope']=claim['scope'];p['proof_id']=sha(canonical(p));proofs[claim['metric']]=p
        except (ValueError,KeyError,TypeError,ImportError,ArithmeticError) as e:errors.append(str(e))
    actual={};origins={};missing=[]
    for k in ACTUAL:
        f=by_metric.get(k);p=proofs.get(k)
        if p is not None and f is not None and not close(p['value'],f['value'],.0005):errors.append('vendor/primary conflict: '+k)
        if p is not None:actual[k]=p['value'];origins[k]=p['proof_id']
        elif f is not None:actual[k]=f['value'];origins[k]=f['id']
        else:missing.append(k)
    if 'ocf' in actual and 'capex' in actual:actual['fcf']=actual['ocf']-actual['capex']
    if not missing:
        try:check_actual(actual)
        except ValueError as e:errors.append(str(e))
    if snap['conflicts']:errors.append('unresolved database conflicts')
    prices=[r for r in snap['facts'] if r['metric']=='close' and r['scope']=='unadjusted_close'];price=prices[-1] if prices else None
    if price and (date.fromisoformat(cutoff)-date.fromisoformat(price['period'])).days>7:errors.append('stale price')
    bundle={'symbol':symbol,'cutoff':cutoff,'actual_period':period,'snapshot_id':snap['snapshot_id'],'snapshot_persisted':bool(snap.get('persisted')),'actual':actual,'origins':origins,'proofs':proofs,'missing':missing,'errors':errors,'price':price,'source_ids':sorted({r['id'] for r in snap['facts']}|{p['proof_id'] for p in proofs.values()})}
    # Digest binds reviewer to exact case-specific archive provenance, not model attestations.
    bundle['digest']=sha(canonical(bundle));return bundle

def review_db(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS reviews(case_id TEXT PRIMARY KEY, body BLOB NOT NULL, digest TEXT NOT NULL)');store.db.commit()
REVIEW_KEYS={'case_sha256','bundle_sha256','reviewer','source_findings','economic_findings',
             'source_status','economic_status','judgments','risk_policy'}

def register_review(store,case,review):
    """Human CLI only; an attestation, not cryptographic proof of human identity."""
    need(isinstance(review,dict),'review must be an object');need('_review_context' not in review,'reserved review field: _review_context')
    need(set(review)<=REVIEW_KEYS,'unexpected review keys: '+str(sorted(set(review)-REVIEW_KEYS)))
    cid=sha(canonical(case));b=materialize(store,case);need(review.get('case_sha256')==cid and review.get('bundle_sha256')==b['digest'],'review not bound to case/source snapshot');need(isinstance(review.get('reviewer'),str) and review['reviewer'].strip(),'named reviewer required');need(isinstance(review.get('source_findings'),str) and review['source_findings'].strip(),'source findings required');need(isinstance(review.get('economic_findings'),str) and review['economic_findings'].strip(),'economic findings required');need(review.get('source_status') in ('PASS','FAIL','UNKNOWN') and review.get('economic_status') in ('PASS','FAIL','UNKNOWN'),'invalid review status');
    if review['source_status']=='PASS':need(not b['missing'] and not b['errors'] and set(b['proofs'])==set(ACTUAL) and b['price'] is not None and b['price']['origin']=='network','primary matches or network price missing; cannot approve source gate')
    judgments=review.get('judgments')
    need(isinstance(judgments,dict) and set(judgments)=={'quality','fatal_risk_absent'},'judgments must contain exactly quality and fatal_risk_absent')
    for key in ('quality','fatal_risk_absent'):
        item=judgments[key];need(isinstance(item,dict) and item.get('status') in ('PASS','FAIL','UNKNOWN'),'invalid judgment')
        if 'rationale' in item:need(isinstance(item['rationale'],str),'judgment rationale must be a string')
        if 'evidence_ids' in item:need(isinstance(item['evidence_ids'],list) and all(isinstance(x,str) and x for x in item['evidence_ids']),'judgment evidence_ids must be strings')
        if item['status']!='UNKNOWN':
            need(isinstance(item.get('rationale'),str) and item['rationale'].strip() and item.get('evidence_ids')
                 and set(item['evidence_ids'])<=set(b['source_ids']),'judgment evidence not in source snapshot')
    if 'risk_policy' in review:need(isinstance(review['risk_policy'],dict),'risk_policy must be an object')
    if review['economic_status']=='PASS':
        applicability=model_applicability(case)
        need(applicability['status']=='APPLICABLE','economic PASS requires applicable non-financial company declaration; applicability='+applicability['status'])
        need(bool(validate_falsification_conditions(case.get('falsification_conditions'))),
             'economic PASS requires non-empty falsification_conditions')
        need(not b['missing'] and not b['errors'],'economic PASS requires no missing actuals or data errors')
        need(not missing_provenance_keys(case,b),'economic PASS requires complete baseline provenance')
    body_obj=dict(review);ctx=review_context(case,b);body_obj['_review_context']=ctx
    body=canonical(body_obj);review_db(store)
    with store.db:store.db.execute('INSERT OR REPLACE INTO reviews VALUES(?,?,?)',(cid,body,sha(body)))
    return {'case_sha256':cid,'review_sha256':sha(body),'review_context':ctx,'warning':'Local attestation only; authorship not authenticated. Do not let the analysis agent create it.'}
def _review_lookup(store,case,bundle):
    review_db(store);r=store.db.execute('SELECT * FROM reviews WHERE case_id=?',(sha(canonical(case)),)).fetchone()
    if not r:return None,'ABSENT'
    need(sha(r['body'])==r['digest'],'review hash mismatch');j=__import__('json').loads(r['body'])
    if j.get('bundle_sha256')!=bundle['digest']:return None,'STALE_BUNDLE'
    if '_review_context' not in j:return None,'LEGACY_UNBOUND'
    if j.get('_review_context')!=review_context(case,bundle):return None,'STALE_CONTEXT'
    return j,'VALID'
def get_review(store,case,bundle):
    return _review_lookup(store,case,bundle)[0]

def compute(store,case,snapshot_id=None):
    applicability=model_applicability(case)
    need(applicability['status']!='NOT_APPLICABLE','model not applicable: '+applicability['basis'])
    falsification=validate_falsification_conditions(case.get('falsification_conditions'))
    bundle=materialize(store,case,snapshot_id=snapshot_id);models=case['scenarios'];need(set(models)=={'bear','base','bull','stress'},'four scenarios required');base_model=models['base'];cutoff=bundle['cutoff']
    need(str(base_model['base_year'])==cutoff[:4],'base year mismatch')
    basis=case['valuation_date_basis'];need(basis in ('year_end_actual','year_end_approximation'),'unsupported valuation convention')
    gap=(date.fromisoformat(base_model['valuation_date'])-date.fromisoformat(cutoff)).days
    need((basis=='year_end_actual' and gap==0) or (basis=='year_end_approximation' and 0<=gap<=31),'unsupported valuation date')
    if basis=='year_end_actual':
        need(bundle['actual_period']==cutoff,'year-end actual period mismatch')
        for key in ('revenue','shares','equity'):
            if key in bundle['actual']:need(close(bundle['actual'][key],base_model['base'][key],.0005),'actual/model mismatch: '+key)
    if bundle['price'] is not None:need(close(base_model['price'],bundle['price']['value'],.0005),'model price not bound to data')

    for name in models:
        need(bool(case['scenario_rationales'][name]),'missing scenario rationale')
    validate_scenario_policies(models,base_model)
    missing_provenance=missing_provenance_keys(case,bundle)

    results={name:forecast(model) for name,model in models.items()}
    audit={name:reconstruct(models[name],result) for name,result in results.items()}
    arithmetic_audit={name:audit_model(models[name],result) for name,result in results.items()}
    base_result=results['base'];base_per_share=base_result['valuation']['per_share']
    validate_stress(models,results)
    need(results['bear']['valuation']['per_share']<=base_per_share<=results['bull']['valuation']['per_share']
         and results['stress']['valuation']['per_share']<=base_per_share,'scenario ordering invalid')
    diag=stress_diagnostics(base_model,models['stress'],base_result,results['stress'])

    review,review_state=_review_lookup(store,case,bundle)
    source_ready=(not bundle['missing'] and not bundle['errors'] and set(bundle['proofs'])==set(ACTUAL)
                  and bundle['price'] is not None and bundle['price']['origin']=='network')
    evidence_status=review['source_status'] if review and source_ready else 'UNKNOWN'
    data_ready=bool(review is not None and not missing_provenance and not bundle['errors'] and not bundle['missing'])
    contract_ready=(applicability['status']=='APPLICABLE' and bool(falsification))
    if review is not None and review['economic_status']=='PASS':
        audit_status='PASS' if data_ready and contract_ready else 'UNKNOWN'
    else:
        audit_status=(review['economic_status'] if data_ready and review is not None else 'UNKNOWN')
    price=base_model['price']
    comparison={'name':bundle['symbol'],'currency':'CNY','as_of':cutoff,'horizon':10,'base_irr':base_result['investor_irr'],
                'stress_loss':max(0,min(1,1-results['stress']['valuation']['per_share']/price)),
                'verified':evidence_status=='PASS' and audit_status=='PASS',
                'basis':'recomputed common forecast; stress intrinsic-value loss proxy'}
    ctx=review_context(case,bundle)
    return {'bundle':bundle,'review_present':review is not None,'review_state':review_state,
            'missing_baseline_provenance':missing_provenance,
            'source_status':evidence_status,'economic_status':audit_status,'results':results,
            'independent_audit':audit,'arithmetic_audit':arithmetic_audit,
            'stress_diagnostics':diag,'comparison':comparison,'review':review,
            'model_applicability':applicability,'falsification_conditions':falsification,
            'review_context':ctx}


def run_snapshot(store,run_id):
    """Load a stored run and its pinned snapshot ID, failing closed on binding mismatch."""
    stored=store.load_run(run_id)
    sid=(stored.get('result',{}).get('data') or {}).get('snapshot_id')
    bound=store.run_snapshot(run_id) if getattr(store,'schema_version',0)>=2 else None
    if sid is not None and bound!=sid:
        raise ValueError('run snapshot binding missing or mismatch: '+str(run_id))
    if sid is None and bound is not None:sid=bound
    return stored,sid

def evaluate(store,case,alternative_run_ids=(),save=True):
    from ..validate import opportunities
    c=compute(store,case);b=c['bundle'];base=case['scenarios']['base'];v=c['results']['base'];rv=c['review'];gates={k:{'status':'UNKNOWN','basis':None} for k in ('quality','fatal_risk_absent')}
    if rv:
        for k in ('quality','fatal_risk_absent'):gates[k]={'status':rv['judgments'][k]['status'],'basis':{'rationale':rv['judgments'][k].get('rationale'),'evidence_ids':rv['judgments'][k].get('evidence_ids')}}
    gates['model_applicability']={'status':'PASS' if c['model_applicability']['status']=='APPLICABLE' else 'UNKNOWN','basis':c['model_applicability']}
    gates['evidence']={'status':c['source_status'],'basis':{'bundle_sha256':b['digest'],'missing':b['missing'],'errors':b['errors']}};gates['audit']={'status':c['economic_status'],'basis':{'arithmetic':c['independent_audit'],'arithmetic_reconciliation':c['arithmetic_audit'],'missing_provenance':c['missing_baseline_provenance']}};gates['return']={'status':'PASS' if v['investor_irr']>=base['required_return'] else 'FAIL','basis':{'irr':v['investor_irr'],'hurdle':base['required_return']}};gates['margin']={'status':'PASS' if base['price']<=v['buy_ceiling'] else 'FAIL','basis':{'price':base['price'],'ceiling':v['buy_ceiling']}}
    candidates=[];seen={b['symbol']};need(len(alternative_run_ids)<=30,'too many alternative cases')
    for rid in alternative_run_ids:
        old,sid=run_snapshot(store,rid);cc=compute(store,old['case'],snapshot_id=sid);x=cc['comparison'];need(x['name'] not in seen,'duplicate or self alternative');seen.add(x['name']);x['basis']={'run_id':rid,'recomputed':True,'snapshot_id':sid};candidates.append(x)
    gates['opportunity']=opportunities(c['comparison'],candidates)
    # Only separate user-controlled review policy is accepted; ignore LLM case booleans.
    policy=rv.get('risk_policy',{}) if rv else {};decision=decide({'held':case['held'],'checks':gates,'risk_policy':policy})
    model_warnings={}
    for name,res in c['results'].items():
        if res.get('warnings'):model_warnings[name]=list(res['warnings'])
    warnings=['Not a trade; scenario values are conditional.','Source numerical matches do not prove semantic validity; independent local review required.','Year-end convention only; vendor snapshots are not certified point-in-time history.','Stress scenario is a conditional test, not a maximum possible loss guarantee.']
    if c['model_applicability']['status']=='UNKNOWN':
        warnings.append('Model applicability UNKNOWN: declare company_type or industry; financial, restructuring and complex-financial businesses are not supported.')
    if not c['falsification_conditions']:
        warnings.append('Falsification conditions missing: supply case.falsification_conditions for economic review.')
    if c.get('review_state')=='LEGACY_UNBOUND':
        warnings.append('Legacy review lacks P2-04 model/audit/context binding and is treated as invalid; re-register review.')
    elif c.get('review_state') in ('STALE_BUNDLE','STALE_CONTEXT'):
        warnings.append('Review binding is stale for current case/bundle/model/audit versions; re-register review.')
    for name,items in model_warnings.items():
        for msg in items:warnings.append(f'{name}: {msg}')
    value_range={'basis':'Conditional bear/base/bull/stress scenario range; not a statistical confidence interval.',
                 'currency':'CNY','per_share':{name:c['results'][name]['valuation']['per_share'] for name in c['results']},
                 'exit_value_per_share':{name:c['results'][name]['exit_price'] for name in c['results']},
                 'base_buy_ceiling':v['buy_ceiling'],'price':base['price'],
                 'warning':'Scenario ranges are conditional on assumptions, not probabilities or guarantees.'}
    downside={'basis':'Stress scenario intrinsic value and loss proxy; not a maximum possible loss guarantee.',
              'stress_per_share':c['results']['stress']['valuation']['per_share'],
              'stress_loss_vs_price':c['comparison']['stress_loss'],
              'stress_diagnostics':c['stress_diagnostics'],
              'minimum_cash':base['minimum_cash']}
    economic_contract={'model_formula_version':model_engine.MODEL_FORMULA_VERSION,
                       'model_applicability':c['model_applicability'],
                       'case_sha256':sha(canonical(case)),'bundle_sha256':b['digest'],
                       'review_context':c['review_context'],
                       'falsification_conditions':c['falsification_conditions'],
                       'required_case_fields':['company_type or industry declaration','scenario_rationales',
                                               'baseline_provenance','falsification_conditions'],
                       'required_review_fields':['case_sha256','bundle_sha256','reviewer','source_findings',
                                                 'economic_findings','source_status','economic_status','judgments'],
                       'independent_checks':{'decimal_reconstruction':c['independent_audit'],
                                             'arithmetic_reconciliation':c['arithmetic_audit']},
                       'certification_note':'NOT_CERTIFIED_BY_CODE; requires separate human review'}
    out={'version':API_VERSION,'case_sha256':sha(canonical(case)),'bundle_sha256':b['digest'],'data':b,'missing_baseline_provenance':c['missing_baseline_provenance'],'scenarios':c['results'],'independent_audit':c['independent_audit'],'arithmetic_audit':c['arithmetic_audit'],'stress_diagnostics':c['stress_diagnostics'],'model_applicability':c['model_applicability'],'source_status':c['source_status'],'economic_status':c['economic_status'],'review_state':c['review_state'],'falsification_conditions':c['falsification_conditions'],'value_range':value_range,'downside':downside,'economic_review_contract':economic_contract,'review_context':c['review_context'],'gates':gates,'comparison':c['comparison'],'alternatives':candidates,'decision':decision,'sensitivity':sensitivity(base,v,[.08,.09,.10,.11,.12],[.01,.02,.025,.03]),'nwc_sensitivity':nwc_sensitivity(base,v),'nwc_classification_sensitivity':nwc_classification_sensitivity(base,v),'model_warnings':model_warnings,'warnings':warnings}
    if save:out['run_id']=store.save_run(b['symbol'],b['cutoff'],case,out)
    return out
