"""Value Investing Pro 2.1/P2 deterministic financial engine.
All money CNY billion, share counts billion, ratios decimal. Year-end convention.

P2 model: F-01 non-operating cash realization, F-02 dynamic cash policy, F-03
mutually exclusive exit valuation modes, F-04 buyback/share policy, F-05 NWC
classification, F-06 terminal diagnostics/convergence, F-07 financing constraint,
F-08 timing/bridge attribution. Legacy model inputs keep their original numeric
results unless new optional policy fields are supplied.
"""
import json, math, sys
from datetime import date
from pathlib import Path

MODEL_FORMULA_VERSION='vip-model-2-p2-1'
NWC_MAPPING_VERSION='nwc-map-1'
CASH_POLICY_VERSION='cash-policy-1'
BUYBACK_POLICY_VERSION='buyback-policy-1'
VALUATION_POLICY_VERSION='valuation-policy-1'
FINANCING_POLICY_VERSION='financing-policy-1'
PARENT_EXIT_NOTE='Full parent EPS x comparable PE; no separate net cash/investments/debt bridge added.'
OPERATING_EXIT_NOTE='Operating EV (terminal FCFF x EV/FCFF multiple) + terminal non-operating bridge less claims, once.'
SPLIT_NONOP_FIELDS=('cash_interest_income','dividend_received','equity_method_income',
                    'fair_value_change','disposal_gain','disposal_proceeds')
LEGACY_INPUT_KEYS=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex','nwc_ratio',
                   'interest_rate','investment_income','minority_profit','minority_dividend','payout',
                   'buyback','buyback_price','debt_change')
REQUIRED_INPUT_KEYS=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex',
                     'interest_rate','minority_profit','minority_dividend','payout',
                     'buyback','debt_change')
NWC_CLASSES=('operating','financing','non_operating')
MIN_EBIT_MARGIN=-2.0
SURVIVAL_MODEL_REQUIRED='explicit financing, restructuring or liquidation/distress model; no going-concern valuation produced'

def require(ok, message):
    if not ok: raise ValueError(message)

def number(x, name):
    require(type(x) in (float,int) and math.isfinite(x), f'{name}: finite number required')
    return x

def close(a,b,tol=1e-6): return abs(a-b)<=tol*max(1,abs(a),abs(b))

def tight(a,b,rel=1e-8,abs_tol=1e-6): return abs(a-b)<=max(abs_tol,rel*max(abs(a),abs(b)))

def evidence(records, as_of):
    cutoff=date.fromisoformat(as_of); seen=set()
    for r in records:
        require(r['id'] not in seen,'duplicate evidence ID'); seen.add(r['id'])
        require(date.fromisoformat(r['published_at'])<=cutoff,'look-ahead evidence')
        require(date.fromisoformat(r['period_end'])<=cutoff,'future actual period')
        require(r['unit'] in ('CNY_bn','shares_bn','ratio','CNY/share','GWh'),'unsupported unit')
        number(r['value'],r['id']); require(r['source'].startswith('https://') and bool(r['locator']),'missing source/locator')
        require(r['grade'] in ('A','B','C'),'invalid evidence grade')
    return seen

def normalize(value, unit):
    return number(value,'value')*{'CNY':1e-9,'CNY_thousand':1e-6,'CNY_million':.001,'CNY_100m':.1,'CNY_bn':1,'shares':1e-9,'shares_100m':.1,'shares_bn':1,'ratio':1,'percent':.01,'CNY/share':1,'GWh':1}[unit]

def check_actual(a):
    for k in ('revenue','cost','ocf','capex','fcf','assets','liabilities','equity','shares','net_income_parent','eps_basis_shares','eps'):
        number(a[k],k)
    require(a['revenue']>0 and a['shares']>0 and a['eps_basis_shares']>0 and a['capex']>=0,'invalid actuals')
    require(close(a['assets'],a['liabilities']+a['equity'],.0005),'balance sheet does not balance')
    require(close(a['fcf'],a['ocf']-a['capex'],.0005),'FCF mismatch')
    require(close(a['eps'],a['net_income_parent']/a['eps_basis_shares'],.005),'EPS mismatch (weighted average shares)')

def dcf(flows, valuation_year, wacc, g, bridge, shares, terminal_fcff=None):
    require(0<=g<wacc<1 and shares>0,'invalid WACC/g/shares')
    require(len(flows)==10 and [x['year'] for x in flows]==list(range(valuation_year+1,valuation_year+11)),'DCF requires exactly ten future years; exclude base year')
    vals=[number(x['fcff'],'FCFF') for x in flows]
    keys=('cash','restricted_cash','operating_cash','investments','debt','minority_value','other_claims')
    b={k:number(bridge[k],k) for k in keys}; require(all(v>=0 for v in b.values()),'bridge values must be nonnegative')
    require(b['restricted_cash']+b['operating_cash']<=b['cash'],'cash overlap or exceeds cash')
    components={'cash':b['cash'],'restricted_cash':-b['restricted_cash'],'operating_cash':-b['operating_cash'],
                'investments':b['investments'],'debt':-b['debt'],'minority_value':-b['minority_value'],
                'other_claims':-b['other_claims']}
    net=sum(components.values())
    f=number(terminal_fcff,'normalized terminal FCFF'); require(f>=0,'negative terminal FCFF: use explicit recovery/liquidation model')
    pv=sum(v/(1+wacc)**i for i,v in enumerate(vals,1)); tv=f/(wacc-g)/(1+wacc)**10
    return {'enterprise_value':pv+tv,'explicit_pv':pv,'terminal_pv':tv,'net_nonoperating':net,'equity_value':pv+tv+net,
            'per_share':(pv+tv+net)/shares,'terminal_share_ev':tv/(pv+tv) if pv+tv>0 else None,
            'bridge_method':'operating_ev_bridge','bridge_items':components}

