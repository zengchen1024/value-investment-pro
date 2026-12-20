"""Value Investing Pro 2.1/P2 deterministic financial engine.
All money CNY billion, share counts billion, ratios decimal. Year-end convention.

P2-02 adds explicit non-operating income realization/investment book roll (F-01),
dynamic operating/restricted cash policy (F-02) and versioned NWC classification/
warnings (F-05). Legacy model inputs keep their original numeric results.
"""
import json, math, sys
from datetime import date
from pathlib import Path

MODEL_FORMULA_VERSION='vip-model-2-p2'
NWC_MAPPING_VERSION='nwc-map-1'
CASH_POLICY_VERSION='cash-policy-1'
SPLIT_NONOP_FIELDS=('cash_interest_income','dividend_received','equity_method_income',
                    'fair_value_change','disposal_gain','disposal_proceeds')
LEGACY_INPUT_KEYS=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex','nwc_ratio',
                   'interest_rate','investment_income','minority_profit','minority_dividend','payout',
                   'buyback','buyback_price','debt_change')
REQUIRED_INPUT_KEYS=('volume_growth','price_growth','ebit_margin','tax_rate','da','capex',
                     'interest_rate','minority_profit','minority_dividend','payout',
                     'buyback','buyback_price','debt_change')
NWC_CLASSES=('operating','financing','non_operating')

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
    nwc_policy=_validate_nwc_policy(m,opening)
    cash_policy=_validate_cash_policy(m,bridge)
    warnings=[]
    component_method=any('nwc_components' in y for y in years)
    require(not component_method or nwc_policy is not None,'nwc_components requires nwc_policy')
    if nwc_policy is not None and component_method:
        require(all('nwc_components' in y for y in years),
                'nwc_policy requires consistent component projection across all forecast years')
    dynamic_cash=cash_policy is not None
    previous = dict(opening)
    previous['operating_cash']=cash_policy['base_operating_cash'] if dynamic_cash else float(bridge['operating_cash'])
    previous['restricted_cash']=cash_policy['base_restricted_cash'] if dynamic_cash else float(bridge['restricted_cash'])
    rows = []
    for assumptions in years:
        v = {key: number(assumptions[key], key) for key in REQUIRED_INPUT_KEYS}
        require(v['volume_growth'] > -1 and v['price_growth'] > -1 and 0 <= v['tax_rate'] <= 1
                and 0 <= v['payout'] <= 1 and v['interest_rate'] >= 0, 'invalid growth/tax/payout/rate')
        require(min(v['da'], v['capex'], v['buyback'], v['minority_dividend']) >= 0 and v['buyback_price'] > 0,
                'invalid spending')
        require(0 <= v['ebit_margin'] <= 1, 'ebit_margin must be within [0,1]')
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
            warnings.append(f'negative NWC unwinding causes cash outflow in {assumptions["year"]}: delta_nwc={delta_nwc:.6f}')
        nonop=_nonop_components(assumptions);tax=1-v['tax_rate']
        nonop_pretax=nonop['cash_interest_income']+nonop['equity_method_income']+nonop['fair_value_change']+nonop['disposal_gain']
        nonop_tax=nonop_pretax*v['tax_rate']
        # Tax on all non-operating P&L is paid in cash; investment book changes are gross
        # (equity method/FV accrue gross, dividends reduce book, disposals remove book value).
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
        shares = previous['shares'] - v['buyback'] / v['buyback_price']
        debt = previous['debt'] + v['debt_change']
        ppe = previous['ppe'] + v['capex'] - v['da']
        investments = previous['investments'] + investments_delta
        require(investments >= -1e-9, 'non-operating investment book value cannot be negative')
        if investments < 0: investments = 0.0
        after_tax_interest = interest * tax
        if dynamic_cash:
            prev_total=previous['cash'];prev_op=previous['operating_cash'];prev_res=previous['restricted_cash']
            excess_before = prev_total - prev_op - prev_res + fcff + nonop_cash - after_tax_interest - dividend - v['minority_dividend'] - v['buyback'] + v['debt_change']
            excess_cash = excess_before
            cash = excess_cash + req_op + req_res
            require(cash >= m['minimum_cash'] - 1e-9, 'liquidity shortfall; explicitly model financing or distress')
        else:
            cash = (previous['cash'] + fcff - after_tax_interest + nonop_cash
                    - dividend - v['minority_dividend'] - v['buyback'] + v['debt_change'])
            require(cash >= m['minimum_cash'], 'liquidity shortfall; explicitly model financing or distress')
            excess_cash = cash - req_op - req_res
        equity = previous['equity'] + net_income - dividend - v['minority_dividend'] - v['buyback']
        minority_equity = previous['minority_equity'] + v['minority_profit'] - v['minority_dividend']
        require(shares > 0 and min(debt, ppe, minority_equity, investments) >= -1e-9, 'invalid forecast balances')
        require(close(cash + investments + ppe + nwc, debt + equity), 'forecast balance sheet mismatch')
        row = dict(year=assumptions['year'], revenue=revenue, ebit=ebit, nopat=nopat, nwc=nwc, fcff=fcff,
                   net_income=net_income, net_income_parent=parent_profit, shares=shares, eps=parent_profit / shares,
                   dividend_per_share=dividend / shares, cash=cash, operating_cash=req_op,
                   restricted_cash=req_res, excess_cash=excess_cash, debt=debt, ppe=ppe, equity=equity,
                   minority_equity=minority_equity, investments=investments,
                   non_operating_income=nonop_pretax, non_operating_tax_paid=nonop_tax,
                   non_operating_cash_flow=nonop_cash,
                   cash_interest_income=nonop['cash_interest_income'],
                   dividend_received=nonop['dividend_received'], equity_method_income=nonop['equity_method_income'],
                   fair_value_change=nonop['fair_value_change'], disposal_gain=nonop['disposal_gain'],
                   disposal_proceeds=nonop['disposal_proceeds'], nwc_method=nwc_method)
        rows.append(row)
        previous = row

    # Terminal value: normalized next-year NOPAT with reinvestment g / incremental ROIC.
    terminal = m['terminal']
    growth = number(terminal['growth'], 'terminal growth')
    incremental_roic = number(terminal['incremental_roic'], 'terminal ROIC')
    require(incremental_roic > 0 and 0 <= growth < incremental_roic,
            'terminal growth requires feasible reinvestment')
    terminal_nopat = rows[-1]['nopat'] * (1 + growth)
    terminal_fcff = terminal_nopat * (1 - growth / incremental_roic)
    terminal_reserve_growth = 0.0
    if dynamic_cash:
        # Growth in required operating/restricted cash is a perpetual cash retention,
        # consistent with the explicit-period FCFF treatment of reserve changes.
        terminal_reserve_growth = growth * (rows[-1]['operating_cash'] + rows[-1]['restricted_cash'])
        terminal_fcff -= terminal_reserve_growth
    valuation = dcf(rows, base_year, m['wacc'], growth, bridge, opening['shares'], terminal_fcff)

    # Exit PE applies to modeled parent EPS; investor IRR uses modeled distributions and sale price.
    exit_pe = number(m['exit_pe'], 'exit PE')
    price = number(m['price'], 'price')
    require(exit_pe > 0 and rows[-1]['eps'] >= 0, 'exit PE inappropriate for loss-making company')
    dividends = [row['dividend_per_share'] for row in rows]
    exit_price = rows[-1]['eps'] * exit_pe
    hurdle = number(m['required_return'], 'required return')
    margin = number(m['margin'], 'margin')
    require(0 < hurdle < 1 and 0 <= margin < 1, 'invalid policy thresholds')
    return_ceiling = sum(x / (1 + hurdle) ** i for i, x in enumerate(dividends, 1)) + exit_price / (1 + hurdle) ** 10
    return {
        'model_formula_version':MODEL_FORMULA_VERSION,
        'rows': rows,
        'valuation': valuation,
        'terminal_fcff': terminal_fcff,
        'terminal_reserve_growth': terminal_reserve_growth,
        'exit_price': exit_price,
        'investor_irr': irr(price, dividends, exit_price),
        'buy_ceiling': min(valuation['per_share'] * (1 - margin), return_ceiling),
        'return_ceiling': return_ceiling,
        'nwc_policy':nwc_policy,
        'cash_policy':cash_policy,
        'warnings':warnings,
    }


