"""V3 production pipeline. Never trust booleans embedded in an LLM-generated case."""
import copy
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
from ..analytics import sensitivity,portfolio_stress,nwc_sensitivity,nwc_classification_sensitivity,combined_stress

ACTUAL=('revenue','cost','ocf','capex','assets','liabilities','equity','shares','net_income_parent','eps_basis_shares','eps')
SPLIT_NONOP_FIELDS=('cash_interest_income','dividend_received','equity_method_income',
                    'fair_value_change','disposal_gain','disposal_proceeds')
POLICY_KEYS=('cash_policy','nwc_policy','valuation_policy','buyback_policy','financing_policy')
APPLICABLE_COMPANY_TYPES={'non_financial_operating','非金融经营企业','非金融企业'}
EXCLUDED_COMPANY_TYPES={'bank','commercial_bank','insurance','securities','broker_dealer','trust',
                        'asset_management','fund','fintech','financial_services','other_financial',
                        'complex_financial','restructuring',
                        '银行','保险','证券','信托','资产管理','基金','金融','重组'}
APPLICABLE_OPERATING_STATUSES={'going_concern','operating','continuing_operations','持续经营'}
EXCLUDED_OPERATING_STATUSES={'restructuring','bankruptcy','bankrupt','insolvency','liquidation',
                             'reorganization','distressed','cease_going_concern','bankrupt_restructuring',
                             'bankruptcy_restructuring','破产','重整','破产重整','清算','重组','停止持续经营'}
PLACEHOLDER_DECLARATIONS={'unknown','n/a','na','none','null','other','其他','未知','不确定','待定',
                          '未披露','无','待确认','tbd'}
DISTRESS_TOKENS=('bankrupt','restructur','liquidat','insolven','reorganiz','distress','cease_going',
                 '破产','重整','清算','重组','停业','倒闭')
EXCLUDED_TYPE_TOKENS=('bank','insur','securit','trust','financ','fund','asset_management','assetmanagement',
                      'investment_bank','银行','保险','证券','信托','金融','基金','资产管理','投资银行')
_NEGATION_RE=re.compile(r'(?:(?:not|never|no|without|non)(?:_+(?:a|an|any|the))?_*|非|未|无|没有|并非|不存在|不涉及|不包含|不包括)\s*$')


def _token_scan(scan,tokens):
    positive=negated=False
    for token in tokens:
        start=0
        while True:
            idx=scan.find(token,start)
            if idx<0:break
            prefix=scan[max(0,idx-35):idx]
            if _NEGATION_RE.search(prefix):negated=True
            else:positive=True
            start=idx+1
    return positive,negated


RESEARCH_MODES=('ordinary_research','deep_research','formal_action_review')
RESEARCH_MODE_ALIASES={'ordinary':'ordinary_research','ordinary_research':'ordinary_research',
                       'deep':'deep_research','deep_research':'deep_research',
                       'formal':'formal_action_review','formal_action_review':'formal_action_review'}


def _evaluation_binding_sha(out,base_gates,base_decision,research_mode):
    return sha(canonical({'case_sha256':out.get('case_sha256'),'bundle_sha256':out.get('bundle_sha256'),
                          'research_mode':research_mode,'source_status':out.get('source_status'),
                          'economic_status':out.get('economic_status'),'review_state':out.get('review_state'),
                          'review_sha256':out.get('review_sha256'),
                          'alternative_run_ids':out.get('alternative_run_ids') or [],
                          'alternatives':out.get('alternatives') or [],
                          'gates':base_gates,'base_decision':base_decision}))