def irr(price, dividends, exit_price):
    require(price>0 and exit_price>=0 and dividends and all(x>=0 for x in dividends),'invalid investor flows')
    flows=list(dividends); flows[-1]+=exit_price
    if sum(flows)==0: return -1.0
    lo,hi=-.999999,1.
    def npv(r): return sum(x/(1+r)**i for i,x in enumerate(flows,1))-price
    while npv(hi)>0: hi=hi*2+1; require(hi<1e8,'IRR out of range')
    for _ in range(120):
        mid=(lo+hi)/2
        if npv(mid)>0: lo=mid
        else: hi=mid
    return (lo+hi)/2

def _nonop_components(a):
    split=any(k in a for k in SPLIT_NONOP_FIELDS)
    def opt(k,default=0.0): return number(a[k],k) if k in a else float(default)
    if not split:
        return {'cash_interest_income':opt('investment_income',0.0),'dividend_received':0.0,
                'equity_method_income':0.0,'fair_value_change':0.0,'disposal_gain':0.0,'disposal_proceeds':0.0}
    ci=opt('cash_interest_income',0.0);div=opt('dividend_received',0.0);eq=opt('equity_method_income',0.0)
    fv=opt('fair_value_change',0.0);dg=opt('disposal_gain',0.0);dp=opt('disposal_proceeds',0.0)
    if 'cash_interest_income' in a:
        if 'investment_income' in a:
            require(close(number(a['investment_income'],'investment_income'),ci+eq+fv+dg,1e-9),
                    'investment_income must equal split non-operating P&L components')
    elif 'investment_income' in a:
        ci=number(a['investment_income'],'investment_income')-(eq+fv+dg)
    require(div>=0 and dp>=0,'invalid dividend/disposal assumptions')
    require(dp-dg>=-1e-9,'disposal book value must be nonnegative (proceeds - gain)')
    return {'cash_interest_income':ci,'dividend_received':div,'equity_method_income':eq,
            'fair_value_change':fv,'disposal_gain':dg,'disposal_proceeds':dp}

def _validate_nwc_policy(m, opening):
    policy=m.get('nwc_policy')
    if policy is None:return None
    require(isinstance(policy,dict) and policy.get('version')==NWC_MAPPING_VERSION,'nwc_policy version must be '+NWC_MAPPING_VERSION)
    classification=policy.get('classification');rationales=policy.get('rationales');components=policy.get('components')
    require(isinstance(classification,dict) and classification,'nwc_policy.classification required')
    require(isinstance(rationales,dict) and set(rationales)==set(classification),'nwc_policy.rationales must cover classified accounts')
    require(isinstance(components,dict) and set(components)==set(classification),'nwc_policy.components must cover classified accounts')
    for account,cls in classification.items():
        require(cls in NWC_CLASSES,f'nwc_policy invalid class: {account}')
        require(isinstance(rationales[account],str) and rationales[account].strip(),f'nwc_policy rationale required: {account}')
        number(components[account],'nwc_policy.components.'+account)
    op=sum(number(components[k],k) for k in classification if classification[k]=='operating')
    fin=sum(number(components[k],k) for k in classification if classification[k]=='financing')
    nonop=sum(number(components[k],k) for k in classification if classification[k]=='non_operating')
    require(tight(op,opening['nwc']),'base nwc must equal classified operating components')
    return {'version':NWC_MAPPING_VERSION,'classification':dict(classification),'rationales':dict(rationales),
            'operating_total':op,'financing_total':fin,'non_operating_total':nonop,
            'components':{k:float(v) for k,v in components.items()}}

