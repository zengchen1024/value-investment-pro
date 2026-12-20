"""One tool registry powers CLI and MCP; no arbitrary URLs, paths, shell or order tools."""
import copy,json,os
from .store import Store,need
from . import providers,data,pipeline,backtest,primary,workflow
from ..analytics import reverse_dcf,multibagger,portfolio_stress,wealth
from ..engine import forecast
from ..audit import audit_model
from .independent import reconstruct

def obj(**properties):return {'type':'object','properties':properties,'required':[k for k,v in properties.items() if 'default' not in v],'additionalProperties':False}
S={'type':'string'};N={'type':'number'};I={'type':'integer'};O={'type':'object'};L={'type':'array','items':S}
B={'type':'boolean'};REFRESH={'type':'boolean','default':False};OFFLINE={'type':'boolean','default':False};PERSIST={'type':'boolean','default':False}
TOOLS={}
def tool(name,desc,schema):
    def dec(fn):TOOLS[name]=({'name':name,'description':desc,'inputSchema':schema},fn);return fn
    return dec
@tool('get_company_profile','Fetch current SH/SZ A-share profile from CNINFO; archive response. Optional refresh bypasses cache; offline serves archived bytes only.',obj(symbol=S,refresh=REFRESH,offline=OFFLINE))
def t_profile(db,symbol,refresh,offline):return providers.profile(db,symbol,refresh=refresh,offline=offline)
@tool('get_financial_statements','Fetch mapped income, balance or cashflow report data from Eastmoney. Third-party; not primary proof. Optional refresh bypasses cache; offline serves archived bytes only.',obj(symbol=S,kind={'type':'string','enum':['income','balance','cashflow']},start={'type':'string','default':'2010-01-01'},cutoff=S,refresh=REFRESH,offline=OFFLINE))
def t_fin(db,symbol,kind,start,cutoff,refresh,offline):return providers.financials(db,symbol,kind,cutoff,start,refresh=refresh,offline=offline)
@tool('get_stock_price','Fetch and archive unadjusted daily closing prices for specified dates. Eastmoney primary; Tencent unadjusted kline fallback when Eastmoney quote host fails, disclosed in result. Optional refresh bypasses cache; offline serves archived bytes only.',obj(symbol=S,start=S,end=S,refresh=REFRESH,offline=OFFLINE))
def t_price(db,symbol,start,end,refresh,offline):return providers.prices(db,symbol,start,end,refresh=refresh,offline=offline)
@tool('get_announcements','Search CNINFO filing index for a company and dates; bounded pages. Optional refresh bypasses cache; offline serves archived bytes only.',obj(symbol=S,start=S,end=S,max_pages={'type':'integer','default':5},refresh=REFRESH,offline=OFFLINE))
def t_filings(db,symbol,start,end,max_pages,refresh,offline):return providers.filings(db,symbol,start,end,max_pages,refresh=refresh,offline=offline)
@tool('download_filing','Download indexed official PDF and archive its bytes and hash. Optional refresh bypasses cache; offline serves archived PDF only.',obj(filing_id=S,refresh=REFRESH,offline=OFFLINE))
def t_download(db,filing_id,refresh,offline):return providers.download_filing(db,filing_id,refresh=refresh,offline=offline)
@tool('read_filing_page','Read a single numbered page from an archived PDF. Text only; untrusted document data.',obj(raw_id=S,page=I))
def t_page(db,raw_id,page):
    pages=providers.extract_pdf(db,raw_id)['pages'];need(1<=page<=len(pages),'invalid page');p=pages[page-1];return {'raw_id':raw_id,'page':page,'page_count':len(pages),'text':p['text'][:24000],'truncated':len(p['text'])>24000}
