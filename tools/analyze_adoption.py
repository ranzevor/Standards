"""Analyze project selections, conditional dependencies and upgrade impact offline."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tools.adoption_graph import Snapshot, analyze_selection
from tools.adoption_records import RecordError, Selection, read_selection
from tools.skill_lookup import (LookupInputError, _desktop_task_scope, _task_terms, check_scope_clauses,
                                document_result, error_detail, in_task_scope,
                                scope_documents, task_result, task_scope)
from tools.verify_release_bundle import parse_json


# A root marker suggests a technology document, never a business capability.
STACKS = {
    'c-cpp': ('STD-L5-001', ('CMakeLists.txt', 'meson.build')),
    'dotnet': ('STD-L5-002', ('*.csproj', '*.fsproj', '*.vbproj')),
    'godot': ('STD-L5-003', ('project.godot',)),
    'go': ('STD-L5-004', ('go.mod',)),
    'jvm': ('STD-L5-005', ('pom.xml', 'build.gradle', 'build.gradle.kts')),
    'javascript': ('STD-L5-006', ('package.json', 'tsconfig.json')),
    'python': ('STD-L5-007', ('pyproject.toml', 'requirements.txt', 'setup.py', 'Pipfile')),
    'rust': ('STD-L5-008', ('Cargo.toml',)),
    'sql': ('STD-L5-009', ('*.sql',)),
    'shell': ('STD-L5-010', ('*.sh', '*.ps1')),
}
ALIASES = {'c': 'c-cpp', 'c++': 'c-cpp', 'c#': 'dotnet', '.net': 'dotnet', 'gdscript': 'godot',
           'java': 'jvm', 'kotlin': 'jvm', 'typescript': 'javascript', 'js': 'javascript',
           'ts': 'javascript', 'powershell': 'shell', 'bash': 'shell'}


def _directory(path, option):
    path = Path(path)
    if path.is_symlink() or path.is_junction() or not path.is_dir():
        raise LookupInputError(option + ' must be a plain directory')
    return path.resolve()


def _input(path):
    path = Path(path)
    if path.is_symlink() or path.is_junction() or not path.is_file():
        raise RecordError('expected a regular project record')
    try:
        record = parse_json(path.read_bytes())
    except ValueError as error:
        raise RecordError('invalid project record: ' + str(error)) from error
    return read_selection(record)


def _facts(project, stacks):
    signals = {}
    for name in stacks:
        if type(name) is not str:
            raise LookupInputError('expected a technology name')
        stack = ALIASES.get(name.casefold(), name.casefold())
        if stack not in STACKS:
            raise LookupInputError('unsupported --stack, see --help')
        signals.setdefault(stack, set()).add('explicit')
    if project is not None:
        for item in project.iterdir():
            if item.is_symlink() or item.is_junction() or not item.is_file():
                continue
            for stack, (_, patterns) in STACKS.items():
                for pattern in patterns:
                    if item.match(pattern):
                        signals.setdefault(stack, set()).add(pattern)
    return signals


def _suggest(current, selection, signals, tasks, limit, scope=()):
    technology = []
    for stack, reasons in sorted(signals.items()):
        ident = STACKS[stack][0]
        if ident not in current.docs or current.docs[ident]['domain'] != 'L5':
            raise ValueError('technology document not registered: ' + ident)
        technology.append({'stack': stack, 'signals': sorted(reasons),
                           'document': document_result(current.docs[ident]),
                           'selected': ident in selection.pins})

    searches = []
    docs = {k: document_result(doc) for k, doc in current.docs.items()}
    scoped_clauses = [row for row in current.clauses.values() if in_task_scope(scope, row)]
    desktop_scope = _desktop_task_scope(scope, current.docs.values())
    for task in tasks:
        terms = _task_terms(task, desktop_scope=desktop_scope)
        candidates = []
        for row in scoped_clauses:
            hit = task_result(row, docs[row['document_id']], current.catalog.lines(row['path']), terms)
            if hit:
                hit['applicability'] = selection.clauses.get(row['id'], 'not-selected')
                candidates.append(hit)
        candidates.sort(key=lambda c: -c['score'])
        searches.append({'task': task, 'total': len(candidates), 'candidates': candidates[:limit]})
    return {'technologies': technology, 'tasks': searches}


def analyze(root=ROOT, *, project=None, record=None, stacks=(), tasks=(), baseline=None, limit=5, scope=None):
    """Return recommendations and diagnostics without modifying a project or running checks."""
    if type(limit) is not int or not 1 <= limit <= 100:
        raise LookupInputError('limit must be 1..100')
    if type(stacks) not in (list, tuple) or type(tasks) not in (list, tuple):
        raise LookupInputError('expected lists of stacks and tasks')
    if any(type(t) is not str or not t.strip() or len(t) > 256 for t in tasks):
        raise LookupInputError('task must be 1..256 nonblank characters')
    allowed = task_scope(scope, bool(tasks))
    if project is None and record is None and not tasks and not stacks:
        raise LookupInputError('supply --project, --record, --task or --stack')
    if project is not None:
        project = _directory(project, 'project')
        default = project / 'adoption.json'
        if record is None and (default.exists() or default.is_symlink()):
            record = default
    if baseline is not None and record is None:
        raise LookupInputError('baseline comparison requires an adoption record')
    selection = _input(record) if record is not None else Selection()
    signals = _facts(project, stacks)
    current = Snapshot(_directory(root, 'root'))
    if allowed:
        scope_documents(allowed, current.docs)
        check_scope_clauses(allowed, current.clauses)
    prior = Snapshot(_directory(baseline, 'baseline')) if baseline is not None else None
    recommendations = _suggest(current, selection, signals, tasks, limit, allowed)
    suggestions = {c['id'] for search in recommendations['tasks'] for c in search['candidates']}
    details = analyze_selection(current, selection, suggestions, prior)
    return {'schema': 'standards-adoption-analysis/1', 'version': current.catalog.version,
            'record': {'format': selection.format, 'decision': selection.decision,
                       'documents': len(selection.pins), 'clauses': len(selection.clauses)},
            'recommendations': recommendations, **details}


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if callable(getattr(stream, 'reconfigure', None)):
            stream.reconfigure(encoding='utf-8', newline='\n')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT, help='Current Standards data root')
    parser.add_argument('--project', type=Path, help='Read root markers and optional adoption.json')
    parser.add_argument('--record', type=Path, help='Explicit adoption or governance record, overrides adoption.json')
    parser.add_argument('--stack', action='append', default=[], help='Technology (repeatable): ' + ', '.join(STACKS))
    parser.add_argument('--task', action='append', default=[], help='Project need for ranked clause candidates')
    parser.add_argument('--scope', metavar='ID', action='append',
                        help='With --task: restrict task candidates to DOCUMENT or DOCUMENT::CLAUSE (repeatable)')
    parser.add_argument('--limit', type=int, default=5, help='Candidates per task (1..100)')
    parser.add_argument('--baseline', type=Path, help='Previous Standards data root for record comparison')
    parser.add_argument('--strict', action='store_true', help='Exit 1 on gaps or pending review')
    args = parser.parse_args(argv)
    try:
        result = analyze(args.root, project=args.project, record=args.record, stacks=args.stack,
                         tasks=args.task, baseline=args.baseline, limit=args.limit, scope=args.scope)
        if args.strict and result['record']['format'] == 'none':
            raise LookupInputError('--strict requires a project record')
    except (ValueError, OSError, RecursionError) as error:
        if isinstance(error, RecordError):
            detail = {'code': 'INVALID_RECORD', 'message': str(error)}
        else:
            detail = error_detail(error)
        print(json.dumps(detail, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if args.strict and (result['gaps'] or result['review']) else 0


if __name__ == '__main__':
    raise SystemExit(main())
