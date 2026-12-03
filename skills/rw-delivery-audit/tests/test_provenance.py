"""Known controls for transitive source selection and scoped human acceptance."""
import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

PACKAGE = Path(__file__).resolve().parents[1]
SCRIPT = PACKAGE / 'scripts/audit_delivery.py'
SPEC = importlib.util.spec_from_file_location('delivery_provenance_guard', SCRIPT)
qa = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(qa)


class ManifestBoundaryTests(unittest.TestCase):
    def test_network_manifest_is_rejected_before_file_access(self):
        with patch.object(Path, 'read_text', side_effect=AssertionError('unexpected file access')):
            with self.assertRaises(qa.InputError):
                qa.load_input('//example.invalid/manifest.json')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_plan(root):
    artifacts = []
    stages = {'project': 'project', 'old': 'chapter', 'fixed': 'chapter', 'assembly': 'assembly',
              'post': 'postprocess', 'final': 'final'}
    for key, stage in stages.items():
        path = root / (key + '.bin')
        path.write_bytes(('synthetic distinct bytes: ' + key).encode('utf-8'))
        artifacts.append({'id': key, 'path': path.name, 'stage': stage, 'version': key,
                          'expected_sha256': sha(path)})
    for name, text in [('user', '已接受最终版整片。已接受修复章节。仅接受 J1。撤销 J1。已发布这份。'),
                       ('production', '合成执行记录。技术检查通过。内容比较记录。'),
                       ('assistant', '助手自称完成。')]:
        (root / (name + '.txt')).write_text(text, encoding='utf-8')
    evidence = [{'id': key, 'path': filename, 'actor': actor,
                 'excerpt': (root / filename).read_text(encoding='utf-8'),
                 'expected_sha256': sha(root / filename)}
                for key, filename, actor in [('human', 'user.txt', 'user'), ('production', 'production.txt', 'tool'),
                                              ('assistant', 'assistant.txt', 'assistant')]]
    links = [('old-export', 'old', ['project'], 'export'), ('fixed-export', 'fixed', ['project'], 'export'),
             ('concat', 'assembly', ['fixed'], 'concat'), ('post-step', 'post', ['assembly'], 'postprocess'),
             ('encode', 'final', ['post'], 'reencode')]
    lineage = [{'id': key, 'output_id': output, 'source_ids': sources, 'expected_source_ids': sources.copy(),
                'operation': operation, 'evidence_id': 'production', 'source_list_complete': True}
               for key, output, sources, operation in links]
    return {'schema_version': '1.0', 'dataset': 'synthetic', 'artifacts': artifacts, 'evidence': evidence,
            'events': [], 'lineage': lineage, 'deliverables': [{'id': 'delivery', 'candidate_ids': ['final'],
             'selected_id': 'final', 'required_scopes': ['overall'], 'required_source_ids': ['fixed']}]}


def event(plan, artifact='final', scope='overall', kind='accepted', evidence='human',
          at='2026-10-30T10:00:00+08:00', name='accept'):
    target = next(row for row in plan['artifacts'] if row['id'] == artifact)
    return {'id': name, 'artifact_id': artifact, 'scope': scope, 'kind': kind, 'evidence_id': evidence,
            'artifact_sha256': target['expected_sha256'], 'binding': 'explicit', 'at': at}