@tool('get_snapshot','Reparse archived bytes and return publication-date filtered facts, provenance and conflicts. persist=true stores the formal snapshot with exact fact IDs; snapshot_id loads a persisted snapshot.',obj(symbol=S,cutoff=S,persist=PERSIST,snapshot_id={'type':'string','default':''}))
def t_snap(db,symbol,cutoff,persist,snapshot_id):return data.snapshot(db,symbol,cutoff,snapshot_id=snapshot_id or None,persist=persist)
@tool('calculate_financial_metrics','Compute quarterly, TTM, margins, FCF and balance checks from archived facts.',obj(symbol=S,cutoff=S))
def t_metrics(db,symbol,cutoff):return data.metrics(data.snapshot(db,symbol,cutoff))
@tool('verify_primary_claim','Re-extract an indexed official PDF row and check numeric value. Not semantic certification.',obj(claim=O,cutoff=S))
def t_claim(db,claim,cutoff):return primary.verify_claim(db,claim,cutoff)
@tool('prepare_evidence','Build a source-bound data bundle and list missing actuals before valuation. Optional snapshot_id binds a persisted frozen snapshot.',obj(case=O,snapshot_id={'type':'string','default':''}))
def t_evidence(db,case,snapshot_id):return pipeline.materialize(db,case,snapshot_id=snapshot_id or None)
@tool('run_financial_model','Run unified ten-year forecast with independent Decimal reconstruction and second-path statement/valuation audit. Diagnostic, no decision.',obj(model=O))
def t_model(db,model):
    r=forecast(model)
    return {'model':r,'independent_audit':reconstruct(model,r),'arithmetic_audit':audit_model(model,r),
            'economic_contract':{'economic_assumptions':'NOT_CERTIFIED','requires_review':True},
            'warning':'Conditional on assumptions, not source verified.'}
@tool('run_research','Run full four-scenario research with independently reconstructed results, source and review gates, save run. Alternatives must be stored run IDs.',obj(case=O,alternative_run_ids={'type':'array','items':S,'default':[]}))
def t_run(db,case,alternative_run_ids):return pipeline.evaluate(db,case,alternative_run_ids)
@tool('get_research_run','Retrieve stored case and result by content hash.',obj(run_id=S))
def t_get(db,run_id):return db.load_run(run_id)
@tool('compare_opportunities','Recompute alternative research cases from archived inputs, compare return and stress on common basis.',obj(run_ids=L))
def t_compare(db,run_ids):
    from ..validate import opportunities
    need(3<=len(run_ids)<=31 and len(set(run_ids))==len(run_ids),'require target and >=2 distinct run IDs')
    xs=[]
    for i in run_ids:
        stored,sid=pipeline.run_snapshot(db,i)
        xs.append(pipeline.compute(db,stored['case'],snapshot_id=sid)['comparison'])
    need(len({x['name'] for x in xs})==len(xs),'duplicate company');return {'comparables':xs,'comparison':opportunities(xs[0],xs[1:])}
@tool('screen_stocks','Accounting pre-screen supplied symbol universe from local archive; never a buy list.',obj(symbols=L,cutoff=S,min_margin={'type':'number','default':0.08},min_fcf={'type':'number','default':0}))
def t_screen(db,symbols,cutoff,min_margin,min_fcf):return data.screen(db,symbols,cutoff,min_margin,min_fcf)
@tool('run_backtest','Walk-forward equal-weight simulation on explicitly supplied dated universe and total returns; not certified alpha.',obj(spec=O))
def t_backtest(db,spec):return backtest.simulate(spec)
@tool('run_reverse_dcf','Constant-growth market-implied FCFF diagnostic.',obj(price=N,shares=N,net_nonoperating=N,normalized_fcff=N,wacc=N,g=N))
def t_reverse(db,**a):return reverse_dcf(**a)
@tool('run_multibagger_test','Compute required profits and market share for a hypothetical price multiple.',obj(price=N,shares=N,multiple=N,exit_pe=N,net_margin=N,industry_revenue=N))
def t_multi(db,**a):return multibagger(**a)
@tool('run_portfolio_stress','Compute direct portfolio loss from single-stock weight and hypothetical drawdowns.',obj(weight=N,declines={'type':'array','items':N}))
def t_stress(db,**a):return portfolio_stress(**a)
@tool('run_wealth_scenario','Hypothetical compound wealth path, with end-year contributions.',obj(initial=N,years=I,annual_return=N,contribution={'type':'number','default':0}))
def t_wealth(db,**a):return wealth(**a)