def adversarial_review_gate(summary):
    """Validity and unresolved major/critical findings gate for positive action certification.

    Missing review -> UNKNOWN; stale/invalid review or unresolved CRITICAL/MAJOR -> FAIL;
    current review with no unresolved major/critical -> PASS (open minor/info disclosed).
    Reviewer identity is always disclosed as unauthenticated: this is not a human review.
    """
    disclosure = []
    if not isinstance(summary, dict) or not summary.get('present'):
        return {'status': 'UNKNOWN',
                'basis': {'review_state': 'ABSENT', 'stale': False, 'identity_authenticated': False,
                          'latest_status': None, 'rounds': 0, 'latest_review_id': None,
                          'unresolved_critical': [], 'unresolved_major': [],
                          'open_minor_or_info_count': 0, 'positive_action_eligible': False},
                'disclosure': ['Adversarial review missing: positive action certification requires a current independent adversarial review with no unresolved CRITICAL/MAJOR findings.',
                               'Adversarial reviewer identity_authenticated=false: identity is not authenticated locally; not a human review.'],
                'identity_authenticated': False}
    disclosure.append('Adversarial reviewer identity_authenticated=false (declared independent AI review only; not a human review).')
    stale = bool(summary.get('stale'))
    latest_status = summary.get('latest_status')
    open_findings = [f for f in (summary.get('open_findings') or []) if isinstance(f, dict)]
    unresolved = [f for f in open_findings if f.get('severity') in ('CRITICAL', 'MAJOR')]
    unresolved_critical = [f.get('finding_id') for f in unresolved if f.get('severity') == 'CRITICAL']
    unresolved_major = [f.get('finding_id') for f in unresolved if f.get('severity') == 'MAJOR']
    minor = [f for f in open_findings if f.get('severity') in ('MINOR', 'INFO')]
    basis = {'review_state': 'STALE' if stale else 'CURRENT', 'stale': stale,
             'latest_status': latest_status, 'identity_authenticated': False,
             'rounds': summary.get('rounds'), 'latest_review_id': summary.get('latest_review_id'),
             'unresolved_critical': unresolved_critical, 'unresolved_major': unresolved_major,
             'open_minor_or_info_count': len(minor), 'positive_action_eligible': False,
             'stale_disclosure': stale, 'identity_authenticated_disclosure': True}
    if stale or latest_status != 'CURRENT_UNVERIFIED_INDEPENDENCE':
        disclosure.append('Adversarial review is stale or invalid for the current case/bundle/result/evaluation/decision; independent re-review is required and positive action certification is blocked.')
        return {'status': 'FAIL', 'basis': basis, 'disclosure': disclosure, 'identity_authenticated': False}
    if unresolved:
        disclosure.append('Unresolved major/critical adversarial findings: ' +
                          ', '.join(str(x) for x in unresolved_critical + unresolved_major) +
                          '; positive action certification is blocked until independent re-review resolves them.')
        return {'status': 'FAIL', 'basis': basis, 'disclosure': disclosure, 'identity_authenticated': False}
    basis['positive_action_eligible'] = True
    if minor:
        disclosure.append('Open minor/info adversarial findings remain (disclosed; not blocking positive action certification): ' +
                          ', '.join(str(f.get('finding_id')) for f in minor))
    disclosure.append('Adversarial review validity gate passed with no unresolved CRITICAL/MAJOR findings; reviewer identity remains unauthenticated and this is not a human review.')
    return {'status': 'PASS', 'basis': basis, 'disclosure': disclosure, 'identity_authenticated': False}


def positive_action_certification_gate(research_mode, gates, adversarial_gate):
    """Explicit positive action certification gate: formal mode + all gates + valid adversarial review."""
    if research_mode != 'formal_action_review':
        mode = research_mode or 'unspecified'
        return {'status': 'UNKNOWN',
                'basis': {'research_mode': mode, 'required_research_mode': 'formal_action_review',
                          'reason': 'positive action certification is only available in explicit formal_action_review mode',
                          'adversarial_review_status': adversarial_gate.get('status'),
                          'adversarial_identity_authenticated': False, 'blocking_gates': {}},
                'disclosure': ['Positive action certification is unavailable outside explicit formal_action_review mode; this research output is conditional and is not an action approval.'],
                'identity_authenticated': False}
    blockers = {}
    for name, gate in gates.items():
        if name == 'positive_action_certification':
            continue
        if not isinstance(gate, dict) or gate.get('status') != 'PASS':
            blockers[name] = gate.get('status') if isinstance(gate, dict) else 'UNKNOWN'
    if adversarial_gate.get('status') != 'PASS':
        blockers['adversarial_review'] = adversarial_gate.get('status')
    if any(v == 'FAIL' for v in blockers.values()):
        status = 'FAIL'
    elif blockers:
        status = 'UNKNOWN'
    else:
        status = 'PASS'
    disclosure = []
    if status != 'PASS':
        disclosure.append('Positive action certification gate not passed; blocking gates: ' +
                          ', '.join(f'{k}={v}' for k, v in sorted(blockers.items())))
    disclosure.append('Adversarial reviewer identity is not authenticated locally; positive action certification still requires separate human source/economic review and user-confirmed risk policy.')
    return {'status': status,
            'basis': {'research_mode': research_mode, 'adversarial_review_status': adversarial_gate.get('status'),
                      'adversarial_identity_authenticated': False, 'blocking_gates': blockers,
                      'identity_authenticated': False, 'requires_human_review': True},
            'disclosure': disclosure, 'identity_authenticated': False}


def _structured_declaration(value,applicable,excluded,label):
    if value is None:return 'MISSING',None
    need(isinstance(value,str),label+' must be a string')
    raw=value.strip()
    if not raw:return 'UNKNOWN','empty declaration'
    norm=re.sub(r'[\s\-]+','_',raw.lower())
    compact=re.sub(r'[^a-z0-9\u4e00-\u9fff]+','',raw.lower())
    if compact in PLACEHOLDER_DECLARATIONS or norm in PLACEHOLDER_DECLARATIONS:
        return 'UNKNOWN','placeholder declaration'
    if raw in applicable or norm in applicable or raw.lower() in applicable:
        return 'APPLICABLE',None
    if raw in excluded or norm in excluded or raw.lower() in excluded:
        return 'NOT_APPLICABLE','declared '+label+'='+raw
    token_scan=norm
    negated=False
    if label=='company_type':
        # Non-financial wording itself is not a financial exclusion; remove it before scanning.
        token_scan=re.sub(r'non_?financial','',token_scan).replace('非金融','')
        fin_pos,fin_neg=_token_scan(token_scan,EXCLUDED_TYPE_TOKENS)
        if fin_pos:return 'NOT_APPLICABLE','recognized financial description in '+label+': '+raw
        negated=negated or fin_neg
    dist_pos,dist_neg=_token_scan(norm,DISTRESS_TOKENS)
    if dist_pos:return 'NOT_APPLICABLE','distress/restructuring description in '+label+': '+raw
    negated=negated or dist_neg
    if negated:return 'UNKNOWN','negated distress/financial description cannot establish applicability in '+label+': '+raw
    # Do not infer applicability from arbitrary free text or negations.
    return 'UNKNOWN','unrecognized structured '+label+': '+raw


