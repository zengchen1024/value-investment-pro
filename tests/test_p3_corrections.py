"""P3 遗留补修测试：反方审查积极行动门禁、研究模式、中文报告与并发安全。"""
import copy
import json
import tempfile
import unittest
from pathlib import Path

from _support import ROOT
from vip.engine import decide
from vip.v3.store import Store, canonical
from vip.v3 import pipeline, providers, workflow, adversarial, report
from vip.v3.tools import invoke
from test_engine import decision
from test_p3_02_report_review import populate, request, stage, artifact_payload


def all_pass_base_result():
    gates = {k: {'status': 'PASS', 'basis': {'test': True}}
             for k in ('quality', 'fatal_risk_absent', 'model_applicability', 'solvency',
                       'evidence', 'audit', 'return', 'margin', 'opportunity')}
    return {
        'gates': gates,
        'decision_input': {'held': True, 'risk_policy': {
            'user_confirmed': True, 'weight': .1, 'loss_budget': .15,
            'stress_decline': .7, 'proposed_weight': .15}},
        'case_sha256': 'case-hash', 'bundle_sha256': 'bundle-hash',
        'source_status': 'PASS', 'economic_status': 'PASS', 'review_state': 'VALID',
        'research_mode': None, 'warnings': [], 'decision': {}, 'run_id': None,
    }