@tool('workflow_start','Start or idempotently replay a persistent research workflow (collect→normalize→snapshot→metrics→NEEDS_AI→forecast→valuation→audit→NEEDS_REVIEW→risk→decision→report→archive). Request research_mode selects ordinary_research/deep_research/formal_action_review (formal requires separate human review); concurrent same-database workflow writes are explicitly rejected as busy.',obj(request=O,stop_after={'type':'string','default':''}))
def t_wf_start(db,request,stop_after):return workflow.start(db,request,stop_after=stop_after or None)
@tool('workflow_status','Get persistent workflow state, stage statuses, attempt history, artifact verification, research_mode, awaiting reason, adversarial review gate, positive-action certification and stale decision masking.',obj(workflow_id=S,verify={'type':'boolean','default':True}))
def t_wf_status(db,workflow_id,verify):return workflow.status(db,workflow_id,verify=verify)
@tool('workflow_resume','Resume a paused/failed workflow, optionally applying a request update; unchanged valid stages are reused and stale downstream stages recompute. Concurrent same-database workflow writes are explicitly rejected as busy.',{'type':'object','properties':{'workflow_id':S,'request':{'type':'object','default':{}},'stop_after':{'type':'string','default':''}},'required':['workflow_id'],'additionalProperties':False})
def t_wf_resume(db,workflow_id,request,stop_after):
    return workflow.resume(db,workflow_id,request or None,stop_after=stop_after or None)
@tool('workflow_list','List persistent research workflows (summaries only).',{'type':'object','properties':{},'required':[],'additionalProperties':False})
def t_wf_list(db):return {'workflows':workflow.list_workflows(db)}
@tool('workflow_submit_assumptions','Submit structured AI assumptions (or a case) to a workflow handoff; cannot set human review/gates; creates a new content-addressed handoff artifact and resumes. Concurrent same-database workflow writes are explicitly rejected as busy.',{'type':'object','properties':{'workflow_id':S,'assumptions':O,'case':O,'narrative':O},'required':['workflow_id'],'additionalProperties':False})
def t_wf_submit(db,workflow_id,assumptions=None,case=None,narrative=None):
    return workflow.submit_assumptions(db,workflow_id,assumptions=assumptions,case=case,narrative=narrative)
@tool('workflow_verify','Verify workflow body digests, content-addressed artifact hashes and stage artifact references.',obj(workflow_id=S))
def t_wf_verify(db,workflow_id):return workflow.verify_workflow(db,workflow_id)
@tool('workflow_get_artifact','Read one content-addressed workflow artifact by ID after hash verification.',obj(artifact_id=S))
def t_wf_artifact(db,artifact_id):
    art=workflow.load_artifact(db,artifact_id,verify=True)
    out={'artifact_id':art['id'],'media_type':art['media_type'],'sha256':art['sha256'],'created':art['created']}
    if art['media_type']=='application/json':
        try:out['data']=json.loads(art['body'].decode('utf-8'))
        except Exception:out['body_text']=art['body'].decode('utf-8',errors='replace')
    else:out['body_text']=art['body'].decode('utf-8',errors='replace')
    return out

