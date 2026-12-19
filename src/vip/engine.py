"""Value Investing Pro 2.1: deterministic, standard-library financial engine.
All money CNY billion, share counts billion, ratios decimal. Year-end convention.
"""
import json, math, sys
from datetime import date
from pathlib import Path

def require(ok, message):
    if not ok: raise ValueError(message)

def number(x, name):
    require(type(x) in (float,int) and math.isfinite(x), f'{name}: finite number required')
    return x

def close(a,b,tol=1e-6): return abs(a-b)<=tol*max(1,abs(a),abs(b))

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
    net=b['cash']-b['restricted_cash']-b['operating_cash']+b['investments']-b['debt']-b['minority_value']-b['other_claims']
    f=number(terminal_fcff,'normalized terminal FCFF'); require(f>=0,'negative terminal FCFF: use explicit recovery/liquidation model')
    pv=sum(v/(1+wacc)**i for i,v in enumerate(vals,1)); tv=f/(wacc-g)/(1+wacc)**10
    return {'enterprise_value':pv+tv,'explicit_pv':pv,'terminal_pv':tv,'net_nonoperating':net,'equity_value':pv+tv+net,'per_share':(pv+tv+net)/shares,'terminal_share_ev':tv/(pv+tv) if pv+tv>0 else None}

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
    # Simplified consolidated balance sheet: cash + investments + PPE + net operating WC = debt + total equity.
    require(close(opening['cash'] + opening['investments'] + opening['ppe'] + opening['nwc'],
                  opening['debt'] + opening['equity']), 'opening balance mismatch')
    bridge = m['bridge']
    require(close(bridge['cash'], opening['cash']) and close(bridge['debt'], opening['debt'])
            and close(bridge['investments'], opening['investments']), 'bridge must match opening balance')
    require(bridge['minority_value'] >= 0 and (opening['minority_equity'] == 0 or bridge['minority_value'] > 0),
            'minority claim omitted')

    previous = dict(opening)
    rows = []
    input_keys = ('volume_growth', 'price_growth', 'ebit_margin', 'tax_rate', 'da', 'capex', 'nwc_ratio',
                  'interest_rate', 'investment_income', 'minority_profit', 'minority_dividend', 'payout',
                  'buyback', 'buyback_price', 'debt_change')
    for assumptions in years:
        v = {key: number(assumptions[key], key) for key in input_keys}
        require(v['volume_growth'] > -1 and v['price_growth'] > -1 and 0 <= v['tax_rate'] <= 1
                and 0 <= v['payout'] <= 1 and v['interest_rate'] >= 0, 'invalid growth/tax/payout/rate')
        require(min(v['da'], v['capex'], v['buyback'], v['minority_dividend']) >= 0 and v['buyback_price'] > 0,
                'invalid spending')

        # Operating build-up: revenue -> EBIT -> NOPAT -> FCFF.
        revenue = previous['revenue'] * (1 + v['volume_growth']) * (1 + v['price_growth'])
        ebit = revenue * v['ebit_margin']
        nopat = ebit * (1 - v['tax_rate'])
        nwc = revenue * v['nwc_ratio']
        delta_nwc = nwc - previous['nwc']
        fcff = nopat + v['da'] - v['capex'] - delta_nwc
        # Financing and shareholder flows; the income statement, cash and equity must articulate.
        interest = previous['debt'] * v['interest_rate']
        net_income = (ebit - interest + v['investment_income']) * (1 - v['tax_rate'])
        parent_profit = net_income - v['minority_profit']
        dividend = max(parent_profit, 0) * v['payout']
        shares = previous['shares'] - v['buyback'] / v['buyback_price']
        debt = previous['debt'] + v['debt_change']
        ppe = previous['ppe'] + v['capex'] - v['da']
        after_tax_interest = interest * (1 - v['tax_rate'])
        after_tax_investment_income = v['investment_income'] * (1 - v['tax_rate'])
        cash = (previous['cash'] + fcff - after_tax_interest + after_tax_investment_income
                - dividend - v['minority_dividend'] - v['buyback'] + v['debt_change'])
        equity = previous['equity'] + net_income - dividend - v['minority_dividend'] - v['buyback']
        minority_equity = previous['minority_equity'] + v['minority_profit'] - v['minority_dividend']
        require(shares > 0 and min(debt, ppe, minority_equity) >= 0, 'invalid forecast balances')
        require(cash >= m['minimum_cash'], 'liquidity shortfall; explicitly model financing or distress')
        require(close(cash + previous['investments'] + ppe + nwc, debt + equity),
                'forecast balance sheet mismatch')
        row = dict(year=assumptions['year'], revenue=revenue, ebit=ebit, nopat=nopat, nwc=nwc, fcff=fcff,
                   net_income_parent=parent_profit, shares=shares, eps=parent_profit / shares,
                   dividend_per_share=dividend / shares, cash=cash, debt=debt, ppe=ppe, equity=equity,
                   minority_equity=minority_equity, investments=previous['investments'])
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
        'rows': rows,
        'valuation': valuation,
        'terminal_fcff': terminal_fcff,
        'exit_price': exit_price,
        'investor_irr': irr(price, dividends, exit_price),
        'buy_ceiling': min(valuation['per_share'] * (1 - margin), return_ceiling),
        'return_ceiling': return_ceiling,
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
