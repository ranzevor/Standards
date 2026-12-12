"""Task search ranks candidates and identifies the verified lines behind them."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests import test_skill_consumption
from tests.test_release_bundle import fixture_source
from tools.skill_lookup import LookupInputError, _preconditions, find
from tools.verify_release_bundle import VerificationError, canonical


ROOT = Path(__file__).resolve().parents[1]


class TaskLookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = fixture_source()
        clauses = json.loads(source['registry/requirements.json'])
        for row, sentence in zip(clauses, ['PR 审查与合并', '变更提案与发行', 'Process preview', 'PR 复核']):
            source[row['path']] = source[row['path']].replace('完整要求。'.encode(), sentence.encode())
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        fixture = test_skill_consumption.SkillConsumptionTests
        fixture.write_fixture(cls.root, fixture.refresh_fixture_source(source))

    def test_aliases_case_boundaries_evidence_and_tie_order(self):
        result = find(self.root, task='Pull Request')
        self.assertEqual(set(result), {'version', 'total', 'results'})
        self.assertEqual(result['total'], 3)
        rows = result['results']
        self.assertEqual([row['clause_id'] for row in rows], ['ARC-001', 'ARC-002', 'ARC-004'])
        self.assertEqual([row['task_matches'][0]['matched_text'] for row in rows], ['PR', '变更提案', 'PR'])
        self.assertEqual(rows[1]['task_matches'][0]['matched_line'], 6)
        self.assertIn('变更提案', rows[1]['matched_excerpt'])
        self.assertEqual(find(self.root, task='pR PR pr')['total'], 3)
        self.assertEqual(find(self.root, task='release')['results'][0]['id'], 'STD-L0-002::ARC-002')
        self.assertEqual(find(self.root, task='release readiness')['results'][0]['id'], 'STD-L0-002::ARC-002')
        self.assertEqual(find(self.root, task='no_such_task')['total'], 0)
        self.assertEqual(find(self.root, text_query='pull request')['total'], 0)

    def test_ranking_precedes_pagination_and_scope_intersects_other_filters(self):
        result = find(self.root, task='PR release')
        self.assertEqual([r['clause_id'] for r in result['results']], ['ARC-002', 'ARC-001', 'ARC-004'])
        page = find(self.root, task='PR release', limit=1, offset=1)
        self.assertEqual(page, {**result, 'results': result['results'][1:2]})
        self.assertEqual(find(self.root, task='PR release', offset=3)['results'], [])
        options = dict(task='PR', scope=['STD-L0-002::ARC-002', 'STD-L0-004', 'STD-L0-002'],
                       query='测试规范', domain='CORE')
        self.assertEqual(find(self.root, **options)['total'], 2)
        self.assertEqual(find(self.root, **options, document_id='STD-L0-001')['total'], 0)
        self.assertEqual(find(self.root, **options, clause_id='arc-004')['total'], 1)
        hit = find(self.root, **options, text_query='发行', text_all=['条款'])['results'][0]
        self.assertEqual(hit['id'], 'STD-L0-002::ARC-002')
        self.assertEqual([m['text_query'] for m in hit['term_matches']], ['发行', '条款'])
        self.assertEqual(hit['matched_line'], hit['term_matches'][0]['matched_line'])
        self.assertEqual(hit['task_matches'][0]['matched_text'], '变更提案')
        self.assertNotIn('preconditions', hit)

    def test_explicit_preconditions_preserve_all_registered_label_forms(self):
        clauses = json.loads((ROOT / 'registry/requirements.json').read_bytes())
        for row in clauses:
            expected = {key: value for key, value in row['fields'].items()
                        if any(marker in key for marker in ('适用', '前置', '前提', '触发'))}
            self.assertEqual(_preconditions(row['fields']), expected, row['id'])
        self.assertEqual(_preconditions({'完成条件': '验收通过', '失败后触发恢复': '恢复动作',
                                         '不变量': '前置条件不得变更'}), {})

    def test_compound_preconditions_are_returned_by_task_search(self):
        expected = {'STD-L4-CLOUD-001::§01': '主体、前置与输入',
                    'STD-PG-007::PGW-01': '输入与适用', 'STD-PG-007::PGW-02': '前置',
                    'STD-L4-DESKTOP-001::DT4-01': '角色/前置/必要动作'}
        result = find(ROOT, task='执行范围 工作区 仓库 控件', scope=list(expected))
        self.assertEqual({hit['id'] for hit in result['results']}, set(expected))
        for hit in result['results']:
            self.assertIn(expected[hit['id']], hit['preconditions'])

    def test_invalid_or_ambiguous_filters_do_not_broaden_search(self):
        for value in [' ', 'x' * 257, 'foo\nbar', 'a\0b', '!?', 7, False]:
            with self.subTest(task=value), self.assertRaises(LookupInputError):
                find(self.root, task=value)
        for scope in ['STD-L0-001', ['ARC-001'], [], [False], ['STD-L0-001::ARC-002'],
                      ['STD-L0-001', 'STD-L0-999']]:
            with self.subTest(scope=scope), self.assertRaises(LookupInputError):
                find(self.root, task='PR', scope=scope)
        with self.assertRaises(LookupInputError):
            find(self.root, scope=['STD-L0-001'])
        invalid = subprocess.run([sys.executable, '-S', '-B', str(ROOT / 'tools/skill_lookup.py'),
                                  '--root', str(self.root), '--task', 'PR', '--scope', 'ARC-001',
                                  '--error-json'], capture_output=True)
        self.assertEqual((invalid.returncode, invalid.stdout), (1, b''))
        self.assertEqual(json.loads(invalid.stderr)['code'], 'INVALID_QUERY')

    def test_rejects_unverified_clauses_even_beyond_page(self):
        path = self.root / 'registry/requirements.json'
        raw = path.read_bytes()
        self.addCleanup(path.write_bytes, raw)
        clauses = json.loads(raw)
        clauses[-1]['normative_sha256'] = '0' * 64
        path.write_bytes(canonical(clauses))
        with self.assertRaisesRegex(VerificationError, 'normative clause digest mismatch'):
            find(self.root, task='PR', limit=1)

    def test_real_pr_merge_and_release_readiness_with_original_lines(self):
        task = '检查这个 GitHub PR 是否可以合并，并判断合并后能否正式发行'
        rows = find(ROOT, task=task, limit=5)['results']
        self.assertTrue({'STD-PG-009::PGC-05', 'STD-PG-015::PGV-02'} <= {r['id'] for r in rows})
        for row in rows:
            lines = (ROOT / row['path']).read_bytes().splitlines()
            self.assertIn(row['clause_title'], lines[row['line'] - 1].decode('utf-8'))
            for match in row['task_matches']:
                number = match['matched_line']
                self.assertTrue(row['normative_start_line'] <= number <= row['normative_end_line'])
                self.assertIn(match['matched_text'], lines[number - 1].decode('utf-8'))
            if row['document_id'].startswith('STD-PG-'):
                self.assertIn('输入与前置', row['preconditions'])

    def test_real_normative_chapter_and_technical_task(self):
        hit = find(ROOT, task='未知提交与断线后回读', scope=['STD-L4-BACKEND-003'], limit=1)['results'][0]
        self.assertEqual(hit['clause_id'], 'BE-018')
        self.assertIn('未知提交', hit['section_heading'])
        self.assertEqual(hit['matched_line'], hit['normative_start_line'])
        self.assertLess(hit['matched_line'], hit['line'])
        cli = find(ROOT, task='CLI 并发输出与完整性', domain='cli-sdk', limit=1)
        self.assertEqual(cli['results'][0]['id'], 'STD-L4-CLI-SDK-003::CLI-PROC-03')
        self.assertEqual(cli['results'][0]['preconditions'], {'触发/前置': 'CLI输出供人或程序消费。'})


if __name__ == '__main__':
    unittest.main()