@tool('get_adversarial_bindings','Return current workflow case/bundle/result/evaluation/decision hashes for an independent adversarial review binding.',obj(workflow_id=S))
def t_adv_bindings(db,workflow_id):return workflow.get_adversarial_bindings(db,workflow_id)
@tool('submit_adversarial_review','Submit an independent adversarial AI review bound to current workflow case/bundle/result/evaluation/decision hashes; findings include finding_id/severity/evidence/suggested_fix. Missing/stale/unresolved CRITICAL or MAJOR findings block positive-action certification; cannot approve human/gate status or impersonate human review; concurrent same-database writes are explicitly rejected as busy.',obj(workflow_id=S,review=O))
def t_adv_submit(db,workflow_id,review):return workflow.submit_adversarial_review(db,workflow_id,review)
@tool('submit_review_response','Record primary-researcher responses to adversarial findings; responses alone cannot close findings or approve gates; concurrent same-database writes are explicitly rejected as busy.',obj(workflow_id=S,review_id=S,response=O))
def t_adv_response(db,workflow_id,review_id,response):return workflow.submit_review_response(db,workflow_id,review_id,response)
@tool('list_adversarial_reviews','List adversarial AI review rounds, stale status, identity-authentication limitation, open findings and responses; never treats AI reviews as human approval.',obj(workflow_id=S))
def t_adv_list(db,workflow_id):return workflow.list_adversarial_reviews(db,workflow_id)
@tool('get_workflow_report','Read verified Chinese program-generated report data (units/display_unit/percentages/tables), markdown, manifest and verification for a workflow.',obj(workflow_id=S))
def t_get_report(db,workflow_id):return workflow.get_workflow_report(db,workflow_id)
@tool('verify_workflow_report','Verify report fields/values/units/display_unit/displays/tables/markdown/manifest against the frozen evaluation result and artifact hashes.',obj(workflow_id=S))
def t_verify_report(db,workflow_id):return workflow.verify_workflow_report(db,workflow_id)

def validate_arg(v,s,path='arguments'):
    t=s['type'];valid={'object':isinstance(v,dict),'array':isinstance(v,list),'string':isinstance(v,str),'number':type(v) in (int,float),'integer':type(v) is int,'boolean':type(v) is bool}[t];need(valid,f'{path}: expected {t}')
    if 'enum' in s:need(v in s['enum'],f'{path}: must be one of {s["enum"]}')
    if t=='array':
        need(len(v)<=5000,f'{path}: array too long')
        return [validate_arg(x,s['items'],f'{path}[{i}]') for i,x in enumerate(v)]
    if t=='object' and 'properties' in s:
        props=s['properties'];required=s.get('required',list(props));missing=[k for k in required if k not in v];extra=[k for k in v if k not in props]
        need(not missing and not extra,f'{path}: missing={missing} unexpected={extra}')
        out={}
        for k in props:
            if k in v:out[k]=validate_arg(v[k],props[k],f'{path}.{k}')
            elif 'default' in props[k]:out[k]=copy.deepcopy(props[k]['default'])
        return out
    return v
def invoke(db,name,args):
    need(name in TOOLS,'unknown tool');schema,fn=TOOLS[name];args=validate_arg(args,schema['inputSchema']);return fn(db,**args)

@tool('collect_company','Collect all three mapped statements, recent unadjusted prices and official filing index. Partial failures are reported, not hidden. Optional refresh bypasses cache; offline serves archived bytes only.',obj(symbol=S,start=S,cutoff=S,filing_pages={'type':'integer','default':5},refresh=REFRESH,offline=OFFLINE))
def t_collect(db,symbol,start,cutoff,filing_pages,refresh,offline):
    from datetime import date,timedelta
    from .store import day
    providers.symbol_ok(symbol);day(start);day(cutoff);need(start<=cutoff and 1<=filing_pages<=30,'invalid collection window');need(not (refresh and offline),'refresh and offline are mutually exclusive');steps={}
    jobs={k:(lambda k=k:providers.financials(db,symbol,k,cutoff,start,refresh=refresh,offline=offline)) for k in providers.MAP}
    jobs['recent_prices']=lambda:providers.prices(db,symbol,str(max(date.fromisoformat(start),date.fromisoformat(cutoff)-timedelta(days=21))),cutoff,refresh=refresh,offline=offline)
    jobs['filing_index']=lambda:providers.filings(db,symbol,start,cutoff,filing_pages,refresh=refresh,offline=offline)
    network_anomalies=[]
    for k,fn in jobs.items():
        try:
            res=fn();step={'status':'FETCHED','result':res}
            if isinstance(res,dict) and res.get('fallback_used'):
                step['status']='DEGRADED';errs=res.get('fallback_errors') or []
                detail=errs[0].get('eastmoney_error') if errs and isinstance(errs[0],dict) else 'primary source unavailable'
                network_anomalies.append({'step':k,'primary_source':res.get('primary_source'),'error':detail,'sources':res.get('sources')})
            steps[k]=step
        except Exception as e:steps[k]={'status':'ERROR','reason':str(e)}
    degraded=any(x['status']=='DEGRADED' for x in steps.values())
    partial=any(x['status']=='ERROR' or x.get('result',{}).get('complete_pages') is False for x in steps.values())
    out={'symbol':symbol,'steps':steps,'status':'PARTIAL' if (partial or degraded) else 'FETCHED','data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network'),'warning':'FETCHED is not verified; audit the snapshot and download specific filings.'}
    if network_anomalies:out['network_anomalies']=network_anomalies;out['warning']='Primary source failures were disclosed; fallback data may have been used; FETCHED is not verified; audit snapshot/filings.'
    return out
