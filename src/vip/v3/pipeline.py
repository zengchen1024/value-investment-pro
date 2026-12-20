"""V3 production pipeline. Never trust booleans embedded in an LLM-generated case."""
from datetime import date
from .store import need,sha,canonical,day
from .providers import symbol_ok
from .data import snapshot,metrics,base_accounting_scope_errors
from .primary import verify_claim
from .independent import reconstruct
from .. import API_VERSION
from ..engine import forecast,check_actual,close,decide
from ..analytics import sensitivity,portfolio_stress,nwc_sensitivity,nwc_classification_sensitivity

ACTUAL=('revenue','cost','ocf','capex','assets','liabilities','equity','shares','net_income_parent','eps_basis_shares','eps')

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
def register_review(store,case,review):
    """Human CLI only; an attestation, not cryptographic proof of human identity."""
    cid=sha(canonical(case));b=materialize(store,case);need(review['case_sha256']==cid and review['bundle_sha256']==b['digest'],'review not bound to case/source snapshot');need(isinstance(review['reviewer'],str) and review['reviewer'].strip(),'named reviewer required');need(isinstance(review.get('source_findings'),str) and review['source_findings'].strip(),'source findings required');need(isinstance(review.get('economic_findings'),str) and review['economic_findings'].strip(),'economic findings required');need(review.get('source_status') in ('PASS','FAIL','UNKNOWN') and review.get('economic_status') in ('PASS','FAIL','UNKNOWN'),'invalid review status');
    if review['source_status']=='PASS':need(not b['missing'] and not b['errors'] and set(b['proofs'])==set(ACTUAL) and b['price'] is not None and b['price']['origin']=='network','primary matches or network price missing; cannot approve source gate')
    for key in ('quality','fatal_risk_absent'):
        item=review['judgments'][key];need(item['status'] in ('PASS','FAIL','UNKNOWN'),'invalid judgment');
        if item['status']!='UNKNOWN':need(bool(item.get('rationale')) and bool(item.get('evidence_ids')) and set(item['evidence_ids'])<=set(b['source_ids']),'judgment evidence not in source snapshot')
    body=canonical(review);review_db(store)
    with store.db:store.db.execute('INSERT OR REPLACE INTO reviews VALUES(?,?,?)',(cid,body,sha(body)))
    return {'case_sha256':cid,'review_sha256':sha(body),'warning':'Local attestation only; authorship not authenticated. Do not let the analysis agent create it.'}
def get_review(store,case,bundle):
    review_db(store);r=store.db.execute('SELECT * FROM reviews WHERE case_id=?',(sha(canonical(case)),)).fetchone()
    if not r:return None
    need(sha(r['body'])==r['digest'],'review hash mismatch');j=__import__('json').loads(r['body']);return j if j['bundle_sha256']==bundle['digest'] else None