def _validate_cash_policy(m, bridge):
    policy=m.get('cash_policy')
    if policy is None:return None
    require(isinstance(policy,dict) and policy.get('version')==CASH_POLICY_VERSION,'cash_policy version must be '+CASH_POLICY_VERSION)
    months=number(policy.get('operating_cash_months'),'cash_policy.operating_cash_months')
    require(0<=months<=24,'operating_cash_months out of range')
    base_cost=number(policy.get('base_operating_cost'),'cash_policy.base_operating_cost')
    require(base_cost>=0,'base_operating_cost must be nonnegative')
    mode=policy.get('restricted_cash_mode','fixed')
    require(mode in ('fixed','operating_cost_months'),'invalid restricted_cash_mode')
    base_op=base_cost/12*months
    require(close(base_op,bridge['operating_cash'],1e-6),'cash_policy base operating cash must match bridge.operating_cash')
    if mode=='fixed':
        res_months=None;base_res=number(bridge['restricted_cash'],'bridge.restricted_cash')
    else:
        res_months=number(policy.get('restricted_cash_months'),'cash_policy.restricted_cash_months')
        require(res_months>=0,'restricted_cash_months must be nonnegative')
        base_res=base_cost/12*res_months
        require(close(base_res,bridge['restricted_cash'],1e-6),'cash_policy base restricted cash must match bridge.restricted_cash')
    return {'version':CASH_POLICY_VERSION,'operating_cash_months':months,'base_operating_cost':base_cost,
            'restricted_cash_mode':mode,'restricted_cash_months':res_months,'base_operating_cash':base_op,
            'base_restricted_cash':base_res}

def _validate_buyback_policy(m):
    policy=m.get('buyback_policy')
    if policy is None:return None
    require(isinstance(policy,dict) and policy.get('version')==BUYBACK_POLICY_VERSION,'buyback_policy version must be '+BUYBACK_POLICY_VERSION)
    max_fraction=number(policy.get('max_fraction_of_free_cash',1.0),'buyback_policy.max_fraction_of_free_cash')
    require(0<=max_fraction<=1,'buyback max_fraction_of_free_cash out of range')
    timing=number(policy.get('timing_fraction',1.0),'buyback_policy.timing_fraction')
    require(0<=timing<=1,'buyback timing_fraction out of range')
    cancellation=number(policy.get('cancellation_fraction',1.0),'buyback_policy.cancellation_fraction')
    require(0<=cancellation<=1,'buyback cancellation_fraction out of range')
    dividend_timing=policy.get('dividend_timing','year_end')
    require(dividend_timing in ('year_end','year_start'),'buyback_policy.dividend_timing must be year_end or year_start')
    rule=policy.get('price_rule');require(isinstance(rule,dict),'buyback_policy.price_rule required')
    method=rule.get('method')
    if method=='fixed':
        price=number(rule.get('price'),'buyback_policy.price_rule.price');require(price>0,'buyback fixed price must be positive')
        out={'method':'fixed','price':price}
    elif method=='prior_eps_pe':
        multiple=number(rule.get('multiple'),'buyback_policy.price_rule.multiple');require(multiple>0,'buyback PE multiple must be positive')
        base_eps=number(rule.get('base_eps'),'buyback_policy.price_rule.base_eps');require(base_eps>0,'buyback prior_eps_pe requires base_eps')
        out={'method':'prior_eps_pe','multiple':multiple,'base_eps':base_eps}
    else:raise ValueError('unsupported buyback price_rule method')
    return {'version':BUYBACK_POLICY_VERSION,'max_fraction_of_free_cash':max_fraction,'timing_fraction':timing,
            'cancellation_fraction':cancellation,'dividend_timing':dividend_timing,'price_rule':out}

def _validate_valuation_policy(m):
    policy=m.get('valuation_policy')
    if policy is None:return {'version':VALUATION_POLICY_VERSION,'mode':'parent_eps_pe','rationale':'legacy default parent EPS x PE (no bridge add)','legacy_default':True}
    require(isinstance(policy,dict),'valuation_policy must be an object')
    require(set(policy)<={'version','mode','rationale','exit_ev_fcff'},'valuation_policy unexpected keys')
    require(policy.get('version')==VALUATION_POLICY_VERSION,'valuation_policy version must be '+VALUATION_POLICY_VERSION)
    mode=policy.get('mode');require(mode in ('parent_eps_pe','operating_ev_bridge'),'valuation_policy.mode must be parent_eps_pe or operating_ev_bridge')
    rationale=policy.get('rationale');require(isinstance(rationale,str) and rationale.strip(),'valuation_policy.rationale required')
    out={'version':VALUATION_POLICY_VERSION,'mode':mode,'rationale':rationale.strip(),'legacy_default':False}
    if mode=='parent_eps_pe':
        require('exit_ev_fcff' not in policy,'valuation_policy.exit_ev_fcff is only allowed with operating_ev_bridge')
    if mode=='operating_ev_bridge':
        multiple=number(policy.get('exit_ev_fcff'),'valuation_policy.exit_ev_fcff')
        require(multiple>0,'valuation_policy.exit_ev_fcff must be positive')
        out['exit_ev_fcff']=multiple
    return out

def _validate_financing_policy(m):
    policy=m.get('financing_policy')
    if policy is None:return None
    require(isinstance(policy,dict) and policy.get('version')==FINANCING_POLICY_VERSION,'financing_policy version must be '+FINANCING_POLICY_VERSION)
    allow=policy.get('allow_new_debt');require(type(allow) is bool,'financing_policy.allow_new_debt must be boolean')
    max_inc=policy.get('max_annual_debt_increase')
    if max_inc is not None:
        max_inc=number(max_inc,'financing_policy.max_annual_debt_increase');require(max_inc>=0,'max_annual_debt_increase must be nonnegative')
    return {'version':FINANCING_POLICY_VERSION,'allow_new_debt':allow,'max_annual_debt_increase':max_inc}

