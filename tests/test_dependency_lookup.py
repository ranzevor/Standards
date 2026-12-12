"""Offline dependency traversal and release binding."""
import json
import subprocess
import sys
import tempfile
import unittest

from tests.test_release_bundle import add_dependencies, bundle_parts, fixture_source, write_directory
from tools.build_release_bundle import canonical, verify_normative
from tools.skill_lookup import LookupInputError, LookupSourceMissing, find
from tools.verify_release_bundle import VerificationError, validate_adopted_bytes, validate_manifest


EDGES = 'registry/technical-dependencies.json'
DECLARATIONS = 'registry/interface-requirements.json'


def qualified(number):
    return f'STD-L0-{number:03d}::ARC-{number:03d}'


class DependencyLookupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = fixture_source()
        # Deliberately non-topological, with a shared provider and a back edge.
        add_dependencies(source, [(3, 4), (1, 2), (2, 4), (1, 3), (4, 1), (5, 6)])
        cls.source = source
        cls.temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.temporary.cleanup)
        records, _, metadata = bundle_parts(source, 'agent-skill')
        cls.skill = write_directory(cls.temporary.name, records, metadata)
        cls.root = cls.skill / 'references'

    def test_direct_and_transitive_edges_preserve_conditions_and_orientation(self):
        direct = find(self.root, dependencies=qualified(1))
        self.assertEqual(direct['total'], 2)
        self.assertEqual([row['to']['id'] for row in direct['results']], [qualified(2), qualified(3)])
        for reverse in (False, True):
            args = {'dependents' if reverse else 'dependencies': qualified(1)}
            traversal = find(self.root, **args, depth='all')
            self.assertEqual(traversal['total'], 5)
            rows = traversal['results']
            self.assertEqual([row['depth'] for row in rows], [1, 2, 2, 3, 3] if reverse else [1, 1, 2, 2, 3])
            self.assertCountEqual([(r['from']['id'], r['to']['id']) for r in rows],
                                  [(qualified(a), qualified(b)) for a, b in [(1, 2), (1, 3), (2, 4), (3, 4), (4, 1)]])
            self.assertEqual(find(self.root, **args, depth=2)['results'], [r for r in rows if r['depth'] <= 2])
            self.assertEqual(find(self.root, **args, depth='all', offset=2, limit=2),
                             {**traversal, 'results': rows[2:4]})
            self.assertEqual(find(self.root, **args, depth=9, offset=5)['results'], [])
            self.assertEqual(find(self.root, **args, depth='1000000000'), traversal)
        edge = find(self.root, dependents=qualified(2))['results'][0]
        self.assertEqual(edge['condition'], '使用接口 1-2 时')
        self.assertEqual(edge['interface'], '接口 1-2')
        self.assertIs(edge['required'], True)
        self.assertEqual(edge['verification_owner'], '使用方与提供方')
        self.assertEqual(edge['from']['id'], qualified(1))
        for endpoint in ('from', 'to'):
            row = edge[endpoint]
            self.assertNotIn('preconditions', row)
            self.assertTrue(row['path'].startswith('references/standards/'))
            self.assertTrue((self.skill / row['path']).is_file())
            self.assertEqual((row['version'], row['line'], row['end_line']), ('0.1.0', 5, 6))
            self.assertEqual(len(row['normative_sha256']), 64)

    def test_document_roots_leaf_and_unrelated_components(self):
        self.assertEqual(find(self.root, dependencies='STD-L0-005', depth='all')['results'][0]['to']['id'],
                         qualified(6))
        self.assertEqual(find(self.root, dependencies=qualified(6))['results'], [])
        self.assertEqual(find(self.root, dependents='STD-L0-005')['total'], 0)

    def test_invalid_queries_fail_instead_of_silently_broadening(self):
        for kwargs in ({'depth': 1}, {'dependencies': 'ARC-001'}, {'dependencies': 'STD-L0-999'},
                       {'dependencies': 'STD-L0-001::ARC-002'}, {'dependents': ''},
                       {'dependencies': qualified(1), 'dependents': qualified(2)},
                       *({'dependencies': qualified(1), key: value} for key, value in (
                           ('query', '测试'), ('document_id', 'STD-L0-001'), ('domain', 'core'),
                           ('clause_id', 'ARC-001'), ('text_query', '条款'), ('text_all', ['正文']),
                           ('task', '完整要求'), ('scope', ['STD-L0-001']),
                           ('depth', 0), ('depth', -1), ('depth', True), ('depth', 'many')))):
            with self.subTest(args=kwargs), self.assertRaises(LookupInputError):
                find(self.root, **kwargs)

    def test_missing_or_drifted_off_page_data_is_not_a_leaf(self):
        path = self.root / EDGES
        raw = path.read_bytes()
        self.addCleanup(path.write_bytes, raw)
        path.unlink()
        with self.assertRaises(LookupSourceMissing):
            find(self.root, dependencies=qualified(6))
        for field, value in [('from_document', 'unknown'), ('from_clause', 'ARC-003'),
                             ('to_clause', 'ARC-002'), ('from_sha256', 'a' * 64),
                             ('to_sha256', 'b' * 64), ('from_path', 'other'), ('to_path', 'other'),
                             ('to_version', '0.1.1'), ('to_anchor', 'wrong'), ('required', 1),
                             ('condition', 'changed'), ('interface', 'other'), ('verification_owner', ' '),
                             ('state', 'draft')]:
            edges = json.loads(raw)
            edges[-1][field] = value
            path.write_bytes(canonical(edges))
            with self.subTest(field=field), self.assertRaises(VerificationError):
                find(self.root, dependencies=qualified(1), limit=1)
        for rows in [None, [], [{}], json.loads(raw)[:-1], json.loads(raw) * 2]:
            path.write_bytes(canonical(rows))
            with self.assertRaises(VerificationError):
                find(self.root, dependencies=qualified(1), offset=99)

    def test_cli_distinguishes_unknown_root_from_missing_registry(self):
        argv = [sys.executable, '-S', '-B', str(self.skill / 'scripts/lookup.py'), '--error-json']
        for value, code in [('ARC-001', 'INVALID_QUERY'), (qualified(1), 'SOURCE_MISSING')]:
            if code == 'SOURCE_MISSING':
                path = self.root / DECLARATIONS
                self.addCleanup(path.write_bytes, path.read_bytes())
                path.unlink()
            p = subprocess.run([*argv, '--dependents', value, '--depth', 'all'], capture_output=True)
            self.assertEqual((p.returncode, p.stdout), (1, b''))
            self.assertEqual(json.loads(p.stderr)['code'], code)

    def test_current_release_requires_consistent_declarations_before_and_after_packaging(self):
        source = fixture_source('0.3.0')
        add_dependencies(source, [(1, 2), (2, 3)])
        declarations = json.loads(source[DECLARATIONS])
        for invalid in [[], [{}], declarations[1:], declarations * 2, [declarations[0]] * 2]:
            with self.assertRaises(VerificationError):
                verify_normative({**source, DECLARATIONS: canonical(invalid)})
        with self.assertRaises(VerificationError):
            verify_normative({**source, EDGES: b'[]', DECLARATIONS: b'[]'})
        # Optional references cannot satisfy a declared necessary interface.
        edges = json.loads(source[EDGES])
        edges[0]['required'] = False
        with self.assertRaises(VerificationError):
            verify_normative({**source, EDGES: canonical(edges)})
        verify_normative({**source, EDGES: canonical(edges), DECLARATIONS: canonical(declarations[1:])})
        for kind, prefix in [('source', 'source/'), ('agent-skill', 'references/')]:
            records, _, metadata = bundle_parts(source, kind)
            validate_manifest(metadata)
            validate_adopted_bytes(metadata, records.__getitem__)
            records[prefix + DECLARATIONS] = canonical(declarations[:-1])
            with self.assertRaises(VerificationError):
                validate_adopted_bytes(metadata, records.__getitem__)
            for name in (EDGES, DECLARATIONS):
                files = [row for row in metadata['files'] if row['path'] != prefix + name]
                with self.assertRaisesRegex(VerificationError, 'required files missing'):
                    validate_manifest({**metadata, 'files': files})


if __name__ == '__main__':
    unittest.main()
