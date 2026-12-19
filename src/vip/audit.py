"""Second computational route using backward discounting, not a second independent agent."""
from .engine import require, close

def audit_model(model, result):
    a=result['valuation']; r=model['wacc']; g=model['terminal']['growth']; rows=result['rows']
    ev=result['terminal_fcff']/(r-g)
    for row in reversed(rows):ev=(ev+row['fcff'])/(1+r)
    require(close(ev,a['enterprise_value']),'independent DCF arithmetic mismatch')
    require(close(a['equity_value'],ev+a['net_nonoperating']),'equity bridge mismatch')
    require(close(a['per_share'],a['equity_value']/model['base']['shares']),'per-share mismatch')
    prev=model['base']
    for row, inp in zip(rows,model['years']):
        require(close(row['fcff'],row['nopat']+inp['da']-inp['capex']-(row['nwc']-prev['nwc'])),'FCFF reconciliation mismatch')
        require(close(row['eps'],row['net_income_parent']/row['shares']),'EPS reconciliation mismatch')
        require(close(row['cash']+row['investments']+row['ppe']+row['nwc'],row['debt']+row['equity']),'balance reconciliation mismatch')
        prev=row
    v=result['exit_price']; irr=result['investor_irr']
    if irr>-1:
        for row in reversed(rows):v=(v+row['dividend_per_share'])/(1+irr)
        require(close(v,model['price']),'investor IRR mismatch')
    return {'arithmetic':'PASS','terminal_share_ev':a['terminal_share_ev'],'flags':(['terminal value exceeds 60% of EV; review assumptions'] if a['terminal_share_ev'] is not None and a['terminal_share_ev']>.6 else [])+(['net operating working capital negative; test unwind'] if model['base']['nwc']<0 else []),'economic_assumptions':'NOT_CERTIFIED'}
