"""Reparse archived bytes, detect conflicting revisions and compute dated diagnostics."""
from collections import defaultdict
from .store import need,sha,canonical,day,numeric,snapshot_content_id
from .providers import parse,symbol_ok,MAPPING_VERSION
from ..engine import close

SELECTION_POLICY_VERSION='published_date_latest_v2'
FALLBACK_PROVIDERS=frozenset({'tencent'})
METRICS_VERSION='vip-metrics-2'
P2_FIELDS_VERSION='vip-p2-fields-1'
CORE_METRICS=('revenue','cost','net_income_parent','ocf','capex','assets','liabilities','equity',
              'shares','minority_equity','eps','eps_basis_shares')
P2_FINANCIAL_FIELDS=(
    'cash','inventory','receivables','payables','notes_receivable','notes_payable','contract_assets',
    'prepayments','other_current_assets','other_current_liabilities','taxes_payable',
    'employee_benefits_payable','other_noncurrent_assets','other_noncurrent_liabilities',
    'long_term_prepaid_expenses','dividends_receivable','finance_receivables','long_term_receivables',
    'other_payables','other_receivables','current_assets','current_liabilities','noncurrent_assets',
    'noncurrent_liabilities','short_term_debt','long_term_debt','bonds_payable','lease_liabilities',
    'current_liabilities_due','contract_liabilities','deferred_revenue','deferred_tax_assets',
    'deferred_tax_liabilities','provisions','fixed_assets','construction_in_progress','intangible_assets',
    'goodwill','right_of_use_assets','long_term_equity_investments','other_equity_investments',
    'trading_financial_assets','other_noncurrent_financial_assets','held_to_maturity_investments',
    'total_parent_equity','treasury_stock','operating_revenue','total_operating_cost','diluted_eps',
    'deducted_net_income_parent','interest_income','interest_expense','investment_income',
    'equity_method_income_disclosed','fair_value_change','disposal_gain','nonbusiness_income',
    'nonbusiness_expense','income_tax','minority_profit','operating_profit','total_profit',
    'selling_expense','admin_expense','research_expense','finance_expense','taxes_and_surcharges',
    'cash_from_sales','tax_refunds_received','cash_for_services','cash_paid_to_employees',
    'investment_income_cash_received','investment_recovery_cash','investment_purchase_cash',
    'disposal_long_asset_cash','disposal_subsidiary_cash','other_investing_receipts',
    'other_investing_payments','dividends_and_interest_paid','subsidiary_dividends_paid','debt_repaid',
    'loan_proceeds','bond_proceeds','absorbing_investment_cash','subsidiary_absorbing_investment_cash',
    'other_financing_receipts','other_financing_payments','cash_taxes_paid','investing_cash_flow',
    'financing_cash_flow','cash_equivalent_increase','beginning_cash_equivalents',
    'ending_cash_equivalents','fx_effect_on_cash','restricted_cash','depreciation_amortization')
VALUE_METRICS=tuple(dict.fromkeys(('revenue','cost','net_income_parent','ocf','capex','assets','liabilities','equity',
               'eps','shares','eps_basis_shares','minority_equity',*P2_FINANCIAL_FIELDS)))
EXPECTED_UNITS={m:'CNY_bn' for m in VALUE_METRICS}
EXPECTED_UNITS.update({'shares':'shares_bn','eps_basis_shares':'shares_bn','eps':'CNY/share','diluted_eps':'CNY/share'})
EPS_REL_TOL=0.02
FLOW_BASES=('flow_ytd','flow_annual','flow')
BALANCE_FIELDS=('assets','liabilities','equity','cash','inventory','receivables','payables','notes_receivable',
                'notes_payable','contract_assets','prepayments','other_current_assets','other_current_liabilities',
                'taxes_payable','employee_benefits_payable','other_noncurrent_assets','other_noncurrent_liabilities',
                'long_term_prepaid_expenses','dividends_receivable','finance_receivables','long_term_receivables',
                'other_payables','other_receivables','current_assets','current_liabilities','noncurrent_assets',
                'noncurrent_liabilities','short_term_debt','long_term_debt','bonds_payable','lease_liabilities',
                'current_liabilities_due','contract_liabilities','deferred_revenue','deferred_tax_assets',
                'deferred_tax_liabilities','provisions','fixed_assets','construction_in_progress','intangible_assets',
                'goodwill','right_of_use_assets','long_term_equity_investments','other_equity_investments',
                'trading_financial_assets','other_noncurrent_financial_assets','held_to_maturity_investments',
                'total_parent_equity','treasury_stock','minority_equity','restricted_cash')
