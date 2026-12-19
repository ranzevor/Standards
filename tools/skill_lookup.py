"""Look up adopted Standards documents and exact clause spans offline."""
from __future__ import annotations
import argparse
from collections import defaultdict
import json
from pathlib import Path
import re
import sys

if __name__ == '__main__':
    sys.dont_write_bytecode = True

HERE=Path(__file__).resolve().parent
if (HERE/'verify_bundle.py').is_file():
    from verify_bundle import (checked_path,parse_json,read_dependencies,validate_registry_bytes,
                           validate_project_release,validate_clause_registry,_decode_physical_line)
else:
    sys.path.insert(0,str(HERE.parent))
    from tools.verify_release_bundle import (checked_path,parse_json,read_dependencies,validate_registry_bytes,
                                         validate_project_release,validate_clause_registry,_decode_physical_line)
ROOT=HERE.parent/'references' if (HERE.parent/'references').is_dir() else HERE.parent


class LookupInputError(ValueError):
    """An invalid filter or unregistered exact document identity."""


class LookupRootError(LookupInputError):
    """The caller supplied a non-directory or symlinked lookup root."""


class LookupSourceMissing(ValueError):
    """A required released file is missing."""


def task_scope(scope, has_task, *, missing_task_hint=''):
    """Normalize exact task scope IDs before reading the catalogue."""
    if scope is None:
        return frozenset()
    if not has_task:
        raise LookupInputError('--scope requires --task' + missing_task_hint)
    if (type(scope) not in (list, tuple) or not scope
            or any(type(v) is not str or not v.strip() or len(v) > 256 for v in scope)):
        raise LookupInputError('--scope needs a list of document or DOCUMENT::CLAUSE IDs')
    return frozenset(scope)


def scope_documents(scope, document_ids):
    """Read the document portion of each scope ID and resolve exact documents."""
    scoped_docs = {ident.split('::', 1)[0] for ident in scope}
    if not scoped_docs <= set(document_ids):
        raise LookupInputError('unknown document ID in scope')
    return scoped_docs


def _desktop_task_scope(scope, documents):
    return bool(scope) and {ident.partition('::')[0] for ident in scope} <= {
        doc['id'] for doc in documents if doc['domain'] == 'desktop'
    }


def check_scope_clauses(scope, clause_ids):
    """Resolve qualified scope IDs against the available clauses."""
    if {ident for ident in scope if '::' in ident} - set(clause_ids):
        raise LookupInputError('unknown exact clause ID in scope')


def in_task_scope(scope, row):
    return not scope or row['id'] in scope or row['document_id'] in scope


def _casefold_match(text: str, needle: str):
    """Return original character bounds for a Unicode casefolded substring match."""
    folded_parts = []
    starts = []
    ends = []
    for index, char in enumerate(text):
        folded = char.casefold()
        folded_parts.append(folded)
        starts.extend([index] * len(folded))
        ends.extend([index + 1] * len(folded))
    position = ''.join(folded_parts).find(needle)
    if position < 0:
        return None
    return starts[position], ends[position + len(needle) - 1]