class DeliveryProvenanceTests(unittest.TestCase):
    def setUp(self):
        cache = PACKAGE / 'tests/.cache'
        cache.mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=cache)
        self.root = Path(self.temporary.name)
        self.plan = make_plan(self.root)
        self.plan['events'] = [event(self.plan)]

    def tearDown(self):
        self.temporary.cleanup()

    def audit(self):
        return qa.audit(self.plan, self.root)

    def artifact(self, result, key='final'):
        return next(row for row in result['artifacts'] if row['id'] == key)

    def codes(self, result):
        return {row['code'] for row in result['findings']}

    def link(self, key):
        return next(row for row in self.plan['lineage'] if row['id'] == key)

    def scopes(self):
        self.plan['scope_definitions'] = [
            {'id': 'J1', 'artifact_id': 'final', 'description': '只确认第一处起音与衔接',
             'time_window': {'start': 8, 'end': 10, 'basis': 'final-local-seconds'}},
            {'id': 'J2', 'artifact_id': 'final', 'description': '第二处尚待复听',
             'time_window': {'start': 20, 'end': 22, 'basis': 'final-local-seconds'}}]

    def test_complete_multistage_declaration_and_direct_final_acceptance(self):
        result = self.audit()
        self.assertEqual('checks_passed', result['status'])
        self.assertEqual(['assembly', 'fixed', 'post', 'project'], self.artifact(result)['provenance']['upstream_ids'])
        self.assertTrue(result['deliverables'][0]['selection_verified'])
        self.assertFalse(result['publication_authorized_by_this_tool'])

    def test_immediate_source_mismatch_blocks_selection_without_revoking_human_fact(self):
        self.link('encode')['source_ids'] = ['assembly']
        result = self.audit()
        self.assertIn('LINEAGE_SOURCE_MISMATCH', self.codes(result))
        self.assertFalse(result['deliverables'][0]['selection_verified'])
        self.assertEqual('accepted', self.artifact(result)['human_state'])

    def test_upstream_old_chapter_mismatch_blocks_downstream_candidate(self):
        self.link('concat')['source_ids'] = ['old']
        result = self.audit()
        self.assertIn('assembly', self.artifact(result)['provenance']['blocking_artifact_ids'])
        self.assertFalse(result['deliverables'][0]['selection_verified'])
        self.assertIsNone(result['deliverables'][0]['recommended_id'])

    def test_required_fixed_source_catches_consistent_but_wrong_old_chain(self):
        self.link('concat').update(source_ids=['old'], expected_source_ids=['old'])
        result = self.audit()
        self.assertIn('REQUIRED_SOURCE_NOT_IN_LINEAGE', self.codes(result))
        self.assertEqual(['fixed'], result['deliverables'][0]['missing_required_sources']['final'])
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_missing_ancestor_blocks_final_even_when_final_file_is_present(self):
        (self.root / 'fixed.bin').rename(self.root / 'fixed-unlisted.bin')
        result = self.audit()
        self.assertTrue(self.artifact(result)['exists'])
        self.assertIn('LINEAGE_SOURCE_UNAVAILABLE', self.codes(result))
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_wrong_ancestor_manifest_hash_is_not_ignored(self):
        next(row for row in self.plan['artifacts'] if row['id'] == 'fixed')['expected_sha256'] = '0' * 64
        self.assertFalse(self.audit()['deliverables'][0]['selection_verified'])

    def test_derived_stage_without_source_record_stays_pending(self):
        self.plan['lineage'].remove(self.link('post-step'))
        result = self.audit()
        self.assertIn('MISSING_LINEAGE', self.codes(result))
        self.assertIn('post', self.artifact(result)['provenance']['blocking_artifact_ids'])
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_explicit_unknown_stage_stays_pending(self):
        self.plan['artifacts'][-1]['stage'] = 'unknown'
        result = self.audit()
        self.assertIn('MISSING_LINEAGE', self.codes(result))
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_partial_source_list_does_not_become_complete_lineage(self):
        self.link('post-step')['source_list_complete'] = False
        result = self.audit()
        self.assertIn('LINEAGE_INCOMPLETE', self.codes(result))
        self.assertIn('assembly', self.artifact(result)['provenance']['upstream_ids'])
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_staged_lineage_without_completeness_evidence_stays_pending(self):
        del self.link('encode')['source_list_complete']
        result = self.audit()
        self.assertIn('LINEAGE_INCOMPLETE', self.codes(result))
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_conflicting_declarations_for_one_output_do_not_get_merged(self):
        extra = copy.deepcopy(self.link('concat'))
        extra.update(id='other-concat', source_ids=['old'], expected_source_ids=['old'])
        self.plan['lineage'].append(extra)
        result = self.audit()
        self.assertIn('LINEAGE_OUTPUT_CONFLICT', self.codes(result))
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_consistent_duplicate_records_are_not_false_conflicts(self):
        extra = copy.deepcopy(self.link('concat'))
        extra['id'] = 'corroborating-concat'
        self.plan['lineage'].append(extra)
        self.assertTrue(self.audit()['deliverables'][0]['selection_verified'])

    def test_different_step_descriptions_are_not_automatically_version_conflicts(self):
        extra = copy.deepcopy(self.link('concat'))
        extra.update(id='other-step-description', operation='拼接并导出')
        self.plan['lineage'].append(extra)
        result = self.audit()
        self.assertNotIn('LINEAGE_OUTPUT_CONFLICT', self.codes(result))
        self.assertTrue(result['deliverables'][0]['selection_verified'])

    def test_complementary_partial_source_lists_are_gaps_not_contradictions(self):
        self.link('concat')['source_list_complete'] = False
        extra = copy.deepcopy(self.link('concat'))
        extra.update(id='other-known-input', source_ids=['old'], expected_source_ids=['old'])
        self.plan['lineage'].append(extra)
        result = self.audit()
        self.assertIn('LINEAGE_INCOMPLETE', self.codes(result))
        self.assertNotIn('LINEAGE_OUTPUT_CONFLICT', self.codes(result))
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_cycle_blocks_all_affected_descendants(self):
        self.plan['lineage'].append({'id': 'loop', 'output_id': 'project', 'source_ids': ['assembly'], 'evidence_id': 'production'})
        result = self.audit()
        self.assertIn('LINEAGE_CYCLE', self.codes(result))
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_reencoding_byte_difference_is_not_a_quality_error(self):
        result = self.audit()
        self.assertNotEqual(self.artifact(result)['sha256'], self.artifact(result, 'post')['sha256'])
        self.assertEqual('checks_passed', result['status'])
        row = next(row for row in result['lineage'] if row['id'] == 'encode')
        self.assertFalse(row['content_derivation_verified_by_this_script'])
        self.assertEqual('unverified', row['content_check']['status'])

    def test_comparison_report_does_not_transfer_source_acceptance(self):
        self.link('encode')['content_evidence_id'] = 'production'
        self.plan['events'] = [event(self.plan, 'fixed')]
        result = self.audit()
        self.assertEqual('unconfirmed', self.artifact(result)['human_state'])
        self.assertEqual('provided_report_requires_review', result['lineage'][-1]['content_check']['status'])
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_invalid_supplied_comparison_report_blocks_the_chain(self):
        self.link('encode')['content_evidence_id'] = 'assistant'
        next(row for row in self.plan['evidence'] if row['id'] == 'assistant')['expected_sha256'] = '0' * 64
        result = self.audit()
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_technical_pass_is_independent_of_human_acceptance(self):
        self.plan['events'] = [event(self.plan, kind='technical_pass', evidence='production')]
        result = self.audit()
        self.assertEqual('passed', self.artifact(result)['technical_state'])
        self.assertEqual('unconfirmed', self.artifact(result)['human_state'])

    def test_scoped_J1_acceptance_leaves_J2_and_overall_unconfirmed(self):
        self.scopes()
        self.plan['events'] = [event(self.plan, scope='J1')]
        result = self.audit()
        self.assertEqual('accepted', self.artifact(result)['human_scopes']['J1']['state'])
        self.assertEqual('unconfirmed', self.artifact(result)['human_scopes']['J2']['state'])
        self.assertEqual('unconfirmed', self.artifact(result)['human_state'])
        self.assertFalse(result['deliverables'][0]['selection_verified'])
        self.plan['deliverables'][0]['required_scopes'] = ['J1']
        self.assertTrue(self.audit()['deliverables'][0]['selection_verified'])

    def test_approximate_human_scope_can_be_described_without_invented_endpoints(self):
        self.scopes()
        del self.plan['scope_definitions'][0]['time_window']
        self.plan['scope_definitions'][0]['description'] = '用户确认约 8 秒的再根据起音，精确音素边界未测'
        self.plan['events'] = [event(self.plan, scope='J1')]
        result = self.audit()
        self.assertEqual('accepted', self.artifact(result)['human_scopes']['J1']['state'])
        self.assertNotIn('time_window', result['scope_definitions'][0])

    def test_two_partial_ranges_do_not_automatically_become_whole_review(self):
        self.scopes()
        self.plan['scope_definitions'][0]['time_window'].update(start=0, end=10)
        self.plan['scope_definitions'][1]['time_window'].update(start=10, end=20)
        self.plan['events'] = [event(self.plan, scope='J1'), event(self.plan, scope='J2', name='accept-J2')]
        self.assertEqual('unconfirmed', self.artifact(self.audit())['human_state'])

    def test_scope_cannot_be_reused_on_a_different_file(self):
        self.scopes()
        self.plan['scope_definitions'][0]['artifact_id'] = 'fixed'
        self.plan['events'] = [event(self.plan, scope='J1')]
        result = self.audit()
        self.assertIn('SCOPE_ARTIFACT_CONFLICT', self.codes(result))
        self.assertEqual('unconfirmed', self.artifact(result)['human_state'])

    def test_overall_acceptance_of_other_file_cannot_fill_a_version_bound_scope(self):
        self.scopes()
        self.plan['deliverables'][0].update(candidate_ids=['final', 'post'], selected_id='post', required_scopes=['J1'])
        self.plan['events'] = [event(self.plan, artifact='post')]
        self.assertFalse(self.audit()['deliverables'][0]['selection_verified'])

    def test_reserved_scope_cannot_be_redefined_as_a_small_range(self):
        self.scopes()
        self.plan['scope_definitions'][0]['id'] = 'overall'
        with self.assertRaises(qa.InputError):
            self.audit()

    def test_unregistered_scope_in_explicit_scope_catalog_stays_unconfirmed(self):
        self.scopes()
        self.plan['events'] = [event(self.plan, scope='guessed-scope')]
        result = self.audit()
        self.assertIn('UNDEFINED_ACCEPTANCE_SCOPE', self.codes(result))
        self.assertEqual('unconfirmed', self.artifact(result)['human_state'])

    def test_scoped_revocation_still_blocks_whole_acceptance(self):
        self.scopes()
        self.plan['events'].append(event(self.plan, scope='J1', kind='acceptance_revoked',
                                         at='2026-10-30T11:00:00+08:00', name='revoke'))
        result = self.audit()
        self.assertEqual('revoked', self.artifact(result)['human_state'])
        self.assertFalse(result['deliverables'][0]['selection_verified'])

    def test_published_report_does_not_assign_human_acceptance_or_release_permission(self):
        self.plan['events'] = [event(self.plan, kind='published')]
        result = self.audit()
        self.assertEqual('reported_by_user', self.artifact(result)['publication_state'])
        self.assertEqual('unconfirmed', self.artifact(result)['human_state'])
        self.assertFalse(result['publication_authorized_by_this_tool'])

    def test_invalid_scope_ranges_are_rejected(self):
        self.scopes()
        self.plan['scope_definitions'][0]['time_window']['end'] = float('nan')
        with self.assertRaises(qa.InputError):
            self.audit()

    def test_old_input_without_optional_fields_remains_supported(self):
        for row in self.plan['artifacts']:
            row.pop('stage')
        self.plan['lineage'] = []
        self.plan['deliverables'][0].pop('required_source_ids')
        self.assertTrue(self.audit()['deliverables'][0]['selection_verified'])

    def test_cli_is_read_only_and_reports_scope_and_provenance(self):
        path = self.root / 'input.json'
        path.write_text(json.dumps(self.plan, ensure_ascii=False), encoding='utf-8')
        before = {p.name: sha(p) for p in self.root.iterdir()}
        response = subprocess.run([sys.executable, '-B', '-X', 'utf8', str(SCRIPT), 'audit', '--root', str(self.root),
                                   '--input', str(path)], capture_output=True, text=True, encoding='utf-8')
        self.assertEqual(0, response.returncode, response.stdout + response.stderr)
        result = json.loads(response.stdout)
        self.assertTrue(self.artifact(result)['provenance']['declaration_usable'])
        self.assertEqual(before, {p.name: sha(p) for p in self.root.iterdir()})


if __name__ == '__main__':
    unittest.main()
