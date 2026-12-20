"""P3-01 tests: persistent workflow state machine, snapshots/artifacts, resume, invalidation, idempotency."""
import copy
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from _support import ROOT, subprocess_env
from vip import database, schema as vip_schema
from vip.schema import CURRENT_SCHEMA_VERSION
from vip.v3.store import Store, ArchiveIntegrityError, canonical, sha
from vip.v3 import pipeline, providers, workflow
from vip.v3.tools import invoke
from test_v3 import S, C, P, raw, pc, case


def populate(db):
    for kind in providers.MAP:
        providers.ingest(db, S, kind, 'https://datacenter-web.eastmoney.com/api/data/v1/get', raw(kind), 'fixture')
    providers.ingest(db, S, 'price', 'https://push2his.eastmoney.com/api/qt/stock/kline/get', pc(), 'fixture')


def request(key='k1', **extra):
    req = {'idempotency_key': key, 'symbol': S, 'cutoff': C, 'actual_period': P,
           'case': case(), 'allow_unreviewed': True}
    req.update(extra)
    return req


def assumptions_spec():
    from test_build_case import spec as bc_spec
    s = bc_spec()
    s['company_type'] = 'non_financial_operating'
    s['operating_status'] = 'going_concern'
    s['falsification_conditions'] = ['Synthetic revenue growth below 0% for two years', 'Synthetic margin below 8%']
    variables = pipeline.FORECAST_VARIABLES
    s['forecast_provenance'] = {
        name: [{'variable': var, 'path': 'synthetic flat path', 'metrics': ['revenue'],
                'rationale': 'synthetic assumption', 'counterarguments': ['synthetic counter'],
                'falsification_conditions': ['synthetic falsifier']}
               for var in variables]
        for name in ('bear', 'base', 'bull', 'stress')}
    return s


class WorkflowStateMachineTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.db = Store(Path(self.t.name) / 'db.sqlite')
        populate(self.db)

    def tearDown(self):
        self.db.close()
        self.t.cleanup()

    def test_complete_workflow_stage_sequence_and_artifact_hashes(self):
        st = workflow.start(self.db, request())
        self.assertEqual(st['status'], 'COMPLETED')
        self.assertEqual(st['stage_order'], list(workflow.STAGES))
        self.assertEqual(st['stage_status'], {s: ('SKIPPED' if s == 'NEEDS_REVIEW' else 'PASSED')
                                              for s in workflow.STAGES})
        self.assertEqual(len(st['stages']), 13)
        self.assertTrue(st['snapshot_id'])
        self.assertTrue(st['run_id'])
        self.assertTrue(st['artifact_verification']['ok'])
        meta_artifact = next(s for s in st['stages'] if s['name'] == 'NEEDS_AI')['output_artifacts'][1]
        meta_payload = workflow.load_artifact_json(self.db, meta_artifact)
        self.assertFalse(meta_payload['canonical_structured_handoff'])
        self.assertTrue(any('legacy/non-canonical full-case handoff' in w for w in meta_payload['warnings']))
        for stage in st['stages']:
            self.assertTrue(stage['output_artifacts'], stage['name'])
            self.assertGreaterEqual(stage['attempts'], 1)
        # Artifacts are content-addressed and hash-verifiable.
        snap_stage = next(s for s in st['stages'] if s['name'] == 'snapshot')
        art = workflow.load_artifact(self.db, snap_stage['output_artifacts'][0])
        self.assertEqual(sha(art['body']), art['sha256'])
        self.assertEqual(workflow.artifact_id(art['media_type'], art['body']), art['id'])
        snap = json.loads(art['body'])
        self.assertEqual(snap['snapshot_id'], st['snapshot_id'])
        self.assertTrue(snap['persisted'])
        loaded = self.db.load_snapshot(st['snapshot_id'])
        self.assertEqual(loaded['snapshot_id'], st['snapshot_id'])
        # Skipped review has an explicit reason and never creates a human review or passes gates.
        review_stage = next(s for s in st['stages'] if s['name'] == 'NEEDS_REVIEW')
        self.assertEqual(review_stage['status'], 'SKIPPED')
        self.assertTrue(review_stage['log'])
        self.assertIn('SKIPPED', review_stage['log'][0])
        self.assertIsNone(pipeline.get_review(self.db, case(), pipeline.materialize(self.db, case())))
        self.assertFalse(self.db.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0])

    def test_idempotent_replay_creates_no_duplicate_attempts_or_artifacts(self):
        req = request('idem-1')
        st = workflow.start(self.db, req)
        attempts_before = sum(s['attempts'] for s in st['stages'])
        artifacts_before = self.db.db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0]
        rows_before = self.db.db.execute('SELECT COUNT(*) FROM workflow_stages').fetchone()[0]
        st2 = workflow.start(self.db, copy.deepcopy(req))
        self.assertTrue(st2.get('idempotent_replay'))
        self.assertEqual(st2['workflow_id'], st['workflow_id'])
        self.assertEqual(st2['status'], 'COMPLETED')
        self.assertEqual(sum(s['attempts'] for s in st2['stages']), attempts_before)
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0], artifacts_before)
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM workflow_stages').fetchone()[0], rows_before)
        # Different idempotency key creates a distinct run.
        st3 = workflow.start(self.db, request('idem-2'))
        self.assertNotEqual(st3['workflow_id'], st['workflow_id'])
        self.assertEqual(len(workflow.list_workflows(self.db)), 2)
        # Same key with changed symbol/cutoff is rejected as an idempotency conflict.
        bad = request('idem-1'); bad['symbol'] = '600519.SH'
        with self.assertRaisesRegex(ValueError, 'idempotency key already used'):
            workflow.start(self.db, bad)

    def test_interruption_leaves_running_stage_and_resume_recovers_from_failed_stage(self):
        real = workflow.STAGE_EXECUTORS['forecast']

        def interrupt(ctx):
            raise KeyboardInterrupt('simulated interruption')

        with patch.dict(workflow.STAGE_EXECUTORS, {'forecast': interrupt}):
            with self.assertRaises(KeyboardInterrupt):
                workflow.start(self.db, request('interrupt-1'))
        wid = workflow.workflow_id_for(workflow._normalize_request(request('interrupt-1')))
        st = workflow.status(self.db, wid, verify=False)
        self.assertEqual(st['status'], 'RUNNING')
        self.assertEqual(st['stage_status']['forecast'], 'RUNNING')
        self.assertEqual(st['stage_status']['valuation'], 'PENDING')
        st2 = workflow.resume(self.db, wid)
        self.assertEqual(st2['status'], 'COMPLETED')
        forecast_stage = next(s for s in st2['stages'] if s['name'] == 'forecast')
        self.assertEqual(forecast_stage['status'], 'PASSED')
        self.assertEqual(forecast_stage['attempt'], 2)
        history = [a for a in st2['attempt_history'] if a['stage'] == 'forecast']
        self.assertEqual([(a['attempt'], a['status']) for a in history], [(1, 'FAILED'), (2, 'PASSED')])
        self.assertIn('interrupted', history[0]['error'])
        # Upstream completed stages were reused without duplicate attempts.
        self.assertEqual(next(s for s in st2['stages'] if s['name'] == 'snapshot')['attempts'], 1)

    def test_ordinary_failure_records_error_and_resume_reuses_valid_upstream(self):
        real = workflow.STAGE_EXECUTORS['valuation']
        calls = {'n': 0}

        def flaky(ctx):
            calls['n'] += 1
            if calls['n'] == 1:
                raise RuntimeError('injected valuation failure')
            return real(ctx)

        with patch.dict(workflow.STAGE_EXECUTORS, {'valuation': flaky}):
            st = workflow.start(self.db, request('fail-1'))
        self.assertEqual(st['status'], 'FAILED')
        val = next(s for s in st['stages'] if s['name'] == 'valuation')
        self.assertEqual(val['status'], 'FAILED')
        self.assertIn('injected valuation failure', val['error'])
        self.assertEqual(next(s for s in st['stages'] if s['name'] == 'forecast')['status'], 'PASSED')
        self.assertEqual(next(s for s in st['stages'] if s['name'] == 'valuation')['status'], 'FAILED')
        st2 = workflow.resume(self.db, st['workflow_id'])
        self.assertEqual(st2['status'], 'COMPLETED')
        val2 = next(s for s in st2['stages'] if s['name'] == 'valuation')
        self.assertEqual(val2['attempt'], 2)
        self.assertEqual(val2['status'], 'PASSED')
        self.assertEqual(next(s for s in st2['stages'] if s['name'] == 'forecast')['attempts'], 1)
        hist = [a for a in st2['attempt_history'] if a['stage'] == 'valuation']
        self.assertEqual([(a['attempt'], a['status']) for a in hist], [(1, 'FAILED'), (2, 'PASSED')])

    def test_request_change_invalidates_downstream_and_preserves_old_records(self):
        st = workflow.start(self.db, request('invalidate-1'))
        self.assertEqual(st['status'], 'COMPLETED')
        old_case_artifact = next(s for s in st['stages'] if s['name'] == 'NEEDS_AI')['output_artifacts'][0]
        old_case = workflow.load_artifact_json(self.db, old_case_artifact)
        old_report_artifact = next(s for s in st['stages'] if s['name'] == 'report')['output_artifacts'][0]
        old_artifacts = self.db.db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0]
        changed = case(); changed['held'] = False; changed['company_type'] = 'non_financial_operating'
        changed['operating_status'] = 'going_concern'
        # Case is supplied via a changed compact assumptions spec? Use full case change here.
        st_pending = workflow.update_request(self.db, st['workflow_id'],
                                             {'case': changed}, run=False)
        self.assertEqual(st_pending['status'], 'STALE')
        status_map = st_pending['stage_status']
        self.assertEqual(status_map['collect'], 'PASSED')
        self.assertEqual(status_map['snapshot'], 'PASSED')
        self.assertEqual(status_map['historical_metrics'], 'PASSED')
        self.assertEqual(status_map['NEEDS_AI'], 'INVALIDATED')
        for name in ('forecast', 'valuation', 'mathematical_audit', 'opportunity_risk', 'decision', 'report', 'archive'):
            self.assertEqual(status_map[name], 'INVALIDATED', name)
        resumed = workflow.resume(self.db, st['workflow_id'])
        self.assertEqual(resumed['status'], 'COMPLETED')
        attempts = {s['name']: s['attempts'] for s in resumed['stages']}
        for name in ('collect', 'normalize', 'snapshot', 'historical_metrics'):
            self.assertEqual(attempts[name], 1, name)
        for name in ('NEEDS_AI', 'forecast', 'valuation', 'mathematical_audit',
                     'opportunity_risk', 'decision', 'report', 'archive'):
            self.assertEqual(attempts[name], 2, name)
        # Old artifacts and old attempt records remain retained and readable.
        self.assertGreater(self.db.db.execute('SELECT COUNT(*) FROM artifacts').fetchone()[0], old_artifacts)
        self.assertIsNotNone(workflow.load_artifact_json(self.db, old_case_artifact))
        self.assertIsNotNone(workflow.load_artifact_json(self.db, old_report_artifact))
        self.assertEqual(old_case['held'], True)
        new_case_artifact = next(s for s in resumed['stages'] if s['name'] == 'NEEDS_AI')['output_artifacts'][0]
        self.assertNotEqual(old_case_artifact, new_case_artifact)
        new_case = workflow.load_artifact_json(self.db, new_case_artifact)
        self.assertEqual(new_case['held'], False)
        self.assertTrue(workflow.verify_artifacts(self.db, st['workflow_id'])['ok'])
        old_hist = [a for a in resumed['attempt_history'] if a['stage'] == 'NEEDS_AI']
        self.assertEqual([(a['attempt'], a['status']) for a in old_hist], [(1, 'PASSED'), (2, 'PASSED')])

    def test_changed_forecast_assumptions_invalidate_from_ai_stage(self):
        st = workflow.start(self.db, request('assump-change-1'))
        # Reuse the case artifact as an assumptions-like structured case with altered scenario rationale.
        spec = assumptions_spec()
        st3 = workflow.submit_assumptions(self.db, st['workflow_id'], assumptions=spec)
        self.assertEqual(st3['workflow_id'], st['workflow_id'])
        self.assertEqual(st3['status'], 'COMPLETED')
        attempts = {s['name']: s['attempts'] for s in st3['stages']}
        for name in ('collect', 'normalize', 'snapshot', 'historical_metrics'):
            self.assertEqual(attempts[name], 1, name)
        self.assertEqual(attempts['NEEDS_AI'], 2)
        self.assertEqual(attempts['forecast'], 2)
        # The handoff artifact stores the AI metadata marker and remains not-human-review.
        handoff = workflow.load_artifact_json(self.db, st3['handoff_artifact_id'])
        self.assertTrue(handoff['not_human_review'])
        self.assertEqual(handoff['role'], 'ai_analyst')

    def test_snapshot_is_frozen_against_later_database_changes(self):
        st = workflow.start(self.db, request('frozen-1'))
        snap_artifact = next(s for s in st['stages'] if s['name'] == 'snapshot')['output_artifacts'][0]
        old_snap = workflow.load_artifact_json(self.db, snap_artifact)
        old_sid = st['snapshot_id']
        old_facts = copy.deepcopy(self.db.load_snapshot(old_sid)['facts'])
        # Add later same-cutoff archived data with publication <= cutoff (a new period).
        from vip.v3 import providers as pv
        fields = {'income': dict(SECUCODE=S, REPORT_DATE='2025-09-30', NOTICE_DATE='2025-10-20',
                                 TOTAL_OPERATE_INCOME=283070000000, OPERATE_COST=200000000000,
                                 PARENT_NETPROFIT=48000000000, BASIC_EPS=10.5)}
        body = canonical({'result': {'data': [fields['income']], 'pages': 1}})
        pv.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get', body, 'fixture')
        # Old artifact and persisted snapshot are unchanged.
        self.assertEqual(workflow.load_artifact_json(self.db, snap_artifact), old_snap)
        self.assertEqual(self.db.load_snapshot(old_sid)['facts'], old_facts)
        self.assertEqual(workflow.status(self.db, st['workflow_id'])['status'], 'COMPLETED')
        # A new workflow sees the new archived data (snapshot_id differs).
        st_new = workflow.start(self.db, request('frozen-2'))
        self.assertNotEqual(st_new['snapshot_id'], old_sid)
        # Old workflow case continues binding to old frozen snapshot in bundle.
        old_case = workflow.load_artifact_json(
            self.db, next(s for s in st['stages'] if s['name'] == 'NEEDS_AI')['output_artifacts'][0])
        old_bundle = pipeline.materialize(self.db, old_case, snapshot_id=old_sid)
        self.assertEqual(old_bundle['snapshot_id'], old_sid)
        self.assertEqual(old_bundle['digest'], workflow.load_artifact_json(
            self.db, next(s for s in st['stages'] if s['name'] == 'forecast')['output_artifacts'][0])['bundle_digest'])

    def test_needs_ai_pause_submit_structured_assumptions_and_strip_or_reject_forgery(self):
        req = {'idempotency_key': 'ai-1', 'symbol': S, 'cutoff': C, 'actual_period': P, 'allow_unreviewed': True}
        st = workflow.start(self.db, req)
        self.assertEqual(st['status'], 'NEEDS_AI')
        self.assertEqual(st['stage_status']['historical_metrics'], 'PASSED')
        self.assertEqual(st['stage_status']['NEEDS_AI'], 'NEEDS_AI')
        self.assertEqual(st['stage_status']['forecast'], 'PENDING')
        # Forged gate/human approval in assumptions is rejected as a failed stage; human review table remains empty.
        bad = assumptions_spec(); bad['source_status'] = 'PASS'
        st_bad = workflow.submit_assumptions(self.db, st['workflow_id'], assumptions=bad)
        self.assertEqual(st_bad['status'], 'FAILED')
        self.assertEqual(st_bad['stage_status']['NEEDS_AI'], 'FAILED')
        self.assertIn('cannot set gate/human review', next(
            s for s in st_bad['stages'] if s['name'] == 'NEEDS_AI')['error'])
        st_good = workflow.submit_assumptions(self.db, st['workflow_id'], assumptions=assumptions_spec())
        self.assertEqual(st_good['status'], 'COMPLETED')
        self.assertEqual(st_good['stage_status']['NEEDS_AI'], 'PASSED')
        self.assertEqual(st_good['stage_status']['NEEDS_REVIEW'], 'SKIPPED')
        self.assertFalse(self.db.db.execute('SELECT COUNT(*) FROM reviews').fetchone()[0])
        # Case handoff cannot supply user-confirmed risk policy or audit.reviewed=True.
        forged = case(); forged['risk_policy'] = {'user_confirmed': True, 'weight': 0.1,
                                                 'loss_budget': 0.2, 'stress_decline': 0.5, 'proposed_weight': 0.1}
        st_forged = workflow.start(self.db, request('ai-forge-risk', case=forged))
        self.assertEqual(st_forged['status'], 'FAILED')
        self.assertIn('user-confirmed risk policy', next(
            s for s in st_forged['stages'] if s['name'] == 'NEEDS_AI')['error'])
        forged2 = case(); forged2['audit'] = {'reviewed': True}
        st_forged2 = workflow.start(self.db, request('ai-forge-audit', case=forged2))
        self.assertEqual(st_forged2['status'], 'FAILED')

    def test_needs_review_pauses_until_separate_human_review_then_resumes(self):
        req = request('review-1'); req.pop('allow_unreviewed')
        st = workflow.start(self.db, req)
        self.assertEqual(st['status'], 'NEEDS_REVIEW')
        self.assertEqual(st['stage_status']['NEEDS_REVIEW'], 'NEEDS_REVIEW')
        self.assertEqual(st['stage_status']['mathematical_audit'], 'PASSED')
        self.assertEqual(st['stage_status']['opportunity_risk'], 'PENDING')
        case_artifact = next(s for s in st['stages'] if s['name'] == 'NEEDS_AI')['output_artifacts'][0]
        wf_case = workflow.load_artifact_json(self.db, case_artifact)
        bundle = pipeline.materialize(self.db, wf_case, snapshot_id=st['snapshot_id'])
        review = {'case_sha256': sha(canonical(wf_case)), 'bundle_sha256': bundle['digest'],
                  'reviewer': 'local-human', 'source_findings': 'reviewed source', 'economic_findings': 'reviewed economics',
                  'source_status': 'UNKNOWN', 'economic_status': 'UNKNOWN',
                  'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')}}
        pipeline.register_review(self.db, wf_case, review)
        st2 = workflow.resume(self.db, st['workflow_id'])
        self.assertEqual(st2['status'], 'COMPLETED')
        self.assertEqual(st2['stage_status']['NEEDS_REVIEW'], 'PASSED')
        review_payload = workflow.load_artifact_json(
            self.db, next(s for s in st2['stages'] if s['name'] == 'NEEDS_REVIEW')['output_artifacts'][0])
        self.assertTrue(review_payload['human_review_present'])
        self.assertEqual(review_payload['review_state'], 'VALID')
        self.assertEqual(review_payload['reviewer'], 'local-human')

    def test_artifact_tamper_and_workflow_body_tamper_are_detected(self):
        st = workflow.start(self.db, request('tamper-1'))
        snap_id = next(s for s in st['stages'] if s['name'] == 'snapshot')['output_artifacts'][0]
        with self.db.db:
            self.db.db.execute('UPDATE artifacts SET body = CAST(body AS BLOB) || X\'20\' WHERE id=?', (snap_id,))
        ver = workflow.verify_artifacts(self.db, st['workflow_id'])
        self.assertFalse(ver['ok'])
        self.assertTrue(any(e.get('artifact_id') == snap_id for e in ver['errors']))
        st_tampered = workflow.status(self.db, st['workflow_id'])
        self.assertFalse(st_tampered['artifact_verification']['ok'])
        snap_stage = next(s for s in st_tampered['stages'] if s['name'] == 'snapshot')
        self.assertEqual(snap_stage['status'], 'INVALIDATED')
        self.assertTrue(snap_stage['stale'])
        self.assertFalse(workflow.verify_workflow(self.db, st['workflow_id'])['ok'])
        with self.assertRaises(ArchiveIntegrityError):
            workflow.resume(self.db, st['workflow_id'])
        self.assertNotEqual(workflow.status(self.db, st['workflow_id'], verify=False)['recorded_status'], 'RUNNING')
        # Workflow body digest mismatch is also detected.
        with self.db.db:
            self.db.db.execute("UPDATE workflows SET body = CAST(body AS BLOB) || X'20' WHERE id=?",
                               (st['workflow_id'],))
        self.assertFalse(workflow.verify_workflow(self.db, st['workflow_id'])['ok'])


    def test_hidden_snapshot_dependency_invalidates_case_handoff_forecast_and_downstream(self):
        req = request('hidden-dep-1')
        st = workflow.start(self.db, req)
        self.assertEqual(st['status'], 'COMPLETED')
        old_sid = st['snapshot_id']
        old_attempts = {x['name']: x['attempts'] for x in st['stages']}
        # Add a new same-cutoff fact then re-run collection via a known request change.
        fields = {'income': dict(SECUCODE=S, REPORT_DATE='2025-09-30', NOTICE_DATE='2025-10-20',
                                 TOTAL_OPERATE_INCOME=283070000000, OPERATE_COST=200000000000,
                                 PARENT_NETPROFIT=48000000000, BASIC_EPS=10.5)}
        body = canonical({'result': {'data': [fields['income']], 'pages': 1}})
        providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get', body, 'fixture')
        resumed = workflow.update_request(self.db, st['workflow_id'], {'collect': {'fetch': False}}, run=True)
        self.assertNotEqual(resumed['snapshot_id'], old_sid)
        attempts = {x['name']: x['attempts'] for x in resumed['stages']}
        for name in ('collect', 'normalize', 'snapshot', 'historical_metrics', 'NEEDS_AI',
                     'forecast', 'valuation', 'mathematical_audit', 'opportunity_risk',
                     'decision', 'report', 'archive'):
            self.assertEqual(attempts[name], old_attempts[name] + 1, name)
        self.assertEqual(resumed['status'], 'COMPLETED')
        fc = workflow.load_artifact_json(
            self.db, next(x for x in resumed['stages'] if x['name'] == 'forecast')['output_artifacts'][0])
        self.assertEqual(fc['snapshot_id'], resumed['snapshot_id'])
        meta = workflow.load_artifact_json(
            self.db, next(x for x in resumed['stages'] if x['name'] == 'NEEDS_AI')['output_artifacts'][1])
        self.assertEqual(meta['snapshot_id'], resumed['snapshot_id'])
        self.assertTrue(workflow.verify_workflow(self.db, st['workflow_id'])['ok'])

    def test_crash_after_stage_finish_before_pointer_save_recovers_on_resume(self):
        real_save = workflow._save_workflow
        calls = {'n': 0}

        def flaky_save(db, wf):
            calls['n'] += 1
            # _advance saves RUNNING once, then after collect/normalize/snapshot stages: 4th save is after snapshot.
            if calls['n'] == 4:
                raise KeyboardInterrupt('simulated crash before workflow pointer save')
            return real_save(db, wf)

        with patch('vip.v3.workflow._save_workflow', side_effect=flaky_save):
            with self.assertRaises(KeyboardInterrupt):
                workflow.start(self.db, request('crash-pointer-1'))
        wid = workflow.workflow_id_for(workflow._normalize_request(request('crash-pointer-1')))
        st = workflow.status(self.db, wid, verify=False)
        snap_stage = next(x for x in st['stages'] if x['name'] == 'snapshot')
        self.assertEqual(snap_stage['status'], 'PASSED')
        self.assertEqual(snap_stage['attempt'], 1)
        resumed = workflow.resume(self.db, wid)
        self.assertEqual(resumed['status'], 'COMPLETED')
        self.assertEqual(resumed['snapshot_id'], workflow.load_artifact_json(
            self.db, snap_stage['output_artifacts'][0])['snapshot_id'])
        self.assertTrue(resumed['integrity_ok'])
        self.assertIsNotNone(resumed['run_id'])
        self.assertEqual(len(resumed['report_artifact_ids']), 3)
        self.assertTrue(workflow.verify_workflow(self.db, wid)['ok'])

    def test_frozen_snapshot_review_binding_survives_archive_change(self):
        req = request('review-frozen-1'); req.pop('allow_unreviewed')
        st = workflow.start(self.db, req)
        self.assertEqual(st['status'], 'NEEDS_REVIEW')
        sid = st['snapshot_id']
        case_art = next(x for x in st['stages'] if x['name'] == 'NEEDS_AI')['output_artifacts'][0]
        wf_case = workflow.load_artifact_json(self.db, case_art)
        # Archive changes at the same cutoff after the snapshot was frozen.
        fields = {'income': dict(SECUCODE=S, REPORT_DATE='2025-09-30', NOTICE_DATE='2025-10-20',
                                 TOTAL_OPERATE_INCOME=283070000000, OPERATE_COST=200000000000,
                                 PARENT_NETPROFIT=48000000000, BASIC_EPS=10.5)}
        body = canonical({'result': {'data': [fields['income']], 'pages': 1}})
        providers.ingest(self.db, S, 'income', 'https://datacenter-web.eastmoney.com/api/data/v1/get', body, 'fixture')
        # Without snapshot_id, the review binds the current archive and cannot be used by the frozen workflow.
        latest_bundle = pipeline.materialize(self.db, wf_case)
        frozen_bundle = pipeline.materialize(self.db, wf_case, snapshot_id=sid)
        self.assertNotEqual(latest_bundle['digest'], frozen_bundle['digest'])
        review = {'case_sha256': sha(canonical(wf_case)), 'bundle_sha256': frozen_bundle['digest'],
                  'reviewer': 'frozen-human', 'source_findings': 'reviewed frozen snapshot',
                  'economic_findings': 'reviewed economics',
                  'source_status': 'UNKNOWN', 'economic_status': 'UNKNOWN',
                  'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')}}
        pipeline.register_review(self.db, wf_case, review, snapshot_id=sid)
        resumed = workflow.resume(self.db, st['workflow_id'])
        self.assertEqual(resumed['status'], 'COMPLETED')
        self.assertEqual(resumed['stage_status']['NEEDS_REVIEW'], 'PASSED')
        self.assertTrue(workflow.verify_workflow(self.db, st['workflow_id'])['ok'])

    def test_stage_row_tampering_and_snapshot_table_tampering_detected(self):
        st = workflow.start(self.db, request('row-tamper-1'))
        wid = st['workflow_id']
        # Tamper archive stage row status/log -> digest mismatch and DB check failure.
        with self.db.db:
            self.db.db.execute("UPDATE workflow_stages SET status='SKIPPED', log='[\"forged\"]' "
                               "WHERE workflow_id=? AND stage='archive'", (wid,))
        with self.assertRaises(ArchiveIntegrityError):
            workflow.resume(self.db, wid)
        status_corrupt = workflow.status(self.db, wid, verify=False)
        self.assertEqual(status_corrupt['status'], 'CORRUPT')
        self.assertFalse(status_corrupt['integrity_ok'])
        self.assertFalse(workflow.verify_workflow(self.db, wid)['ok'])
        self.assertEqual(database.check(self.db.path)['status'], 'FAIL')
    def test_stage_row_input_digest_tamper_and_snapshot_table_tamper(self):
        st = workflow.start(self.db, request('row-tamper-2'))
        wid = st['workflow_id']
        from vip.schema import workflow_stage_digest
        conn = self.db.db
        row = conn.execute('SELECT * FROM workflow_stages WHERE workflow_id=? AND stage=?', (wid, 'valuation')).fetchone()
        ins = json.loads(row['input_artifacts']); outs = json.loads(row['output_artifacts']); log = json.loads(row['log'])
        digest = workflow_stage_digest(wid, 'valuation', row['attempt'], row['status'], '0' * 64,
                                       ins, outs, log, row['error'], row['started'], row['finished'])
        with conn:
            conn.execute('UPDATE workflow_stages SET input_digest=?, digest=? WHERE workflow_id=? AND stage=?',
                         ('0' * 64, digest, wid, 'valuation'))
        self.assertFalse(workflow.verify_workflow(self.db, wid)['ok'])
        self.assertEqual(workflow.status(self.db, wid, verify=False)['status'], 'STALE')
        # Snapshot table body tampering is detected by workflow verification.
        st2 = workflow.start(self.db, request('row-tamper-3'))
        with self.db.db:
            self.db.db.execute("UPDATE snapshots SET body = CAST(body AS BLOB) || X'20' WHERE snapshot_id=?",
                               (st2['snapshot_id'],))
        ver = workflow.verify_workflow(self.db, st2['workflow_id'])
        self.assertFalse(ver['ok'])
        self.assertEqual(workflow.status(self.db, st2['workflow_id'], verify=False)['status'], 'CORRUPT')
        self.assertEqual(database.check(self.db.path)['status'], 'FAIL')

    def test_repeated_resume_on_paused_stages_does_not_duplicate_attempts(self):
        req = {'idempotency_key': 'pause-reuse-ai', 'symbol': S, 'cutoff': C, 'actual_period': P, 'allow_unreviewed': True}
        st = workflow.start(self.db, req)
        self.assertEqual(st['status'], 'NEEDS_AI')
        st1 = workflow.resume(self.db, st['workflow_id'])
        st2 = workflow.resume(self.db, st['workflow_id'])
        self.assertEqual(st1['status'], 'NEEDS_AI'); self.assertEqual(st2['status'], 'NEEDS_AI')
        self.assertEqual(next(x for x in st2['stages'] if x['name'] == 'NEEDS_AI')['attempts'], 1)
        req2 = request('pause-reuse-review'); req2.pop('allow_unreviewed')
        st3 = workflow.start(self.db, req2)
        self.assertEqual(st3['status'], 'NEEDS_REVIEW')
        st4 = workflow.resume(self.db, st3['workflow_id'])
        st5 = workflow.resume(self.db, st3['workflow_id'])
        self.assertEqual(st4['status'], 'NEEDS_REVIEW'); self.assertEqual(st5['status'], 'NEEDS_REVIEW')
        self.assertEqual(next(x for x in st5['stages'] if x['name'] == 'NEEDS_REVIEW')['attempts'], 1)

    def test_assumptions_missing_mandatory_provenance_or_falsification_fails_closed(self):
        req = {'idempotency_key': 'strict-ai-1', 'symbol': S, 'cutoff': C, 'actual_period': P, 'allow_unreviewed': True}
        st = workflow.start(self.db, req)
        base = assumptions_spec()
        no_fc = copy.deepcopy(base); no_fc.pop('forecast_provenance')
        r = workflow.submit_assumptions(self.db, st['workflow_id'], assumptions=no_fc)
        self.assertEqual(r['status'], 'FAILED')
        self.assertIn('forecast provenance', next(x for x in r['stages'] if x['name'] == 'NEEDS_AI')['error'])
        no_fals = copy.deepcopy(base); no_fals.pop('falsification_conditions')
        r = workflow.submit_assumptions(self.db, st['workflow_id'], assumptions=no_fals)
        self.assertEqual(r['status'], 'FAILED')
        self.assertIn('falsification_conditions', next(x for x in r['stages'] if x['name'] == 'NEEDS_AI')['error'])
        no_prov = copy.deepcopy(base); no_prov['model'].pop('provenance')
        r = workflow.submit_assumptions(self.db, st['workflow_id'], assumptions=no_prov)
        self.assertEqual(r['status'], 'FAILED')
        self.assertIn('baseline provenance', next(x for x in r['stages'] if x['name'] == 'NEEDS_AI')['error'])
        bad_rq = copy.deepcopy(base)
        bad_rq['research_questions'] = [{'question': 'Fabricated evidence?', 'evidence_ids': ['not-in-snapshot'],
                                         'status': 'UNKNOWN'}]
        r = workflow.submit_assumptions(self.db, st['workflow_id'], assumptions=bad_rq)
        self.assertEqual(r['status'], 'FAILED')
        self.assertIn('research_questions[0].evidence_ids', next(x for x in r['stages'] if x['name'] == 'NEEDS_AI')['error'])
        good = copy.deepcopy(base)
        good['research_questions'] = [{'question': 'Evidence-bound question?', 'evidence_ids': [],
                                       'status': 'UNKNOWN'}]
        r = workflow.submit_assumptions(self.db, st['workflow_id'], assumptions=good)
        self.assertEqual(r['status'], 'COMPLETED')

    def test_runtime_versions_environment_model_id_recorded_and_version_change_invalidates(self):
        req = request('versions-1', model_identifier='declared-test-model')
        st = workflow.start(self.db, req)
        self.assertEqual(st['status'], 'COMPLETED')
        rt = st['runtime']
        self.assertTrue(rt['package_version']); self.assertTrue(rt['model_formula_version'])
        self.assertTrue(rt['policy_versions']['nwc']); self.assertTrue(rt['audit_versions']['decimal_reconstruction'])
        self.assertTrue(rt['runtime_environment']['python_version'])
        self.assertEqual(rt['actual_model_identifier'], 'declared-test-model')
        archive = workflow.load_artifact_json(
            self.db, next(x for x in st['stages'] if x['name'] == 'archive')['output_artifacts'][0])
        self.assertEqual(archive['runtime']['actual_model_identifier'], 'declared-test-model')
        self.assertIn('model_formula_version', archive['runtime'])
        # Default model identifier remains explicitly unknown, not invented.
        st_unknown = workflow.start(self.db, request('versions-2'))
        self.assertEqual(st_unknown['runtime']['actual_model_identifier'], 'unknown')
        # Changing a model version constant invalidates computational stages on resume.
        before = {x['name']: x['attempts'] for x in st['stages']}
        with patch('vip.v3.workflow.model_engine.MODEL_FORMULA_VERSION', 'vip-model-test-new'):
            after = workflow.resume(self.db, st['workflow_id'])
        self.assertGreater(next(x for x in after['stages'] if x['name'] == 'forecast')['attempts'],
                           before['forecast'])
        self.assertNotEqual(after['status'], 'COMPLETED')  # new formula mismatch fails audit closed

    def test_external_review_change_invalidates_completed_workflow(self):
        req = request('review-change-1'); req.pop('allow_unreviewed')
        st = workflow.start(self.db, req)
        wid = st['workflow_id']
        case_art = next(x for x in st['stages'] if x['name'] == 'NEEDS_AI')['output_artifacts'][0]
        wf_case = workflow.load_artifact_json(self.db, case_art)
        sid = st['snapshot_id']
        bundle = pipeline.materialize(self.db, wf_case, snapshot_id=sid)
        review = {'case_sha256': sha(canonical(wf_case)), 'bundle_sha256': bundle['digest'],
                  'reviewer': 'human-1', 'source_findings': 'source v1', 'economic_findings': 'econ v1',
                  'source_status': 'UNKNOWN', 'economic_status': 'UNKNOWN',
                  'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')}}
        pipeline.register_review(self.db, wf_case, review, snapshot_id=sid)
        done = workflow.resume(self.db, wid)
        self.assertEqual(done['status'], 'COMPLETED')
        self.assertEqual(done['status'], 'COMPLETED')
        # Re-register a changed human review bound to the same frozen snapshot.
        review2 = dict(review, reviewer='human-2', source_findings='source v2 changed')
        pipeline.register_review(self.db, wf_case, review2, snapshot_id=sid)
        stale = workflow.status(self.db, wid, verify=False)
        self.assertEqual(stale['status'], 'STALE')
        self.assertEqual(next(x for x in stale['stages'] if x['name'] == 'NEEDS_REVIEW')['status'], 'INVALIDATED')
        self.assertEqual(next(x for x in stale['stages'] if x['name'] == 'report')['status'], 'INVALIDATED')
        resumed = workflow.resume(self.db, wid)
        self.assertEqual(resumed['status'], 'COMPLETED')
        self.assertEqual(next(x for x in resumed['stages'] if x['name'] == 'NEEDS_REVIEW')['attempts'], 3)
        rev_payload = workflow.load_artifact_json(
            self.db, next(x for x in resumed['stages'] if x['name'] == 'NEEDS_REVIEW')['output_artifacts'][0])
        self.assertEqual(rev_payload['reviewer'], 'human-2')
        self.assertIn('human-2', workflow.get_workflow_report(self.db, wid)['markdown'])

    def test_unknown_request_keys_rejected_and_archive_tracks_request_digest(self):
        st = workflow.start(self.db, request('req-keys-1'))
        with self.assertRaisesRegex(ValueError, 'unexpected request keys'):
            workflow.update_request(self.db, st['workflow_id'], {'note': 'typo'}, run=False)
        # Changing a known report option invalidates archive/report and updates archive request digest.
        resumed = workflow.update_request(self.db, st['workflow_id'], {'narrative': {'summary': 'updated narrative only'}}, run=True)
        self.assertEqual(resumed['status'], 'COMPLETED')
        archive = workflow.load_artifact_json(
            self.db, next(x for x in resumed['stages'] if x['name'] == 'archive')['output_artifacts'][0])
        self.assertEqual(archive['request_digest'], resumed['request_digest'])
        self.assertTrue(workflow.verify_workflow(self.db, st['workflow_id'])['ok'])

    def test_invalid_stop_after_creates_no_workflow_and_mcp_tool_accepts_stop_after(self):
        before = self.db.db.execute('SELECT COUNT(*) FROM workflows').fetchone()[0]
        with self.assertRaisesRegex(ValueError, 'unknown stop_after'):
            workflow.start(self.db, request('bad-stop'), stop_after='no_such_stage')
        self.assertEqual(self.db.db.execute('SELECT COUNT(*) FROM workflows').fetchone()[0], before)
        out = invoke(self.db, 'workflow_start', {'request': request('mcp-stop-1'), 'stop_after': 'snapshot'})
        self.assertEqual(out['status'], 'PAUSED')
        self.assertEqual(out['stopped_after'], 'snapshot')
        self.assertEqual(out['stage_status']['snapshot'], 'PASSED')
        self.assertEqual(out['stage_status']['historical_metrics'], 'PENDING')


    def test_malformed_stage_attempt_reports_corruption_without_crashing(self):
        st = workflow.start(self.db, request('malformed-row-1'))
        wid = st['workflow_id']
        with self.db.db:
            self.db.db.execute("UPDATE workflow_stages SET attempt='abc' WHERE workflow_id=? AND stage='collect'",
                               (wid,))
        chk = database.check(self.db.path)
        self.assertEqual(chk['status'], 'FAIL')
        self.assertGreater(chk['hashes']['mismatch_count'], 0)
        status_out = workflow.status(self.db, wid, verify=False)
        self.assertEqual(status_out['status'], 'CORRUPT')
        self.assertFalse(workflow.verify_workflow(self.db, wid)['ok'])


class WorkflowAPIContractTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.root = Path(self.t.name)
        self.db_path = self.root / 'cli.sqlite'
        with Store(self.db_path) as db:
            populate(db)

    def tearDown(self):
        self.t.cleanup()

    def _cli(self, args, env=None):
        return subprocess.run([sys.executable, '-m', 'vip', *args], cwd=str(ROOT), text=True,
                              capture_output=True, env=env or subprocess_env())

    def test_cli_and_mcp_share_workflow_service(self):
        req_file = self.root / 'req.json'; req_file.write_text(json.dumps(request('cli-1')), encoding='utf-8')
        r = self._cli(['--db', str(self.db_path), 'workflow', 'start', str(req_file)])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out['status'], 'COMPLETED')
        wid = out['workflow_id']
        r2 = self._cli(['--db', str(self.db_path), 'workflow', 'status', wid])
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertEqual(json.loads(r2.stdout)['status'], 'COMPLETED')
        r3 = self._cli(['--db', str(self.db_path), 'workflow', 'verify', wid])
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertTrue(json.loads(r3.stdout)['ok'])
        # research alias is a single command and shares the same service/idempotency.
        r4 = self._cli(['--db', str(self.db_path), 'research', 'start', str(req_file)])
        self.assertEqual(r4.returncode, 0, r4.stdout + r4.stderr)
        self.assertTrue(json.loads(r4.stdout)['idempotent_replay'])
        # MCP workflow_start invokes the same service and replays the same workflow.
        with Store(self.db_path) as db:
            mcp_out = invoke(db, 'workflow_start', {'request': request('cli-1')})
        self.assertTrue(mcp_out['idempotent_replay'])
        self.assertEqual(mcp_out['workflow_id'], wid)
        with Store(self.db_path) as db:
            status_out = invoke(db, 'workflow_status', {'workflow_id': wid})
        self.assertEqual(status_out['status'], 'COMPLETED')

    def test_evaluate_snapshot_binding_is_backward_compatible(self):
        with Store(self.db_path) as db:
            # Existing evaluate signature still works without snapshot_id.
            result = pipeline.evaluate(db, case())
            self.assertEqual(result['decision']['action'], 'DEFER')
            self.assertIn('run_id', result)
            sid = result['data']['snapshot_id']
            pinned = pipeline.evaluate(db, case(), snapshot_id=sid)
            self.assertEqual(pinned['bundle_sha256'], result['bundle_sha256'])