def compute(store,case,snapshot_id=None):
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

    known_ids=set(bundle['source_ids']);provenance=case['baseline_provenance'];missing_provenance=[]
    provenance_keys=list(base_model['base'])+['bridge.'+x for x in base_model['bridge']]+['price']
    for policy_key in ('cash_policy','nwc_policy'):
        if base_model.get(policy_key) is not None:provenance_keys.append(policy_key)
    for key in provenance_keys:
        entry=provenance.get(key,{})
        if (entry.get('kind') not in ('actual','estimate','judgment') or not entry.get('rationale')
                or not entry.get('evidence_ids') or not set(entry['evidence_ids'])<=known_ids):
            missing_provenance.append(key)
    shared_keys=('base','bridge','base_year','valuation_date','price','unit','share_unit','required_return','margin','minimum_cash')
    for name,model in models.items():
        need(bool(case['scenario_rationales'][name]),'missing scenario rationale')
        for key in shared_keys:
            need(model.get(key)==base_model.get(key),'scenario starting point differs: '+key)
        for key in ('cash_policy','nwc_policy'):
            need((key in model)==(key in base_model) and model.get(key)==base_model.get(key),'scenario starting point differs: '+key)

    results={name:forecast(model) for name,model in models.items()}
    audit={name:reconstruct(models[name],result) for name,result in results.items()}
    base_result=results['base'];base_per_share=base_result['valuation']['per_share']
    need(results['bear']['valuation']['per_share']<=base_per_share<=results['bull']['valuation']['per_share']
         and results['stress']['valuation']['per_share']<=base_per_share,'scenario ordering invalid')

    review=get_review(store,case,bundle)
    source_ready=(not bundle['missing'] and not bundle['errors'] and set(bundle['proofs'])==set(ACTUAL)
                  and bundle['price'] is not None and bundle['price']['origin']=='network')
    evidence_status=review['source_status'] if review and source_ready else 'UNKNOWN'
    audit_status=(review['economic_status']
                  if review and not missing_provenance and not bundle['errors'] and not bundle['missing'] else 'UNKNOWN')
    price=base_model['price']
    comparison={'name':bundle['symbol'],'currency':'CNY','as_of':cutoff,'horizon':10,'base_irr':base_result['investor_irr'],
                'stress_loss':max(0,min(1,1-results['stress']['valuation']['per_share']/price)),
                'verified':evidence_status=='PASS' and audit_status=='PASS',
                'basis':'recomputed common forecast; stress intrinsic-value loss proxy'}
    return {'bundle':bundle,'review_present':review is not None,'missing_baseline_provenance':missing_provenance,
            'source_status':evidence_status,'economic_status':audit_status,'results':results,
            'independent_audit':audit,'comparison':comparison,'review':review}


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
        for k in gates:gates[k]={'status':rv['judgments'][k]['status'],'basis':{'rationale':rv['judgments'][k].get('rationale'),'evidence_ids':rv['judgments'][k].get('evidence_ids')}}
    gates['evidence']={'status':c['source_status'],'basis':{'bundle_sha256':b['digest'],'missing':b['missing'],'errors':b['errors']}};gates['audit']={'status':c['economic_status'],'basis':{'arithmetic':c['independent_audit'],'missing_provenance':c['missing_baseline_provenance']}};gates['return']={'status':'PASS' if v['investor_irr']>=base['required_return'] else 'FAIL','basis':{'irr':v['investor_irr'],'hurdle':base['required_return']}};gates['margin']={'status':'PASS' if base['price']<=v['buy_ceiling'] else 'FAIL','basis':{'price':base['price'],'ceiling':v['buy_ceiling']}}
    candidates=[];seen={b['symbol']};need(len(alternative_run_ids)<=30,'too many alternative cases')
    for rid in alternative_run_ids:
        old,sid=run_snapshot(store,rid);cc=compute(store,old['case'],snapshot_id=sid);x=cc['comparison'];need(x['name'] not in seen,'duplicate or self alternative');seen.add(x['name']);x['basis']={'run_id':rid,'recomputed':True,'snapshot_id':sid};candidates.append(x)
    gates['opportunity']=opportunities(c['comparison'],candidates)
    # Only separate user-controlled review policy is accepted; ignore LLM case booleans.
    policy=rv.get('risk_policy',{}) if rv else {};decision=decide({'held':case['held'],'checks':gates,'risk_policy':policy})
    model_warnings={}
    for name,res in c['results'].items():
        if res.get('warnings'):model_warnings[name]=list(res['warnings'])
    warnings=['Not a trade; scenario values are conditional.','Source numerical matches do not prove semantic validity; independent local review required.','Year-end convention only; vendor snapshots are not certified point-in-time history.']
    for name,items in model_warnings.items():
        for msg in items:warnings.append(f'{name}: {msg}')
    out={'version':API_VERSION,'case_sha256':sha(canonical(case)),'bundle_sha256':b['digest'],'data':b,'missing_baseline_provenance':c['missing_baseline_provenance'],'scenarios':c['results'],'independent_audit':c['independent_audit'],'gates':gates,'comparison':c['comparison'],'alternatives':candidates,'decision':decision,'sensitivity':sensitivity(base,v,[.08,.09,.10,.11,.12],[.01,.02,.025,.03]),'nwc_sensitivity':nwc_sensitivity(base,v),'nwc_classification_sensitivity':nwc_classification_sensitivity(base,v),'model_warnings':model_warnings,'warnings':warnings}
    if save:out['run_id']=store.save_run(b['symbol'],b['cutoff'],case,out)
    return out