FLOW_CONSOLIDATED_FIELDS=('revenue','cost','ocf','capex','operating_revenue','total_operating_cost',
                          'deducted_net_income_parent','interest_income','interest_expense','investment_income',
                          'equity_method_income_disclosed','fair_value_change','disposal_gain','nonbusiness_income',
                          'nonbusiness_expense','income_tax','minority_profit','operating_profit','total_profit',
                          'selling_expense','admin_expense','research_expense','finance_expense','taxes_and_surcharges',
                          'cash_from_sales','tax_refunds_received','cash_for_services','cash_paid_to_employees',
                          'investment_income_cash_received','investment_recovery_cash','investment_purchase_cash',
                          'disposal_long_asset_cash','disposal_subsidiary_cash','other_investing_receipts',
                          'other_investing_payments','dividends_and_interest_paid','subsidiary_dividends_paid',
                          'debt_repaid','loan_proceeds','bond_proceeds','absorbing_investment_cash',
                          'subsidiary_absorbing_investment_cash','other_financing_receipts','other_financing_payments',
                          'cash_taxes_paid','investing_cash_flow','financing_cash_flow','cash_equivalent_increase',
                          'beginning_cash_equivalents','ending_cash_equivalents','fx_effect_on_cash',
                          'depreciation_amortization')
FLOW_PARENT_FIELDS=('net_income_parent','eps','diluted_eps')

def revalidate(store,rows):
    parsed={}
    for f in rows:
        rid=f['raw_id']
        if rid not in parsed:
            raw=store.raw(rid);parsed[rid]={sha(canonical([rid,x])):x for x in parse(raw)}
        x=parsed[rid].get(f['id']);need(x is not None,'fact not derived from raw bytes')
        for k in ('symbol','metric','period','published','scope','unit','raw_unit','locator','raw_value'):
            need(str(x[k])==str(f[k]),'fact metadata mismatch: '+k)
        need(close(x['value'],f['value'],1e-10),'fact numeric mismatch')
    return len(rows)

def _spread_exceeds(values,tol):
    if len(values)<2:return False
    scale=max(1.0,*[abs(v) for v in values])
    return (max(values)-min(values))>tol*scale

def _scope_semantics(scope):
    """Classify an accounting-scope label semantically instead of string equality."""
    text=str(scope or '').strip().lower()
    if not text:return ('unknown','unknown')
    if any(x in text for x in ('standalone','company_only','母公司单体','单体')):
        level='standalone'
    elif any(x in text for x in ('parent','attributable','归母','母公司')):
        level='parent'
    elif any(x in text for x in ('consolidat','合并')):
        level='consolidated'
    else:
        return ('unknown','unknown')
    if any(x in text for x in ('balance','point','instant','时点','资产负债表','余额表')):
        basis='point_in_time'
    elif 'ytd' in text or 'cumulative' in text or '年初至今' in text or '累计' in text:
        basis='flow_ytd'
    elif 'annual' in text or 'full_year' in text or '年度' in text or '全年' in text:
        basis='flow_annual'
    elif 'flow' in text or '流量' in text or '利润表' in text or '现金流量表' in text or '报表' in text:
        basis='flow'
    else:
        basis='unknown'
    return (level,basis)

def scope_compatible(kind,metric_a,scope_a,metric_b,scope_b):
    """Semantic accounting compatibility for ratios/derived comparisons.

    Gross margin requires consolidated revenue/cost on the same flow basis.
    Net margin allows parent-attributable profit over consolidated revenue (or
    the same level), but rejects balance-sheet or unknown scopes. EPS consistency
    requires the same accounting level and flow basis.
    """
    la,ba=_scope_semantics(scope_a);lb,bb=_scope_semantics(scope_b)
    if 'unknown' in (la,lb,ba,bb):return False
    if kind=='gross_margin':
        return la=='consolidated' and lb=='consolidated' and ba==bb and ba in FLOW_BASES
    if kind=='net_margin':
        return ba==bb and ba in FLOW_BASES and la=='consolidated' and lb in ('consolidated','parent')
    if kind=='eps_consistency':
        return la==lb and ba==bb and ba in FLOW_BASES
    if kind=='balance_identity':
        if str(scope_a or '').strip() and str(scope_a)==str(scope_b):return True
        return la==lb=='consolidated' and ba==bb=='point_in_time'
    return False