def risk(policy):
    if any(policy.get(k) is None for k in ('weight','loss_budget','stress_decline')) or policy.get('user_confirmed') is not True: return {'status':'UNKNOWN','max_weight':None}
    w,b,d=[number(policy[k],k) for k in ('weight','loss_budget','stress_decline')]; require(0<=w<=1 and 0<=b<=1 and 0<d<=1,'bad risk inputs')
    limit=min(1,b/d); return {'status':'FAIL' if w>limit+1e-12 else 'PASS','max_weight':limit,'direct_loss':w*d,'room':w<limit-1e-12}

def decide(m):
    states=('PASS','FAIL','UNKNOWN'); checks=m['checks']; required=('evidence','audit','quality','fatal_risk_absent','opportunity','return','margin')
    for k in required:
        c=checks[k]; require(c['status'] in states,'invalid three-state status')
        if c['status']!='UNKNOWN': require(bool(c.get('basis')),'non-unknown gate requires basis')
    s={k:checks[k]['status'] for k in required}; held=m['held']; require(type(held) is bool,'held must be boolean'); r=risk(m['risk_policy'])
    if s['fatal_risk_absent']=='FAIL' and s['evidence']=='PASS' and held: action,reason='SELL_REVIEW','verified fatal risk; human review'
    elif r['status']=='FAIL' and held: action,reason='REDUCE_REVIEW','confirmed risk budget exceeded'
    elif s['evidence']!='PASS' or s['audit']!='PASS': action,reason='DEFER','data or audit gate not passed'
    elif s['fatal_risk_absent']!='PASS' or r['status']=='UNKNOWN': action,reason='DEFER','critical risk unknown'
    elif held and s['quality']=='FAIL': action,reason='SELL_REVIEW','investment thesis failed; human review'
    elif all(v=='PASS' for v in s.values()) and r['status']=='PASS' and r.get('room') and m['risk_policy'].get('proposed_weight') is not None and m['risk_policy']['weight']<m['risk_policy']['proposed_weight']<=r['max_weight']: action,reason='BUY_REVIEW','all gates passed; proposed size within budget'
    elif 'UNKNOWN' in s.values(): action,reason='DEFER','unverified decision gate'
    else: action,reason=('HOLD' if held else 'WATCH'),'buy conditions not met'
    return {'action':action,'reason':reason,'risk':r,'automatic_trade':False}

def main():
    cmd,path=sys.argv[1:]; data=json.loads(Path(path).read_text(encoding='utf-8'))
    fn={'forecast':forecast,'decide':decide,'actual':check_actual,'evidence':lambda x:sorted(evidence(x['records'],x['as_of']))}[cmd]
    print(json.dumps(fn(data),ensure_ascii=False,indent=2,allow_nan=False))
if __name__=='__main__': main()