def model_applicability(case):
    """Structured applicability gate for the going-concern non-financial 10-year FCFF model.

    `company_type` must be a recognized structured operating type (canonical `non_financial_operating`)
    and `operating_status` must be `going_concern`. Recognized financial/restructuring types or distress
    statuses return NOT_APPLICABLE. Arbitrary strings, negations, contradictions, missing fields and
    placeholders return UNKNOWN; free-text `industry` never promotes a company to APPLICABLE.
    """
    need(isinstance(case,dict),'case must be an object')
    declared={}
    for key in ('company_type','operating_status','industry'):
        if key in case and case[key] is not None:
            need(isinstance(case[key],str),key+' must be a string')
            if case[key].strip():declared[key]=case[key].strip()
    type_status,type_reason=_structured_declaration(case.get('company_type'),
        APPLICABLE_COMPANY_TYPES,EXCLUDED_COMPANY_TYPES,'company_type')
    status_status,status_reason=_structured_declaration(case.get('operating_status'),
        APPLICABLE_OPERATING_STATUSES,EXCLUDED_OPERATING_STATUSES,'operating_status')
    reasons=[r for r in (type_reason if type_status=='NOT_APPLICABLE' else None,
                         status_reason if status_status=='NOT_APPLICABLE' else None) if r]
    if type_status=='NOT_APPLICABLE' or status_status=='NOT_APPLICABLE':
        status='NOT_APPLICABLE';basis='Model supports going-concern non-financial operating companies only: '+'; '.join(reasons)
    elif type_status=='APPLICABLE' and status_status=='APPLICABLE':
        industry=case.get('industry')
        contradiction=None
        if isinstance(industry,str) and industry.strip():
            iscan=re.sub(r'[\s\-]+','_',industry.lower())
            fin_pos,_=_token_scan(re.sub(r'non_?financial','',iscan).replace('非金融',''),EXCLUDED_TYPE_TOKENS)
            dist_pos,_=_token_scan(iscan,DISTRESS_TOKENS)
            if fin_pos or dist_pos:contradiction=industry.strip()
        if contradiction:
            reasons.append('industry contradicts structured declaration: '+contradiction)
            status='NOT_APPLICABLE';basis='Model supports going-concern non-financial operating companies only: '+'; '.join(reasons)
        else:
            status='APPLICABLE';basis='Structured declaration: non-financial operating company, going concern.'
    else:
        status='UNKNOWN'
        details=[]
        if type_status!='APPLICABLE':details.append('company_type='+str(case.get('company_type'))+' ('+type_status+')')
        if status_status!='APPLICABLE':details.append('operating_status='+str(case.get('operating_status'))+' ('+status_status+')')
        basis='Structured applicability declaration incomplete/unrecognized: '+'; '.join(details)
    return {'status':status,'model':'ten_year_enterprise_fcff_dcf','declared':declared or None,
            'declared_fields':declared,'company_type':case.get('company_type'),
            'operating_status':case.get('operating_status'),
            'company_type_status':type_status,'operating_status_status':status_status,
            'excluded_reasons':reasons,'basis':basis}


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


BASE_ACTUAL_METRICS={'revenue':'revenue','shares':'shares','equity':'equity','cash':'cash',
                     'minority_equity':'minority_equity','bridge.cash':'cash'}
FORECAST_VARIABLES=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex','nwc_ratio',
                    'interest_rate','non_operating_income','cash_interest_income','dividend_received',
                    'equity_method_income','fair_value_change','disposal_gain','disposal_proceeds',
                    'minority_profit','minority_dividend','payout','buyback','buyback_price',
                    'debt_change')
FORECAST_VARIABLE_ALIASES={'investment_income':'non_operating_income',
                           'non_operating':'non_operating_income',
                           'nwc':'nwc_ratio','nwc_components':'nwc_ratio'}