def forecast(m):
    require(m['unit'] == 'CNY_bn' and m['share_unit'] == 'shares_bn', 'canonical units required')
    require(m['valuation_date'] == f"{m['base_year']}-12-31",
            'only year-end supported; document approximation separately')
    base_year = m['base_year']
    opening = m['base']
    years = m['years']
    require([row['year'] for row in years] == list(range(base_year + 1, base_year + 11)), 'forecast dates invalid')
    for key in ('revenue', 'nwc', 'cash', 'debt', 'shares', 'ppe', 'equity', 'minority_equity', 'investments'):
        number(opening[key], key)
    require(opening['revenue'] > 0 and opening['shares'] > 0
            and min(opening['cash'], opening['debt'], opening['ppe'], opening['minority_equity'], opening['investments']) >= 0,
            'bad opening balances')
    require(close(opening['cash'] + opening['investments'] + opening['ppe'] + opening['nwc'],
                  opening['debt'] + opening['equity']), 'opening balance mismatch')
    bridge = m['bridge']
    require(close(bridge['cash'], opening['cash']) and close(bridge['debt'], opening['debt'])
            and close(bridge['investments'], opening['investments']), 'bridge must match opening balance')
    require(bridge['minority_value'] >= 0 and (opening['minority_equity'] == 0 or bridge['minority_value'] > 0),
            'minority claim omitted')
    require(bridge['restricted_cash']+bridge['operating_cash']<=bridge['cash'],'cash overlap or exceeds cash')
    minimum_cash=number(m.get('minimum_cash'),'minimum_cash')
    require(minimum_cash>=0,'minimum_cash must be nonnegative')
    price=number(m.get('price'),'price');require(price>0,'invalid investor flows')
    hurdle=number(m.get('required_return'),'required return');margin=number(m.get('margin'),'margin')
    require(0<hurdle<1 and 0<=margin<1,'invalid policy thresholds')
    terminal=m.get('terminal');require(isinstance(terminal,dict),'model.terminal required')
    growth=number(terminal.get('growth'),'terminal growth')
    incremental_roic=number(terminal.get('incremental_roic'),'terminal ROIC')
    require(incremental_roic>0 and 0<=growth<incremental_roic,'terminal growth requires feasible reinvestment')
    if 'convergence_check' in terminal:
        require(type(terminal['convergence_check']) is bool,'terminal.convergence_check must be boolean')
    wacc=number(m.get('wacc'),'wacc')
    require(0<=growth<wacc<1,'invalid WACC/g/shares')
    nwc_policy=_validate_nwc_policy(m,opening)
    cash_policy=_validate_cash_policy(m,bridge)
    buyback_policy=_validate_buyback_policy(m)
    valuation_policy=_validate_valuation_policy(m)
    financing_policy=_validate_financing_policy(m)
    nwc_warnings=[]
    component_method=any('nwc_components' in y for y in years)
    require(not component_method or nwc_policy is not None,'nwc_components requires nwc_policy')
    if nwc_policy is not None and component_method:
        require(all('nwc_components' in y for y in years),
                'nwc_policy requires consistent component projection across all forecast years')
    dynamic_cash=cash_policy is not None
    previous = dict(opening)
    previous['operating_cash']=cash_policy['base_operating_cash'] if dynamic_cash else float(bridge['operating_cash'])
    previous['restricted_cash']=cash_policy['base_restricted_cash'] if dynamic_cash else float(bridge['restricted_cash'])
    previous['treasury_shares']=0.0
    previous['cancelled_shares']=0.0
    rows = []
    survival=None

    def survival_event(trigger, year, message, **values):
        event={'trigger':trigger,'year':year,'message':message,'valuation_withheld':True,
               'required_model':SURVIVAL_MODEL_REQUIRED,
               'cash':values.get('cash'),'required_cash_floor':values.get('required_cash_floor'),
               'shortfall':values.get('shortfall'),'requested_debt_change':values.get('requested_debt_change'),
               'allowed_debt_cap':values.get('allowed_debt_cap'),
               'terminal_nopat':values.get('terminal_nopat'),'terminal_fcff':values.get('terminal_fcff')}
        return event

    def survival_result(event, warnings_extra):
        warnings=list(nwc_warnings)+list(warnings_extra)
        warnings.append(f"survival risk ({event['trigger']}) in {event['year']}: going-concern valuation withheld")
        return {'model_formula_version':MODEL_FORMULA_VERSION,'status':'SURVIVAL_RISK',
                'rows':rows,'valuation':None,'terminal_fcff':event['terminal_fcff'],
                'terminal_reserve_growth':None,'exit_price':None,'exit_valuation':None,
                'investor_irr':None,'buy_ceiling':None,'return_ceiling':None,
                'terminal_diagnostics':None,'nwc_policy':nwc_policy,'cash_policy':cash_policy,
                'buyback_policy':buyback_policy,'valuation_policy':valuation_policy,
                'financing_policy':financing_policy,'warnings':warnings,'survival_risk':event}

    for assumptions in years:
        year=assumptions['year']
        v = {key: number(assumptions[key], key) for key in REQUIRED_INPUT_KEYS}
        if buyback_policy is None:
            require('buyback_price' in assumptions,'buyback_price required')
            v['buyback_price']=number(assumptions['buyback_price'],'buyback_price')
            require(v['buyback_price']>0,'invalid spending')
        else:
            v['buyback_price']=number(assumptions['buyback_price'],'buyback_price') if 'buyback_price' in assumptions else 0.0
            require(v['buyback_price']>=0,'invalid spending')
        require(v['volume_growth'] > -1 and v['price_growth'] > -1 and 0 <= v['tax_rate'] <= 1
                and 0 <= v['payout'] <= 1 and v['interest_rate'] >= 0, 'invalid growth/tax/payout/rate')
        require(min(v['da'], v['capex'], v['buyback'], v['minority_dividend']) >= 0,
                'invalid spending')
        require(MIN_EBIT_MARGIN <= v['ebit_margin'] <= 1,
                f'ebit_margin must be within [{MIN_EBIT_MARGIN},1]')
        if financing_policy is not None:
            allowed_cap=0.0 if financing_policy['allow_new_debt'] is False else financing_policy['max_annual_debt_increase']
            limit_ok=(v['debt_change']<=1e-12) if financing_policy['allow_new_debt'] is False else True
            if financing_policy['max_annual_debt_increase'] is not None:
                limit_ok=limit_ok and v['debt_change']<=financing_policy['max_annual_debt_increase']+1e-12
            if not limit_ok:
                cap=allowed_cap if allowed_cap is not None else math.inf
                survival=survival_event('financing_constraint',year,
                    f'financing constraint: requested debt_change={v["debt_change"]:.6f} exceeds allowed cap {cap}',
                    requested_debt_change=v['debt_change'],allowed_debt_cap=cap)
                break
        revenue = previous['revenue'] * (1 + v['volume_growth']) * (1 + v['price_growth'])
        ebit = revenue * v['ebit_margin']
        nopat = ebit * (1 - v['tax_rate'])
        if nwc_policy is not None and 'nwc_components' in assumptions:
            comps=assumptions['nwc_components']
            require(isinstance(comps,dict) and set(comps)==set(nwc_policy['classification']),
                    'nwc_components must cover classified accounts')
            vals={k:number(comps[k],'nwc_components.'+k) for k in comps}
            nwc=sum(vals[k] for k in vals if nwc_policy['classification'][k]=='operating')
            nwc_method='components'
        else:
            require('nwc_ratio' in assumptions,'nwc_ratio required when nwc_components are not used')
            nwc = revenue * number(assumptions['nwc_ratio'],'nwc_ratio');nwc_method='ratio'
        delta_nwc = nwc - previous['nwc']
        if previous['nwc'] < 0 and delta_nwc > 0:
            nwc_warnings.append(f'negative NWC unwinding causes cash outflow in {year}: delta_nwc={delta_nwc:.6f}')
        nonop=_nonop_components(assumptions);tax=1-v['tax_rate']
        nonop_pretax=nonop['cash_interest_income']+nonop['equity_method_income']+nonop['fair_value_change']+nonop['disposal_gain']
        nonop_tax=nonop_pretax*v['tax_rate']
        nonop_cash=nonop['cash_interest_income']+nonop['dividend_received']+nonop['disposal_proceeds']-nonop_tax
        investments_delta=nonop['equity_method_income']+nonop['fair_value_change']-nonop['dividend_received']-(nonop['disposal_proceeds']-nonop['disposal_gain'])
        operating_cost=revenue-ebit
        if dynamic_cash:
            req_op=operating_cost/12*cash_policy['operating_cash_months']
            req_res=float(bridge['restricted_cash']) if cash_policy['restricted_cash_mode']=='fixed' else operating_cost/12*cash_policy['restricted_cash_months']
            delta_op_req=req_op-previous['operating_cash'];delta_res_req=req_res-previous['restricted_cash']
        else:
            req_op=previous['operating_cash'];req_res=previous['restricted_cash'];delta_op_req=0.0;delta_res_req=0.0
        fcff = nopat + v['da'] - v['capex'] - delta_nwc - delta_op_req - delta_res_req
        interest = previous['debt'] * v['interest_rate']
        net_income = (ebit - interest + nonop_pretax) * tax
        parent_profit = net_income - v['minority_profit']
        dividend = max(parent_profit, 0) * v['payout']
        debt = previous['debt'] + v['debt_change']
        ppe = previous['ppe'] + v['capex'] - v['da']
        investments = previous['investments'] + investments_delta
        require(investments >= -1e-9, 'non-operating investment book value cannot be negative')
        if investments < 0: investments = 0.0
        after_tax_interest = interest * tax
        if dynamic_cash:
            prev_total=previous['cash'];prev_op=previous['operating_cash'];prev_res=previous['restricted_cash']
            excess_before = prev_total - prev_op - prev_res + fcff + nonop_cash - after_tax_interest - dividend - v['minority_dividend'] + v['debt_change']
            cash_before=excess_before+req_op+req_res
            cash_floor=max(minimum_cash,req_op+req_res)
            if buyback_policy is not None:
                available=max(0.0,cash_before-cash_floor)
                actual_buyback=min(v['buyback'],available*buyback_policy['max_fraction_of_free_cash'])
            else:
                actual_buyback=v['buyback']
            cash=cash_before-actual_buyback
            liquidity_ok=cash >= cash_floor - 1e-9
        else:
            cash_before = previous['cash'] + fcff - after_tax_interest + nonop_cash - dividend - v['minority_dividend'] + v['debt_change']
            cash_floor=max(minimum_cash,req_op+req_res)
            if buyback_policy is not None:
                available=max(0.0,cash_before-cash_floor)
                actual_buyback=min(v['buyback'],available*buyback_policy['max_fraction_of_free_cash'])
            else:
                actual_buyback=v['buyback']
            cash=cash_before-actual_buyback
            liquidity_ok=cash >= cash_floor
        if buyback_policy is not None:
            rule=buyback_policy['price_rule']
            if rule['method']=='fixed':
                price_used=rule['price']
            else:
                prior_eps=rule['base_eps'] if not rows else rows[-1]['eps']
                if prior_eps>0:
                    price_used=rule['multiple']*prior_eps
                elif actual_buyback<=0:
                    price_used=0.0
                else:
                    raise ValueError('prior EPS must be positive for prior_eps_pe buyback price')
            require(actual_buyback<=0 or price_used>0,'buyback cannot reduce shares to nonpositive')
            repurchased=actual_buyback/price_used if actual_buyback>0 else 0.0
            cancelled=previous['cancelled_shares']+repurchased*buyback_policy['cancellation_fraction']
            treasury_shares=previous['treasury_shares']+repurchased*(1-buyback_policy['cancellation_fraction'])
            shares=previous['shares']-repurchased
            weighted_average=previous['shares']-repurchased*(1-buyback_policy['timing_fraction'])
            require(shares>0 and weighted_average>0,'buyback cannot reduce shares to nonpositive')
            dividend_timing=buyback_policy['dividend_timing']
            dividend_shares=previous['shares'] if dividend_timing=='year_start' else shares
            require(dividend_shares>0,'invalid forecast balances')
            eps=parent_profit/weighted_average
            dividend_per_share=dividend/dividend_shares
        else:
            price_used=v['buyback_price']
            repurchased=actual_buyback/price_used
            shares=previous['shares']-repurchased
            weighted_average=shares
            cancelled=previous['cancelled_shares']+repurchased;treasury_shares=0.0
            dividend_timing='year_end';dividend_shares=shares
            require(shares>0,'invalid forecast balances')
            eps=parent_profit/shares
            dividend_per_share=dividend/dividend_shares
        excess_cash=cash-req_op-req_res
        equity = previous['equity'] + net_income - dividend - v['minority_dividend'] - actual_buyback
        minority_equity = previous['minority_equity'] + v['minority_profit'] - v['minority_dividend']
        require(shares > 0 and weighted_average > 0 and dividend_shares > 0 and min(debt, ppe, minority_equity, investments) >= -1e-9, 'invalid forecast balances')
        require(close(cash + investments + ppe + nwc, debt + equity), 'forecast balance sheet mismatch')
        row = dict(year=year, revenue=revenue, ebit=ebit, nopat=nopat, nwc=nwc, fcff=fcff,
                   net_income=net_income, net_income_parent=parent_profit, shares=shares,
                   weighted_average_shares=weighted_average, dividend_shares=dividend_shares,
                   dividend_timing=dividend_timing, eps=eps, dividend_per_share=dividend_per_share,
                   cash=cash, operating_cash=req_op, restricted_cash=req_res, excess_cash=excess_cash,
                   debt=debt, ppe=ppe, equity=equity, minority_equity=minority_equity, investments=investments,
                   buyback_actual=actual_buyback, buyback_price_used=price_used,
                   cancelled_shares=cancelled, treasury_shares=treasury_shares,
                   non_operating_income=nonop_pretax, non_operating_tax_paid=nonop_tax,
                   non_operating_cash_flow=nonop_cash,
                   cash_interest_income=nonop['cash_interest_income'],
                   dividend_received=nonop['dividend_received'], equity_method_income=nonop['equity_method_income'],
                   fair_value_change=nonop['fair_value_change'], disposal_gain=nonop['disposal_gain'],
                   disposal_proceeds=nonop['disposal_proceeds'], nwc_method=nwc_method)
        rows.append(row)
        previous = row
        if not liquidity_ok:
            survival=survival_event('liquidity_shortfall',year,
                f'liquidity shortfall: projected cash {cash:.6f} below required floor {cash_floor:.6f}',
                cash=cash,required_cash_floor=cash_floor,shortfall=cash_floor-cash)
            break

    if survival is not None:
        return survival_result(survival,[])

    # Terminal value: normalized next-year NOPAT with reinvestment g / incremental ROIC.
    explicit_last_growth=rows[-1]['revenue']/rows[-2]['revenue']-1
    last_nopat=rows[-1]['nopat']
    explicit_last_reinvestment=(last_nopat-rows[-1]['fcff'])/last_nopat if last_nopat else None
    terminal_reinvestment=growth/incremental_roic
    if terminal.get('convergence_check') is True:
        require(growth <= explicit_last_growth + 1e-12,
                'terminal growth exceeds explicit-period revenue growth (no unsupported acceleration)')
        prior_reinvest=max(explicit_last_reinvestment or 0.0,0.0)
        require(terminal_reinvestment<=0.5+1e-12 and terminal_reinvestment<=prior_reinvest+0.25+1e-12,
                'terminal reinvestment rate is inconsistent with explicit-period convergence')
    terminal_nopat = rows[-1]['nopat'] * (1 + growth)
    terminal_fcff = terminal_nopat * (1 - growth / incremental_roic)
    terminal_reserve_growth = 0.0
    if dynamic_cash:
        terminal_reserve_growth = growth * (rows[-1]['operating_cash'] + rows[-1]['restricted_cash'])
        terminal_fcff -= terminal_reserve_growth
    terminal_warnings=[]
    if growth>explicit_last_growth+1e-12:
        terminal_warnings.append('terminal growth exceeds explicit-period revenue growth; convergence not demonstrated')
    if terminal_fcff < 0:
        event=survival_event('negative_terminal_fcff',rows[-1]['year'],
            f'negative normalized terminal FCFF ({terminal_fcff:.6f}); going-concern valuation withheld',
            terminal_nopat=terminal_nopat,terminal_fcff=terminal_fcff)
        return survival_result(event,terminal_warnings)
    # Exit valuation may reveal non-viable equity even when terminal FCFF is nonnegative.
    if valuation_policy['mode']=='parent_eps_pe':
        exit_pe=number(m.get('exit_pe'),'exit PE');require(exit_pe>0,'exit PE must be positive')
        if rows[-1]['eps']<0:
            event=survival_event('loss_making_exit',rows[-1]['year'],
                f'negative terminal parent EPS ({rows[-1]["eps"]:.6f}); parent EPS x PE exit not applicable',
                terminal_nopat=terminal_nopat,terminal_fcff=terminal_fcff)
            return survival_result(event,terminal_warnings)
        exit_price=rows[-1]['eps']*exit_pe
        exit_valuation={'mode':'parent_eps_pe','per_share':exit_price,'enterprise_value':None,
                        'equity_value':None,'bridge_added':False,'bridge_items':{},
                        'note':PARENT_EXIT_NOTE}
    else:
        multiple=valuation_policy['exit_ev_fcff']
        exit_ev=terminal_fcff*multiple
        last=rows[-1]
        terminal_excess=last['cash']-last['operating_cash']-last['restricted_cash']
        other_claims=float(bridge['other_claims'])
        items={'excess_cash':terminal_excess,'investments':last['investments'],'debt':-last['debt'],
               'minority_equity':-last['minority_equity'],'other_claims':-other_claims}
        net_bridge=sum(items.values())
        exit_equity=exit_ev+net_bridge
        require(last['shares']>0,'terminal shares must be positive')
        exit_price=exit_equity/last['shares']
        if exit_price<0:
            event=survival_event('negative_exit_value',rows[-1]['year'],
                f'negative operating exit value per share ({exit_price:.6f}); valuation withheld',
                terminal_nopat=terminal_nopat,terminal_fcff=terminal_fcff)
            return survival_result(event,terminal_warnings)
        exit_valuation={'mode':'operating_ev_bridge','per_share':exit_price,'enterprise_value':exit_ev,
                        'equity_value':exit_equity,'bridge_added':True,'bridge_items':items,
                        'exit_ev_fcff':multiple,'terminal_fcff':terminal_fcff,
                        'note':OPERATING_EXIT_NOTE}
    valuation = dcf(rows, base_year, wacc, growth, bridge, opening['shares'], terminal_fcff)
    terminal_share_ev=valuation['terminal_share_ev']
    terminal_diagnostics={'explicit_last_revenue_growth':explicit_last_growth,'terminal_growth':growth,
                          'converged_with_explicit':growth<=explicit_last_growth+1e-12,
                          'terminal_reinvestment_rate':terminal_reinvestment,
                          'explicit_last_reinvestment_rate':explicit_last_reinvestment,
                          'terminal_share_ev':terminal_share_ev,
                          'terminal_reserve_growth':terminal_reserve_growth}
    warnings=list(nwc_warnings)
    if terminal_share_ev is not None and terminal_share_ev>.6:
        warnings.append('terminal value exceeds 60% of enterprise value; review assumptions')
    if growth>explicit_last_growth+1e-12:
        warnings.append('terminal growth exceeds explicit-period revenue growth; convergence not demonstrated')
    valuation['exit_mode']=valuation_policy['mode']
    valuation['exit_bridge_components']=exit_valuation['bridge_items']
    dividends = [row['dividend_per_share'] for row in rows]
    return_ceiling = sum(x / (1 + hurdle) ** i for i, x in enumerate(dividends, 1)) + exit_price / (1 + hurdle) ** 10
    return {
        'model_formula_version':MODEL_FORMULA_VERSION,
        'status':'VALUED',
        'rows': rows,
        'valuation': valuation,
        'terminal_fcff': terminal_fcff,
        'terminal_reserve_growth': terminal_reserve_growth,
        'exit_price': exit_price,
        'exit_valuation': exit_valuation,
        'investor_irr': irr(price, dividends, exit_price),
        'buy_ceiling': min(valuation['per_share'] * (1 - margin), return_ceiling),
        'return_ceiling': return_ceiling,
        'terminal_diagnostics': terminal_diagnostics,
        'nwc_policy':nwc_policy,
        'cash_policy':cash_policy,
        'buyback_policy':buyback_policy,
        'valuation_policy':valuation_policy,
        'financing_policy':financing_policy,
        'warnings':warnings,
        'survival_risk':None,
    }


