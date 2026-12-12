"""Exercise verified Source/Skill archives in independent Unicode working paths.

Uses Python's standard library, records real subprocess results, and never
installs a personal Skill or publishes artifacts. Run once on each target OS.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools.verify_release_bundle import (
    digest_of_file, requires_analysis, requires_dependencies, verify_directory, verify_zip,
)


class ConsumerCheckError(ValueError):
    pass


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    Path(path).write_bytes((json.dumps(value, ensure_ascii=False, indent=2,
                                    sort_keys=True) + '\n').encode('utf-8'))


def require(condition, message):
    if not condition:
        raise ConsumerCheckError(message)


def check_project_commands(command, label, root, cwd):
    """Exercise the public project checks against the examples in this package."""
    records = command(label + '-adoption', root / 'checks/project_adoption.py', [], cwd)
    expected = {'synthetic-' + name for name in (
        'ai-tool', 'commerce-ledger', 'edge-command', 'native-host', 'offline-cli', 'web-service-data')}
    require(isinstance(records, list) and len(records) == len(expected)
            and all(isinstance(row, dict) and isinstance(row.get('record'), str)
                    and type(row.get('selected_requirements')) is int and row['selected_requirements'] > 0
                    and row.get('result') == 'record-consistency-only'
                    and row.get('authority_established') is False for row in records)
            and {row.get('record') for row in records} == expected,
            label + ' adoption results do not match the six synthetic examples')

    result = command(label + '-governance', root / 'checks/project_governance.py',
                     ['--project', str(root / 'examples/project-governance/project-record.json')], cwd)
    domain = result.get('domain') if isinstance(result, dict) else None
    project = result.get('project') if isinstance(result, dict) else None
    require(isinstance(domain, dict) and domain.get('mapping_consistency') == 'pass'
            and domain.get('documents') == 20 and domain.get('clause_units_bound') == 135,
            label + ' governance mapping is incomplete')
    require(isinstance(project, dict) and project.get('record_consistency') == 'pass'
            and project.get('check_aggregate') == 'not-run'
            and project.get('actual_project_implementation_acceptance') == 'not-run'
            and project.get('authority_authenticated') is False
            and project.get('independent_review_authenticated') is False,
            label + ' governance example has an inconsistent decision or result')


def check_task_commands(command, label, script, base, cwd, version, edges):
    """Follow an actual release task to its providers, then back to its consumers."""
    release = 'STD-PG-015::PGV-02'
    quality = 'STD-PG-011::PGQ-04'
    expected = next(edge for edge in edges if edge['from_document'] + '::' + edge['from_clause'] == release
                    and edge['to_document'] + '::' + edge['to_clause'] == quality)

    def lookup(name, args):
        result = command(label + '-' + name, script, args, cwd, stdio_encoding='ascii')
        require(result['version'] == version and result['total'] >= len(result['results']) > 0,
                label + ' unexpected result for ' + name)
        return result['results']

    hits = lookup('task', ['--task', 'GitHub PR merge and release readiness', '--scope', 'STD-PG-009',
                           '--scope', 'STD-PG-015', '--limit', '5'])
    require({release, 'STD-PG-009::PGC-05'} <= {hit['id'] for hit in hits}
            and all(hit['document_id'] in ('STD-PG-009', 'STD-PG-015') for hit in hits),
            label + ' missing or out-of-scope task candidates')
    for hit in hits:
        lines = (base / hit['path']).read_bytes().splitlines()
        require(hit['task_matches'] and all(
            hit['normative_start_line'] <= m['matched_line'] <= hit['normative_end_line']
            and m['matched_text'] in lines[m['matched_line'] - 1].decode('utf-8')
            for m in hit['task_matches']), label + ' task terms do not identify source lines')

    forward = lookup('dependencies', ['--dependencies', release])
    reverse = lookup('dependents', ['--dependents', quality, '--depth', '2'])
    require(any(row['depth'] == 2 and row['from']['id'] == 'STD-PG-017::PGM-03'
                and row['to']['id'] == release for row in reverse),
            label + ' missing second-level consumer')
    for rows in (forward, reverse):
        matches = [row for row in rows if row['from']['id'] == release and row['to']['id'] == quality]
        require(len(matches) == 1 and matches[0]['depth'] == 1
                and all(matches[0][key] == expected[key] for key in
                        ('interface', 'condition', 'required', 'verification_owner')),
                label + ' dependency orientation or interface mismatch')
        for side in ('from', 'to'):
            endpoint = matches[0][side]
            require(digest_of_file(base / endpoint['path']) == endpoint['sha256'] == expected[side + '_sha256'],
                    label + ' dependency path or reference mismatch')
            require('输入与前置' in endpoint.get('preconditions', {}),
                    label + ' missing clause preconditions on dependency endpoint')


def check_analysis(command, label, root, cwd, version):
    project = root / 'examples/adoption-contracts/commerce-ledger.json'
    result = command(label + '-analysis', root / 'tools/analyze_adoption.py',
                     ['--record', str(project), '--stack', 'python',
                      '--task', 'GitHub PR 合并条件与发行准备', '--limit', '2'],
                     cwd, stdio_encoding='ascii')
    require(result['schema'] == 'standards-adoption-analysis/1' and result['version'] == version
            and result['record']['decision'] == 'not-decided' and result['gaps'] == [],
            label + ' project identity or adoption decision mismatch')
    suggestions = result['recommendations']
    require(suggestions['technologies'][0]['document']['document_id'] == 'STD-L5-007'
            and len(suggestions['tasks'][0]['candidates']) == 2
            and suggestions['tasks'][0]['candidates'][0]['id'] == 'STD-PG-015::PGV-02',
            label + ' missing technology or task candidate')
    edges = result['dependencies']
    require(sum(e['origin'] == 'project' and e['trigger'] == 'applies' for e in edges) == 3
            and any(e['depth'] == 2 and e['from'] == 'STD-L4-BACKEND-003::BE-018'
                    and e['to'] == 'STD-L4-DATABASE-004::§04'
                    and e['trigger'] == 'undetermined' for e in edges),
            label + ' project or transitive dependency mismatch')
    return result


def run(source_archive, skill_archive, evidence_dir):
    source_archive = Path(source_archive).resolve()
    skill_archive = Path(skill_archive).resolve()
    evidence_dir = Path(evidence_dir).resolve()
    project_root = Path(__file__).resolve().parents[1]
    require(not evidence_dir.is_relative_to(project_root),
            'consumer evidence must be outside the reviewed source tree')
    require(not evidence_dir.exists(), 'consumer evidence directory already exists')
    evidence_dir.mkdir(parents=True)
    record = {
        'schema': 'standards-offline-consumer-check/1', 'status': 'running',
        'started_at': timestamp(), 'commands': [], 'archives': {},
        'environment': {
            'system': platform.system(), 'platform': platform.platform(),
            'machine': platform.machine(), 'python': sys.version,
            'executable': sys.executable, 'filesystem_encoding': sys.getfilesystemencoding(),
        },
        'scope': 'this native OS, exact supplied archives, independent Source/Skill consumers',
        'other_platforms': 'not-run',
        'network_scope': 'no consumer network operation requested; no OS network-isolation claim',
    }
    report = evidence_dir / 'execution.json'
    write_json(report, record)

    def command(ident, script, arguments, cwd, *, stdio_encoding='utf-8'):
        argv = [sys.executable, '-S', '-X', 'utf8', '-B', str(script), *arguments]
        environment = dict(os.environ)
        environment.pop('PYTHONPATH', None)
        environment.pop('PYTHONHOME', None)
        environment.update(PYTHONDONTWRITEBYTECODE='1', PYTHONUTF8='1',
                           PYTHONIOENCODING=stdio_encoding, PYTHONNOUSERSITE='1')
        row = {'id': ident, 'argv': argv, 'cwd': str(cwd),
               'stdio_environment': stdio_encoding, 'started_at': timestamp()}
        record['commands'].append(row)
        stdout_path = evidence_dir / (ident + '.stdout')
        stderr_path = evidence_dir / (ident + '.stderr')
        try:
            with stdout_path.open('wb') as stdout, stderr_path.open('wb') as stderr:
                result = subprocess.run(argv, cwd=cwd, env=environment,
                                        stdout=stdout, stderr=stderr, timeout=180)
            row['exit_code'] = result.returncode
        except (OSError, subprocess.TimeoutExpired) as error:
            row.update(exit_code=None, error=str(error))
            raise ConsumerCheckError('consumer process did not complete: ' + ident) from error
        finally:
            row['finished_at'] = timestamp()
            for label, path in (('stdout', stdout_path), ('stderr', stderr_path)):
                if path.is_file():
                    raw = path.read_bytes()
                    row[label] = {'path': path.name, 'bytes': len(raw),
                                  'sha256': hashlib.sha256(raw).hexdigest()}
            write_json(report, record)
        require(result.returncode == 0, 'consumer command failed: ' + ident + '; see ' + str(stderr_path))
        try:
            return json.loads(stdout_path.read_bytes().decode('utf-8'))
        except (UnicodeError, ValueError) as error:
            raise ConsumerCheckError('consumer did not emit UTF-8 JSON: ' + ident) from error

    try:
        require(sys.version_info >= (3, 12), 'Python 3.12 or later is required')
        for label, archive, kind in (
                ('source', source_archive, 'source'),
                ('agent-skill', skill_archive, 'agent-skill')):
            verified = verify_zip(archive)
            require(verified['kind'] == kind, 'wrong archive kind for ' + label)
            record['archives'][label] = {'path': str(archive), **verified}
        source_identity = record['archives']['source']
        skill_identity = record['archives']['agent-skill']
        for field in ('version', 'current_snapshot_sha256', 'source_tree_sha256'):
            require(source_identity[field] == skill_identity[field],
                    'Source/Skill inputs differ: ' + field)
        record['version'] = source_identity['version']

        # Extraction follows full manifest/path verification, into a new tree.
        # Spaces and non-ASCII characters exercise actual argv/path handling.
        consumers = evidence_dir / '独立 离线消费者'
        extracted = {}
        for label, archive in (('source', source_archive), ('agent-skill', skill_archive)):
            destination = consumers / label
            destination.mkdir(parents=True)
            with zipfile.ZipFile(archive) as bundle:
                bundle.extractall(destination)
            extracted[label] = destination / record['archives'][label]['root']
            materialized = verify_directory(extracted[label])
            for field in ('kind', 'version', 'current_snapshot_sha256',
                          'source_tree_sha256', 'manifest_sha256'):
                require(materialized[field] == record['archives'][label][field],
                        'archive identity changed during extraction: ' + label)
            require(digest_of_file(archive) == record['archives'][label]['sha256'],
                    'archive bytes changed during extraction: ' + label)
        source_bundle = extracted['source']
        source = source_bundle / 'source'
        skill = extracted['agent-skill']
        require(not (source / '.git').exists(), 'Source consumer must not depend on a Git checkout')
        foreign_cwd = consumers / '无关 工作目录'
        foreign_cwd.mkdir()

        command('source-verify', source_bundle / 'verify.py', [], foreign_cwd)
        command('skill-verify', skill / 'scripts/verify_bundle.py', [], foreign_cwd)
        for ident, relative in (
                ('source-registry', 'checks/generate_registry.py'),
                ('source-index', 'checks/generate_index.py')):
            command(ident, source / relative, ['--check'], foreign_cwd)
        command('source-contracts', source / 'checks/validate_all.py', [], foreign_cwd)
        check_project_commands(command, 'source', source, foreign_cwd)
        check_project_commands(command, 'skill', skill / 'references', foreign_cwd)
        if requires_analysis(record['version']):
            analysis = check_analysis(command, 'source', source, foreign_cwd, record['version'])
            require(analysis == check_analysis(command, 'skill', skill / 'references',
                                               foreign_cwd, record['version']),
                    'Source and Skill project analyses differ')

        documents = json.loads((source / 'registry/standards.json').read_bytes())
        clauses = json.loads((source / 'registry/requirements.json').read_bytes())
        document = documents[0]
        clause = next(row for row in clauses if row['document_id'] == document['id'])
        arguments = ['--document-id', document['id'], '--clause-id', clause['clause_id']]
        for ident, script, base in (
                ('source-lookup', source / 'tools/skill_lookup.py', source),
                ('skill-lookup', skill / 'scripts/lookup.py', skill)):
            # Deliberately hostile redirected-output encoding. CLI output must
            # remain valid UTF-8 JSON and preserve the Chinese title/path.
            result = command(ident, script, arguments, foreign_cwd, stdio_encoding='ascii')
            require(result['version'] == record['version'] and result['total'] == 1,
                    'lookup returned the wrong release or result count')
            row = result['results'][0]
            require(row['document_id'] == document['id'] and row['title'] == document['title'] and
                    row['clause_id'] == clause['clause_id'] and
                    row['section_sha256'] == clause['section_sha256'],
                    'lookup output differs from the indexed document/clause')
            path = base / row['path']
            require(path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == document['sha256'],
                    'lookup path does not identify the expected consumer file')
            if requires_dependencies(record['version']):
                edges = json.loads((source / 'registry/technical-dependencies.json').read_bytes())
                check_task_commands(command, ident.removesuffix('-lookup'), script, base, foreign_cwd,
                                    record['version'], edges)

        # Exercise substantive text in the middle and at the end of a real clause.
        clause_lines = (source / clause['path']).read_bytes().splitlines(keepends=True)
        body_lines = []
        for raw_line in clause_lines[clause['line']:clause['end_line']]:
            line = raw_line.decode('utf-8').rstrip('\r\n').strip(' \t')
            if line and not line.lstrip().startswith('#'):
                body_lines.append(line)
        require(len(body_lines) >= 2, 'reference clause needs distinct middle and end body lines')
        selected_lines = (('middle', body_lines[len(body_lines) // 2]),
                          ('end', body_lines[-1]))
        queries = []
        for label, line in selected_lines:
            phrase = line[-min(80, len(line)):]
            require(bool(phrase.strip()), 'reference body query is empty: ' + label)
            queries.append((label, phrase))
        for ident, script in (
                ('source', source / 'tools/skill_lookup.py'),
                ('skill', skill / 'scripts/lookup.py')):
            for label, phrase in queries:
                result = command(ident + '-text-' + label, script,
                                 ['--document-id', document['id'],
                                  '--clause-id', clause['clause_id'],
                                  '--text-query', phrase],
                                 foreign_cwd, stdio_encoding='ascii')
                require(result['total'] == 1, 'text lookup did not resolve the ' + label + ' body query')
                match = result['results'][0]
                require(match['section_sha256'] == clause['section_sha256'] and
                        clause['line'] <= match['matched_line'] <= clause['end_line'] and
                        phrase.casefold() in match['matched_excerpt'].casefold(),
                        'text lookup result is not bound to the matched source text and lines')

        # Read-only consumers must not leave unlisted bytecode/cache files or
        # alter any packaged bytes while running from the foreign directory.
        record['post_run_integrity'] = {
            label: verify_directory(root) for label, root in extracted.items()}
        record['status'] = 'pass'
    except Exception as error:
        record.update(status='fail', error={'type': type(error).__name__, 'detail': str(error)})
        raise
    finally:
        record['finished_at'] = timestamp()
        write_json(report, record)
    return record


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-archive', type=Path, required=True)
    parser.add_argument('--skill-archive', type=Path, required=True)
    parser.add_argument('--evidence-dir', type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = run(args.source_archive, args.skill_archive, args.evidence_dir)
    except (ValueError, OSError, KeyError, StopIteration, zipfile.BadZipFile) as error:
        print(json.dumps({'status': 'fail', 'error': str(error)}, ensure_ascii=True), file=sys.stderr)
        return 1
    print(json.dumps({'status': result['status'], 'version': result['version'],
                      'system': result['environment']['system'],
                      'commands': len(result['commands']),
                      'report': str(args.evidence_dir.resolve() / 'execution.json')},
                     ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
