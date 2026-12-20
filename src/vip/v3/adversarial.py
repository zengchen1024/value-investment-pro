"""Independent adversarial AI review and re-review artifacts.

Reviews are bound to the workflow case/bundle/result hashes, cannot approve
source/economic/human gates, and automatically become stale when the bound
inputs/results change. Re-review references the prior review and records
finding-by-finding responses. Platform identity cannot be proven locally, so
every record discloses that limitation and never claims certified independent
or human review. Genuine human review remains the separate local CLI
``register-review`` attestation.
"""
import copy
from datetime import datetime, timezone

from .store import need, sha, canonical
from . import workflow

REVIEW_SCHEMA = 'vip-adversarial-review-1'
RESPONSE_SCHEMA = 'vip-review-response-1'
SEVERITIES = ('CRITICAL', 'MAJOR', 'MINOR', 'INFO')
RESPONSE_STATUSES = ('RESOLVED', 'ADDRESSED', 'PARTIAL', 'NOT_ADDRESSED', 'STILL_OPEN')
FORBIDDEN_REVIEW_KEYS = frozenset({
    'source_status', 'economic_status', 'human_review', 'human_reviewed', 'human_attestation',
    'approved', 'approval', 'review_pass', 'reviewer_approved', 'gate_override', 'can_approve',
    'passes_gate', 'economic_pass', 'source_pass',
})
ALLOWED_REVIEW_KEYS = frozenset({
    'schema', 'reviewer', 'role', 'findings', 'summary', 'case_sha256', 'bundle_sha256',
    'result_sha256', 'evaluation_sha256', 'decision_sha256',
    'supersedes', 'responses_to_previous', 'independence_note', 'created',
    'scope', 'limitations',
})
ALLOWED_FINDING_KEYS = frozenset({
    'finding_id', 'severity', 'claim', 'evidence', 'evidence_ids', 'suggested_fix',
    'category', 'affected_fields', 'affected_assumptions', 'rationale',
})


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def _forbidden(obj, path='review'):
    bad = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.lower() in FORBIDDEN_REVIEW_KEYS:
                bad.append(path + '.' + k)
            bad.extend(_forbidden(v, path + '.' + str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            bad.extend(_forbidden(v, path + f'[{i}]'))
    return bad


def current_result_artifact(db, workflow_id):
    latest, _ = workflow._latest_stages(db, workflow_id)
    forecast_row = latest.get('forecast')
    need(forecast_row and forecast_row['status'] == 'PASSED' and forecast_row['output_artifacts'],
         'workflow forecast result not available for adversarial review binding')
    forecast_id = forecast_row['output_artifacts'][0]
    forecast_obj = workflow.load_artifact_json(db, forecast_id, verify=True)
    case_row = latest.get('NEEDS_AI')
    need(case_row and case_row['status'] == 'PASSED' and case_row['output_artifacts'],
         'workflow case artifact not available')
    case_id = case_row['output_artifacts'][0]
    case_obj = workflow.load_artifact_json(db, case_id, verify=True)
    eval_id = None
    eval_obj = None
    ev_row = latest.get('opportunity_risk')
    if ev_row and ev_row['status'] == 'PASSED' and ev_row['output_artifacts']:
        eval_id = ev_row['output_artifacts'][0]
        eval_obj = workflow.load_artifact_json(db, eval_id, verify=True)
    dec_id = None
    dec_obj = None
    dec_row = latest.get('decision')
    if dec_row and dec_row['status'] == 'PASSED' and dec_row['output_artifacts']:
        dec_id = dec_row['output_artifacts'][0]
        dec_obj = workflow.load_artifact_json(db, dec_id, verify=True)
    evaluation_binding = None
    decision_binding = None
    if eval_obj is not None:
        evaluation_binding = eval_obj.get('evaluation_binding_sha256')
        decision_binding = eval_obj.get('decision_binding_sha256')
    if dec_obj is not None:
        evaluation_binding = dec_obj.get('evaluation_binding_sha256') or evaluation_binding
        decision_binding = dec_obj.get('decision_binding_sha256') or decision_binding
    if evaluation_binding is None and eval_obj is not None:
        evaluation_binding = sha(canonical(eval_obj))
    if decision_binding is None and dec_obj is not None:
        decision_binding = sha(canonical(dec_obj))
    return {'case_artifact_id': case_id, 'case_sha256': sha(canonical(case_obj)),
            'bundle_sha256': forecast_obj.get('bundle_digest'),
            'result_sha256': sha(canonical({'case_sha256': sha(canonical(case_obj)),
                                            'results': forecast_obj.get('results')})),
            'forecast_artifact_id': forecast_id,
            'evaluation_artifact_id': eval_id,
            'evaluation_sha256': evaluation_binding,
            'decision_artifact_id': dec_id,
            'decision_sha256': decision_binding,
            'forecast': forecast_obj, 'case': case_obj, 'evaluation': eval_obj, 'decision': dec_obj}


def current_bindings(db, workflow_id):
    b = current_result_artifact(db, workflow_id)
    return {k: b[k] for k in ('case_sha256', 'bundle_sha256', 'result_sha256',
                              'evaluation_sha256', 'decision_sha256',
                              'case_artifact_id', 'forecast_artifact_id',
                              'evaluation_artifact_id', 'decision_artifact_id')}


def _workflow_current(db, workflow_id):
    """Require forecast + all existing downstream stage records to be current and not failed/stale."""
    try:
        wf = workflow._load_workflow(db, workflow_id)
        latest, _ = workflow._latest_stages(db, workflow_id)
        frow = latest.get('forecast')
        if not frow or frow.get('status') != 'PASSED':
            return False
        ev_row = latest.get('opportunity_risk')
        dec_row = latest.get('decision')
        if not ev_row or ev_row.get('status') != 'PASSED' or not ev_row.get('output_artifacts'):
            return False
        if dec_row is None:
            return False
        if dec_row.get('status') == 'RUNNING':
            rows = workflow._stage_rows(db, workflow_id)
            if not any(r['stage'] == 'decision' and r['status'] == 'PASSED' and r['output_artifacts']
                       for r in rows):
                return False
        elif dec_row.get('status') != 'PASSED' or not dec_row.get('output_artifacts'):
            return False
        for stage, row in latest.items():
            if stage in ('decision', 'report', 'archive'):
                # Decision/report/archive depend on the adversarial summary itself; they may
                # be stale awaiting resume after this review was submitted while rendering.
                if row.get('status') == 'FAILED':
                    return False
                continue
            if row.get('status') in ('FAILED', 'RUNNING', 'INVALIDATED'):
                return False
            if row.get('status') not in ('PASSED', 'SKIPPED') and not (
                    stage == 'NEEDS_REVIEW' and row.get('status') == 'NEEDS_REVIEW'):
                continue
            try:
                expected, _ = workflow._expected_input(db, wf, stage, latest, tolerant=True)
            except Exception:
                return False
            if expected is None or row.get('input_digest') != expected:
                return False
        return True
    except Exception:
        return False


def _bindings_match(meta, bindings):
    for key in ('case_sha256', 'bundle_sha256', 'result_sha256', 'evaluation_sha256', 'decision_sha256'):
        if meta.get(key) != bindings.get(key):
            return False
    return True


def _normalize_finding(f, idx, source_ids):
    label = f'findings[{idx}]'
    need(isinstance(f, dict), label + ' must be an object')
    extra = set(f) - ALLOWED_FINDING_KEYS
    need(not extra, label + ' unexpected keys: ' + str(sorted(extra)))
    fid = f.get('finding_id')
    need(isinstance(fid, str) and fid.strip(), label + '.finding_id required')
    sev = f.get('severity')
    need(sev in SEVERITIES, label + '.severity must be one of ' + '/'.join(SEVERITIES))
    claim = f.get('claim')
    need(isinstance(claim, str) and claim.strip(), label + '.claim required')
    fix = f.get('suggested_fix')
    need(isinstance(fix, str) and fix.strip(), label + '.suggested_fix required')
    evidence = f.get('evidence')
    if isinstance(evidence, str):
        need(evidence.strip(), label + '.evidence must be non-empty')
        evidence = [evidence]
    need(isinstance(evidence, list) and evidence and all(isinstance(x, str) and x.strip() for x in evidence),
         label + '.evidence must be non-empty string(s)')
    eids = f.get('evidence_ids')
    if eids is not None:
        need(isinstance(eids, list) and eids and all(isinstance(x, str) and x for x in eids),
             label + '.evidence_ids must be a list of strings')
        if source_ids is not None:
            need(set(eids) <= set(source_ids), label + '.evidence_ids not in archived source snapshot')
    return {'finding_id': fid.strip(), 'severity': sev, 'claim': claim.strip(),
            'evidence': list(evidence), 'evidence_ids': list(eids) if eids else [],
            'suggested_fix': fix.strip(),
            'category': f.get('category'), 'affected_fields': list(f.get('affected_fields') or []),
            'affected_assumptions': list(f.get('affected_assumptions') or []),
            'rationale': f.get('rationale')}


def _validate_responses_to_previous(responses, prior_findings):
    need(isinstance(responses, list), 're-review requires responses_to_previous list')
    prior_ids = [f['finding_id'] for f in prior_findings]
    seen = set()
    out = []
    for i, item in enumerate(responses):
        need(isinstance(item, dict), f'responses_to_previous[{i}] must be an object')
        fid = item.get('finding_id')
        need(fid in prior_ids, f'responses_to_previous[{i}].finding_id not in prior review findings')
        need(fid not in seen, 'duplicate responses_to_previous finding_id: ' + str(fid))
        seen.add(fid)
        status = item.get('status')
        need(status in RESPONSE_STATUSES, f'responses_to_previous[{i}].status invalid')
        rationale = item.get('rationale')
        need(isinstance(rationale, str) and rationale.strip(),
             f'responses_to_previous[{i}].rationale required')
        evidence = item.get('evidence')
        if evidence is None:
            evidence = []
        elif isinstance(evidence, str):
            evidence = [evidence]
        need(isinstance(evidence, list) and all(isinstance(x, str) and x.strip() for x in evidence),
             f'responses_to_previous[{i}].evidence must be strings')
        out.append({'finding_id': fid, 'status': status, 'rationale': rationale.strip(),
                    'evidence': list(evidence)})
    missing = [fid for fid in prior_ids if fid not in seen]
    need(not missing, 're-review must address every prior finding: missing ' + ', '.join(missing))
    return out


@workflow.serialized
def submit_review(db, workflow_id, review):
    """Submit an independent adversarial AI review bound to current workflow hashes."""
    need(isinstance(review, dict), 'review must be an object')
    bad = _forbidden(review)
    need(not bad, 'adversarial review cannot set human/gate approval fields: ' + ', '.join(bad[:5]))
    extra = set(review) - ALLOWED_REVIEW_KEYS
    need(not extra, 'unexpected adversarial review keys: ' + str(sorted(extra)))
    if 'schema' in review:
        need(review['schema'] == REVIEW_SCHEMA, 'review schema must be ' + REVIEW_SCHEMA)
    reviewer = review.get('reviewer')
    need(isinstance(reviewer, str) and reviewer.strip(), 'named reviewer required')
    role = review.get('role', 'independent_adversarial_ai')
    need(role in ('independent_adversarial_ai', 'independent_ai_reviewer', 'adversarial_reviewer_ai'),
         'adversarial review role must be an independent AI role; it cannot impersonate human review')
    wf = workflow._load_workflow(db, workflow_id)
    bindings = current_result_artifact(db, workflow_id)
    need(_workflow_current(db, workflow_id),
         'workflow evaluation/decision results are not current (complete the workflow first); resume workflow before submitting adversarial review')
    need(bindings.get('evaluation_sha256') and bindings.get('decision_sha256'),
         'workflow evaluation/decision bindings unavailable; complete the workflow before submitting adversarial review')
    for key in ('case_sha256', 'bundle_sha256', 'result_sha256', 'evaluation_sha256', 'decision_sha256'):
        if key in review and review[key] is not None:
            need(isinstance(review[key], str) and review[key] == bindings[key],
                 f'adversarial review {key} does not match current workflow binding (stale or wrong)')
    findings_raw = review.get('findings')
    need(isinstance(findings_raw, list), 'findings list required')
    source_ids = forecast_source_ids(db, bindings['forecast_artifact_id'])
    findings = []
    seen_ids = set()
    for i, f in enumerate(findings_raw):
        nf = _normalize_finding(f, i, source_ids)
        need(nf['finding_id'] not in seen_ids, 'duplicate finding_id: ' + nf['finding_id'])
        seen_ids.add(nf['finding_id'])
        findings.append(nf)
    summary = review.get('summary', '')
    need(isinstance(summary, str), 'summary must be a string')
    # Re-review handling: if prior reviews exist, require supersedes or default latest and require responses.
    prior_meta_list = list(wf.get('adversarial_reviews') or [])
    prior = prior_meta_list[-1] if prior_meta_list else None
    supersedes = review.get('supersedes')
    if prior is not None:
        if supersedes is None:
            supersedes = prior['review_id']
        need(supersedes == prior['review_id'],
             're-review must supersede the latest adversarial review: ' + prior['review_id'])
        prior_artifact = workflow.load_artifact_json(db, prior['review_id'], verify=True)
        responses = _validate_responses_to_previous(review.get('responses_to_previous'),
                                                    prior_artifact.get('findings') or [])
        round_no = int(prior['round']) + 1
    else:
        need(supersedes is None, 'supersedes references unknown prior review')
        responses = []
        round_no = 1
    review_obj = {
        'schema': REVIEW_SCHEMA, 'review_id': None,
        'reviewer': reviewer.strip(), 'role': 'independent_adversarial_ai',
        'case_sha256': bindings['case_sha256'], 'bundle_sha256': bindings['bundle_sha256'],
        'result_sha256': bindings['result_sha256'],
        'evaluation_sha256': bindings['evaluation_sha256'],
        'decision_sha256': bindings['decision_sha256'],
        'round': round_no, 'supersedes': supersedes,
        'findings': findings, 'summary': summary.strip(),
        'responses_to_previous': responses,
        'identity_authenticated': False,
        'independence_limitation': 'Local platform cannot cryptographically prove reviewer identity or independence; this is a declared independent adversarial AI review, not certified human review.',
        'can_approve_human_gate': False,
        'scope': review.get('scope'),
        'limitations': review.get('limitations'),
        'independence_note': review.get('independence_note'),
        'created': review.get('created') or utc_now(),
        'warning': 'Adversarial AI review cannot register human review or set source/economic gates to PASS; human register-review remains separate.',
    }
    artifact_body = canonical(review_obj)
    rid = workflow.artifact_id('application/json', artifact_body)
    review_obj['review_id'] = rid
    artifact_body = canonical(review_obj)
    rid = workflow.artifact_id('application/json', artifact_body)
    review_obj['review_id'] = rid
    # Save once content includes its deterministic ID? Avoid self-reference hash loop: store artifact without review_id field as ID key separate.
    stored_obj = {k: v for k, v in review_obj.items() if k != 'review_id'}
    stored_body = canonical(stored_obj)
    rid = workflow.artifact_id('application/json', stored_body)
    review_obj['review_id'] = rid
    existing = [r for r in prior_meta_list if r.get('review_id') == rid]
    if existing:
        return {'review_id': rid, 'idempotent_replay': True, 'round': existing[0]['round'],
                'binding': bindings, 'summary': summary_of_reviews(db, workflow_id)}
    workflow.save_artifact(db, 'application/json', stored_body)
    meta = {'review_id': rid, 'round': round_no, 'reviewer': reviewer.strip(),
            'role': 'independent_adversarial_ai', 'case_sha256': bindings['case_sha256'],
            'bundle_sha256': bindings['bundle_sha256'], 'result_sha256': bindings['result_sha256'],
            'evaluation_sha256': bindings['evaluation_sha256'], 'decision_sha256': bindings['decision_sha256'],
            'finding_ids': [f['finding_id'] for f in findings], 'supersedes': supersedes,
            'created': review_obj['created'], 'identity_authenticated': False}
    wf = workflow._load_workflow(db, workflow_id)
    wf.setdefault('adversarial_reviews', []).append(meta)
    workflow._save_workflow(db, wf)
    auto_resumed = False
    auto_status = None
    auto_error = None
    try:
        wf_now = workflow._load_workflow(db, workflow_id)
        mode_now = workflow._research_mode(wf_now.get('request') or {})
        if wf_now.get('status') == 'NEEDS_ADVERSARIAL_REVIEW' or \
                (mode_now in ('deep_research', 'formal_action_review') and wf_now.get('status') == 'COMPLETED'):
            advanced = workflow._advance(db, wf_now)
            auto_resumed = True
            auto_status = advanced.get('status')
    except Exception as exc:
        auto_error = str(exc)
    out = {'review_id': rid, 'idempotent_replay': False, 'round': round_no,
           'binding': {k: bindings[k] for k in ('case_sha256', 'bundle_sha256', 'result_sha256',
                                                'evaluation_sha256', 'decision_sha256')},
           'findings_count': len(findings), 'summary': summary_of_reviews(db, workflow_id),
           'auto_resumed': auto_resumed, 'auto_resume_status': auto_status,
           'warning': 'Adversarial AI review recorded as unverified-independence artifact; it cannot approve human/gate status.'}
    if auto_error:
        out['auto_resume_error'] = auto_error
    return out


def forecast_source_ids(db, forecast_artifact_id):
    fc = workflow.load_artifact_json(db, forecast_artifact_id, verify=True)
    ids = fc.get('source_ids')
    return list(ids) if isinstance(ids, list) else None


@workflow.serialized
def submit_response(db, workflow_id, review_id, response):
    """Record primary researcher's revision response to an adversarial review; cannot close findings or approve."""
    need(isinstance(response, dict), 'response must be an object')
    bad = _forbidden(response)
    need(not bad, 'review response cannot set human/gate approval fields: ' + ', '.join(bad[:5]))
    allowed = {'responses', 'changes_summary', 'case_changes', 'revision_note', 'evidence_ids'}
    extra = set(response) - allowed
    need(not extra, 'unexpected review response keys: ' + str(sorted(extra)))
    wf = workflow._load_workflow(db, workflow_id)
    reviews = wf.get('adversarial_reviews') or []
    meta = next((r for r in reviews if r.get('review_id') == review_id), None)
    need(meta is not None, 'adversarial review not found for workflow')
    changes = response.get('changes_summary')
    need(isinstance(changes, str) and changes.strip(), 'response.changes_summary required')
    items = response.get('responses')
    need(isinstance(items, list) and items, 'response.responses list required')
    prior_review = workflow.load_artifact_json(db, review_id, verify=True)
    prior_ids = [f['finding_id'] for f in prior_review.get('findings') or []]
    seen = set()
    cleaned = []
    for i, item in enumerate(items):
        need(isinstance(item, dict), f'responses[{i}] must be an object')
        fid = item.get('finding_id')
        need(fid in prior_ids, f'responses[{i}].finding_id not in review')
        need(fid not in seen, 'duplicate response finding_id: ' + str(fid))
        seen.add(fid)
        text = item.get('response')
        need(isinstance(text, str) and text.strip(), f'responses[{i}].response required')
        claimed = item.get('claimed_status')
        if claimed is not None:
            need(claimed in ('CHANGED', 'DISPUTED', 'ACCEPTED_FOR_REVISION', 'NEEDS_REVIEW'),
                 f'responses[{i}].claimed_status invalid')
        ev = item.get('evidence_ids')
        if ev is not None:
            need(isinstance(ev, list) and all(isinstance(x, str) and x for x in ev),
                 f'responses[{i}].evidence_ids must be strings')
        cleaned.append({'finding_id': fid, 'response': text.strip(), 'claimed_status': claimed,
                        'evidence_ids': list(ev) if ev is not None else []})
    response_obj = {
        'schema': RESPONSE_SCHEMA, 'workflow_id': workflow_id, 'review_id': review_id,
        'responder_role': 'primary_researcher', 'changes_summary': changes.strip(),
        'responses': cleaned, 'case_sha256_before': meta.get('case_sha256'),
        'case_sha256_after': current_bindings(db, workflow_id)['case_sha256'],
        'case_changes': response.get('case_changes'),
        'evidence_ids': list(response.get('evidence_ids') or []),
        'not_human_review': True, 'can_close_findings': False,
        'created': utc_now(),
        'warning': 'Primary researcher response is not independent re-review and cannot close findings or approve gates.',
    }
    body = canonical(response_obj)
    aid = workflow.artifact_id('application/json', body)
    existing = [r for r in (wf.get('adversarial_responses') or []) if r.get('response_id') == aid]
    if existing:
        return {'response_id': aid, 'idempotent_replay': True, 'review_id': review_id}
    workflow.save_artifact(db, 'application/json', body)
    wf = workflow._load_workflow(db, workflow_id)
    wf.setdefault('adversarial_responses', []).append({
        'response_id': aid, 'review_id': review_id, 'created': response_obj['created']})
    workflow._save_workflow(db, wf)
    return {'response_id': aid, 'idempotent_replay': False, 'review_id': review_id,
            'not_independent_closure': True,
            'warning': 'Response recorded; only an independent re-review can resolve prior findings.'}


def summary_of_reviews(db, workflow_id):
    try:
        wf = workflow._load_workflow(db, workflow_id)
    except Exception:
        wf = {'adversarial_reviews': [], 'adversarial_responses': []}
    metas = list(wf.get('adversarial_reviews') or [])
    if not metas:
        return {'present': False, 'rounds': 0, 'latest_status': 'ABSENT', 'stale': False,
                'identity_authenticated': False, 'open_findings': [], 'reviews': [],
                'warning': 'No adversarial review submitted; not treated as approval.'}
    null_bindings = {'case_sha256': None, 'bundle_sha256': None, 'result_sha256': None,
                     'evaluation_sha256': None, 'decision_sha256': None}
    current_ok = _workflow_current(db, workflow_id)
    if current_ok:
        try:
            bindings = current_bindings(db, workflow_id)
        except Exception:
            bindings = null_bindings; current_ok = False
    else:
        bindings = null_bindings
    by_review = {}
    responses = []
    collected = {}
    order = []
    for meta in metas:
        try:
            rev = workflow.load_artifact_json(db, meta['review_id'], verify=True)
        except Exception as exc:
            by_review[meta['review_id']] = {'review_id': meta['review_id'], 'status': 'CORRUPT', 'error': str(exc)}
            continue
        stale = (not current_ok) or (not _bindings_match(meta, bindings))
        rec = {
            'review_id': meta['review_id'], 'round': meta['round'], 'reviewer': meta['reviewer'],
            'role': meta['role'], 'case_sha256': meta['case_sha256'],
            'bundle_sha256': meta['bundle_sha256'], 'result_sha256': meta['result_sha256'],
            'evaluation_sha256': meta.get('evaluation_sha256'),
            'decision_sha256': meta.get('decision_sha256'),
            'supersedes': meta.get('supersedes'), 'findings': rev.get('findings') or [],
            'responses_to_previous': rev.get('responses_to_previous') or [],
            'summary': rev.get('summary'), 'stale': stale,
            'identity_authenticated': False,
            'independence_limitation': rev.get('independence_limitation'),
            'can_approve_human_gate': False,
        }
        by_review[meta['review_id']] = rec
        for f in rev.get('findings') or []:
            fid = f['finding_id']
            if fid not in collected:
                order.append(fid)
                collected[fid] = dict(f, review_id=meta['review_id'], round=meta['round'],
                                      resolution_status='OPEN')
            else:
                collected[fid].update(dict(f, review_id=meta['review_id'], round=meta['round'],
                                           resolution_status='OPEN'))
        for resp in rev.get('responses_to_previous') or []:
            fid = resp['finding_id']
            if fid in collected:
                collected[fid]['resolution_status'] = resp['status']
                collected[fid]['resolution_rationale'] = resp.get('rationale')
    # Link primary researcher responses (not final closure).
    response_metas = list(wf.get('adversarial_responses') or [])
    for rm in response_metas:
        try:
            resp_obj = workflow.load_artifact_json(db, rm['response_id'], verify=True)
        except Exception as exc:
            responses.append({'response_id': rm.get('response_id'), 'status': 'CORRUPT', 'error': str(exc)})
            continue
        responses.append({k: resp_obj.get(k) for k in ('schema', 'review_id', 'responder_role', 'changes_summary',
                                                        'responses', 'case_sha256_before', 'case_sha256_after',
                                                        'not_human_review', 'can_close_findings', 'created')}
                         | {'response_id': rm['response_id']})
    latest_meta = metas[-1]
    latest_rec = by_review.get(latest_meta['review_id'])
    latest_stale = True if not latest_rec or latest_rec.get('stale', True) else False
    open_findings = [f for fid in order for f in [collected[fid]]
                     if f.get('resolution_status') not in ('RESOLVED', 'ADDRESSED')]
    return {
        'present': True, 'rounds': len(metas),
        'latest_review_id': latest_meta['review_id'],
        'latest_status': 'STALE' if latest_stale else 'CURRENT_UNVERIFIED_INDEPENDENCE',
        'stale': latest_stale, 'identity_authenticated': False,
        'identity_note': 'Platform cannot prove independent identity; do not claim certified independent review.',
        'reviews': [by_review[m['review_id']] for m in metas if m['review_id'] in by_review],
        'responses': responses,
        'open_findings': open_findings,
        'unresolved_critical': sum(1 for f in open_findings if f.get('severity') == 'CRITICAL'),
        'can_approve_human_gate': False,
        'warning': 'Adversarial AI review is not human review and cannot set source/economic gates to PASS; stale reviews require re-review after input/result changes.',
    }


def list_reviews(db, workflow_id):
    return summary_of_reviews(db, workflow_id)


review_status = summary_of_reviews
submit_adversarial_review = submit_review
submit_review_response = submit_response
