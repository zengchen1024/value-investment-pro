"""Research-only walk-forward equal-weight simulator on explicit as-of universes and total-return series.
No live price series is treated as total return. Missing holdings or returns stop the test.
"""
from .store import need,day,numeric
import math

def simulate(spec):
    fee=numeric(spec['fee_bps'])/10000;need(0<=fee<.1,'bad fee');top=spec['top_n'];need(type(top) is int and top>0,'bad top_n');steps=spec['periods'];need(len(steps)>=2,'at least two periods required');need(spec.get('return_basis')=='total_return','total return inputs required');need(spec.get('dataset_kind') in ('synthetic','external_unverified'),'unknown dataset provenance')
    wealth=1.;bench=1.;peak=1.;mdd=0.;weights={};out=[];last_end=None
    for step in steps:
        start=day(step['signal_date']);trade=day(step['trade_date']);end=day(step['end_date']);need(start<trade<end and (last_end is None or start>=last_end),'overlapping/invalid signal trade dates');last_end=end
        universe=step['universe'];need(len(universe)==len(set(universe)) and universe,'invalid universe');scores=step['scores'];need(set(scores)==set(universe),'missing point-in-time scores; include delisted members and unknowns explicitly');rank=[]
        for s,v in scores.items():
            need(day(v['available_at'])<=start,'look-ahead score');need(v.get('source_id'),'score provenance required');
            if v['score'] is not None:rank.append((numeric(v['score']),s))
        need(len(rank)>=top,'not enough eligible securities');selected=[s for _,s in sorted(rank,key=lambda x:(-x[0],x[1]))[:top]];target={s:1/top for s in selected};turnover=sum(abs(target.get(s,0)-weights.get(s,0)) for s in set(target)|set(weights));# 1-way traded notional incl first purchase
        returns=step['returns'];need(set(selected)<=set(returns),'missing held return/delisting payoff');rs={s:numeric(returns[s]) for s in selected};need(all(x>=-1 for x in rs.values()),'invalid total return');br=numeric(step['benchmark_return']);need(br>=-1,'invalid benchmark return');gross=sum(target[s]*(1+rs[s]) for s in selected);cost=fee*turnover;need(cost<1,'cost exceeds wealth');wealth*=gross*(1-cost);bench*=1+br;peak=max(peak,wealth);mdd=max(mdd,1-wealth/peak);weights={s:target[s]*(1+rs[s])/gross for s in selected} if gross>0 else {};out.append({'signal_date':start,'trade_date':trade,'end_date':end,'selected':selected,'turnover':turnover,'period_return':gross*(1-cost)-1,'wealth':wealth,'benchmark_wealth':bench})
        if gross==0:break
    from datetime import date
    years=(date.fromisoformat(out[-1]['end_date'])-date.fromisoformat(out[0]['trade_date'])).days/365.25
    return {'periods':out,'ending_wealth':wealth,'benchmark_wealth':bench,'cagr':wealth**(1/years)-1 if years>0 else None,'benchmark_cagr':bench**(1/years)-1 if years>0 else None,'period_end_max_drawdown':mdd,'dataset_kind':spec['dataset_kind'],'certification':'NOT_CERTIFIED','warnings':['External universes/total returns/delisting completeness and vintage dates are not authenticated.','Period-end drawdown understates intra-period drawdown; fees are simplified; no execution slippage or taxes unless included in fee.','Not a live-trading engine; no evidence of alpha from synthetic data.']}