def risk(policy):
    if any(policy.get(k) is None for k in ('weight','loss_budget','stress_decline')) or policy.get('user_confirmed') is not True: return {'status':'UNKNOWN','max_weight':None}
    w,b,d=[number(policy[k],k) for k in ('weight','loss_budget','stress_decline')]; require(0<=w<=1 and 0<=b<=1 and 0<d<=1,'bad risk inputs')
    limit=min(1,b/d); return {'status':'FAIL' if w>limit+1e-12 else 'PASS','max_weight':limit,'direct_loss':w*d,'room':w<limit-1e-12}

def decide(m):
    states=('PASS','FAIL','UNKNOWN'); checks=dict(m['checks']); required=('evidence','audit','quality','fatal_risk_absent','opportunity','return','margin')
    if 'model_applicability' in checks: required=required+('model_applicability',)
    if 'solvency' in checks: required=required+('solvency',)
    for gk in ('adversarial_review','positive_action_certification'):
        if gk not in checks:
            checks[gk]={'status':'UNKNOWN','basis':{'reason':gk+' gate missing; positive action cannot be certified'}}
        required=required+(gk,)
    for k in required:
        c=checks[k]; require(c['status'] in states,'invalid three-state status')
        if c['status']!='UNKNOWN': require(bool(c.get('basis')),'non-unknown gate requires basis')
    s={k:checks[k]['status'] for k in required}; held=m['held']; require(type(held) is bool,'held must be boolean'); r=risk(m['risk_policy'])
    if s['fatal_risk_absent']=='FAIL' and s['evidence']=='PASS' and held: action,reason='SELL_REVIEW','verified fatal risk; human review'
    elif r['status']=='FAIL' and held: action,reason='REDUCE_REVIEW','confirmed risk budget exceeded'
    elif s.get('model_applicability') not in (None,'PASS'): action,reason='DEFER','model not applicable or applicability unknown'
    elif s.get('solvency') not in (None,'PASS'): action,reason='DEFER','survival/liquidity risk prevents feasible valuation'
    elif s['evidence']!='PASS' or s['audit']!='PASS': action,reason='DEFER','data or audit gate not passed'
    elif s['fatal_risk_absent']!='PASS' or r['status']=='UNKNOWN': action,reason='DEFER','critical risk unknown'
    elif held and s['quality']=='FAIL': action,reason='SELL_REVIEW','investment thesis failed; human review'
    elif all(v=='PASS' for k,v in s.items() if k not in ('adversarial_review','positive_action_certification')) and r['status']=='PASS' and r.get('room') and m['risk_policy'].get('proposed_weight') is not None and m['risk_policy']['weight']<m['risk_policy']['proposed_weight']<=r['max_weight']:
        if s.get('adversarial_review') not in (None,'PASS'):
            action,reason='DEFER','adversarial review missing, stale/invalid, or unresolved major/critical findings; positive action certification blocked'
        elif s.get('positive_action_certification') not in (None,'PASS'):
            action,reason='DEFER','positive action certification gate not passed (requires formal_action_review mode and all gates)'
        else: action,reason='BUY_REVIEW','all gates passed; proposed size within budget'
    elif all(v=='PASS' for v in s.values()) and r['status']=='PASS' and r.get('room') and m['risk_policy'].get('proposed_weight') is not None and m['risk_policy']['weight']<m['risk_policy']['proposed_weight']<=r['max_weight']: action,reason='BUY_REVIEW','all gates passed; proposed size within budget'
    elif 'UNKNOWN' in s.values(): action,reason='DEFER','unverified decision gate'
    else: action,reason=('HOLD' if held else 'WATCH'),'buy conditions not met'
    return {'action':action,'reason':reason,'risk':r,'automatic_trade':False}

def main():
    cmd,path=sys.argv[1:]; data=json.loads(Path(path).read_text(encoding='utf-8'))
    fn={'forecast':forecast,'decide':decide,'actual':check_actual,'evidence':lambda x:sorted(evidence(x['records'],x['as_of']))}[cmd]
    print(json.dumps(fn(data),ensure_ascii=False,indent=2,allow_nan=False))
if __name__=='__main__': main()