def _provenance_problem(key,entry,bundle,known_ids):
    if not isinstance(entry,dict):return 'entry must be an object'
    kind=entry.get('kind')
    if kind not in ('actual','derived','estimate','judgment'):return 'invalid provenance kind'
    if not isinstance(entry.get('rationale'),str) or not entry['rationale'].strip():return 'rationale required'
    ids=entry.get('evidence_ids')
    if not isinstance(ids,list) or not ids or not all(isinstance(x,str) and x for x in ids):
        return 'evidence_ids required'
    if not set(ids)<=known_ids:return 'evidence_ids not in source snapshot'
    if kind=='derived':
        if not isinstance(entry.get('derivation'),str) or not entry['derivation'].strip():
            return 'derived provenance requires derivation formula'
        inputs=entry.get('inputs')
        if not isinstance(inputs,list) or not inputs or not all(isinstance(x,str) and x for x in inputs):
            return 'derived provenance requires inputs evidence IDs'
        if not set(inputs)<=known_ids:return 'derivation inputs not in source snapshot'
        if not set(inputs)<=set(ids):return 'derivation inputs must be included in evidence_ids'
    if kind=='actual':
        if key=='price':
            price=bundle.get('price')
            if not isinstance(price,dict) or price.get('id') not in ids:return 'actual price must bind archived price fact ID'
            if type(price.get('value')) not in (int,float) or not math.isfinite(price['value']):
                return 'archived price value missing'
            return ('OK',{'value':price['value']})
        metric=BASE_ACTUAL_METRICS.get(key)
        if metric is None:return 'actual kind requires a directly archived metric; use derived/estimate/judgment'
        facts=bundle.get('fact_index') or {}
        fact=facts.get(metric)
        if fact is None:return 'archived fact missing for actual provenance: '+metric
        if fact.get('id') not in ids:return 'actual provenance must bind archived fact ID for '+metric
        if type(fact.get('value')) not in (int,float) or not math.isfinite(fact['value']):
            return 'archived fact value missing for: '+metric
        return ('OK',fact)
    return None


def _provenance_issues(case,bundle):
    provenance=case.get('baseline_provenance') or {}
    base_model=case['scenarios']['base'];models=case['scenarios'];known_ids=set(bundle.get('source_ids') or [])
    issues={};missing=[]
    for key in required_provenance_keys(base_model,models):
        entry=provenance.get(key,{}) if isinstance(provenance,dict) else {}
        problem=_provenance_problem(key,entry,bundle,known_ids)
        if isinstance(problem,tuple) and problem[0]=='OK':
            fact=problem[1]
            model_value=(base_model['bridge']['cash'] if key=='bridge.cash'
                         else base_model['price'] if key=='price' else base_model['base'][key])
            if not close(model_value,fact['value'],0.0005):
                problem='actual provenance value does not match archived '+key
            else:
                problem=None
        if problem:
            issues[key]=problem;missing.append(key)
    return missing,issues


def missing_provenance_keys(case,bundle):
    return _provenance_issues(case,bundle)[0]