@tool('collect_optional_tushare','Fetch optional second-provider statements or daily valuation history using local TUSHARE_TOKEN; never expose the credential. Optional refresh bypasses cache; offline serves archived bytes only.',obj(symbol=S,kind={'type':'string','enum':['income','balance','cashflow','daily_basic']},start=S,end=S,refresh=REFRESH,offline=OFFLINE))
def t_ts(db,symbol,kind,start,end,refresh,offline):
    from .tushare_adapter import collect
    return collect(db,symbol,kind,start,end,refresh=refresh,offline=offline)
@tool('get_valuation_history','Return archived positive PE-TTM/PB history and empirical percentile. Requires optional daily valuation data.',obj(symbol=S,cutoff=S,metric={'type':'string','enum':['pe_ttm','pb']},start=S))
def t_valhist(db,symbol,cutoff,metric,start):
    from .store import day
    day(start);need(start<=cutoff,'invalid window');snap=data.snapshot(db,symbol,cutoff);rows=sorted([r for r in snap['facts'] if r['metric']==metric and r['period']>=start and r['value']>0],key=lambda x:x['period']);
    if not rows:return {'status':'UNKNOWN','reason':'no positive historical observations','conflicts':snap['conflicts']}
    last=rows[-1]['value'];return {'status':'DIAGNOSTIC','latest':last,'percentile':sum(r['value']<=last for r in rows)/len(rows),'observations':len(rows),'dates':[rows[0]['period'],rows[-1]['period']],'history':[{'date':r['period'],'value':r['value'],'source_id':r['id']} for r in rows],'conflicts':snap['conflicts'],'warning':'Positive observations only; incomplete history and provider revisions can bias percentile.'}
@tool('find_primary_rows','Search archived PDF text for exact known labels and explicit units. Return candidate page/number positions, not verified semantic claims.',obj(raw_id=S,metric=S,raw_unit=S))
def t_find(db,raw_id,metric,raw_unit):
    out=[];pages=providers.extract_pdf(db,raw_id)['pages'];contexts=primary.page_contexts(pages)
    for p,ctx in zip(pages,contexts):
        for row in primary.row_candidates(p['text'],metric,raw_unit,prior_unit=ctx):out.append({'page':p['page'],**row})
    return {'raw_id':raw_id,'candidates':out[:100],'total_candidates':len(out),'warning':'Candidate matches only; inspect reporting period, column and scope.'}