def base_accounting_scope_errors(facts):
    errors=[];flow_bases=set()
    for f in facts:
        m=f.get('metric');scope=f.get('scope')
        level,basis=_scope_semantics(scope)
        if m in FLOW_CONSOLIDATED_FIELDS:
            ok=level=='consolidated' and basis in FLOW_BASES
            if ok:flow_bases.add(basis)
        elif m in FLOW_PARENT_FIELDS:
            ok=level=='parent' and basis in FLOW_BASES
            if ok:flow_bases.add(basis)
        elif m in BALANCE_FIELDS:
            ok=level=='consolidated' and basis=='point_in_time'
        elif m in ('shares','eps_basis_shares'):
            ok=level in ('consolidated','parent') and basis in ('point_in_time',*FLOW_BASES)
        else:
            continue
        if not ok:errors.append(f'incompatible accounting scope for {m}: {scope!r}')
    if len(flow_bases)>1:
        errors.append('inconsistent flow basis across base-period facts: '+str(sorted(flow_bases)))
    return errors

def _snapshot_storage_payload(snap):
    clean=dict(snap)
    clean['facts']=[{k:v for k,v in f.items() if k not in ('retrieved','first_retrieved','last_retrieved')} for f in snap['facts']]
    return clean

def snapshot(store,symbol,cutoff,snapshot_id=None,persist=False):
    symbol_ok(symbol);day(cutoff)
    if snapshot_id is not None:
        snap=store.load_snapshot(snapshot_id)
        need(snap.get('symbol')==symbol and snap.get('cutoff')==cutoff,'persisted snapshot symbol/cutoff mismatch')
        snap=dict(snap);snap['persisted']=True;return snap
    rows=store.facts(symbol,cutoff);revalidate(store,rows);groups=defaultdict(list)
    for r in rows:groups[(r['metric'],r['period'],r['scope'],r['unit'])].append(r)
    chosen=[];conflicts=[];revisions=[]
    for key in sorted(groups):
        raw_rs=groups[key]
        # Collapse logically identical observations across repeated/refreshed raw snapshots.
        # Keep a stable canonical fact (earliest archived observation) so unchanged data does
        # not create duplicate facts, revisions, or a different old snapshot_id when a later
        # request re-downloads the same historical report.
        observations={}
        for r in raw_rs:
            obs=(r['provider'],r['published'],r['value'])
            rank=(r.get('first_retrieved') or r.get('retrieved') or '',r.get('origin')!='network',r['raw_id'],r['id'])
            if obs not in observations or rank<observations[obs][0]:observations[obs]=(rank,r)
        rs=[x[1] for x in observations.values()]
        # Fallback providers (e.g. Tencent price) are superseded whenever a primary source exists.
        primary=[r for r in rs if r['provider'] not in FALLBACK_PROVIDERS]
        active=primary if primary else rs
        newest=max(r['published'] for r in active);latest=sorted([r for r in active if r['published']==newest],key=lambda r:(r['provider'],r['id']))
        provider_latest=[]
        for provider in sorted({r['provider'] for r in active}):
            prs=[r for r in active if r['provider']==provider];pd=max(r['published'] for r in prs)
            provider_latest.extend(sorted([r for r in prs if r['published']==pd],key=lambda r:(r['provider'],r['id'])))
        provider_latest.sort(key=lambda r:(r['provider'],r['id']))
        selected=None;conflict=False
        if len({r['provider'] for r in provider_latest})>1 and _spread_exceeds([r['value'] for r in provider_latest],.0005):
            conflicts.append({'key':key,'ids':sorted(r['id'] for r in provider_latest),'reason':'cross-provider mismatch; may be revision or scope difference'});conflict=True
        elif _spread_exceeds([r['value'] for r in latest],1e-9):
            conflicts.append({'key':key,'ids':sorted(r['id'] for r in latest),'reason':'same-publication conflicting values'});conflict=True
        else:
            # Network observations preferred, but never interpreted as primary authentication.
            selected=sorted(latest,key=lambda r:(r['origin']!='network',r['id']))[0];chosen.append(selected)
        if len(rs)>1 or conflict:
            versions=sorted(rs,key=lambda r:(r['published'],r['provider'],r['id']))
            revisions.append({'metric':key[0],'period':key[1],'scope':key[2],'unit':key[3],
                              'versions':[{'id':r['id'],'published':r['published'],'provider':r['provider'],'origin':r['origin'],
                                           'value':r['value'],'selected':selected is not None and r['id']==selected['id'],
                                           'superseded':selected is not None and r['id']!=selected['id']} for r in versions],
                              'conflict':conflict})
    # Snapshot facts are canonicalized without volatile retrieval timestamps for
    # both live and persisted snapshots, keeping bundle digests/review binding stable.
    clean_facts=sorted(({k:v for k,v in f.items() if k not in ('retrieved','first_retrieved','last_retrieved')} for f in chosen),
                       key=lambda f:(f['metric'],f['period'],f['scope'],f['unit'],f['id']))
    result={'symbol':symbol,'cutoff':cutoff,'selection_policy_version':SELECTION_POLICY_VERSION,
            'facts':clean_facts,'conflicts':conflicts,'revisions':revisions,'provenance':'BYTE_REPARSED','source_authenticity':'NOT_CERTIFIED',
            'point_in_time':'Publication-date filtered; later-published revisions stay isolated, while same-publication/backdated corrections surface as conflicts; vendor vintage not certified.'}
    snapshot_id=snapshot_content_id(result)
    result['snapshot_id']=snapshot_id
    if persist:
        store.save_snapshot(_snapshot_storage_payload(result))
        result['persisted']=True
    return result