def _matched_excerpt(text: str, start: int, end: int, limit: int = 240) -> str:
    """Keep a bounded, match-centred excerpt that always includes the matched text."""
    width = max(limit, end - start)
    if len(text) <= width:
        return text
    left = max(0, min(start - (width - (end - start)) // 2, len(text) - width))
    right = left + width
    return ('…' if left else '') + text[left:right] + ('…' if right < len(text) else '')


# The alternatives are vocabulary, never a mapping from tasks to obligations.
_EXIT_CODES = ('exit code', 'exit status', 'return code', 'returncode',
               '命令行退出码', '命令退出码', '命令返回码', '退出码', '返回码', '退出状态', '退出代码', '退出传播')
_PROCESS_TITLE = re.compile(r'(?<![a-z0-9_])(?:cli|shell|powershell)(?![a-z0-9_])|命令行|子进程', re.I)
_EXIT_HEADING = re.compile(r'退出|(?<![a-z0-9_])exit(?![a-z0-9_])', re.I)
_ALTERNATIVES = (
    ('pr', 'pull request', '合并请求', '变更提案'),
    ('merge', '合并'), ('review', '审查', '评审'), ('release', '发行', '发布'),
    ('release readiness', '发行准备', '发布准备', '准备门禁', '正式发行', '正式发布'),
    ('ci', '持续集成', '质量门禁'), ('rollback', '回滚', '回退'),
    ('backup', '备份'), ('restore', '恢复'), ('database', '数据库'),
    ('test', '测试'), ('deploy', '部署'), ('dependency', '依赖'),
    ('subprocess', 'child process', '子进程'),
    _EXIT_CODES, ('nonzero', 'non-zero', '非零'),
    ('required check', 'required checks', '必要检查', '必需检查'),
    ('not run', 'not-run', '未执行', '未运行'), ('skipped', '跳过'),
)
_ALIASES = {word: group for group in _ALTERNATIVES for word in group}
_PHRASES = sorted((word for word in _ALIASES if ' ' in word), key=len, reverse=True)
_TASK_TOKEN = re.compile(
    r'(?:' + '|'.join(map(re.escape, _PHRASES)) + r')(?![a-z0-9_-])'
    r'|[a-z0-9]+(?:[-_][a-z0-9]+)*|§\d+|[\u3400-\u9fff]+')
_FILLER = re.compile(r'这个|是否|能否|可以|判断|需要|如何|哪些|进行|以及|怎么|对于|我们|的|与|和')
_KEYWORDS = re.compile('(' + '|'.join(sorted(
    [word for word in _ALIASES if not word.isascii()] + ['检查', '条件', '处理', '完整性'],
    key=len, reverse=True)) + ')')
_GENERAL = {'检查', '条件', '处理', '正式', '实际', '真实'}
_DESKTOP_WORKSPACE = re.compile(r'工作(?:区|空间)|桌面')
_MIGRATION_FAILURE = re.compile(r'(迁移|升级)(?:过程(?:中)?|期间|时)?(?:被)?(中断|失败|崩溃)')
_TRANSACTIONAL_CHANGE = re.compile(r'事务|原地(?:迁移|升级)')
_PROGRAM_ROLLBACK = re.compile(
    r'(?:迁移|升级)(?:完成|成功)|(?:程序|应用)(?:回滚|回退)'
    r'|(?:回滚|回退|换回)(?:到|至)?(?:旧(?:版(?:本)?)?)?(?:程序|应用)')
_MIGRATION_RECOVERY_EVIDENCE = re.compile(r'(?:迁移|转换)(?:可能|期间|时)?中断')


def _task_terms(task, *, desktop_scope=False):
    """Keep known phrases together and use adjacent words for unsegmented Chinese."""
    if any(c in task for c in '\0\r\n'):
        raise LookupInputError('task must be a single line')
    terms = {}
    normalized = ' '.join(task.casefold().split())
    for token in _TASK_TOKEN.findall(_FILLER.sub(' ', normalized)):
        if token in ('the', 'a', 'an', 'and', 'or', 'to', 'for', 'is', 'can', 'this'):
            continue
        chinese = '\u3400' <= token[0] <= '\u9fff'
        parts = []
        for part in _KEYWORDS.split(token) if chinese else [token]:
            if chinese and len(part) < 2:
                continue
            parts.append(part)
            if part in _ALIASES:
                # Keep 发行 in 发行准备 and release in release readiness, but never PR in subprocess.
                if chinese:
                    parts.extend(word for word in _ALIASES if word != part and word in part)
                else:
                    parts.extend(word for word in part.split() if word != part and word in _ALIASES)
            elif chinese and len(part) >= 4:
                parts.extend(part[i:i+2] for i in range(0, len(part)-1, 2))
        for term in parts:
            group = _ALIASES.get(term, (term,))
            if group in terms:
                continue
            patterns = []
            for word in group:
                literal = re.escape(word)
                if word.isascii():
                    literal = r'(?<![a-z0-9_])' + literal + r'(?![a-z0-9_])'
                patterns.append(literal)
            terms[group] = (term, re.compile('|'.join(patterns), re.I))
    if not terms:
        raise LookupInputError('task needs a searchable word or at least two Chinese characters')
    failure = _MIGRATION_FAILURE.search(normalized)
    if (desktop_scope and failure and _DESKTOP_WORKSPACE.search(normalized)
            and not _PROGRAM_ROLLBACK.search(normalized)
            and (failure.groups() == ('迁移', '中断') or _TRANSACTIONAL_CHANGE.search(normalized))):
        # Preserve normal terms and add a contextual match, backed by the source line.
        terms[_MIGRATION_RECOVERY_EVIDENCE] = (failure.group(), _MIGRATION_RECOVERY_EVIDENCE)

    specific = [item for item in terms.values() if item[0] not in _GENERAL]
    return specific or list(terms.values())


def _rank_clause(row, doc, lines, terms):
    """Prefer heading and multi-term matches, preserving exact source coordinates."""
    start = row['normative_start_line']
    body = [_decode_physical_line(line) for line in lines[start-1:row['normative_end_line']]]
    matches = []
    score = 0
    for term, pattern in terms:
        migration_recovery = pattern is _MIGRATION_RECOVERY_EVIDENCE
        if migration_recovery and doc['domain'] != 'desktop':
            continue
        hit = None
        count = 0
        for number, text in enumerate(body, start):
            match = pattern.search(text)
            if match is None or (migration_recovery and '事务' not in text):
                continue
            count += 1
            heading = number in (start, row['line'])
            if hit is None or heading:
                hit = (heading, number, match)
        # CLI headings can discuss exit semantics without the word "code".
        # A bare 退出 in a product lifecycle or account clause is not an exit code.
        if hit is None and term in _EXIT_CODES and _PROCESS_TITLE.search(doc['title']):
            for number in (row['line'], start):
                match = _EXIT_HEADING.search(body[number - start])
                if match:
                    hit, count = (True, number, match), 1
                    break
        if hit is None:
            continue
        heading, number, match = hit
        weight = 2 + min(count, 3) + 9 * heading + 4 * bool(pattern.search(doc['title']))
        if migration_recovery:
            # Three corroborating signals on one line (migration, interruption
            # and transaction) outweigh an isolated generic rollback heading.
            weight += 3 * 9
        score += weight
        matches.append((weight, number, match, term))
    if not matches:
        return None
    matches.sort(key=lambda item: -item[0])
    _, number, best, _ = matches[0]
    return {'score': score, 'matched_line': number,
            'matched_excerpt': _matched_excerpt(best.string, *best.span()),
            'task_matches': [{'term': term, 'matched_text': match.group(), 'matched_line': number}
                             for _, number, match, term in matches]}


def _clause_result(doc, row):
    return {**doc, **{key: row[key] for key in (
        'clause_id', 'line', 'end_line', 'section_sha256',
        'normative_start_line', 'normative_end_line', 'normative_sha256')}}


def _preconditions(fields):
    """Match explicit contract labels, including compound labels such as 触发/前置."""
    labels = {'适用', '适用条件', '适用触发', '前置', '前提', '触发'}
    return {key: value for key, value in fields.items()
            if labels.intersection(re.split(r'[/、与和]', key))}


def _qualified_result(doc, row, lines):
    result = {**_clause_result(doc, row), 'id': row['id'], 'clause_title': row['title']}
    conditions = _preconditions(row['fields'])
    if conditions:
        result['preconditions'] = conditions
    if row['normative_start_line'] < row['line']:
        result['section_heading'] = _decode_physical_line(lines[row['normative_start_line'] - 1])
    return result


class Catalog:
    """One verified set of document bytes shared by offline readers."""
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.version = validate_project_release(parse_json(self.read('project.json')))
        self.documents = parse_json(self.read('registry/standards.json'))
        self._bytes = {}
        self._lines = {}

        def normative(path):
            self._bytes[path] = self.read(path)
            return self._bytes[path]

        validate_registry_bytes(self.documents, normative)

    def read(self, path):
        target = self.root
        for part in checked_path(path).parts:
            target = target / part
            if target.is_symlink() or target.is_junction():
                raise ValueError('symlink in lookup path: ' + path)
        if not target.is_file():
            raise LookupSourceMissing('lookup source missing: ' + path)
        return target.read_bytes()

    def lines(self, path):
        if path not in self._lines:
            self._lines[path] = self._bytes[path].splitlines(keepends=True)
        return self._lines[path]

    def clauses(self, selected=None):
        rows = parse_json(self.read('registry/requirements.json'))
        return validate_clause_registry(rows, self.documents, self._bytes.__getitem__, selected)

    def dependencies(self, clauses):
        return read_dependencies(self.read, self.documents, clauses)


def document_result(doc, prefix=''):
    return {'document_id': doc['id'], 'number': doc['id'].rsplit('-', 1)[1],
            'title': doc['title'], 'version': doc['version'], 'status': doc['status'],
            'path': prefix + doc['path'], 'sha256': doc['sha256'], 'domain': doc['domain']}


def task_result(row, doc, lines, terms):
    ranked = _rank_clause(row, doc, lines, terms)
    if ranked:
        return {**_qualified_result(doc, row, lines), **ranked}
    return None


def _depth(value):
    if value is None:
        return 1
    if value == 'all':
        return None
    if type(value) is str and value.isascii() and value.isdecimal():
        try:
            value = int(value)
        except ValueError as error:
            raise LookupInputError('depth is too large for integer conversion') from error
    if type(value) is not int or value < 1:
        raise LookupInputError('depth must be a positive integer or all')
    return value


def _dependency_results(origin, reverse, depth, edges, clauses, documents, lines_for):
    """Expand each clause once, keeping every registered edge in its original direction."""
    index = {row['id']: row for row in clauses}
    if origin in documents:
        frontier = {row['id'] for row in clauses if row['document_id'] == origin}
    elif origin in index:
        frontier = {origin}
    else:
        raise LookupInputError('expected a registered document ID or DOCUMENT::CLAUSE: ' + origin)

    def endpoint(ident):
        row = index[ident]
        return _qualified_result(documents[row['document_id']], row, lines_for(row['path']))

    adjacent = defaultdict(list)
    for order, edge in enumerate(edges):
        source = edge['from_document'] + '::' + edge['from_clause']
        target = edge['to_document'] + '::' + edge['to_clause']
        adjacent[target if reverse else source].append((order, source, target, edge))

    visited = set(frontier)
    distance = 0
    while frontier and (depth is None or distance < depth):
        distance += 1
        layer = sorted(item for ident in frontier for item in adjacent.get(ident, ()))
        frontier = set()
        for _, source, target, edge in layer:
            yield {'depth': distance, 'from': endpoint(source), 'to': endpoint(target),
                   **{key: edge[key] for key in ('interface', 'condition', 'required',
                                                'verification_owner', 'state', 'family',
                                                'to_anchor', 'semantic_basis')}}
            other = source if reverse else target
            if other not in visited:
                visited.add(other)
                frontier.add(other)


def find(root: Path,query=None,document_id=None,clause_id=None,domain=None,limit=20,text_query=None,*,
         offset=0,text_all=None,task=None,scope=None,dependencies=None,dependents=None,depth=None):
    root=Path(root)
    if root.is_symlink() or root.is_junction() or not root.is_dir():raise LookupRootError('lookup root is not a plain directory')
    root=root.resolve()
    if type(limit) is not int or not 1<=limit<=100:raise LookupInputError('limit must be 1..100')
    if type(offset) is not int or offset<0:raise LookupInputError('offset must be a nonnegative integer')
    for label,value in (('query',query),('document-id',document_id),('clause-id',clause_id),('domain',domain),
                        ('dependencies',dependencies),('dependents',dependents),('task',task)):
        if value is not None and (type(value) is not str or not value.strip() or len(value)>256):
            raise LookupInputError(label+' must be 1..256 nonblank characters')
    graph = dependencies is not None or dependents is not None
    if graph:
        filters = (query, document_id, clause_id, domain, text_query, task, scope)
        if (dependencies and dependents) or any(f is not None for f in filters) or text_all:
            raise LookupInputError('use one dependency direction without other search filters')
        depth = _depth(depth)
    elif depth is not None:
        raise LookupInputError('depth requires dependencies or dependents')
    allowed = task_scope(scope, bool(task), missing_task_hint=
                         '. Use --document-id and --clause-id for an exact lookup')
    catalog = Catalog(root)
    release_version, docs = catalog.version, catalog.documents
    task_terms = _task_terms(task, desktop_scope=_desktop_task_scope(allowed, docs)) if task else None
    if document_id is not None and document_id not in {doc['id'] for doc in docs}:
        raise LookupInputError('unknown exact document ID: '+str(document_id)+'; search the document registry with --query before selecting a document ID')
    if text_all is None:
        text_all=()
    if type(text_all) not in (list,tuple):raise LookupInputError('text-all must be a list of literal terms')
    terms=([text_query] if text_query is not None else [])+list(text_all)
    if len(terms)>8:raise LookupInputError('at most eight text-query terms are supported')
    text_needles=[]
    seen_terms=set()
    for term in terms:
        if type(term) is not str or not term.strip() or len(term)>256 or any(chr(c) in term for c in (0,10,13)):
            raise LookupInputError('text-query must be 1..256 nonblank characters')
        folded=term.casefold()
        if folded not in seen_terms:
            text_needles.append((term,folded))
            seen_terms.add(folded)
    needle=query.casefold() if query else None
    prefix='references/' if root.name=='references' else ''
    matching=[]
    for doc in docs:
        ident=doc['id']
        if document_id and ident!=document_id:continue
        if domain and doc['domain'].casefold()!=domain.casefold():continue
        if needle and not any(needle in str(doc[key]).casefold() for key in ('id','title','path','domain')):continue
        matching.append(document_result(doc, prefix))
    if clause_id or text_needles or graph or task:
        selected={doc['document_id']:doc for doc in matching}
        if allowed:
            scoped_docs = scope_documents(allowed, (doc['id'] for doc in docs))
            selected = {key: doc for key, doc in selected.items() if key in scoped_docs}
        # Check every indexed clause for the selected documents before filtering.
        clauses=catalog.clauses(set(selected))
        if allowed:
            check_scope_clauses(allowed, (row['id'] for row in clauses))
        if graph:
            edges = catalog.dependencies(clauses)
            rows = list(_dependency_results(dependencies or dependents, dependents is not None,
                                            depth, edges, clauses, selected, catalog.lines))
            return {'version': release_version, 'total': len(rows), 'results': rows[offset:offset+limit]}
        results=[]
        for row in clauses:
            if clause_id and row['clause_id'].casefold()!=clause_id.casefold():continue
            doc=selected.get(row['document_id'])
            if doc is None:continue
            if not in_task_scope(allowed, row):continue
            lines=catalog.lines(row['path'])
            normative_start,normative_end=row['normative_start_line'],row['normative_end_line']
            if task:
                result = task_result(row, doc, lines, task_terms)
                if not result:continue
            else:
                result=_clause_result(doc, row)
            if text_needles:
                term_matches=[]
                for term,text_needle in text_needles:
                    matched=None
                    for line_offset,raw_line in enumerate(lines[normative_start-1:normative_end]):
                        line_text=_decode_physical_line(raw_line)
                        bounds=_casefold_match(line_text,text_needle)
                        if bounds is not None:
                            matched=(normative_start+line_offset,line_text,bounds)
                            break
                    if matched is None:break
                    line_number,line_text,(match_start,match_end)=matched
                    term_matches.append({'text_query':term,'matched_line':line_number,
                                         'matched_excerpt':_matched_excerpt(line_text,match_start,match_end)})
                if len(term_matches)!=len(text_needles):continue
                result['matched_line']=term_matches[0]['matched_line']
                result['matched_excerpt']=term_matches[0]['matched_excerpt']
                if len(term_matches)>1:result['term_matches']=term_matches
            results.append(result)
        if task:
            results.sort(key=lambda result: -result['score'])
        matching=results
    return {'version':release_version,'total':len(matching),'results':matching[offset:offset+limit]}

def error_detail(exc):
    if isinstance(exc,LookupRootError):
        code,action='INVALID_QUERY','Set --root to an existing plain directory.'
    elif isinstance(exc,LookupInputError):
        code,action='INVALID_QUERY','Correct the query or exact identifier.'
    elif isinstance(exc,LookupSourceMissing):
        code,action='SOURCE_MISSING','Restore the missing file from the verified release.'
    elif isinstance(exc,OSError):
        code,action='IO_ERROR','Check filesystem access and retry the lookup.'
    else:
        code,action='INTEGRITY_ERROR','Restore the verified release before citing clauses.'
    return {'code':code,'message':str(exc),'next_action':action}


def main(argv=None):
    # JSON redirected to a file or pipe is always UTF-8, including Windows
    # hosts with a legacy console code page. Imported find() has no I/O effects.
    for stream in (sys.stdout,sys.stderr):
        if callable(getattr(stream,'reconfigure',None)):
            stream.reconfigure(encoding='utf-8',newline='\n')
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,default=ROOT)
    parser.add_argument('--query',help='Case-insensitive document metadata search (ID, title, path, domain)');parser.add_argument('--document-id',help='Exact registered document ID')
    parser.add_argument('--clause-id',help='Exact clause ID within selected documents; zero matches do not prove inapplicability');parser.add_argument('--domain')
    parser.add_argument('--text-query',action='append',help='Literal text in a verified clause; repeat for AND matching inside one clause (up to 8)')
    parser.add_argument('--task',help='Rank verified clause candidates by task terms and aliases')
    parser.add_argument('--scope',metavar='ID',action='append',help='Requires --task. Limit candidates to DOCUMENT or DOCUMENT::CLAUSE (repeatable)')
    parser.add_argument('--dependencies',metavar='ID',help='Interfaces required by DOCUMENT or DOCUMENT::CLAUSE')
    parser.add_argument('--dependents',metavar='ID',help='Consumers of DOCUMENT or DOCUMENT::CLAUSE')
    parser.add_argument('--depth',help='Dependency hops (default 1), or all for the reachable graph')
    parser.add_argument('--limit',type=int,default=20)
    parser.add_argument('--offset',type=int,default=0,help='Skip this many filtered results')
    parser.add_argument('--error-json',action='store_true',help='Write categorized runtime lookup failures as JSON to stderr')
    args=parser.parse_args(argv)
    try:
        if not 1<=args.limit<=100:
            if not args.error_json:parser.error('limit must be 1..100')
            raise LookupInputError('limit must be 1..100')
        if args.offset<0:
            if not args.error_json:parser.error('offset must be a nonnegative integer')
            raise LookupInputError('offset must be a nonnegative integer')
        terms=args.text_query or []
        result=find(args.root,args.query,args.document_id,args.clause_id,args.domain,args.limit,
                    terms[0] if terms else None,offset=args.offset,text_all=terms[1:],
                    task=args.task,scope=args.scope,dependencies=args.dependencies,
                    dependents=args.dependents,depth=args.depth)
    except (ValueError,OSError,KeyError,TypeError) as exc:
        if args.error_json:
            print(json.dumps(error_detail(exc),ensure_ascii=False),file=sys.stderr)
        else:
            print('lookup failed: '+str(exc),file=sys.stderr)
        return 1
    print(json.dumps(result,ensure_ascii=False,indent=2));return 0

if __name__=='__main__':raise SystemExit(main())