@tool('download_recent_reports','Download bounded full periodic reports from already archived official filing index, newest first. Excludes summaries and English editions. Optional refresh bypasses cache; offline serves archived PDFs only.',obj(symbol=S,cutoff=S,max_count={'type':'integer','default':10},refresh=REFRESH,offline=OFFLINE))
def t_reports(db,symbol,cutoff,max_count,refresh,offline):
    import re
    from .store import day
    providers.symbol_ok(symbol);day(cutoff);need(1<=max_count<=30,'report count out of range');need(not (refresh and offline),'refresh and offline are mutually exclusive');rows=db.db.execute('SELECT * FROM filings WHERE symbol=? AND published<=? ORDER BY published DESC,id DESC',(symbol,cutoff));chosen=[];seen=set()
    for row in rows:
        title=row['title'];
        if not re.search(r'(?:\d{4}年)?(?:年度报告|半年度报告|第一季度报告|第三季度报告|一季度报告|三季度报告)',title) or re.search(r'摘要|英文|英语|说明|审核|审计|意见|提示|问询|会议|独立董事',title):continue
        if row['url'] in seen:continue
        seen.add(row['url']);chosen.append(dict(row))
        if len(chosen)>=max_count:break
    out=[]
    for r in chosen:
        try:
            v=None
            if not refresh:
                prior=db.db.execute('SELECT id FROM raw WHERE provider="cninfo" AND kind="pdf" AND origin="network" AND symbol=? AND url=? ORDER BY retrieved DESC LIMIT 1',(symbol,r['url'])).fetchone()
                if prior:
                    raw=db.raw(prior['id'])
                    if raw['body'].startswith(b'%PDF-'):
                        v={'raw_id':prior['id'],'cached':True,'data_mode':'offline' if offline else 'cache_or_network'}
                    elif offline:raise ValueError('offline mode: archived PDF has invalid magic bytes')
            if v is None:v=providers.download_filing(db,r['id'],refresh=refresh,offline=offline)
            out.append({'filing_id':r['id'],'title':r['title'],'published':r['published'],'status':'FETCHED',**v})
        except Exception as e:out.append({'filing_id':r['id'],'title':r['title'],'status':'ERROR','reason':str(e)})
    return {'reports':out,'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network'),'warning':'Most recent matches only; completeness and correct reporting vintage must be checked.'}

@tool('suggest_primary_claims','Scan one archived report once for supported metrics; match extracted numbers to selected vendor period facts. All suggestions require semantic column/scope review.',obj(symbol=S,cutoff=S,period=S,filing_id=S,raw_id=S))
def t_claim_candidates(db,symbol,cutoff,period,filing_id,raw_id):
    from .store import day
    from ..engine import close
    day(period);need(period<=cutoff,'future period');r=db.raw(raw_id);need(r['symbol']==symbol and r['kind']=='pdf' and r['provider']=='cninfo','not matching archived report');snap=data.snapshot(db,symbol,cutoff);facts={f['metric']:f for f in snap['facts'] if f['period']==period};pages=providers.extract_pdf(db,raw_id)['pages'];contexts=primary.page_contexts(pages);out={};missing=[]
    scan_metrics=tuple(dict.fromkeys((*pipeline.ACTUAL,'minority_equity')))
    manual_column_review={'eps':'EPS rows may show single-quarter vs year-to-date values; automatic numeric matching withheld until column/period semantics are independently verified.'}
    manual_review={m:manual_column_review[m] for m in scan_metrics if m in manual_column_review}
    for metric in scan_metrics:
        if metric in manual_column_review:
            missing.append(metric);continue
        f=facts.get(metric)
        if f is None:
            missing.append(metric);continue
        hits=[];units=('CNY/share',) if metric=='eps' else ('shares','shares_10000','shares_100m') if metric in ('shares','eps_basis_shares') else ('CNY','CNY_thousand','CNY_10000','CNY_million','CNY_100m')
        for p,ctx in zip(pages,contexts):
            for u in units:
                for row in primary.row_candidates(p['text'],metric,u,prior_unit=ctx):
                    for i,n in enumerate(row['raw_numbers']):
                        v=primary.normalize_local(n.replace(',',''),u)
                        if not close(v,f['value'],.0005):continue
                        hits.append({'raw_id':raw_id,'filing_id':filing_id,'symbol':symbol,'period':period,'metric':metric,'scope':f['scope'],'page':p['page'],'line':row['line'],'raw_unit':u,'numeric_index':i,'expected_value':f['value'],'extracted_value':v,'row_text':row['text'],'vendor_fact_id':f['id'],'expected_value_source':{'kind':'archived_snapshot_fact','fact_id':f['id'],'value':f['value'],'unit':f['unit'],'period':f['period'],'published':f['published'],'scope':f['scope'],'provider':f.get('provider'),'raw_id':f.get('raw_id')}})
        if hits:out[metric]={'count':len(hits),'candidates':hits[:12],'semantic_status':'UNKNOWN'}
        else:missing.append(metric)
    result={'suggestions':out,'missing':missing,'warning':'Never auto-select first numeric match. Only candidates bound to an archived snapshot fact are emitted; metrics without a vendor fact are not matched from PDF values alone. Verify statement heading, period, column, scope and unit.'}
    if manual_review:result['manual_review']=manual_review
    return result