def validate_forecast_provenance(case,bundle):
    raw=case.get('forecast_provenance')
    if not isinstance(raw,dict) or not raw:
        return ['forecast_provenance']
    missing=[]
    known_ids=set(bundle.get('source_ids') or [])
    for name in ('bear','base','bull','stress'):
        records=raw.get(name)
        if not isinstance(records,list) or not records:
            missing.append('forecast_provenance.'+name);continue
        covered=set();bad=False
        for idx,rec in enumerate(records):
            if not isinstance(rec,dict):
                bad=True;break
            if 'variable' in rec and not (isinstance(rec['variable'],str) and rec['variable'].strip()):
                bad=True;break
            if 'variables' in rec and not (isinstance(rec['variables'],list) and rec['variables']
                                           and all(isinstance(v,str) and v.strip() for v in rec['variables'])):
                bad=True;break
            variables=[]
            if isinstance(rec.get('variable'),str):variables.append(rec['variable'])
            if isinstance(rec.get('variables'),list):variables.extend(rec['variables'])
            if not all(isinstance(v,str) for v in variables):
                bad=True;break
            variables=[FORECAST_VARIABLE_ALIASES.get(v,v) for v in variables]
            if not variables or not all(isinstance(v,str) and v in FORECAST_VARIABLES for v in variables):
                bad=True;break
            path=rec.get('path',rec.get('range'))
            path_ok=((isinstance(path,str) and path.strip()) or (type(path) in (int,float) and math.isfinite(path))
                     or (isinstance(path,list) and path) or (isinstance(path,dict) and path))
            ids=rec.get('evidence_ids')
            if not path_ok or not isinstance(ids,list) or not ids or not all(isinstance(x,str) and x for x in ids) \
               or not set(ids)<=known_ids:
                bad=True;break
            if not isinstance(rec.get('rationale'),str) or not rec['rationale'].strip():
                bad=True;break
            for field in ('counterarguments','falsification_conditions'):
                val=rec.get(field)
                if not isinstance(val,list) or not val or not all(isinstance(x,str) and x.strip() for x in val):
                    bad=True;break
            if bad:break
            covered.update(variables)
        if bad:
            missing.append('forecast_provenance.'+name);continue
        for variable in FORECAST_VARIABLES:
            if variable not in covered:
                missing.append(f'forecast_provenance.{name}.{variable}')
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
    minimum_cash=base_model['minimum_cash'];stress_valued=stress_result.get('status')=='VALUED'
    base_valued=base_result.get('status')=='VALUED'
    rows_liquidity_ok=all(r['cash']>=max(minimum_cash,r['operating_cash']+r['restricted_cash'])-1e-9 for r in stress_rows)
    trigger=(stress_result.get('survival_risk') or {}).get('trigger')
    liquidity_ok=rows_liquidity_ok and trigger not in ('liquidity_shortfall','financing_constraint')
    stress_ps=stress_result['valuation']['per_share'] if stress_valued else None
    base_ps=base_result['valuation']['per_share'] if base_valued else None
    return {'stress_status':stress_result.get('status'),
            'stress_survival_risk':stress_result.get('survival_risk'),
            'min_revenue_growth':min((1+y['volume_growth'])*(1+y['price_growth'])-1 for y in stress_years),
            'min_ebit_margin':min(y['ebit_margin'] for y in stress_years),
            'max_nwc_intensity':max((r['nwc']/r['revenue'] for r in stress_rows),default=None),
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
            'minimum_cash':minimum_cash,
            'min_cash':min((r['cash'] for r in stress_rows),default=None),
            'min_excess_cash':min((r['excess_cash'] for r in stress_rows),default=None),
            'liquidity_ok':liquidity_ok,'stress_per_share':stress_ps,
            'downside_vs_base':(1-stress_ps/base_ps) if (stress_valued and base_valued and base_ps and base_ps>0) else None,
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
    fact_index={k:{'id':row['id'],'value':row['value'],'unit':row['unit'],'scope':row['scope'],'raw_id':row['raw_id']}
                for k,row in by_metric.items()}
    bundle={'symbol':symbol,'cutoff':cutoff,'actual_period':period,'snapshot_id':snap['snapshot_id'],'snapshot_persisted':bool(snap.get('persisted')),'actual':actual,'origins':origins,'proofs':proofs,'missing':missing,'errors':errors,'price':price,'fact_index':fact_index,'source_ids':sorted({r['id'] for r in snap['facts']}|{p['proof_id'] for p in proofs.values()})}
    # Digest binds reviewer to exact case-specific archive provenance, not model attestations.
    bundle['digest']=sha(canonical(bundle));return bundle

def review_db(store):
    store.db.execute('CREATE TABLE IF NOT EXISTS reviews(case_id TEXT PRIMARY KEY, body BLOB NOT NULL, digest TEXT NOT NULL)');store.db.commit()
REVIEW_KEYS={'case_sha256','bundle_sha256','reviewer','source_findings','economic_findings',
             'source_status','economic_status','judgments','risk_policy'}

def register_review(store,case,review,snapshot_id=None):
    """Human CLI only; an attestation, not cryptographic proof of human identity."""
    need(isinstance(review,dict),'review must be an object');need('_review_context' not in review,'reserved review field: _review_context')
    need(set(review)<=REVIEW_KEYS,'unexpected review keys: '+str(sorted(set(review)-REVIEW_KEYS)))
    cid=sha(canonical(case));b=materialize(store,case,snapshot_id=snapshot_id);need(review.get('case_sha256')==cid and review.get('bundle_sha256')==b['digest'],'review not bound to case/source snapshot');need(isinstance(review.get('reviewer'),str) and review['reviewer'].strip(),'named reviewer required');need(isinstance(review.get('source_findings'),str) and review['source_findings'].strip(),'source findings required');need(isinstance(review.get('economic_findings'),str) and review['economic_findings'].strip(),'economic findings required');need(review.get('source_status') in ('PASS','FAIL','UNKNOWN') and review.get('economic_status') in ('PASS','FAIL','UNKNOWN'),'invalid review status');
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
        need(not validate_forecast_provenance(case,b),'economic PASS requires complete forecast assumption provenance')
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
    missing_provenance,provenance_issues=_provenance_issues(case,bundle)
    missing_forecast_provenance=validate_forecast_provenance(case,bundle)

    results={name:forecast(model) for name,model in models.items()}
    audit={name:reconstruct(models[name],result) for name,result in results.items()}
    arithmetic_audit={name:audit_model(models[name],result) for name,result in results.items()}
    base_result=results['base'];base_valued=base_result.get('status')=='VALUED'
    base_per_share=base_result['valuation']['per_share'] if base_valued else None
    validate_stress(models,results)
    valued={name:r for name,r in results.items() if r.get('status')=='VALUED'}
    if len(valued)==4:
        need(valued['bear']['valuation']['per_share']<=base_per_share<=valued['bull']['valuation']['per_share']
             and valued['stress']['valuation']['per_share']<=base_per_share,'scenario ordering invalid')
    else:
        if all(name in valued for name in ('bear','base','bull')):
            bps=valued['base']['valuation']['per_share']
            need(valued['bear']['valuation']['per_share']<=bps<=valued['bull']['valuation']['per_share'],'scenario ordering invalid')
        if 'stress' in valued and base_valued:
            need(valued['stress']['valuation']['per_share']<=base_per_share,'scenario ordering invalid')
    diag=stress_diagnostics(base_model,models['stress'],base_result,results['stress'])
    survival_scenarios={name:r['survival_risk'] for name,r in results.items() if r.get('status')=='SURVIVAL_RISK'}
    combined=combined_stress(models['stress'],results['stress'])
    if base_valued:
        bp=base_result['valuation']['per_share'];be=base_result['exit_price']
        combined['base_per_share']=bp;combined['base_exit_value_per_share']=be
        for row in combined.get('rows',[]):
            if row.get('status')=='OK':
                row['downside_vs_base']=1-row['valuation_per_share']/bp if bp>0 else None
                row['exit_downside_vs_base']=1-row['exit_value_per_share']/be if be>0 else None
    else:
        combined['base_per_share']=None;combined['base_exit_value_per_share']=None
    stress_valued=results['stress'].get('status')=='VALUED'
    combined['operating_stress_per_share']=results['stress']['valuation']['per_share'] if stress_valued else None
    combined['operating_stress_exit_value_per_share']=results['stress']['exit_price'] if stress_valued else None
    combined['operating_stress_survival_risk']=results['stress'].get('survival_risk')
    combined['operating_stress_status']=results['stress'].get('status')

    review,review_state=_review_lookup(store,case,bundle)
    source_ready=(not bundle['missing'] and not bundle['errors'] and set(bundle['proofs'])==set(ACTUAL)
                  and bundle['price'] is not None and bundle['price']['origin']=='network')
    evidence_status=review['source_status'] if review and source_ready else 'UNKNOWN'
    data_ready=bool(review is not None and not missing_provenance and not missing_forecast_provenance
                    and not bundle['errors'] and not bundle['missing'])
    contract_ready=(applicability['status']=='APPLICABLE' and bool(falsification) and not survival_scenarios)
    if review is not None and review['economic_status']=='PASS':
        audit_status='PASS' if data_ready and contract_ready else 'UNKNOWN'
    else:
        audit_status=(review['economic_status'] if data_ready and review is not None else 'UNKNOWN')
    price=base_model['price'];stress_valued=results['stress'].get('status')=='VALUED'
    comparison={'name':bundle['symbol'],'currency':'CNY','as_of':cutoff,'horizon':10,
                'base_irr':base_result['investor_irr'] if base_valued else None,
                'stress_loss':(max(0,min(1,1-results['stress']['valuation']['per_share']/price))
                               if (base_valued and stress_valued and price>0) else None),
                'verified':evidence_status=='PASS' and audit_status=='PASS' and not survival_scenarios,
                'survival_risk':bool(survival_scenarios),
                'basis':'recomputed common forecast; stress intrinsic-value loss proxy'}
    ctx=review_context(case,bundle)
    return {'bundle':bundle,'review_present':review is not None,'review_state':review_state,
            'missing_baseline_provenance':missing_provenance,
            'provenance_issues':provenance_issues,
            'missing_forecast_provenance':missing_forecast_provenance,
            'source_status':evidence_status,'economic_status':audit_status,'results':results,
            'independent_audit':audit,'arithmetic_audit':arithmetic_audit,
            'stress_diagnostics':diag,'combined_stress':combined,'comparison':comparison,'review':review,
            'survival_scenarios':survival_scenarios,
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

def evaluate(store,case,alternative_run_ids=(),save=True,snapshot_id=None,adversarial_review=None,research_mode=None):
    from ..validate import opportunities
    need(research_mode is None or research_mode in RESEARCH_MODES,'invalid research_mode')
    c=compute(store,case,snapshot_id=snapshot_id);b=c['bundle'];base=case['scenarios']['base'];v=c['results']['base'];rv=c['review'];gates={k:{'status':'UNKNOWN','basis':None} for k in ('quality','fatal_risk_absent')}
    if rv:
        for k in ('quality','fatal_risk_absent'):gates[k]={'status':rv['judgments'][k]['status'],'basis':{'rationale':rv['judgments'][k].get('rationale'),'evidence_ids':rv['judgments'][k].get('evidence_ids')}}
    gates['model_applicability']={'status':'PASS' if c['model_applicability']['status']=='APPLICABLE' else 'UNKNOWN','basis':c['model_applicability']}
    gates['solvency']={'status':'FAIL' if c['survival_scenarios'] else 'PASS','basis':{'survival_scenarios':c['survival_scenarios']}}
    gates['evidence']={'status':c['source_status'],'basis':{'bundle_sha256':b['digest'],'missing':b['missing'],'errors':b['errors']}};gates['audit']={'status':c['economic_status'],'basis':{'arithmetic':c['independent_audit'],'arithmetic_reconciliation':c['arithmetic_audit'],'missing_provenance':c['missing_baseline_provenance'],'missing_forecast_provenance':c['missing_forecast_provenance']}}
    base_valued=v.get('status')=='VALUED'
    gates['return']=({'status':'PASS' if v['investor_irr']>=base['required_return'] else 'FAIL','basis':{'irr':v['investor_irr'],'hurdle':base['required_return']}}
                     if base_valued else {'status':'UNKNOWN','basis':{'reason':'base scenario valuation withheld (survival risk)'}})
    gates['margin']=({'status':'PASS' if base['price']<=v['buy_ceiling'] else 'FAIL','basis':{'price':base['price'],'ceiling':v['buy_ceiling']}}
                     if base_valued else {'status':'UNKNOWN','basis':{'reason':'base scenario valuation withheld (survival risk)'}})
    candidates=[];seen={b['symbol']};need(len(alternative_run_ids)<=30,'too many alternative cases')
    for rid in alternative_run_ids:
        old,sid=run_snapshot(store,rid);cc=compute(store,old['case'],snapshot_id=sid);x=cc['comparison'];need(x['name'] not in seen,'duplicate or self alternative');seen.add(x['name']);x['basis']={'run_id':rid,'recomputed':True,'snapshot_id':sid};candidates.append(x)
    gates['opportunity']=opportunities(c['comparison'],candidates)
    # Only separate user-controlled review policy is accepted; ignore LLM case booleans.
    policy=rv.get('risk_policy',{}) if rv else {}
    decision_input={'held':case['held'],'risk_policy':policy}
    base_gates={k:v for k,v in gates.items() if k not in ('adversarial_review','positive_action_certification')}
    base_decision=decide({'held':case['held'],'checks':base_gates,'risk_policy':policy})
    review_sha256=sha(canonical(rv)) if rv is not None else None
    binding_out={'case_sha256':sha(canonical(case)),'bundle_sha256':b['digest'],
                 'source_status':c['source_status'],'economic_status':c['economic_status'],
                 'review_state':c['review_state'],'review_sha256':review_sha256,
                 'alternative_run_ids':list(alternative_run_ids),'alternatives':candidates}
    evaluation_binding_sha256=_evaluation_binding_sha(binding_out,base_gates,base_decision,research_mode)
    decision_binding_sha256=sha(canonical({'evaluation_binding_sha256':evaluation_binding_sha256,
                                           'decision':base_decision}))
    adv_gate=adversarial_review_gate(adversarial_review)
    gates['adversarial_review']=adv_gate
    gates['positive_action_certification']=positive_action_certification_gate(research_mode,gates,adv_gate)
    decision=decide({'held':case['held'],'checks':gates,'risk_policy':policy})
    model_warnings={}
    for name,res in c['results'].items():
        if res.get('warnings'):model_warnings[name]=list(res['warnings'])
    warnings=['Not a trade; scenario values are conditional.','Source numerical matches do not prove semantic validity; independent local review required.','Year-end convention only; vendor snapshots are not certified point-in-time history.','Stress scenario is a conditional test, not a maximum possible loss guarantee.']
    if c['model_applicability']['status']=='UNKNOWN':
        warnings.append('Model applicability UNKNOWN: declare structured company_type (e.g. non_financial_operating) and operating_status (e.g. going_concern); financial, restructuring and complex-financial businesses are not supported.')
    if not c['falsification_conditions']:
        warnings.append('Falsification conditions missing: supply case.falsification_conditions for economic review.')
    if c.get('missing_forecast_provenance'):
        warnings.append('Forecast assumption provenance missing or invalid: '+', '.join(c['missing_forecast_provenance'][:12]))
    if c.get('provenance_issues'):
        warnings.append('Baseline provenance issues: '+', '.join(sorted(c['provenance_issues'])))
    for msg in adv_gate.get('disclosure') or []: warnings.append(msg)
    for msg in gates['positive_action_certification'].get('disclosure') or []: warnings.append(msg)
    if c.get('review_state')=='LEGACY_UNBOUND':
        warnings.append('Legacy review lacks P2-04 model/audit/context binding and is treated as invalid; re-register review.')
    elif c.get('review_state') in ('STALE_BUNDLE','STALE_CONTEXT'):
        warnings.append('Review binding is stale for current case/bundle/model/audit versions; re-register review.')
    for name,items in model_warnings.items():
        for msg in items:warnings.append(f'{name}: {msg}')
    for name,risk in c['survival_scenarios'].items():
        warnings.append(f"{name}: survival risk ({risk['trigger']}) in {risk['year']}; going-concern valuation withheld; explicit financing/restructuring/liquidation model required.")
    value_range={'basis':'Conditional bear/base/bull/stress scenario range; not a statistical confidence interval.',
                 'currency':'CNY',
                 'per_share':{name:(c['results'][name]['valuation']['per_share'] if c['results'][name].get('status')=='VALUED' else None) for name in c['results']},
                 'exit_value_per_share':{name:(c['results'][name]['exit_price'] if c['results'][name].get('status')=='VALUED' else None) for name in c['results']},
                 'base_buy_ceiling':v['buy_ceiling'] if v.get('status')=='VALUED' else None,'price':base['price'],
                 'survival_scenarios':sorted(c['survival_scenarios']),
                 'warning':'Scenario ranges are conditional on assumptions, not probabilities or guarantees; survival-risk scenarios have no valuation.'}
    stress_result=c['results']['stress']
    downside={'basis':'Stress scenario intrinsic value and loss proxy; not a maximum possible loss guarantee.',
              'stress_status':stress_result.get('status'),
              'stress_per_share':stress_result['valuation']['per_share'] if stress_result.get('status')=='VALUED' else None,
              'stress_loss_vs_price':c['comparison']['stress_loss'],
              'stress_survival_risk':stress_result.get('survival_risk'),
              'stress_diagnostics':c['stress_diagnostics'],
              'minimum_cash':base['minimum_cash']}
    economic_contract={'model_formula_version':model_engine.MODEL_FORMULA_VERSION,
                       'model_applicability':c['model_applicability'],
                       'case_sha256':sha(canonical(case)),'bundle_sha256':b['digest'],
                       'review_context':c['review_context'],
                       'falsification_conditions':c['falsification_conditions'],
                       'required_case_fields':['structured company_type and operating_status declaration','scenario_rationales',
                                               'baseline_provenance','forecast_provenance','falsification_conditions'],
                       'required_review_fields':['case_sha256','bundle_sha256','reviewer','source_findings',
                                                 'economic_findings','source_status','economic_status','judgments'],
                       'missing_baseline_provenance':c['missing_baseline_provenance'],
                       'missing_forecast_provenance':c['missing_forecast_provenance'],
                       'independent_checks':{'decimal_reconstruction':c['independent_audit'],
                                             'arithmetic_reconciliation':c['arithmetic_audit']},
                       'certification_note':'NOT_CERTIFIED_BY_CODE; requires separate human review'}
    base_valued=v.get('status')=='VALUED'
    out={'version':API_VERSION,'research_mode':research_mode,'adversarial_review_summary':adversarial_review,
         'decision_input':decision_input,'review_sha256':review_sha256,
         'alternative_run_ids':list(alternative_run_ids),
         'evaluation_binding_sha256':evaluation_binding_sha256,
         'decision_binding_sha256':decision_binding_sha256,
         'case_sha256':sha(canonical(case)),'bundle_sha256':b['digest'],'data':b,'missing_baseline_provenance':c['missing_baseline_provenance'],'provenance_issues':c['provenance_issues'],'missing_forecast_provenance':c['missing_forecast_provenance'],'scenarios':c['results'],'independent_audit':c['independent_audit'],'arithmetic_audit':c['arithmetic_audit'],'stress_diagnostics':c['stress_diagnostics'],'combined_stress':c['combined_stress'],'survival_scenarios':c['survival_scenarios'],'model_applicability':c['model_applicability'],'source_status':c['source_status'],'economic_status':c['economic_status'],'review_state':c['review_state'],'falsification_conditions':c['falsification_conditions'],'value_range':value_range,'downside':downside,'economic_review_contract':economic_contract,'review_context':c['review_context'],'gates':gates,'comparison':c['comparison'],'alternatives':candidates,'decision':decision,'sensitivity':(sensitivity(base,v,[.08,.09,.10,.11,.12],[.01,.02,.025,.03]) if base_valued else []),'nwc_sensitivity':(nwc_sensitivity(base,v) if base_valued else []),'nwc_classification_sensitivity':(nwc_classification_sensitivity(base,v) if base_valued else []),'model_warnings':model_warnings,'warnings':warnings}
    if save:out['run_id']=store.save_run(b['symbol'],b['cutoff'],case,out)
    return out


def finalize_evaluation(result,adversarial_review=None,research_mode=None):
    """Apply adversarial positive-action gates to a frozen base evaluation without changing its base binding hash.

    The evaluation/decision binding hashes exclude adversarial-review gate fields so a
    newly submitted adversarial review does not make itself stale, while human review,
    alternative, risk-policy, data or case changes still invalidate prior reviews.
    """
    need(isinstance(result,dict),'evaluation result required')
    need(research_mode is None or research_mode in RESEARCH_MODES,'invalid research_mode')
    out=copy.deepcopy(result)
    gates=dict(out.get('gates') or {})
    base_gates={k:v for k,v in gates.items() if k not in ('adversarial_review','positive_action_certification')}
    di=out.get('decision_input') if isinstance(out.get('decision_input'),dict) else {}
    held=di.get('held',False);policy=di.get('risk_policy') or {}
    base_decision=decide({'held':held,'checks':base_gates,'risk_policy':policy})
    eval_bind=_evaluation_binding_sha(out,base_gates,base_decision,research_mode)
    dec_bind=sha(canonical({'evaluation_binding_sha256':eval_bind,'decision':base_decision}))
    adv_gate=adversarial_review_gate(adversarial_review)
    gates['adversarial_review']=adv_gate
    gates['positive_action_certification']=positive_action_certification_gate(research_mode,gates,adv_gate)
    out['gates']=gates
    out['research_mode']=research_mode
    out['adversarial_review_summary']=adversarial_review
    out['evaluation_binding_sha256']=eval_bind
    out['decision_binding_sha256']=dec_bind
    out['decision']=decide({'held':held,'checks':gates,'risk_policy':policy})
    old_warnings=[w for w in (out.get('warnings') or []) if not (
        w.startswith('Adversarial reviewer identity') or w.startswith('Adversarial review missing') or
        w.startswith('Adversarial review is stale') or w.startswith('Unresolved major/critical') or
        w.startswith('Open minor/info') or w.startswith('Adversarial review validity gate passed') or
        w.startswith('Positive action certification'))]
    out['warnings']=old_warnings+list(adv_gate.get('disclosure') or [])+list(
        gates['positive_action_certification'].get('disclosure') or [])
    return out