def _tight_close(a,b,rel=1e-9,abs_tol=1e-6):
    return abs(a-b)<=max(abs_tol,rel*max(abs(a),abs(b)))

def _eps_close(reported,computed):
    return abs(reported-computed)<=max(1e-9,EPS_REL_TOL*abs(reported))

def _same_scope(rows):
    return len({r['scope'] for r in rows})==1

def _same_scope_unit(rows):
    return len({(r['scope'],r['unit']) for r in rows})==1

def metrics(snap):
    from ..validate import ttm
    fs=snap['facts'];out=[]
    by=defaultdict(list)
    for r in fs:by[(r['metric'],r['period'])].append(r)
    valid={};invalid_unit={};ambiguous={}
    for key,rows in sorted(by.items()):
        expected=EXPECTED_UNITS.get(key[0])
        good=[x for x in rows if expected is None or x.get('unit')==expected]
        bad=[x for x in rows if x not in good]
        if bad:invalid_unit[key]=bad
        if len(good)>1:ambiguous[key]=good
        elif good:valid[key]=good[0]
    periods=sorted({r['period'] for r in fs})
    for p in periods:
        r={'period':p,'checks':{},'values':{},'evidence_ids':{},'evidence_meta':{},'missing':[],'missing_p2':[],'anomalies':[]}
        def row(m,d=p):return valid.get((m,d))
        def put(name,val,rows):
            r['values'][name]=val
            r['evidence_ids'][name]=[x['id'] for x in rows]
            r['evidence_meta'][name]=[{'id':x['id'],'metric':x['metric'],'period':x['period'],'scope':x['scope'],
                                       'unit':x['unit'],'published':x.get('published'),'provider':x.get('provider')} for x in rows]
        for (m,d),rows in sorted(invalid_unit.items()):
            if d==p:r['anomalies'].append({'code':'metric_unit_mismatch','severity':'high','period':p,
                'message':f'{m} has unexpected unit {rows[0].get("unit")!r}; expected {EXPECTED_UNITS[m]!r}',
                'evidence_ids':sorted(x['id'] for x in rows)})
        for (m,d),rows in sorted(ambiguous.items()):
            if d==p:r['anomalies'].append({'code':'ambiguous_metric_scope','severity':'high','period':p,
                'message':f'multiple archived facts with different scope/unit for {m}; value omitted',
                'evidence_ids':sorted(x['id'] for x in rows)})
        for m in VALUE_METRICS:
            x=row(m)
            if x is not None:put(m,x['value'],[x])
        r['missing']=[m for m in CORE_METRICS if m not in r['values']]
        r['missing_p2']=[m for m in P2_FINANCIAL_FIELDS if m not in r['values']]
        ar,lr,er=row('assets'),row('liabilities'),row('equity')
        if None in (ar,lr,er):r['checks']['balance']='UNKNOWN'
        elif not (scope_compatible('balance_identity','assets',ar['scope'],'liabilities',lr['scope'])
                  and scope_compatible('balance_identity','assets',ar['scope'],'equity',er['scope'])):
            r['checks']['balance']='UNKNOWN'
            r['anomalies'].append({'code':'balance_scope_mismatch','severity':'high','period':p,
                'message':'assets/liabilities/equity have incompatible accounting scopes; identity not checked',
                'evidence_ids':sorted(x['id'] for x in (ar,lr,er))})
        else:r['checks']['balance']='PASS' if _tight_close(ar['value'],lr['value']+er['value']) else 'FAIL'
        orow,crow=row('ocf'),row('capex')
        if None not in (orow,crow):
            if _same_scope_unit([orow,crow]):put('fcf',orow['value']-crow['value'],[orow,crow])
            else:r['anomalies'].append({'code':'fcf_scope_or_unit_mismatch','severity':'high','period':p,
                'message':'operating cash flow and capex scope/unit differ; FCF omitted',
                'evidence_ids':sorted(x['id'] for x in (orow,crow))})
        rev,cost,profit=row('revenue'),row('cost'),row('net_income_parent')
        if rev is not None and rev['value']>0:
            rv=rev['value']
            if cost is not None:
                if scope_compatible('gross_margin','revenue',rev['scope'],'cost',cost['scope']):
                    put('gross_margin',(rv-cost['value'])/rv,[rev,cost])
                else:r['anomalies'].append({'code':'gross_margin_scope_incompatible','severity':'high','period':p,
                    'message':'revenue and cost accounting scopes are not compatible for gross margin; margin omitted',
                    'evidence_ids':sorted(x['id'] for x in (rev,cost))})
            if profit is not None:
                if scope_compatible('net_margin','revenue',rev['scope'],'net_income_parent',profit['scope']):
                    put('net_margin',profit['value']/rv,[rev,profit])
                else:r['anomalies'].append({'code':'net_margin_scope_incompatible','severity':'high','period':p,
                    'message':'revenue and parent net income accounting scopes are not compatible for net margin; margin omitted',
                    'evidence_ids':sorted(x['id'] for x in (rev,profit))})
        epsr,pr,shr=row('eps'),row('net_income_parent'),row('eps_basis_shares')
        if epsr is not None and pr is not None and shr is not None:
            if not scope_compatible('eps_consistency','eps',epsr['scope'],'net_income_parent',pr['scope']):
                r['checks']['eps_consistency']='UNKNOWN'
                r['anomalies'].append({'code':'eps_scope_mismatch','severity':'high','period':p,
                    'message':'reported EPS and parent net income have incompatible accounting scopes; comparison not performed',
                    'evidence_ids':sorted(x['id'] for x in (epsr,pr))})
            elif shr['value']<=0:r['checks']['eps_consistency']='UNKNOWN'
            else:r['checks']['eps_consistency']='PASS' if _eps_close(epsr['value'],pr['value']/shr['value']) else 'FAIL'
        else:r['checks']['eps_consistency']='UNKNOWN'
        year=int(p[:4]);prior=f'{year-1}{p[4:]}';annual=f'{year-1}-12-31'
        for m in ('revenue','net_income_parent','ocf','capex'):
            yr=row(m)
            if p.endswith('12-31') and yr is not None:
                put('ttm_'+m,yr['value'],[yr])
            else:
                xr,zr=row(m,annual),row(m,prior)
                if None not in (xr,yr,zr):
                    if _same_scope_unit([xr,yr,zr]):put('ttm_'+m,ttm(xr['value'],yr['value'],zr['value']),[xr,yr,zr])
                    else:r['anomalies'].append({'code':'ttm_scope_or_unit_mismatch','severity':'high','period':p,
                        'message':f'TTM {m} components differ in scope/unit; value omitted',
                        'evidence_ids':sorted(x['id'] for x in (xr,yr,zr))})
            prev={'06-30':'03-31','09-30':'06-30','12-31':'09-30'}.get(p[5:])
            if prev is None:
                if yr is not None:put('quarter_'+m,yr['value'],[yr])
            else:
                qr=row(m,f'{year}-{prev}')
                if yr is not None and qr is not None:
                    if _same_scope_unit([yr,qr]):put('quarter_'+m,yr['value']-qr['value'],[yr,qr])
                    else:r['anomalies'].append({'code':'quarter_scope_or_unit_mismatch','severity':'high','period':p,
                        'message':f'quarter {m} components differ in scope/unit; value omitted',
                        'evidence_ids':sorted(x['id'] for x in (yr,qr))})
        # Numeric anomaly records only; semantic/accounting interpretation remains a separate human/primary review.
        if r['checks']['balance']=='FAIL':
            r['anomalies'].append({'code':'balance_sheet_mismatch','severity':'high','period':p,
                                   'message':'assets != liabilities + equity','evidence_ids':sorted(x['id'] for x in (ar,lr,er))})
        if rev is not None and rev['value']<=0:
            r['anomalies'].append({'code':'revenue_nonpositive','severity':'medium','period':p,
                                   'message':'revenue is zero or negative','evidence_ids':[rev['id']]})
        if er is not None and er['value']<0:
            r['anomalies'].append({'code':'negative_equity','severity':'high','period':p,
                                   'message':'consolidated equity is negative','evidence_ids':[er['id']]})
        if r['checks']['eps_consistency']=='FAIL':
            r['anomalies'].append({'code':'eps_income_inconsistent','severity':'high','period':p,
                                   'message':'reported EPS is inconsistent with parent net income / weighted-average shares',
                                   'evidence_ids':sorted(x['id'] for x in (epsr,pr,shr))})
        r['semantic_review']='UNKNOWN'
        out.append(r)
    return {'symbol':snap['symbol'],'periods':out,'conflicts':snap['conflicts'],'formula_version':METRICS_VERSION,
            'mapping_version':MAPPING_VERSION,'p2_fields_version':P2_FIELDS_VERSION,'semantic_review':'NOT_CERTIFIED (numeric checks only)',
            'anomaly_count':sum(len(r['anomalies']) for r in out),
            'warnings':['All ratios use mapped vendor fields. No ROIC inferred from incomplete capital bridge.',
                        'Missing values remain missing (never filled with zero). Units/scopes are checked semantically before arithmetic; P2 model fields absent from archive remain UNKNOWN in missing_p2; numeric checks do not certify accounting semantics.']}

def screen(store,symbols,cutoff,min_margin=.08,min_fcf=0):
    out=[];need(len(symbols)<=5000,'universe too large')
    for s in sorted(set(symbols)):
        try:
            snap=snapshot(store,s,cutoff);m=metrics(snap);annual=[r for r in m['periods'] if r['period'].endswith('12-31')];r=annual[-1] if annual else {};v=r.get('values',{});required=('net_margin','fcf','revenue','net_income_parent');
            if snap['conflicts'] or r.get('checks',{}).get('balance')!='PASS' or any(k not in v for k in required) or ( __import__('datetime').date.fromisoformat(cutoff)-__import__('datetime').date.fromisoformat(r['period'])).days>550:status='UNKNOWN'
            else:status='PASS' if v['net_margin']>=min_margin and v['fcf']>=min_fcf and v['net_income_parent']>0 else 'FAIL'
            out.append({'symbol':s,'status':status,'period':r.get('period'),'values':v,'evidence_ids':r.get('evidence_ids',{})})
        except (ValueError,KeyError,TypeError) as e:out.append({'symbol':s,'status':'UNKNOWN','reason':str(e)})
    return {'rows':out,'scope':'Supplied universe only; accounting pre-screen, not a recommendation.'}
