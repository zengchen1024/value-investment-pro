"""P3-02 tests: program report fields/units/manifest/tamper detection, structured AI handoff, adversarial review/re-review, CLI/MCP parity."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT, subprocess_env
from vip.v3.store import Store, canonical, sha, ArchiveIntegrityError
from vip.v3 import pipeline, providers, workflow, report, adversarial
from vip.v3.tools import invoke, TOOLS
from test_v3 import S, C, P, raw, pc, case


def populate(db):
    for kind in providers.MAP:
        providers.ingest(db, S, kind, 'https://datacenter-web.eastmoney.com/api/data/v1/get', raw(kind), 'fixture')
    providers.ingest(db, S, 'price', 'https://push2his.eastmoney.com/api/qt/stock/kline/get', pc(), 'fixture')


def request(key='p3-2', **extra):
    req = {'idempotency_key': key, 'symbol': S, 'cutoff': C, 'actual_period': P,
           'case': case(), 'allow_unreviewed': True}
    req.update(extra)
    return req


def stage(st, name):
    return next(s for s in st['stages'] if s['name'] == name)


def artifact_payload(db, aid):
    return workflow.load_artifact_json(db, aid)


class ReportProgramFieldTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.db = Store(Path(self.t.name) / 'db.sqlite')
        populate(self.db)
        self.result = pipeline.evaluate(self.db, case())

    def tearDown(self):
        self.db.close()
        self.t.cleanup()

    def test_program_generated_fields_units_tables_manifest_and_verification(self):
        narrative = {
            'business_quality': 'Program base value per share is {{field:valuation.base.per_share}}; '
                                'missing inputs remain {{field:historical.eps_basis_shares}}.',
            'counterarguments': ['Strongest bear case references program price {{field:market.price}} only.'],
        }
        g = report.generate(self.result, narrative, workflow_id='w-test', source_result_artifact_id='eval-test',
                            case=case())
        data, manifest, md = g['data'], g['manifest'], g['markdown']
        self.assertEqual(data['schema'], report.REPORT_DATA_SCHEMA)
        self.assertEqual(manifest['schema'], report.REPORT_MANIFEST_SCHEMA)
        self.assertEqual(manifest['source_result_sha256'], sha(canonical(self.result)))
        self.assertEqual(manifest['source_result_artifact_id'], 'eval-test')
        # Program-generated historical/valuation fields include values, units, formats and source paths.
        base_ps = self.result['scenarios']['base']['valuation']['per_share']
        field = manifest['fields']['valuation.base.per_share']
        self.assertEqual(field['value'], base_ps)
        self.assertEqual(field['unit'], 'CNY/share')
        self.assertIn('CNY/share', md)
        self.assertIn(field['display'], md)
        self.assertEqual(manifest['fields']['historical.revenue']['unit'], 'CNY_bn')
        self.assertEqual(manifest['fields']['valuation.base.return_ceiling']['unit'], 'CNY/share')
        self.assertEqual(manifest['fields']['valuation.base.buy_ceiling']['unit'], 'CNY/share')
        self.assertEqual(manifest['fields']['historical.eps_basis_shares']['status'], 'UNKNOWN')
        self.assertEqual(manifest['fields']['historical.eps_basis_shares']['display'], 'UNKNOWN')
        # Table with field references and program-rendered markdown.
        self.assertTrue(any(t['id'] == 'historical_financials' for t in data['tables']))
        self.assertIn('| Metric | Value (program field) | Unit | Status |', md)
        self.assertIn('CNY_bn', md)
        # AI narrative interpolates placeholders only; copied free digits remain flagged as unverified.
        self.assertIn(field['display'], md)
        self.assertNotIn('{{field:valuation.base.per_share}}', md)
        self.assertEqual(data['ai_narrative']['cited_field_ids'],
                         ['valuation.base.per_share', 'historical.eps_basis_shares', 'market.price'])
        self.assertEqual(manifest['ai_narrative']['freeform_numbers_verified'], False)
        # Values in tables come from the frozen result; verification passes.
        ver = report.verify_report(self.result, manifest, data=data, markdown_bytes=g['markdown_bytes'])
        self.assertTrue(ver['ok'], ver['errors'])
        # Markdown tamper (unit/number) detected.
        tampered_md = g['markdown_bytes'].replace(b'CNY/share', b'USD/share', 1)
        self.assertFalse(report.verify_report(self.result, manifest, data=data, markdown_bytes=tampered_md)['ok'])
        # Field/table value tamper detected against source result.
        d2 = copy.deepcopy(data); d2['fields']['valuation.base.per_share']['value'] = base_ps + 1
        self.assertFalse(report.verify_report(self.result, manifest, data=d2, markdown_bytes=g['markdown_bytes'])['ok'])
        # Manifest unit tamper detected.
        m2 = copy.deepcopy(manifest); m2['fields']['valuation.base.per_share']['unit'] = 'USD/share'
        self.assertFalse(report.verify_report(self.result, m2, data=data, markdown_bytes=g['markdown_bytes'])['ok'])
        # Manifest hash tamper / source result change detected.
        r2 = copy.deepcopy(self.result); r2['scenarios']['base']['valuation']['per_share'] += 1
        self.assertFalse(report.verify_report(r2, manifest, data=data, markdown_bytes=g['markdown_bytes'])['ok'])
        # Manifest field_id, table_ids, symbol/cutoff tampering detected.
        m_id = copy.deepcopy(manifest); m_id['fields']['valuation.base.per_share']['field_id'] = 'EVIL'
        self.assertFalse(report.verify_report(self.result, m_id, data=data, markdown_bytes=g['markdown_bytes'])['ok'])
        m_meta = copy.deepcopy(manifest); m_meta['table_ids'] = ['fake']; m_meta['symbol'] = 'FAKE.SH'; m_meta['cutoff'] = '1999-01-01'
        self.assertFalse(report.verify_report(self.result, m_meta, data=data, markdown_bytes=g['markdown_bytes'])['ok'])
        # Attacker rehashes report_data/Markdown and manifest hashes but tampers tables_by_id or program sections.
        d_tbl = copy.deepcopy(data)
        d_tbl['tables_by_id']['historical_financials'] = copy.deepcopy(d_tbl['tables_by_id']['historical_financials'])
        # corrupt first historical field value cell to 999999
        for row in d_tbl['tables_by_id']['historical_financials']['rows']:
            if len(row['cells']) > 1 and 'field_id' in row['cells'][1] and row['cells'][1]['field_id'] == 'historical.revenue':
                row['cells'][1] = {'text': '999999 CNY_bn'}
        md_tbl = report.render_markdown(d_tbl).encode('utf-8')
        m_tbl = copy.deepcopy(manifest)
        m_tbl['data_sha256'] = sha(canonical(d_tbl)); m_tbl['markdown_sha256'] = sha(md_tbl)
        ver_tbl = report.verify_report(self.result, m_tbl, data=d_tbl, markdown_bytes=md_tbl)
        self.assertFalse(ver_tbl['ok'])
        self.assertTrue(any('tables_by_id' in e for e in ver_tbl['errors']))
        d_prog = copy.deepcopy(data); d_prog['symbol'] = 'FAKE.SH'
        d_prog['falsification_conditions'] = ['tampered']
        d_prog['framework_questions']['questions'][0]['gate_status'] = 'PASS'
        md_prog = report.render_markdown(d_prog).encode('utf-8')
        m_prog = copy.deepcopy(manifest)
        m_prog['data_sha256'] = sha(canonical(d_prog)); m_prog['markdown_sha256'] = sha(md_prog)
        ver_prog = report.verify_report(self.result, m_prog, data=d_prog, markdown_bytes=md_prog)
        self.assertFalse(ver_prog['ok'])
        self.assertTrue(any('symbol' in e or 'falsification' in e or 'framework' in e for e in ver_prog['errors']))
        # Copied combined-stress and sensitivity amounts are rejected too.
        combined_display = manifest['fields']['risk.combined.0.valuation_per_share']['display']
        sens_display = manifest['fields']['sensitivity.0.per_share']['display']
        with self.assertRaisesRegex(ValueError, 'placeholders'):
            report.generate(self.result, {'summary': 'Copied combined amount ' + combined_display})
        with self.assertRaisesRegex(ValueError, 'placeholders'):
            report.generate(self.result, {'summary': 'Copied sensitivity amount ' + sens_display})
        # AI copying a key financial amount instead of placeholder is rejected.
        copied = field['display']
        with self.assertRaisesRegex(ValueError, 'placeholders'):
            report.generate(self.result, {'summary': 'Base value is ' + copied})
        # Unknown placeholder and forged review/status keys rejected.
        with self.assertRaisesRegex(ValueError, 'unknown field ID'):
            report.generate(self.result, {'summary': '{{field:no.such.field}}'})
        with self.assertRaisesRegex(ValueError, 'cannot contain gate'):
            report.generate(self.result, {'summary': 'ok', 'economic_status': 'PASS'})
        with self.assertRaisesRegex(ValueError, 'cannot contain gate'):
            report.generate(self.result, {'summary': 'ok', 'score': 99})

    def test_survival_result_report_preserves_unknowns_without_fabricated_values(self):
        c = case()
        for name in ('base', 'stress'):
            c['scenarios'][name]['years'] = [dict(y, ebit_margin=-0.5) for y in c['scenarios'][name]['years']]
        c['scenarios']['stress']['years'] = [dict(y, ebit_margin=-0.6) for y in c['scenarios']['stress']['years']]
        res = pipeline.evaluate(self.db, c)
        self.assertEqual(res['scenarios']['base']['status'], 'SURVIVAL_RISK')
        g = report.generate(res, None, workflow_id='survival-w', source_result_artifact_id='eval-survival',
                            case=c)
        fields = g['manifest']['fields']
        self.assertEqual(fields['valuation.base.status']['value'], 'SURVIVAL_RISK')
        self.assertEqual(fields['valuation.base.per_share']['display'], 'UNKNOWN')
        self.assertIsNone(fields['valuation.base.per_share']['value'])
        self.assertEqual(fields['valuation.base.survival_trigger']['value'], 'liquidity_shortfall')
        self.assertTrue(report.verify_report(res, g['manifest'], data=g['data'],
                                             markdown_bytes=g['markdown_bytes'])['ok'])
        self.assertIn('SURVIVAL_RISK', g['markdown'])
        self.assertIn('UNKNOWN', g['markdown'])

    def test_framework_questions_link_evidence_and_gates_without_scores(self):
        g = report.generate(self.result, None, case=case())
        fw = g['data']['framework_questions']
        self.assertEqual(fw['scoring'], 'NO_MECHANICAL_SCORE')
        self.assertGreaterEqual(len(fw['questions']), 6)
        for q in fw['questions']:
            self.assertIn('gate', q)
            self.assertIn('gate_status', q)
            self.assertIn('evidence_refs', q)
            self.assertNotIn('score', q)
        md = g['markdown']
        self.assertIn('不机械评分', md)
        self.assertIn('No AI qualitative narrative supplied', md)
        # Frozen result remains unchanged by report generation.
        self.assertEqual(g['manifest']['source_result_sha256'], sha(canonical(self.result)))


class WorkflowReportReviewIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.db = Store(Path(self.t.name) / 'db.sqlite')
        populate(self.db)

    def tearDown(self):
        self.db.close()
        self.t.cleanup()

    def test_workflow_report_artifacts_manifest_tamper_and_narrative_validation(self):
        req = request('report-1', narrative={
            'executive_summary': 'Conditional value reference {{field:valuation.base.per_share}}; review remains unresolved.',
            'counterarguments': ['Demand slowdown remains the key bear case; see {{field:risk.stress.per_share}}.'],
        })
        st = workflow.start(self.db, req)
        self.assertEqual(st['status'], 'COMPLETED')
        self.assertEqual(len(st['report_artifact_ids']), 3)
        payload = invoke(self.db, 'get_workflow_report', {'workflow_id': st['workflow_id']})
        self.assertEqual(payload['manifest']['schema'], report.REPORT_MANIFEST_SCHEMA)
        self.assertTrue(payload['verification']['ok'], payload['verification']['errors'])
        self.assertIn('Program-generated fields', payload['markdown'])
        self.assertIn('CNY/share', payload['markdown'])
        self.assertEqual(payload['manifest']['fields']['valuation.base.per_share']['unit'], 'CNY/share')
        self.assertEqual(payload['manifest']['ai_narrative']['present'], True)
        # Tool reports verification passes through shared service.
        vt = invoke(self.db, 'verify_workflow_report', {'workflow_id': st['workflow_id']})
        self.assertTrue(vt['ok'])
        # No human review exists; decision is DEFER, source/economic UNKNOWN.
        self.assertEqual(payload['report_data']['fields']['decision.action']['value'], 'DEFER')
        self.assertEqual(payload['report_data']['fields']['meta.source_status']['value'], 'UNKNOWN')
        self.assertEqual(payload['report_data']['fields']['meta.economic_status']['value'], 'UNKNOWN')
        self.assertIn('NEEDS_REVIEW', [s['name'] for s in st['stages'] if s['name'] == 'NEEDS_REVIEW'])
        self.assertEqual(stage(st, 'NEEDS_REVIEW')['status'], 'SKIPPED')
        # Tamper the stored markdown artifact body: verification reports failure rather than trusting it.
        md_art_id = payload['manifest']['report_markdown_artifact_id']
        with self.db.db:
            self.db.db.execute('UPDATE artifacts SET body = CAST(body AS BLOB) || X\'20\' WHERE id=?', (md_art_id,))
        vt2 = invoke(self.db, 'verify_workflow_report', {'workflow_id': st['workflow_id']})
        self.assertFalse(vt2['ok'])
        self.assertTrue(vt2['errors'])
        # AI narrative copying key amount fails the report stage explicitly.
        req2 = request('report-copy', narrative={
            'executive_summary': 'Base value is ' + payload['report_data']['fields']['valuation.base.per_share']['display']})
        st2 = workflow.start(self.db, req2)
        self.assertEqual(st2['status'], 'FAILED')
        self.assertEqual(stage(st2, 'report')['status'], 'FAILED')
        self.assertIn('placeholders', stage(st2, 'report')['error'])
        # Forged gate status in narrative fails.
        req3 = request('report-forged', narrative={'summary': 'ok', 'economic_status': 'PASS'})
        st3 = workflow.start(self.db, req3)
        self.assertEqual(st3['status'], 'FAILED')

    def test_adversarial_review_review_response_rereview_invalidation_and_report_update(self):
        st = workflow.start(self.db, request('adv-1'))
        wid = st['workflow_id']
        self.assertEqual(st['status'], 'COMPLETED')
        bindings = invoke(self.db, 'get_adversarial_bindings', {'workflow_id': wid})
        for key in ('case_sha256', 'bundle_sha256', 'result_sha256'):
            self.assertTrue(bindings[key])
        # Forged human review / gate status attempts are rejected via service/tool.
        for bad in (
            {'reviewer': 'ai', 'role': 'human', 'findings': []},
            {'reviewer': 'ai', 'findings': [], 'economic_status': 'PASS'},
            {'reviewer': 'ai', 'findings': [], 'source_status': 'PASS'},
            {'reviewer': 'ai', 'findings': [], 'human_review': True},
            {'reviewer': 'ai', 'findings': [], 'review_pass': True},
        ):
            with self.assertRaises(ValueError):
                invoke(self.db, 'submit_adversarial_review', {'workflow_id': wid, 'review': bad})
        self.assertFalse(self.db.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0])
        r1 = invoke(self.db, 'submit_adversarial_review', {'workflow_id': wid, 'review': {
            'reviewer': 'independent-adversarial-ai-1',
            'findings': [
                {'finding_id': 'F1', 'severity': 'MAJOR', 'claim': 'Flat demand path lacks industry evidence.',
                 'evidence': ['forecast_provenance base path flat', 'historical revenue evidence ID'],
                 'suggested_fix': 'Replace flat path with documented segment evidence or mark UNKNOWN.'},
                {'finding_id': 'F2', 'severity': 'MINOR', 'claim': 'Sensitivity narrative omits terminal share limitation.',
                 'evidence': ['valuation sensitivity table'], 'suggested_fix': 'State terminal share limitation explicitly.'},
            ], 'summary': 'Requires revision before reliance.'}})
        self.assertEqual(r1['round'], 1)
        self.assertFalse(r1['idempotent_replay'])
        self.assertEqual(r1['summary']['rounds'], 1)
        self.assertFalse(r1['summary']['identity_authenticated'])
        self.assertEqual(r1['summary']['unresolved_critical'], 0)
        self.assertEqual(len(r1['summary']['open_findings']), 2)
        # Submitting a review updates report dependency so report becomes stale until resumed.
        st_after = workflow.status(self.db, wid, verify=False)
        self.assertEqual(stage(st_after, 'report')['status'], 'INVALIDATED')
        self.assertEqual(st_after['status'], 'STALE')
        st_resumed = workflow.resume(self.db, wid)
        self.assertEqual(st_resumed['status'], 'COMPLETED')
        self.assertEqual(stage(st_resumed, 'report')['attempt'], 2)
        payload = invoke(self.db, 'get_workflow_report', {'workflow_id': wid})
        self.assertTrue(payload['verification']['ok'], payload['verification']['errors'])
        self.assertIn('F1', payload['markdown'])
        self.assertIn('independent-adversarial-ai-1', payload['markdown'])
        self.assertFalse(payload['report_data']['adversarial_review']['identity_authenticated'])
        # Primary researcher response recorded but cannot close findings or approve.
        resp = invoke(self.db, 'submit_review_response', {'workflow_id': wid, 'review_id': r1['review_id'], 'response': {
            'changes_summary': 'Prepared revision and evidence response; independent re-review still required.',
            'responses': [{'finding_id': 'F1', 'response': 'Replaced path rationale with archived evidence.',
                           'claimed_status': 'CHANGED'},
                          {'finding_id': 'F2', 'response': 'Added limitation wording in narrative.',
                           'claimed_status': 'CHANGED'}]}})
        self.assertTrue(resp['not_independent_closure'])
        listed = invoke(self.db, 'list_adversarial_reviews', {'workflow_id': wid})
        self.assertEqual(len(listed['open_findings']), 2)  # response alone cannot close findings
        # Re-review without responses is rejected; complete response resolves F1/F2 while new finding remains open.
        with self.assertRaises(ValueError):
            invoke(self.db, 'submit_adversarial_review', {'workflow_id': wid, 'review': {
                'reviewer': 'independent-adversarial-ai-2',
                'supersedes': r1['review_id'],
                'findings': [{'finding_id': 'F3', 'severity': 'MINOR', 'claim': 'Monitoring date missing.',
                              'evidence': ['report monitoring section'], 'suggested_fix': 'Add next review date.'}]}})
        r2 = invoke(self.db, 'submit_adversarial_review', {'workflow_id': wid, 'review': {
            'reviewer': 'independent-adversarial-ai-2', 'supersedes': r1['review_id'],
            'responses_to_previous': [
                {'finding_id': 'F1', 'status': 'RESOLVED', 'rationale': 'Revised path rationale now cites archived evidence.'},
                {'finding_id': 'F2', 'status': 'RESOLVED', 'rationale': 'Sensitivity limitation is explicit.'},
            ],
            'findings': [{'finding_id': 'F3', 'severity': 'MINOR', 'claim': 'Monitoring date missing.',
                          'evidence': ['report monitoring section'], 'suggested_fix': 'Add next review date.'}],
            'summary': 'Prior findings resolved; one minor open item.'}})
        self.assertEqual(r2['round'], 2)
        listed2 = invoke(self.db, 'list_adversarial_reviews', {'workflow_id': wid})
        self.assertEqual([f['finding_id'] for f in listed2['open_findings']], ['F3'])
        self.assertEqual(listed2['rounds'], 2)
        self.assertFalse(listed2['stale'])
        self.assertEqual(listed2['latest_status'], 'CURRENT_UNVERIFIED_INDEPENDENCE')
        # Changing the case/results makes old review stale automatically.
        changed = case(); changed['held'] = False
        workflow.submit_assumptions(self.db, wid, case=changed, run=True)
        listed3 = invoke(self.db, 'list_adversarial_reviews', {'workflow_id': wid})
        self.assertTrue(listed3['stale'])
        self.assertEqual(listed3['latest_status'], 'STALE')
        # Re-review bound to old hash is rejected after change; current binding accepted.
        with self.assertRaisesRegex(ValueError, 'does not match current workflow binding'):
            adversarial.submit_review(self.db, wid, {
                'reviewer': 'independent-adversarial-ai-3', 'supersedes': r2['review_id'],
                'case_sha256': bindings['case_sha256'], 'bundle_sha256': bindings['bundle_sha256'],
                'result_sha256': bindings['result_sha256'],
                'responses_to_previous': [{'finding_id': 'F3', 'status': 'PARTIAL', 'rationale': 'still open'}],
                'findings': []})
        # Human review table still untouched by all AI reviews/responses.
        self.assertFalse(self.db.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0])
        self.assertNotIn('register_review', TOOLS)

    def test_review_becomes_stale_when_evaluation_or_downstream_changes(self):
        st = workflow.start(self.db, request('adv-eval-stale'))
        wid = st['workflow_id']
        r1 = adversarial.submit_review(self.db, wid, {
            'reviewer': 'independent-ai-eval-stale',
            'findings': [{'finding_id': 'G1', 'severity': 'MAJOR', 'claim': 'Check evaluation-binding sensitivity.',
                          'evidence': ['report'], 'suggested_fix': 'Re-review after evaluation changes.'}]})
        self.assertFalse(r1['summary']['stale'])
        # Registering a human review changes evaluation/decision artifacts after resume -> old AI review stale.
        case_art = next(x for x in st['stages'] if x['name'] == 'NEEDS_AI')['output_artifacts'][0]
        wf_case = workflow.load_artifact_json(self.db, case_art)
        sid = st['snapshot_id']
        bundle = pipeline.materialize(self.db, wf_case, snapshot_id=sid)
        review = {'case_sha256': sha(canonical(wf_case)), 'bundle_sha256': bundle['digest'],
                  'reviewer': 'human-eval', 'source_findings': 's', 'economic_findings': 'e',
                  'source_status': 'UNKNOWN', 'economic_status': 'UNKNOWN',
                  'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')}}
        pipeline.register_review(self.db, wf_case, review, snapshot_id=sid)
        resumed = workflow.resume(self.db, wid)
        self.assertEqual(resumed['status'], 'COMPLETED')
        listed = adversarial.list_reviews(self.db, wid)
        self.assertTrue(listed['stale'])
        self.assertEqual(listed['latest_status'], 'STALE')
        # Old-hash re-review rejected; new binding includes evaluation/decision hashes.
        bindings = adversarial.current_bindings(self.db, wid)
        self.assertTrue(bindings['evaluation_sha256']); self.assertTrue(bindings['decision_sha256'])
        with self.assertRaisesRegex(ValueError, 'does not match current workflow binding'):
            adversarial.submit_review(self.db, wid, {
                'reviewer': 'independent-ai-eval-stale-2', 'supersedes': r1['review_id'],
                'evaluation_sha256': r1['binding']['evaluation_sha256'],
                'responses_to_previous': [{'finding_id': 'G1', 'status': 'RESOLVED', 'rationale': 'reviewed new evaluation'}],
                'findings': []})
        r2 = adversarial.submit_review(self.db, wid, {
            'reviewer': 'independent-ai-eval-stale-2', 'supersedes': r1['review_id'],
            'evaluation_sha256': bindings['evaluation_sha256'],
            'decision_sha256': bindings['decision_sha256'],
            'responses_to_previous': [{'finding_id': 'G1', 'status': 'RESOLVED', 'rationale': 'reviewed new evaluation'}],
            'findings': []})
        self.assertFalse(r2['summary']['stale'])
        self.assertEqual(r2['summary']['latest_status'], 'CURRENT_UNVERIFIED_INDEPENDENCE')
        # A failed/stale downstream stage also invalidates the current review immediately.
        failed = workflow.update_request(self.db, wid, {'alternative_run_ids': ['missing-run-id']}, run=True)
        self.assertNotEqual(failed['status'], 'COMPLETED')
        listed_failed = adversarial.list_reviews(self.db, wid)
        self.assertTrue(listed_failed['stale'])
        self.assertEqual(listed_failed['latest_status'], 'STALE')

    def test_cli_and_mcp_report_and_adversarial_services_are_shared(self):
        req = request('cli-p3-2', narrative={'executive_summary': 'See {{field:valuation.base.per_share}} and {{field:decision.action}}.'})
        req_path = Path(self.t.name) / 'req.json'; req_path.write_text(json.dumps(req), encoding='utf-8')
        def cli(args):
            return subprocess.run([sys.executable, '-m', 'vip', *args], cwd=str(ROOT), text=True,
                                  capture_output=True, env=subprocess_env())
        r = cli(['--db', str(self.db.path), 'workflow', 'start', str(req_path)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        st = json.loads(r.stdout); wid = st['workflow_id']
        r2 = cli(['--db', str(self.db.path), 'workflow', 'verify-report', wid])
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertTrue(json.loads(r2.stdout)['ok'])
        r3 = cli(['--db', str(self.db.path), 'research', 'report', wid])
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        cli_report = json.loads(r3.stdout)
        mcp_report = invoke(self.db, 'get_workflow_report', {'workflow_id': wid})
        self.assertEqual(cli_report['manifest']['markdown_sha256'], mcp_report['manifest']['markdown_sha256'])
        self.assertEqual(cli_report['markdown'], mcp_report['markdown'])
        # CLI call of adversarial tool and MCP invocation return the same result shape.
        reviews = cli(['--db', str(self.db.path), 'call', 'list_adversarial_reviews',
                       str(self._args_file({'workflow_id': wid}))])
        self.assertEqual(reviews.returncode, 0, reviews.stdout + reviews.stderr)
        self.assertFalse(json.loads(reviews.stdout)['present'])
        mcp_list = invoke(self.db, 'list_adversarial_reviews', {'workflow_id': wid})
        self.assertFalse(mcp_list['present'])

    def _args_file(self, obj):
        p = Path(self.t.name) / ('args-' + sha(canonical(obj))[:8] + '.json')
        p.write_text(json.dumps(obj), encoding='utf-8')
        return p


if __name__ == '__main__':
    unittest.main()