@tool('calculate_roic','Calculate after-tax operating return on average invested capital from explicit capital bridge inputs; reject meaningless small/nonpositive denominator.',obj(core_ebit=N,tax_rate=N,opening_invested_capital=N,closing_invested_capital=N,revenue=N))
def t_roic(db,core_ebit,tax_rate,opening_invested_capital,closing_invested_capital,revenue):
    from .store import numeric
    e,t,a,b,r=map(numeric,(core_ebit,tax_rate,opening_invested_capital,closing_invested_capital,revenue));need(0<=t<=1 and r>0,'invalid ROIC inputs');cap=(a+b)/2;n=e*(1-t)
    if cap<=0 or cap/r<.01:return {'status':'UNKNOWN','nopat':n,'average_invested_capital':cap,'reason':'Nonpositive or tiny invested capital; ROIC not economically meaningful.'}
    return {'status':'DIAGNOSTIC','nopat':n,'average_invested_capital':cap,'roic':n/cap,'warning':'Inputs must be evidence-bound and scope-consistent; not automatically certified historical ROIC.'}

@tool('get_market_universe','Fetch and archive current SH/SZ list from CNINFO. Not historical index membership or delisting history. Optional refresh bypasses cache; offline serves archived bytes only.',obj(refresh=REFRESH,offline=OFFLINE))
def t_universe(db,refresh,offline):
    import re
    u,b,cached,rid=providers.fetch_stock_list(db,refresh=refresh,offline=offline);out=[]
    for x in json.loads(b)['stockList']:
        code=str(x['code']);s=code+'.SH' if re.fullmatch(r'6\d{5}',code) else code+'.SZ' if re.fullmatch(r'[03]\d{5}',code) else None
        if s:out.append({'symbol':s,'name':x.get('zwjc','')})
    need(out,'empty market list');unique={x['symbol']:x for x in out};return {'raw_id':rid,'cached':cached,'data_mode':'offline' if offline else ('refresh' if refresh else 'cache_or_network'),'symbols':list(unique.values()),'warning':'Current list only. Do not use as historic backtest universe.'}

@tool('backtest_from_archive','Derive fixed net-margin plus FCF-margin score from archived as-of annual facts, then run supplied historical universe/total-return periods. External universe/returns not certified.',obj(spec=O))
def t_archive_backtest(db,spec):
    import copy
    from .store import sha,canonical
    out=copy.deepcopy(spec)
    for step in out['periods']:
        scores={};cutoff=step['signal_date'];records=data.screen(db,step['universe'],cutoff,min_margin=-1e6,min_fcf=-1e12)['rows']
        for r in records:
            v=r.get('values',{});ids=r.get('evidence_ids',{});score=None
            if r['status']!='UNKNOWN' and v.get('revenue',0)>0 and 'fcf' in v and 'net_margin' in v:score=v['net_margin']+v['fcf']/v['revenue']
            scores[r['symbol']]={'available_at':cutoff,'score':score,'source_id':sha(canonical(ids)) if ids else 'MISSING'}
        step['scores']=scores
    result=backtest.simulate(out);result['score_rule']='latest annual net margin + OCF-minus-capex margin, as-of archive';return result