class SchemaV3MigrationTests(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory(); self.root = Path(self.t.name)

    def tearDown(self):
        self.t.cleanup()

    def _legacy_v2(self):
        path = self.root / 'v2.sqlite'
        with Store(path) as db:
            populate(db)
            rid = db.save_run(S, C, case(), pipeline.evaluate(db, case()))
        conn = sqlite3.connect(path)
        try:
            conn.execute('PRAGMA foreign_keys=OFF')
            for table in ('workflow_stages', 'workflows', 'artifacts'):
                conn.execute(f'DROP TABLE IF EXISTS {table}')
            conn.execute('PRAGMA user_version = 2'); conn.commit()
        finally:
            conn.close()
        return path, rid

    def test_v2_is_readable_migratable_and_failure_rolls_back(self):
        path, rid = self._legacy_v2()
        st = database.status(path)
        self.assertEqual((st['state'], st['supported'], st['migration_required']), ('legacy_v2', True, True))
        self.assertEqual(database.check(path)['status'], 'PASS')
        dry = database.migrate(path, dry_run=True)
        self.assertEqual([(m['from_version'], m['to_version']) for m in dry['migrations']], [(2, 3)])
        # Legacy v2 store remains readable without auto-migration; workflow persistence refuses clearly.
        with Store(path) as db:
            self.assertEqual(db.schema_state, 'legacy_v2')
            self.assertEqual(db.load_run(rid)['result']['decision']['action'], 'DEFER')
            with self.assertRaisesRegex(ValueError, 'schema migration required'):
                workflow.start(db, request('v2-no-workflow'))
        before = database.file_sha256(path)
        result = database.migrate(path, backup_out=str(self.root / 'pre-v3.sqlite'))
        self.assertEqual((result['status'], result['schema_version']), ('OK', CURRENT_SCHEMA_VERSION))
        self.assertEqual(database.status(path)['state'], 'current_v3')
        self.assertEqual(database.check(path)['status'], 'PASS')
        self.assertTrue((self.root / 'pre-v3.sqlite').is_file())
        self.assertTrue(database.migrate(path)['changed'] is False)
        # Failure injection during 2->3 rolls back to intact legacy_v2 with backup.
        path2, _ = self._legacy_v2()
        before2 = database.file_sha256(path2)

        def bad(conn):
            conn.execute('CREATE TABLE workflows(id TEXT PRIMARY KEY)')
            raise RuntimeError('injected v3 failure')

        bad_m = database.Migration(2, 3, 'bad_v3', bad)
        with self.assertRaises(database.DatabaseLifecycleError):
            database.migrate(path2, backup_out=str(self.root / 'pre-v3-fail.sqlite'), migrations=(bad_m,))
        self.assertEqual(database.file_sha256(path2), before2)
        self.assertEqual(database.status(path2)['state'], 'legacy_v2')
        self.assertTrue((self.root / 'pre-v3-fail.sqlite').is_file())


if __name__ == '__main__':
    unittest.main()