class AdversarialPositiveActionGateTests(unittest.TestCase):
    def test_engine_requires_adversarial_and_positive_action_gates_for_buy(self):
        d = decision()
        d['checks']['adversarial_review'] = {'status': 'PASS', 'basis': {'ok': True}}
        d['checks']['positive_action_certification'] = {'status': 'PASS', 'basis': {'ok': True}}
        self.assertEqual(decide(d)['action'], 'BUY_REVIEW')
        for status in ('FAIL', 'UNKNOWN'):
            d2 = decision()
            d2['checks']['adversarial_review'] = {'status': status, 'basis': {'reason': 'test'}}
            d2['checks']['positive_action_certification'] = {'status': status, 'basis': {'reason': 'test'}}
            out = decide(d2)
            self.assertEqual(out['action'], 'DEFER')
            self.assertIn('adversarial review', out['reason'])
        d3 = decision()
        d3['checks']['adversarial_review'] = {'status': 'PASS', 'basis': {'ok': True}}
        d3['checks']['positive_action_certification'] = {'status': 'UNKNOWN', 'basis': {'mode': 'ordinary'}}
        out = decide(d3)
        self.assertEqual(out['action'], 'DEFER')
        self.assertIn('positive action certification', out['reason'])
        # Missing adversarial/positive-action gates can never authorize BUY_REVIEW.
        legacy = decision()
        legacy['checks'].pop('adversarial_review'); legacy['checks'].pop('positive_action_certification')
        self.assertEqual(decide(legacy)['action'], 'DEFER')
        self.assertEqual(decide(decision())['action'], 'BUY_REVIEW')

    def test_adversarial_review_gate_missing_stale_major_minor_and_identity_disclosure(self):
        missing = pipeline.adversarial_review_gate(None)
        self.assertEqual(missing['status'], 'UNKNOWN')
        self.assertFalse(missing['identity_authenticated'])
        joined = ' '.join(missing['disclosure'])
        self.assertIn('missing', joined)
        self.assertIn('identity_authenticated', joined)
        stale = pipeline.adversarial_review_gate({
            'present': True, 'stale': True, 'latest_status': 'STALE',
            'identity_authenticated': False, 'rounds': 1, 'latest_review_id': 'r1',
            'open_findings': []})
        self.assertEqual(stale['status'], 'FAIL')
        self.assertIn('stale', ' '.join(stale['disclosure']))
        self.assertIn('identity_authenticated', ' '.join(stale['disclosure']))
        major = pipeline.adversarial_review_gate({
            'present': True, 'stale': False, 'latest_status': 'CURRENT_UNVERIFIED_INDEPENDENCE',
            'identity_authenticated': False, 'rounds': 2, 'latest_review_id': 'r2',
            'open_findings': [{'finding_id': 'F1', 'severity': 'MAJOR'},
                              {'finding_id': 'F2', 'severity': 'MINOR'}]})
        self.assertEqual(major['status'], 'FAIL')
        self.assertEqual(major['basis']['unresolved_major'], ['F1'])
        self.assertIn('F1', ' '.join(major['disclosure']))
        critical = pipeline.adversarial_review_gate({
            'present': True, 'stale': False, 'latest_status': 'CURRENT_UNVERIFIED_INDEPENDENCE',
            'identity_authenticated': False, 'rounds': 1, 'latest_review_id': 'r1',
            'open_findings': [{'finding_id': 'C1', 'severity': 'CRITICAL'}]})
        self.assertEqual(critical['status'], 'FAIL')
        self.assertEqual(critical['basis']['unresolved_critical'], ['C1'])
        minor = pipeline.adversarial_review_gate({
            'present': True, 'stale': False, 'latest_status': 'CURRENT_UNVERIFIED_INDEPENDENCE',
            'identity_authenticated': False, 'rounds': 1, 'latest_review_id': 'r1',
            'open_findings': [{'finding_id': 'M1', 'severity': 'MINOR'}]})
        self.assertEqual(minor['status'], 'PASS')
        self.assertIn('M1', ' '.join(minor['disclosure']))
        self.assertIn('identity_authenticated', ' '.join(minor['disclosure']))
        current = pipeline.adversarial_review_gate({
            'present': True, 'stale': False, 'latest_status': 'CURRENT_UNVERIFIED_INDEPENDENCE',
            'identity_authenticated': False, 'rounds': 1, 'latest_review_id': 'r1',
            'open_findings': []})
        self.assertEqual(current['status'], 'PASS')
        self.assertFalse(current['identity_authenticated'])

    def test_finalize_evaluation_blocks_positive_action_unless_formal_current_review(self):
        base = all_pass_base_result()
        current = {'present': True, 'stale': False, 'latest_status': 'CURRENT_UNVERIFIED_INDEPENDENCE',
                   'identity_authenticated': False, 'rounds': 2, 'latest_review_id': 'r2',
                   'open_findings': []}
        stale = dict(current, stale=True, latest_status='STALE')
        major = dict(current, open_findings=[{'finding_id': 'F1', 'severity': 'MAJOR'}])
        # No review -> adversarial UNKNOWN, positive certification UNKNOWN, DEFER with disclosure.
        out = pipeline.finalize_evaluation(base, adversarial_review=None, research_mode='formal_action_review')
        self.assertEqual(out['gates']['adversarial_review']['status'], 'UNKNOWN')
        self.assertEqual(out['gates']['positive_action_certification']['status'], 'UNKNOWN')
        self.assertEqual(out['decision']['action'], 'DEFER')
        self.assertTrue(any('Adversarial review missing' in w for w in out['warnings']))
        self.assertTrue(any('identity_authenticated' in w for w in out['warnings']))
        # Stale review and unresolved major finding block formal positive action.
        for summary, expected in ((stale, 'FAIL'), (major, 'FAIL')):
            out = pipeline.finalize_evaluation(base, adversarial_review=summary, research_mode='formal_action_review')
            self.assertEqual(out['gates']['adversarial_review']['status'], expected)
            self.assertEqual(out['gates']['positive_action_certification']['status'], 'FAIL')
            self.assertEqual(out['decision']['action'], 'DEFER')
        # Valid formal review with no unresolved major findings allows BUY_REVIEW.
        out = pipeline.finalize_evaluation(base, adversarial_review=current, research_mode='formal_action_review')
        self.assertEqual(out['gates']['adversarial_review']['status'], 'PASS')
        self.assertEqual(out['gates']['positive_action_certification']['status'], 'PASS')
        self.assertEqual(out['decision']['action'], 'BUY_REVIEW')
        self.assertIn('identity_authenticated', ' '.join(out['warnings']))
        # Ordinary/deep/legacy modes cannot certify positive action even with a valid adversarial review.
        for mode in (None, 'ordinary_research', 'deep_research'):
            out = pipeline.finalize_evaluation(base, adversarial_review=current, research_mode=mode)
            self.assertEqual(out['gates']['adversarial_review']['status'], 'PASS')
            self.assertEqual(out['gates']['positive_action_certification']['status'], 'UNKNOWN')
            self.assertEqual(out['decision']['action'], 'DEFER')
            self.assertIn('positive action certification', out['decision']['reason'])
        # Binding hash excludes adversarial gate fields so submitting a review does not stale itself.
        out1 = pipeline.finalize_evaluation(base, adversarial_review=None, research_mode='formal_action_review')
        out2 = pipeline.finalize_evaluation(base, adversarial_review=current, research_mode='formal_action_review')
        self.assertEqual(out1['evaluation_binding_sha256'], out2['evaluation_binding_sha256'])
        self.assertEqual(out1['decision_binding_sha256'], out2['decision_binding_sha256'])
        # Human review / base gate changes alter binding hashes.
        base2 = copy.deepcopy(base); base2['gates']['evidence'] = {'status': 'UNKNOWN', 'basis': {'x': 1}}
        out3 = pipeline.finalize_evaluation(base2, adversarial_review=current, research_mode='formal_action_review')
        self.assertNotEqual(out2['evaluation_binding_sha256'], out3['evaluation_binding_sha256'])

    def test_evaluate_discloses_missing_adversarial_review_and_unknown_positive_action_gate(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                from test_v3 import case
                res = pipeline.evaluate(db, case())
                self.assertEqual(res['gates']['adversarial_review']['status'], 'UNKNOWN')
                self.assertEqual(res['gates']['positive_action_certification']['status'], 'UNKNOWN')
                joined = ' '.join(res['warnings'])
                self.assertIn('Adversarial review missing', joined)
                self.assertIn('identity_authenticated', joined)
                self.assertIn('Positive action certification', joined)
                self.assertEqual(res['decision']['action'], 'DEFER')
                self.assertTrue(res.get('evaluation_binding_sha256'))
                self.assertTrue(res.get('decision_binding_sha256'))

    def test_binding_hash_changes_with_human_review_content_and_alternatives(self):
        base = all_pass_base_result()
        current = {'present': True, 'stale': False, 'latest_status': 'CURRENT_UNVERIFIED_INDEPENDENCE',
                   'identity_authenticated': False, 'rounds': 1, 'latest_review_id': 'r1',
                   'open_findings': []}
        base.update({'review_sha256': 'human-review-a', 'alternative_run_ids': ['alt-a'],
                     'alternatives': [{'name': 'alt-a', 'base_irr': 0.1, 'stress_loss': 0.2}]})
        out_a = pipeline.finalize_evaluation(base, adversarial_review=current, research_mode='formal_action_review')
        b2 = copy.deepcopy(base); b2['review_sha256'] = 'human-review-b'
        out_b = pipeline.finalize_evaluation(b2, adversarial_review=current, research_mode='formal_action_review')
        self.assertNotEqual(out_a['evaluation_binding_sha256'], out_b['evaluation_binding_sha256'])
        self.assertNotEqual(out_a['decision_binding_sha256'], out_b['decision_binding_sha256'])
        b3 = copy.deepcopy(base); b3['alternative_run_ids'] = ['alt-b']
        b3['alternatives'] = [{'name': 'alt-b', 'base_irr': 0.1, 'stress_loss': 0.2}]
        out_c = pipeline.finalize_evaluation(b3, adversarial_review=current, research_mode='formal_action_review')
        self.assertNotEqual(out_a['evaluation_binding_sha256'], out_c['evaluation_binding_sha256'])

    def test_formal_action_mode_workflow_can_certify_positive_action_only_with_gates_review(self):
        from unittest.mock import patch
        real_evaluate = pipeline.evaluate

        def all_pass_evaluate(*args, **kwargs):
            res = real_evaluate(*args, **kwargs)
            res['gates'] = {k: {'status': 'PASS', 'basis': {'test_override': True}} for k in res['gates']}
            res['decision_input'] = {'held': False, 'risk_policy': {
                'user_confirmed': True, 'weight': .1, 'loss_budget': .15,
                'stress_decline': .7, 'proposed_weight': .15}}
            base_gates = {k: v for k, v in res['gates'].items()
                          if k not in ('adversarial_review', 'positive_action_certification')}
            base_decision = decide({'held': False, 'checks': base_gates,
                                    'risk_policy': res['decision_input']['risk_policy']})
            res['evaluation_binding_sha256'] = pipeline._evaluation_binding_sha(
                res, base_gates, base_decision, res.get('research_mode'))
            res['decision_binding_sha256'] = sha(canonical(
                {'evaluation_binding_sha256': res['evaluation_binding_sha256'], 'decision': base_decision}))
            return res

        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                req = request('formal-wf-1', research_mode='formal')
                req.pop('allow_unreviewed')
                st = workflow.start(db, req)
                self.assertEqual(st['status'], 'NEEDS_REVIEW')
                self.assertEqual(st['research_mode'], 'formal_action_review')
                case_art = stage(st, 'NEEDS_AI')['output_artifacts'][0]
                wf_case = workflow.load_artifact_json(db, case_art)
                sid = st['snapshot_id']
                from vip.v3.store import canonical, sha
                bundle = pipeline.materialize(db, wf_case, snapshot_id=sid)
                review = {'case_sha256': sha(canonical(wf_case)), 'bundle_sha256': bundle['digest'],
                          'reviewer': 'formal-human', 'source_findings': 'reviewed',
                          'economic_findings': 'reviewed economics', 'source_status': 'UNKNOWN',
                          'economic_status': 'UNKNOWN',
                          'judgments': {k: {'status': 'UNKNOWN'}
                                        for k in ('quality', 'fatal_risk_absent')},
                          'risk_policy': {'user_confirmed': True, 'weight': .1, 'loss_budget': .15,
                                          'stress_decline': .7, 'proposed_weight': .15}}
                pipeline.register_review(db, wf_case, review, snapshot_id=sid)
                with patch('vip.v3.pipeline.evaluate', side_effect=all_pass_evaluate):
                    resumed = workflow.resume(db, st['workflow_id'])
                    self.assertEqual(resumed['status'], 'NEEDS_ADVERSARIAL_REVIEW')
                    self.assertEqual(resumed['awaiting'], 'adversarial_review')
                    dec0 = workflow.load_artifact_json(db, stage(resumed, 'decision')['output_artifacts'][0])
                    self.assertEqual(dec0['gates']['adversarial_review']['status'], 'UNKNOWN')
                    self.assertEqual(dec0['gates']['positive_action_certification']['status'], 'UNKNOWN')
                    self.assertEqual(dec0['decision']['action'], 'DEFER')
                    # Clean current adversarial review -> auto-resume and formal mode allows BUY_REVIEW.
                    r1 = adversarial.submit_review(db, st['workflow_id'], {
                        'reviewer': 'formal-adversarial-ai', 'findings': [], 'summary': 'No findings.'})
                    self.assertFalse(r1['summary']['stale'])
                    self.assertTrue(r1['auto_resumed'])
                    self.assertEqual(r1['auto_resume_status'], 'COMPLETED')
                    resumed2 = workflow.status(db, st['workflow_id'], verify=False)
                    self.assertEqual(resumed2['status'], 'COMPLETED')
                    dec1 = workflow.load_artifact_json(db, stage(resumed2, 'decision')['output_artifacts'][0])
                    self.assertEqual(dec1['gates']['adversarial_review']['status'], 'PASS')
                    self.assertEqual(dec1['gates']['positive_action_certification']['status'], 'PASS')
                    self.assertEqual(dec1['decision']['action'], 'BUY_REVIEW')
                    self.assertTrue(resumed2['positive_action_certified'])
                    report_payload = workflow.get_workflow_report(db, st['workflow_id'])
                    self.assertTrue(report_payload['verification']['ok'], report_payload['verification']['errors'])
                    self.assertEqual(report_payload['report_data']['fields']['decision.action']['value'], 'BUY_REVIEW')
                    self.assertEqual(report_payload['report_data']['fields']['meta.research_mode']['value'], 'formal_action_review')
                    # Updating mode without running masks the stale BUY decision/positive certification.
                    stale = workflow.update_request(db, st['workflow_id'],
                                                    {'research_mode': 'ordinary_research'}, run=False)
                    self.assertEqual(stale['status'], 'STALE')
                    self.assertIsNone(stale['decision_action'])
                    self.assertIsNone(stale['positive_action_certification'])
                    self.assertFalse(stale['positive_action_certified'])
                    self.assertTrue(any('Decision summary withheld' in w for w in stale['warnings']))
                # formal mode forbids allow_unreviewed; invalid mode rejected.
                with self.assertRaisesRegex(ValueError, 'cannot use allow_unreviewed'):
                    workflow.start(db, request('formal-bad', research_mode='formal_action_review'))
                with self.assertRaisesRegex(ValueError, 'research_mode'):
                    workflow.start(db, request('mode-bad', research_mode='unsupported'))

    def test_human_review_content_change_makes_existing_adversarial_review_stale(self):
        from vip.v3.store import canonical as can, sha as h
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                req = request('hr-content-stale'); req.pop('allow_unreviewed')
                st = workflow.start(db, req); wid = st['workflow_id']
                case_art = stage(st, 'NEEDS_AI')['output_artifacts'][0]
                wf_case = workflow.load_artifact_json(db, case_art)
                sid = st['snapshot_id']
                bundle = pipeline.materialize(db, wf_case, snapshot_id=sid)
                base_review = {'case_sha256': h(can(wf_case)), 'bundle_sha256': bundle['digest'],
                               'reviewer': 'human-a', 'source_findings': 'source A',
                               'economic_findings': 'econ A', 'source_status': 'UNKNOWN',
                               'economic_status': 'UNKNOWN',
                               'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')}}
                pipeline.register_review(db, wf_case, base_review, snapshot_id=sid)
                done = workflow.resume(db, wid)
                self.assertEqual(done['status'], 'COMPLETED')
                r1 = adversarial.submit_review(db, wid, {'reviewer': 'adv-hr',
                    'findings': [{'finding_id': 'H1', 'severity': 'MINOR', 'claim': 'c',
                                  'evidence': ['e'], 'suggested_fix': 'f'}]})
                self.assertFalse(r1['summary']['stale'])
                old_hash = adversarial.current_bindings(db, wid)['evaluation_sha256']
                changed = dict(base_review, reviewer='human-b', source_findings='source B different',
                               economic_findings='econ B different')
                pipeline.register_review(db, wf_case, changed, snapshot_id=sid)
                resumed = workflow.resume(db, wid)
                self.assertEqual(resumed['status'], 'COMPLETED')
                listed = adversarial.list_reviews(db, wid)
                self.assertTrue(listed['stale'])
                self.assertEqual(listed['latest_status'], 'STALE')
                self.assertNotEqual(adversarial.current_bindings(db, wid)['evaluation_sha256'], old_hash)

    def test_workflow_review_submission_updates_decision_report_gate_and_unresolved_major(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                st = workflow.start(db, request('gate-update-1'))
                wid = st['workflow_id']
                self.assertEqual(st['status'], 'COMPLETED')
                dec0 = workflow.load_artifact_json(
                    db, stage(st, 'decision')['output_artifacts'][0])
                self.assertEqual(dec0['gates']['adversarial_review']['status'], 'UNKNOWN')
                self.assertEqual(dec0['gates']['positive_action_certification']['status'], 'UNKNOWN')
                self.assertTrue(any('Adversarial review missing' in w for w in dec0['warnings']))
                # Empty current review -> gate PASS after resume, decision/report recomputed.
                r1 = adversarial.submit_review(db, wid, {'reviewer': 'adv-gate-ai',
                                                         'findings': [], 'summary': 'No findings.'})
                self.assertFalse(r1['summary']['stale'])
                st_stale = workflow.status(db, wid, verify=False)
                self.assertEqual(stage(st_stale, 'decision')['status'], 'INVALIDATED')
                self.assertEqual(stage(st_stale, 'report')['status'], 'INVALIDATED')
                resumed = workflow.resume(db, wid)
                self.assertEqual(resumed['status'], 'COMPLETED')
                dec1 = workflow.load_artifact_json(db, stage(resumed, 'decision')['output_artifacts'][0])
                self.assertEqual(dec1['gates']['adversarial_review']['status'], 'PASS')
                self.assertEqual(dec1['gates']['positive_action_certification']['status'], 'UNKNOWN')  # legacy mode
                self.assertIn('identity_authenticated', ' '.join(dec1['warnings']))
                report_payload = workflow.get_workflow_report(db, wid)
                self.assertTrue(report_payload['verification']['ok'], report_payload['verification']['errors'])
                self.assertEqual(report_payload['report_data']['fields']['gate.adversarial_review.status']['value'], 'PASS')
                self.assertEqual(report_payload['report_data']['fields']['adversarial_review.identity_authenticated']['value'], False)
                # Open MAJOR finding blocks adversarial gate; re-review resolution restores PASS.
                r2 = adversarial.submit_review(db, wid, {
                    'reviewer': 'adv-gate-ai-2', 'supersedes': r1['review_id'],
                    'responses_to_previous': [],
                    'findings': [{'finding_id': 'F1', 'severity': 'MAJOR', 'claim': 'Major issue.',
                                  'evidence': ['report'], 'suggested_fix': 'Revise.'}]})
                resumed2 = workflow.resume(db, wid)
                dec2 = workflow.load_artifact_json(db, stage(resumed2, 'decision')['output_artifacts'][0])
                self.assertEqual(dec2['gates']['adversarial_review']['status'], 'FAIL')
                self.assertIn('F1', dec2['gates']['adversarial_review']['basis']['unresolved_major'])
                self.assertEqual(dec2['gates']['positive_action_certification']['status'], 'UNKNOWN')  # legacy mode cannot certify positive action
                self.assertTrue(any('F1' in w and 'Unresolved major/critical' in w for w in dec2['warnings']))
                r3 = adversarial.submit_review(db, wid, {
                    'reviewer': 'adv-gate-ai-3', 'supersedes': r2['review_id'],
                    'responses_to_previous': [{'finding_id': 'F1', 'status': 'RESOLVED',
                                               'rationale': 'Revision verified by independent re-review.'}],
                    'findings': []})
                resumed3 = workflow.resume(db, wid)
                dec3 = workflow.load_artifact_json(db, stage(resumed3, 'decision')['output_artifacts'][0])
                self.assertEqual(dec3['gates']['adversarial_review']['status'], 'PASS')
                self.assertEqual(resumed3['status'], 'COMPLETED')
                self.assertTrue(workflow.get_workflow_report(db, wid)['verification']['ok'])


class ResearchModeTests(unittest.TestCase):
    def test_ordinary_research_single_pass_without_human_review_and_no_positive_action(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                req = request('mode-ordinary-1', research_mode='ordinary')
                req.pop('allow_unreviewed')
                st = workflow.start(db, req)
                self.assertEqual(st['status'], 'COMPLETED')
                self.assertEqual(st['research_mode'], 'ordinary_research')
                self.assertIsNone(st['awaiting'])
                nr = stage(st, 'NEEDS_REVIEW')
                self.assertEqual(nr['status'], 'SKIPPED')
                self.assertIn('ordinary_research', ' '.join(nr['log']))
                self.assertFalse(st['positive_action_certified'])
                self.assertEqual(st['positive_action_certification']['status'], 'UNKNOWN')
                dec = workflow.load_artifact_json(db, stage(st, 'decision')['output_artifacts'][0])
                self.assertNotEqual(dec['decision']['action'], 'BUY_REVIEW')
                self.assertEqual(dec['gates']['positive_action_certification']['status'], 'UNKNOWN')
                self.assertTrue(any('ordinary_research' in w for w in st['warnings']))
                rep = workflow.get_workflow_report(db, st['workflow_id'])
                self.assertTrue(rep['verification']['ok'], rep['verification']['errors'])
                self.assertEqual(rep['report_data']['fields']['meta.research_mode']['value'], 'ordinary_research')
                self.assertEqual(rep['report_data']['fields']['positive_action_certification.gate_status']['value'], 'UNKNOWN')
                self.assertFalse(rep['report_data']['fields']['adversarial_review.identity_authenticated']['value'])

    def test_deep_research_requires_current_adversarial_review_without_human_review(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                req = request('mode-deep-1', research_mode='deep_research')
                req.pop('allow_unreviewed')
                st = workflow.start(db, req)
                self.assertEqual(st['status'], 'NEEDS_ADVERSARIAL_REVIEW')
                self.assertEqual(st['awaiting'], 'adversarial_review')
                self.assertEqual(stage(st, 'NEEDS_REVIEW')['status'], 'SKIPPED')
                self.assertIn('deep_research', ' '.join(stage(st, 'NEEDS_REVIEW')['log']))
                self.assertEqual(st['adversarial_review_gate']['status'], 'UNKNOWN')
                dec = workflow.load_artifact_json(db, stage(st, 'decision')['output_artifacts'][0])
                self.assertEqual(dec['gates']['adversarial_review']['status'], 'UNKNOWN')
                self.assertEqual(dec['decision']['action'], 'DEFER')
                # Clean current adversarial review auto-resumes to COMPLETED; deep still no positive action.
                r1 = adversarial.submit_review(db, st['workflow_id'], {
                    'reviewer': 'deep-adv-1', 'findings': [], 'summary': 'No findings.'})
                self.assertTrue(r1['auto_resumed'])
                self.assertEqual(r1['auto_resume_status'], 'COMPLETED')
                st2 = workflow.status(db, st['workflow_id'], verify=False)
                self.assertEqual(st2['status'], 'COMPLETED')
                self.assertEqual(st2['adversarial_review_gate']['status'], 'PASS')
                self.assertEqual(st2['positive_action_certification']['status'], 'UNKNOWN')
                self.assertFalse(st2['positive_action_certified'])
                dec2 = workflow.load_artifact_json(db, stage(st2, 'decision')['output_artifacts'][0])
                self.assertNotEqual(dec2['decision']['action'], 'BUY_REVIEW')
                self.assertTrue(workflow.get_workflow_report(db, st['workflow_id'])['verification']['ok'])
                # Fresh MAJOR finding blocks completion again; re-review resolution restores COMPLETED.
                r2 = adversarial.submit_review(db, st['workflow_id'], {
                    'reviewer': 'deep-adv-2', 'supersedes': r1['review_id'],
                    'responses_to_previous': [],
                    'findings': [{'finding_id': 'D1', 'severity': 'MAJOR', 'claim': 'Deep issue.',
                                  'evidence': ['report'], 'suggested_fix': 'Revise.'}]})
                self.assertTrue(r2['auto_resumed'])
                self.assertEqual(r2['auto_resume_status'], 'NEEDS_ADVERSARIAL_REVIEW')
                dec3 = workflow.load_artifact_json(db, stage(workflow.status(db, st['workflow_id'], verify=False), 'decision')['output_artifacts'][0])
                self.assertEqual(dec3['gates']['adversarial_review']['status'], 'FAIL')
                self.assertIn('D1', dec3['gates']['adversarial_review']['basis']['unresolved_major'])
                r3 = adversarial.submit_review(db, st['workflow_id'], {
                    'reviewer': 'deep-adv-3', 'supersedes': r2['review_id'],
                    'responses_to_previous': [{'finding_id': 'D1', 'status': 'RESOLVED',
                                               'rationale': 'Verified revision.'}],
                    'findings': []})
                self.assertEqual(r3['auto_resume_status'], 'COMPLETED')

    def test_formal_action_review_remains_human_required_and_mode_change_invalidates(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                req = request('mode-formal-1', research_mode='formal_action_review')
                req.pop('allow_unreviewed')
                st = workflow.start(db, req)
                self.assertEqual(st['status'], 'NEEDS_REVIEW')
                self.assertEqual(st['awaiting'], 'human_review')
                with self.assertRaisesRegex(ValueError, 'evaluation/decision results are not current'):
                    adversarial.submit_review(db, st['workflow_id'],
                                              {'reviewer': 'early-adv', 'findings': []})
                with self.assertRaisesRegex(ValueError, 'cannot use allow_unreviewed'):
                    workflow.start(db, request('mode-formal-bad', research_mode='formal_action_review'))
                # Register a local human review; workflow still pauses for adversarial review.
                case_art = stage(st, 'NEEDS_AI')['output_artifacts'][0]
                wf_case = workflow.load_artifact_json(db, case_art)
                sid = st['snapshot_id']
                from vip.v3.store import canonical as can, sha as h
                bundle = pipeline.materialize(db, wf_case, snapshot_id=sid)
                review = {'case_sha256': h(can(wf_case)), 'bundle_sha256': bundle['digest'],
                          'reviewer': 'formal-human', 'source_findings': 's', 'economic_findings': 'e',
                          'source_status': 'UNKNOWN', 'economic_status': 'UNKNOWN',
                          'judgments': {k: {'status': 'UNKNOWN'} for k in ('quality', 'fatal_risk_absent')}}
                pipeline.register_review(db, wf_case, review, snapshot_id=sid)
                resumed = workflow.resume(db, st['workflow_id'])
                self.assertEqual(resumed['status'], 'NEEDS_ADVERSARIAL_REVIEW')
                clean = adversarial.submit_review(db, st['workflow_id'], {
                    'reviewer': 'formal-adv', 'findings': [], 'summary': 'No findings.'})
                self.assertEqual(clean['auto_resume_status'], 'COMPLETED')
                out = workflow.status(db, st['workflow_id'], verify=False)
                self.assertEqual(out['research_mode'], 'formal_action_review')
                self.assertFalse(out['positive_action_certified'])  # fixture evidence/audit gates still UNKNOWN
                dec = workflow.load_artifact_json(db, stage(out, 'decision')['output_artifacts'][0])
                self.assertEqual(dec['decision']['action'], 'DEFER')
                self.assertNotEqual(dec['gates']['positive_action_certification']['status'], 'PASS')
        # Switching an ordinary workflow to formal makes NEEDS_REVIEW pause (downstream invalidated).
        with tempfile.TemporaryDirectory() as td2:
            with Store(Path(td2) / 'db.sqlite') as db2:
                populate(db2)
                ordinary_req = request('mode-change-1', research_mode='ordinary_research')
                ordinary_req.pop('allow_unreviewed')
                ost = workflow.start(db2, ordinary_req)
                self.assertEqual(ost['status'], 'COMPLETED')
                changed = workflow.update_request(db2, ost['workflow_id'],
                                                   {'research_mode': 'formal_action_review'}, run=True)
                self.assertEqual(changed['status'], 'NEEDS_REVIEW')
                self.assertEqual(changed['research_mode'], 'formal_action_review')
                self.assertEqual(changed['awaiting'], 'human_review')
                self.assertEqual(stage(changed, 'NEEDS_REVIEW')['status'], 'NEEDS_REVIEW')

    def test_awaiting_cleared_or_set_on_pause_failure_and_reuse(self):
        with tempfile.TemporaryDirectory() as td:
            with Store(Path(td) / 'db.sqlite') as db:
                populate(db)
                req = request('awaiting-1', research_mode='ordinary_research')
                req.pop('allow_unreviewed')
                paused = workflow.start(db, req, stop_after='snapshot')
                self.assertEqual(paused['status'], 'PAUSED')
                self.assertIsNone(paused['awaiting'])
                resumed = workflow.resume(db, paused['workflow_id'])
                self.assertEqual(resumed['status'], 'COMPLETED')
                self.assertIsNone(resumed['awaiting'])
                # Paused NEEDS_AI reuse keeps awaiting marker; failed transition clears it.
                ai = workflow.start(db, {'idempotency_key': 'awaiting-ai', 'symbol': '300750.SZ',
                                         'cutoff': '2026-12-18', 'actual_period': '2025-12-31'})
                self.assertEqual(ai['awaiting'], 'structured_ai_handoff')
                ai2 = workflow.resume(db, ai['workflow_id'])
                self.assertEqual(ai2['awaiting'], 'structured_ai_handoff')
                # Failed workflow clears awaiting.
                req_fail = request('awaiting-fail', research_mode='ordinary_research',
                                   alternative_run_ids=['missing-run-id'])
                req_fail.pop('allow_unreviewed')
                failed = workflow.start(db, req_fail)
                self.assertEqual(failed['status'], 'FAILED')
                self.assertIsNone(failed['awaiting'])


if __name__ == '__main__':
    unittest.main()
