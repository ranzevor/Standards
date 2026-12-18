"""Offline adoption analysis over real selections and two independent catalogs."""
import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from tests import test_skill_consumption as fixtures
from tests.platform_support import make_symlink
from tests.test_release_bundle import add_dependencies, bundle_parts, fixture_source
from tools.adoption_graph import Snapshot, analyze_selection
from tools.adoption_records import RecordError, Selection, read_selection
from tools.analyze_adoption import STACKS, _facts, _input, _suggest, analyze
from tools.skill_lookup import LookupInputError, find
from tools.verify_release_bundle import VerificationError, canonical, validate_manifest

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / 'examples/adoption-contracts'
GOVERNANCE = ROOT / 'examples/project-governance/project-record.json'


def codes(result, name='gaps'):
    return {item['code'] for item in result[name]}


def cid(i):
    return f'STD-L0-{i:03d}::ARC-{i:03d}'


def select(snapshot, *ids):
    selection = Selection('1.0', 'not-decided')
    for key in ids:
        document, clause = key.split('::')
        selection.document(dict(snapshot.docs[document], selection='trial'))
        selection.select(document, clause, 'applicable')
    return selection


class RecordTests(unittest.TestCase):
    def test_legacy_and_compact_records_keep_uncertainty(self):
        legacy = _input(ROOT / 'examples/adoption.json')
        self.assertEqual(legacy.clauses, {'STD-PG-001::PGF-01': 'applicable'})
        self.assertNotIn('path', legacy.pins['STD-PG-001'])
        first = read_selection({'schema_version': '1', 'standard_id': 'STD-PG-001',
                                'standard_version': '0.1.0', 'standard_sha256': 'a' * 64,
                                'requirements': [{'clause_id': 'PGF-01', 'applicability': 'unknown'}]})
        self.assertEqual(first.clauses, {'STD-PG-001::PGF-01': 'undetermined'})
        short = read_selection({'origin': 'synthetic-project',
                                'documents': [{'id': sid, 'clauses': ['§04']}
                                              for sid in ('STD-L4-DATABASE-004', 'STD-L4-CLOUD-001')]})
        self.assertEqual(short.clauses, {'STD-L4-DATABASE-004::§04': 'undetermined',
                                         'STD-L4-CLOUD-001::§04': 'undetermined'})
        self.assertIsNone(short.decision)

    def test_reject_ambiguous_fields_and_malformed_selections(self):
        doc = {'id': 'STD-L5-007', 'clauses': ['STK-01']}
        bad = [None, [], {}, {'schema_version': 2}, {'schema_version': 'other', 'documents': []},
               {'documents': [doc, doc]}, {'documents': [dict(doc, clauses=['K', 'K'])]},
               {'documents': [dict(doc, clauses=['a::b'])]}, {'documents': ['abc']},
               {'documents': [dict(doc, version='latest')]}, {'documents': [dict(doc, sha256=0)]},
               {'documents': [dict(doc, id='\ud800')]},
               {'documents': [dict(doc, path='../file')]}, {'documents': [dict(doc, clauses='A')]}]
        for record in bad:
            with self.subTest(record=record), self.assertRaises(RecordError):
                read_selection(record)
        raw = json.loads((CONTRACTS / 'offline-cli.json').read_bytes())
        raw['dependencies'] *= 2
        with self.assertRaisesRegex(RecordError, 'duplicate dependency'):
            read_selection(raw)
        raw['decision']['status'] = 'pass'
        with self.assertRaisesRegex(RecordError, 'decision'):
            read_selection(raw)

    def test_reference_to_same_interface_keeps_required_consumption_in_both_orders(self):
        raw = json.loads((CONTRACTS / 'commerce-ledger.json').read_bytes())
        edge = raw['dependencies'][0]
        ref = dict(edge, kind='technical-reference')
        for links in ([edge, ref], [ref, edge]):
            parsed = read_selection(dict(raw, dependencies=links))
            self.assertEqual(len(parsed.links), 1)
            link = next(iter(parsed.links.values()))
            self.assertEqual(link['kind'], 'required-consumption')
            self.assertTrue(link['also_referenced'])
        with self.assertRaisesRegex(RecordError, 'duplicate dependency'):
            read_selection(dict(raw, dependencies=[edge, dict(edge, interface='另一保证')]))

    def test_invalid_input_does_not_require_catalog(self):
        for options in ({}, {'tasks': [' ']}, {'tasks': 'task'}, {'stacks': [None]},
                        {'stacks': ['unsupported']}, {'limit': False}, {'limit': 101},
                        {'stacks': ['python'], 'baseline': ROOT},
                        {'project': ROOT / 'README.md'}):
            with self.subTest(options=options), self.assertRaises(LookupInputError):
                analyze(**options)

    def test_governance_decision_and_check_definitions(self):
        raw = json.loads(GOVERNANCE.read_bytes())
        adoption = raw['adoption']
        adoption['state'] = 'adopted'
        parsed = read_selection(raw)
        self.assertEqual(parsed.decision, 'adopted')
        self.assertEqual({gap['field'] for gap in parsed.gaps if gap['code'] == 'decision-conflict'},
                         {'example_only', 'adoption.decision.state'})
        raw['example_only'] = False
        adoption['decision'] = {'state': 'approved'}
        self.assertEqual(read_selection(raw).gaps, [{'code': 'missing-decision-attribution'}])
        adoption['decision'].update(actor='synthetic actor', at='2026-01-01T12:00:00Z', reference='fixture')
        self.assertFalse(read_selection(raw).gaps)
        clause = next(c for doc in adoption['selections'] for c in doc['clauses']
                      if c['applicability'] == 'applicable')
        clause.update(acceptance_ids=[], manual_criteria=[])
        self.assertEqual(read_selection(raw).gaps[0]['code'], 'missing-check-contract')

    def test_unattributed_or_example_decisions_are_not_accepted(self):
        raw = json.loads((CONTRACTS / 'offline-cli.json').read_bytes())
        raw['decision']['actor'] = 'synthetic actor'
        self.assertEqual(read_selection(raw).gaps, [{'code': 'decision-conflict', 'field': 'attribution'}])
        raw['decision'].update(status='adopted', at='2026-01-01T12:00:00Z', authority_reference='fixture')
        raw['standards'][0]['selection'] = 'adopted'
        self.assertEqual(read_selection(raw).gaps, [{'code': 'decision-conflict', 'field': 'example_only'}])
        raw['example_only'] = False
        self.assertFalse(read_selection(raw).gaps)
        raw['decision']['actor'] = ''
        self.assertEqual(read_selection(raw).gaps, [{'code': 'missing-decision-attribution'}])

    def test_self_reference_is_not_a_pair_of_mutual_references(self):
        raw = json.loads((CONTRACTS / 'offline-cli.json').read_bytes())
        edge = dict(raw['dependencies'][0], kind='technical-reference')
        raw['dependencies'] = [edge, {**edge, 'to': edge['from'], 'from': edge['to']}]
        self.assertFalse(read_selection(raw).gaps)
        edge['to'] = edge['from']
        self.assertEqual(read_selection(raw).gaps[0]['code'], 'self-dependency')

    def test_root_markers_are_file_names_only(self):
        with tempfile.TemporaryDirectory() as t:
            project = Path(t)
            for marker in ('CMakeLists.txt', 'a.csproj', 'project.godot', 'go.mod', 'pom.xml',
                           'package.json', 'pyproject.toml', 'Cargo.toml', 'a.sql', 'a.ps1'):
                (project / marker).write_bytes(b'\xff')
            (project / 'requirements.txt').mkdir()
            (project / 'nested').mkdir()
            (project / 'nested/setup.py').touch()
            signals = _facts(project, ['C++', 'kotlin', 'js', 'TypeScript', 'PYTHON'])
            self.assertEqual(set(signals), set(STACKS))
            self.assertEqual(signals['javascript'], {'explicit', 'package.json'})
            self.assertEqual(signals['python'], {'explicit', 'pyproject.toml'})

    def test_project_links_do_not_supply_markers_or_records(self):
        with tempfile.TemporaryDirectory() as t:
            path = Path(t)
            make_symlink(path / 'setup.py', ROOT / 'project.json')
            make_symlink(path / 'adoption.json', ROOT / 'examples/adoption.json')
            self.assertEqual(_facts(path, []), {})
            with self.assertRaises(RecordError):
                analyze(project=path)


class CorpusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.current = Snapshot(ROOT)

    def test_all_example_contracts_and_recorded_governance_conditions(self):
        paths = sorted(CONTRACTS.glob('*.json'))
        self.assertEqual(len(paths), 6)
        for path in paths:
            selection = _input(path)
            result = analyze_selection(self.current, selection, [], self.current)
            with self.subTest(path=path):
                self.assertEqual(selection.decision, 'not-decided')
                self.assertEqual(result['gaps'], [])
                self.assertEqual(result['impact']['affected'], [])
                self.assertEqual(result['impact']['document_changes'], [])
        result = analyze_selection(self.current, _input(GOVERNANCE), [])
        self.assertFalse(result['gaps'])
        self.assertEqual({r['trigger'] for r in result['dependencies']},
                         {'applies', 'not-triggered', 'undetermined'})
        self.assertTrue(all(r['condition'] and r['verification_owner'] for r in result['dependencies']))

    def test_scope_of_candidates_is_separate_from_selection(self):
        selection = _input(CONTRACTS / 'offline-cli.json')
        original = copy.deepcopy(selection)
        output = _suggest(self.current, selection, _facts(None, list(STACKS)),
                          ['子进程实际退出码', 'GitHub PR 合并条件与发行准备'], 2)
        self.assertEqual(len(output['technologies']), 10)
        python = next(t for t in output['technologies'] if t['stack'] == 'python')
        self.assertTrue(python['selected'])
        self.assertEqual(python['document']['document_id'], 'STD-L5-007')
        self.assertEqual([x['candidates'][0]['id'] for x in output['tasks']],
                         ['STD-L4-CLI-SDK-001::M09', 'STD-PG-015::PGV-02'])
        for row in output['tasks']:
            self.assertEqual(len(row['candidates']), 2)
            self.assertGreater(row['total'], 2)
            self.assertTrue(all(c['task_matches'] and c['normative_sha256'] for c in row['candidates']))
        result = analyze_selection(self.current, selection, ['STD-PG-015::PGV-02'])
        self.assertFalse(result['gaps'] or result['review'])
        self.assertEqual(selection, original)

    def test_explicit_scope_matches_task_lookup_and_keeps_record_analysis(self):
        record = CONTRACTS / 'offline-cli.json'
        task = '离线命令行 JSON 输出 无结果 退出码'
        scope = ['STD-L4-CLI-SDK-001', 'STD-L4-CLI-SDK-003::CLI-PROC-03',
                 'STD-L4-CLI-SDK-003::CLI-PROC-03']
        options = dict(record=record, stacks=['python'], limit=8)
        unrestricted = analyze(tasks=[task], **options)
        restricted = analyze(tasks=[task], scope=scope, **options)
        lookup = find(ROOT, task=task, scope=scope, limit=8)
        actual = restricted['recommendations']['tasks'][0]
        self.assertEqual(actual['total'], lookup['total'])
        self.assertEqual([x['id'] for x in actual['candidates']],
                         [x['id'] for x in lookup['results']])
        self.assertEqual(actual['candidates'][0]['id'], 'STD-L4-CLI-SDK-003::CLI-PROC-03')
        self.assertLess(actual['total'], unrestricted['recommendations']['tasks'][0]['total'])
        self.assertEqual(restricted['recommendations']['technologies'],
                         unrestricted['recommendations']['technologies'])

        # An unrelated exact scope with no task matches must still analyze every
        # explicitly selected clause and binding, even outside that scope.
        only_record = analyze(**options)
        no_matches = analyze(tasks=['qzxqzxqzx'], scope=['STD-PG-014::PGL-02'], **options)
        self.assertEqual(no_matches['recommendations']['tasks'][0]['total'], 0)
        self.assertTrue(only_record['dependencies'])
        for key in ('record', 'documents', 'clauses', 'dependencies', 'gaps', 'review', 'impact'):
            self.assertEqual(no_matches[key], only_record[key])

    def test_condition_is_not_inferred_from_indirect_candidates(self):
        result = analyze_selection(self.current, _input(CONTRACTS / 'commerce-ledger.json'), [])
        self.assertEqual([(r['depth'], r['trigger']) for r in result['dependencies']
                          if r['origin'] == 'registry'], [(1, 'undetermined'), (2, 'undetermined')])
        self.assertEqual(len(result['review']), 1)
        self.assertEqual(result['review'][0]['to'], 'STD-L4-BACKEND-003::BE-018')
        self.assertFalse(result['gaps'])

    def test_governance_checks_binding_identity_and_applicability(self):
        selection = _input(GOVERNANCE)
        key = next(k for k, v in selection.links.items() if v['trigger'] == 'applies')
        binding = selection.links.pop(key)
        self.assertIn('missing-required-binding', codes(analyze_selection(self.current, selection, [])))
        selection.links[key] = dict(binding, condition='条件已变更')
        result = analyze_selection(self.current, selection, [])
        self.assertIn('condition-drift', codes(result))
        self.assertIn('review-condition', codes(result, 'review'))
        selection.links[key] = binding
        selection.clauses[key[0]] = 'not-applicable'
        self.assertIn('conflicting-trigger', codes(analyze_selection(self.current, selection, [])))

    def test_dictionary_consumer_needs_exact_provider_and_binding(self):
        key = next(k for k, e in self.current.edges.items()
                   if e['family'] == 'normative-definition-consumption')
        selection = select(self.current, key[0])
        self.assertTrue({'missing-provider', 'missing-required-binding'} <=
                        codes(analyze_selection(self.current, selection, [])))
        selection = select(self.current, *key[:2])
        selection.link(key, 'technical-reference', 'reference')
        self.assertIn('missing-required-binding', codes(analyze_selection(self.current, selection, [])))
        selection.links.clear()
        selection.link(key, 'required-consumption', 'applies')
        self.assertNotIn('missing-required-binding', codes(analyze_selection(self.current, selection, [])))

    def test_project_contract_exposes_missing_checks_and_decision_conflict(self):
        contract = json.loads((CONTRACTS / 'offline-cli.json').read_bytes())
        contract['requirements'][0]['checks'] = []
        contract['standards'][0]['selection'] = 'adopted'
        contract['standards'][1].pop('selection')
        result = analyze_selection(self.current, read_selection(contract), [])
        self.assertEqual(codes(result), {'missing-check-contract', 'decision-conflict', 'missing-selection-type'})


class ComparisonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.base = Path(temp.name)
        cls.old, cls.new = cls.base / '原版', cls.base / '现行数据'
        data = fixture_source('0.3.1')
        pairs = [(1, 2), (2, 3), (4, 5)]
        add_dependencies(data, pairs)
        fixtures.SkillConsumptionTests.write_fixture(cls.old, data)
        cls.before = Snapshot(cls.old)
        data = fixture_source('0.4.0')
        for number in (3, 5):
            path = cls.before.docs[cid(number).split('::')[0]]['path']
            data[path] = data[path].replace('完整要求'.encode(), '新要求'.encode())
        fixtures.SkillConsumptionTests.refresh_fixture_source(data)
        add_dependencies(data, pairs)
        fixtures.SkillConsumptionTests.write_fixture(cls.new, data)
        cls.after = Snapshot(cls.new)

    def test_normative_change_reaches_indirect_consumer_only(self):
        selection = select(self.before, cid(1))
        result = analyze_selection(self.after, selection, [], self.before)
        impact = result['impact']
        self.assertEqual(impact['baseline_version'], '0.3.1')
        self.assertEqual([c['id'] for c in impact['clause_changes']], [cid(3)])
        self.assertEqual([d['id'] for d in impact['document_changes']], ['STD-L0-003'])
        self.assertFalse(impact['interface_changes'])
        self.assertEqual(impact['affected'], [{'id': cid(1), 'path': [cid(1), cid(2), cid(3)]}])
        self.assertIn('review-impact', codes(result, 'review'))
        self.assertFalse(result['gaps'])

    def test_old_only_interface_and_changed_condition_are_not_lost(self):
        selection = select(self.before, cid(1))
        now = copy.deepcopy(self.after)
        edge = (cid(2), cid(3), '接口 2-3')
        now.edges[edge]['condition'] = '另一条件'
        change = analyze_selection(now, selection, [], self.before)['impact']
        self.assertEqual(change['interface_changes'][0]['change'], 'modified')
        self.assertEqual(change['affected'][0]['path'], [cid(1), cid(2)])
        del now.edges[edge]
        removed = analyze_selection(now, selection, [], self.before)['impact']
        self.assertEqual(removed['interface_changes'][0]['change'], 'removed')
        self.assertEqual(removed['clause_changes'][0]['id'], cid(3))
        new = analyze_selection(self.after, selection, [], now)['impact']
        self.assertEqual(new['interface_changes'][0]['change'], 'added')

    def test_explicitly_untriggered_edges_stop_traversal_and_propagation(self):
        selection = select(self.before, cid(1))
        selection.format = 'standards-governance-project/1'
        key = (cid(1), cid(2), '接口 1-2')
        selection.link(key, 'binding', 'not-triggered', self.before.edges[key]['condition'])
        result = analyze_selection(self.after, selection, [], self.before)
        self.assertEqual(len(result['dependencies']), 1)
        self.assertFalse(result['impact']['affected'] or result['gaps'] or result['review'])

    def test_interface_change_propagates_only_through_potential_consumption(self):
        prior = copy.deepcopy(self.before)
        selection = select(prior, cid(1), cid(2))
        selection.format = 'standards-governance-project/1'
        active = (cid(1), cid(2), '接口 1-2')
        inactive = (cid(2), cid(3), '接口 2-3')
        reference = (cid(2), cid(4), '参考')
        prior.edges[reference] = dict(prior.edges[inactive], required=False, interface=reference[2],
                                      to_document='STD-L0-004', to_clause='ARC-004')
        selection.link(active, 'binding', 'applies', prior.edges[active]['condition'])
        selection.link(inactive, 'binding', 'not-triggered', prior.edges[inactive]['condition'])
        now = copy.deepcopy(prior)
        for key in (inactive, reference):
            now.edges[key]['verification_owner'] = '新责任方'
        result = analyze_selection(now, selection, [], prior)
        self.assertEqual(len(result['impact']['interface_changes']), 2)
        self.assertFalse(result['impact']['affected'] or result['gaps'] or result['review'])
        now.edges[inactive]['condition'] = '新条件'
        result = analyze_selection(now, selection, [], prior)
        self.assertIn('condition-drift', codes(result))
        self.assertEqual(codes(result, 'review'), {'review-condition', 'review-impact'})
        self.assertEqual([a['path'] for a in result['impact']['affected']], [[cid(1), cid(2)], [cid(2)]])
        now = copy.deepcopy(prior)
        now.edges[active]['verification_owner'] = '新责任方'
        result = analyze_selection(now, selection, [], prior)
        self.assertEqual(result['impact']['affected'], [{'id': cid(1), 'path': [cid(1)]}])

    def test_document_movement_and_version_drift_do_not_imply_changed_clause_text(self):
        now = copy.deepcopy(self.before)
        now.docs['STD-L0-001'].update(version='0.1.1', path='other.md', sha256='f' * 64)
        now.clauses[cid(1)]['line'] += 1
        selection = select(self.before, cid(1))
        result = analyze_selection(now, selection, [], self.before)
        self.assertEqual(codes(result), {'document-drift'})
        self.assertEqual(set(result['gaps'][0]['fields']), {'version', 'path', 'sha256'})
        self.assertFalse(result['impact']['clause_changes'] or result['impact']['affected'])
        self.assertEqual(result['impact']['document_changes'][0]['change'], 'modified')
        result = analyze_selection(now, select(now, cid(1)), [], self.before)
        self.assertEqual(codes(result), {'baseline-mismatch'})

    def test_unknown_document_and_removed_clause(self):
        now = copy.deepcopy(self.before)
        del now.docs['STD-L0-003'], now.clauses[cid(3)]
        result = analyze_selection(now, select(self.before, cid(3)), [], self.before)
        self.assertEqual(codes(result), {'unknown-document', 'unknown-clause'})
        self.assertIsNone(result['clauses'][0]['current'])
        self.assertEqual(result['impact']['clause_changes'][0]['change'], 'removed')
        self.assertEqual(result['impact']['document_changes'][0]['change'], 'removed')

    def test_required_cycle_has_witness_but_references_do_not_form_cycles(self):
        selection = select(self.before, cid(1), cid(2))
        a, b = (cid(1), cid(2), '接口 1-2'), (cid(2), cid(1), '自定义')
        selection.link(a, 'required-consumption', 'applies')
        selection.link(b, 'technical-reference', 'reference')
        self.assertNotIn('required-cycle', codes(analyze_selection(self.before, selection, [])))
        selection.links[b].update(kind='required-consumption', trigger='applies')
        result = analyze_selection(self.before, selection, [])
        self.assertEqual(result['gaps'], [{'code': 'required-cycle', 'path': [cid(1), cid(2), cid(1)]}])
        selection.clauses[cid(2)] = 'not-applicable'
        result = analyze_selection(self.before, selection, [])
        self.assertEqual(codes(result), {'provider-not-applicable', 'required-cycle'})

    def test_provider_gaps_distinguish_references(self):
        selection = select(self.before, cid(1))
        key = (cid(1), cid(2), '接口 1-2')
        selection.link(key, 'technical-reference', 'reference')
        result = analyze_selection(self.before, selection, [])
        self.assertIn('missing-dependency-endpoint', codes(result))
        self.assertIn('review-condition', codes(result, 'review'))
        selection.links[key].update(kind='required-consumption', trigger='applies')
        self.assertEqual(codes(analyze_selection(self.before, selection, [])), {'missing-provider'})

    def invoke(self, *args, expected=0):
        proc = subprocess.run([sys.executable, '-S', '-X', 'utf8', '-B',
                               str(ROOT / 'tools/analyze_adoption.py'), '--root', str(self.new),
                               *map(str, args)], capture_output=True, cwd=self.base,
                              env=dict(os.environ, PYTHONIOENCODING='ascii'), timeout=90)
        self.assertEqual(proc.returncode, expected, proc.stderr.decode('utf-8', errors='replace'))
        self.assertFalse(proc.stdout if expected == 2 else proc.stderr)
        return json.loads(proc.stderr if expected == 2 else proc.stdout)

    def test_cli_auto_discovery_override_and_unchanged_inputs(self):
        with tempfile.TemporaryDirectory(dir=self.base) as t:
            project = Path(t)
            record = project / 'adoption.json'
            doc = self.before.docs['STD-L0-001']
            value = {'schema_version': '1.0', 'decision': {'status': 'not-decided'},
                     'standards': [dict(doc, selection='trial')], 'dependencies': [],
                     'requirements': [{'document_id': doc['id'], 'clause_id': 'ARC-001',
                                       'applicability': 'applicable',
                                       'checks': [{'command': 'NEVER_EXECUTE_ME', 'expected': 'synthetic'}]}]}
            original = canonical(value)
            record.write_bytes(original)
            result = self.invoke('--project', project, '--baseline', self.old, '--strict', expected=1)
            self.assertIn('review-impact', codes(result, 'review'))
            self.assertNotIn('NEVER_EXECUTE_ME', json.dumps(result))
            self.assertEqual(record.read_bytes(), original)
            self.assertEqual(list(project.iterdir()), [record])
            other = project / '明确 选择.json'
            value['requirements'][0]['applicability'] = 'not-applicable'
            other.write_bytes(canonical(value))
            self.assertFalse(self.invoke('--project', project, '--record', other, '--strict')['review'])
            self.assertIn('review-condition', codes(self.invoke('--record', record), 'review'))

    def test_cli_repeatable_scope_and_exact_id_errors(self):
        attrs = ('--task', '完整要求', '--task', '条款 完整要求', '--limit', '8')
        unrestricted = self.invoke(*attrs)
        restricted = self.invoke(*attrs, '--scope', 'STD-L0-002::ARC-002',
                                 '--scope', 'STD-L0-004')
        for all_rows, scoped_rows in zip(unrestricted['recommendations']['tasks'],
                                         restricted['recommendations']['tasks'], strict=True):
            self.assertGreater(all_rows['total'], scoped_rows['total'])
            self.assertEqual({row['id'] for row in scoped_rows['candidates']},
                             {'STD-L0-002::ARC-002', 'STD-L0-004::ARC-004'})
        for ident in ('missing-document', 'STD-L0-002::', 'STD-L0-002::ARC-001',
                      'STD-L0-002::ARC-002::extra'):
            with self.subTest(ident=ident):
                self.assertEqual(self.invoke(*attrs, '--scope', ident, expected=2)['code'],
                                 'INVALID_QUERY')
        missing_task = self.invoke('--scope', 'STD-L0-004', expected=2)
        self.assertEqual(missing_task['code'], 'INVALID_QUERY')
        self.assertEqual(missing_task['message'], '--scope requires --task')
        for value in ([], 'STD-L0-004', [False]):
            with self.subTest(value=value), self.assertRaises(LookupInputError):
                analyze(ROOT, tasks=['PR'], scope=value)

    def test_cli_invalid_record_or_query_errors_are_distinct(self):
        with tempfile.TemporaryDirectory(dir=self.base) as t:
            record = Path(t) / 'adoption.json'
            for raw in (b'{"documents":[],"documents":[]}', b'\xff', b'{}'):
                record.write_bytes(raw)
                self.assertEqual(self.invoke('--record', record, expected=2)['code'], 'INVALID_RECORD')
            record.write_bytes(b'{"documents":[]}')
            self.assertIn('empty-selection', codes(self.invoke('--record', record, '--strict', expected=1)))
            self.assertEqual(self.invoke('--project', self.base, '--strict', expected=2)['code'], 'INVALID_QUERY')
            self.assertEqual(self.invoke('--record', record, '--baseline', self.base,
                                         expected=2)['code'], 'SOURCE_MISSING')

    def test_modified_catalog_rejected_even_outside_selected_set(self):
        with tempfile.TemporaryDirectory(dir=self.base) as t:
            path = Path(t)
            data = fixture_source('0.3.1')
            data[self.before.docs['STD-L0-162']['path']] += b'\n'
            fixtures.SkillConsumptionTests.write_fixture(path, data)
            record = path / 'adoption.json'
            record.write_bytes(canonical({'documents': [{'id': 'STD-L0-001', 'clauses': ['ARC-001']}]}))
            for flag in ('--baseline', '--root'):
                with self.subTest(flag=flag):
                    self.assertEqual(self.invoke('--record', record, flag, path, expected=2)['code'],
                                     'INTEGRITY_ERROR')

    def test_new_distribution_requires_analyzer_both_kinds_older_packages_unchanged(self):
        for kind in ('source', 'agent-skill'):
            for version in ('0.3.1', '0.4.0'):
                with self.subTest(kind=kind, version=version):
                    _, _, meta = bundle_parts(fixture_source(version), kind)
                    validate_manifest(meta)
                    if version == '0.4.0':
                        for filename in ('analyze_adoption.py', 'adoption_graph.py', 'adoption_records.py'):
                            rows = [f for f in meta['files'] if not f['path'].endswith('/' + filename)]
                            with self.assertRaisesRegex(VerificationError, 'required files missing'):
                                validate_manifest(dict(meta, files=rows))
