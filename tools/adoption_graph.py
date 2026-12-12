"""Project-specific dependency resolution and comparison of verified catalogs."""
from __future__ import annotations

from collections import defaultdict, deque

from tools.adoption_records import edge_key
from tools.skill_lookup import Catalog, _preconditions


class Snapshot:
    def __init__(self, root):
        self.catalog = Catalog(root)
        clauses = self.catalog.clauses()
        self.docs = {row['id']: row for row in self.catalog.documents}
        self.clauses = {row['id']: row for row in clauses}
        self.edges = {edge_key(e): e for e in self.catalog.dependencies(clauses)}

    def clause(self, key):
        row = self.clauses.get(key)
        if row is None:
            return None
        data = {k: row[k] for k in ('title', 'line', 'end_line', 'normative_start_line',
                                    'normative_end_line', 'normative_sha256')}
        conditions = _preconditions(row['fields'])
        if conditions:
            data['preconditions'] = conditions
        return data


def _identity(doc):
    return None if doc is None else {k: doc[k] for k in ('version', 'path', 'sha256')}


def _link(key):
    return dict(zip(('from', 'to', 'interface'), key))


def _adjacency(keys):
    out = defaultdict(list)
    for key in sorted(keys):
        out[key[0]].append(key)
    return out


def _trigger(key, edge, selection):
    """Interpret explicit project decisions without assuming conditional edges apply."""
    state = selection.clauses.get(key[0])
    link = selection.links.get(key)
    if state == 'not-applicable':
        return 'not-triggered'
    if link and link['kind'] == 'required-consumption':
        return 'applies' if state == 'applicable' else 'undetermined'
    if not edge or not edge['required']:
        return 'reference'
    if state != 'applicable':
        return 'undetermined'
    if edge['family'] == 'normative-definition-consumption':
        return 'applies'
    if link and link['kind'] == 'binding' and link['condition'] == edge['condition']:
        return link['trigger']
    return 'undetermined'


def _cycle(adjacency):
    """Return a witness for a required cycle without recursing on project input."""
    visited = set()
    for start in sorted(adjacency):
        if start in visited:
            continue
        active = {}
        stack = [(start, iter(adjacency[start]))]
        while stack:
            node, neighbors = stack[-1]
            active[node] = len(stack) - 1
            other = next(neighbors, None)
            if other is None:
                active.pop(node)
                visited.add(node)
                stack.pop()
            elif other in active:
                return [entry[0] for entry in stack[active[other]:]] + [other]
            elif other not in visited:
                stack.append((other, iter(adjacency.get(other, ()))))
    return None


def _interfaces(snapshot, selection, suggestions, gaps, pending):
    adjacency = _adjacency(snapshot.edges.keys() | selection.links.keys())
    required = defaultdict(list)
    visited = set(selection.clauses) | set(suggestions)
    reached = set(visited)
    queue = deque((key, 0) for key in sorted(visited))
    rows = []
    while queue:
        source, depth = queue.popleft()
        for key in adjacency.get(source, ()):
            target = key[1]
            edge = snapshot.edges.get(key)
            binding = selection.links.get(key)
            trigger = _trigger(key, edge, selection)
            state = selection.clauses.get(source)
            if (state and selection.format == 'standards-governance-project/1'
                    and edge and edge['required'] and not binding):
                gaps.append({'code': 'missing-required-binding', **_link(key)})
            if binding and binding['kind'] == 'binding':
                if not edge or not edge['required']:
                    gaps.append({'code': 'unknown-binding', **_link(key)})
                elif binding['condition'] != edge['condition']:
                    gaps.append({'code': 'condition-drift', **_link(key),
                                 'recorded_condition': binding['condition']})
                if ((state == 'not-applicable' and binding['trigger'] != 'not-triggered')
                        or (state == 'undetermined' and binding['trigger'] != 'undetermined')
                        or (trigger == 'applies' and binding['trigger'] != 'applies')):
                    gaps.append({'code': 'conflicting-trigger', **_link(key)})
            elif binding and trigger != 'applies' and target not in selection.clauses:
                gaps.append({'code': 'missing-dependency-endpoint', **_link(key)})
            declared_required = binding is not None and binding['kind'] == 'required-consumption'
            # The adoption contract forbids cycles among declared necessary edges
            # even when a consumer is currently inactive.
            if trigger == 'applies' or declared_required:
                required[source].append(target)
            if trigger == 'applies':
                provider = selection.clauses.get(target)
                if provider != 'applicable':
                    gaps.append({'code': 'provider-not-applicable' if provider else 'missing-provider',
                                 **_link(key), 'provider_state': provider})
                if (selection.format != 'standards-governance-project/1' and edge
                        and edge['family'] == 'normative-definition-consumption'
                        and (not binding or binding['trigger'] != 'applies')):
                    gaps.append({'code': 'missing-required-binding', **_link(key)})
            elif trigger == 'undetermined' and state:
                pending.append({'code': 'review-condition', **_link(key)})
            rows.append({**_link(key), 'depth': depth + 1, 'trigger': trigger,
                         'origin': 'registry' if edge else 'project',
                         'declared_kind': binding['kind'] if binding else None,
                         'also_referenced': bool(binding and binding.get('also_referenced')),
                         'required': (edge is not None and edge['required']) or declared_required,
                         'condition': edge['condition'] if edge else None,
                         'verification_owner': edge['verification_owner'] if edge else None})
            reached.add(target)
            if trigger in ('applies', 'undetermined') and target not in visited:
                visited.add(target)
                queue.append((target, depth + 1))
    witness = _cycle(required)
    if witness:
        gaps.append({'code': 'required-cycle', 'path': witness})
    return rows, reached


def _pins(selection, current, prior, reached, gaps, pending):
    documents = []
    selected_docs = {key.split('::')[0] for key in selection.clauses}
    for sid in sorted(selection.pins.keys() | {key.split('::')[0] for key in reached}):
        pinned = selection.pins.get(sid)
        now = _identity(current.docs.get(sid))
        item = {'id': sid, 'pinned': pinned, 'current': now}
        if pinned is not None:
            if pinned.get('selection') == 'adopted' and selection.decision != 'adopted':
                gaps.append({'code': 'decision-conflict', 'id': sid})
            if selection.format in ('1.0', 'standards-governance-project/1') and 'selection' not in pinned:
                gaps.append({'code': 'missing-selection-type', 'id': sid})
            missing = [key for key in ('version', 'sha256', 'path') if key not in pinned]
            if missing:
                pending.append({'code': 'incomplete-pin', 'id': sid, 'fields': missing})
            if not now:
                gaps.append({'code': 'unknown-document', 'id': sid})
            else:
                changed = [k for k in now if k in pinned and now[k] != pinned[k]]
                if changed:
                    gaps.append({'code': 'document-drift', 'id': sid, 'fields': changed})
            if sid not in selected_docs:
                pending.append({'code': 'no-clause-selection', 'id': sid})
            if prior:
                before = _identity(prior.docs.get(sid))
                item['baseline'] = before
                if not before or any(k in pinned and before[k] != pinned[k] for k in before):
                    gaps.append({'code': 'baseline-mismatch', 'id': sid})
        documents.append(item)
    return documents


def _change(before, after):
    if before is None:
        return 'added'
    return 'removed' if after is None else 'modified'


def _contract(edge):
    return {field: edge[field] for field in (
        'condition', 'required', 'verification_owner', 'family', 'semantic_basis')} if edge else None


def _impact(selection, prior, current):
    """Compare relevant bodies and interfaces, including removed dependency paths."""
    reverse = defaultdict(set)
    relevant = set()
    reachable = set(selection.clauses)
    keys = prior.edges.keys() | current.edges.keys() | selection.links.keys()
    adjacency = _adjacency(keys)
    queue = deque(sorted(reachable))
    while queue:
        source = queue.popleft()
        for key in adjacency.get(source, ()):
            if not any(_trigger(key, snap.edges.get(key), selection) in ('applies', 'undetermined')
                       for snap in (prior, current)):
                continue
            relevant.add(key)
            target = key[1]
            reverse[target].add(source)
            if target not in reachable:
                reachable.add(target)
                queue.append(target)

    documents, bodies, interfaces, changed = [], [], [], set()
    for sid in sorted(selection.pins.keys() | {k.split('::')[0] for k in reachable}):
        old = _identity(prior.docs.get(sid))
        new = _identity(current.docs.get(sid))
        if old != new:
            documents.append({'id': sid, 'change': _change(old, new), 'before': old, 'after': new})
    for key in sorted(prior.clauses.keys() | current.clauses.keys()):
        if key not in reachable and key.split('::')[0] not in selection.pins:
            continue
        old = prior.clauses.get(key, {}).get('normative_sha256')
        new = current.clauses.get(key, {}).get('normative_sha256')
        if old != new:
            bodies.append({'id': key, 'change': _change(old, new), 'before': old, 'after': new})
            changed.add(key)
    for key in sorted(keys):
        if key[0] not in reachable:
            continue
        old, new = _contract(prior.edges.get(key)), _contract(current.edges.get(key))
        if old != new:
            interfaces.append({**_link(key), 'change': _change(old, new), 'before': old, 'after': new})
            if key in relevant:
                changed.add(key[0])

    # One shortest witness per selected consumer, with stable tie breaking.
    paths = {key: [key] for key in sorted(changed)}
    queue = deque(paths)
    while queue:
        target = queue.popleft()
        for source in sorted(reverse[target]):
            if source not in paths:
                paths[source] = [source] + paths[target]
                queue.append(source)
    return {'baseline_version': prior.catalog.version, 'document_changes': documents, 'clause_changes': bodies,
            'interface_changes': interfaces,
            'affected': [{'id': k, 'path': paths[k]} for k in sorted(paths.keys() & selection.clauses.keys())]}


def analyze_selection(current, selection, suggestions, prior=None):
    gaps, pending = list(selection.gaps), []
    if selection.format != 'none' and not selection.pins:
        gaps.append({'code': 'empty-selection'})
    for key, state in sorted(selection.clauses.items()):
        if key not in current.clauses:
            gaps.append({'code': 'unknown-clause', 'id': key})
        if state == 'undetermined':
            pending.append({'code': 'review-applicability', 'id': key})
    links, reached = _interfaces(current, selection, suggestions, gaps, pending)
    documents = _pins(selection, current, prior, reached, gaps, pending)
    impact = _impact(selection, prior, current) if prior else None
    if impact:
        pending.extend({'code': 'review-impact', 'id': item['id']} for item in impact['affected'])
    clauses = [{'id': k, 'applicability': selection.clauses.get(k, 'not-selected'),
                'current': current.clause(k)} for k in sorted(reached)]
    return {'documents': documents, 'clauses': clauses, 'dependencies': links,
            'gaps': gaps, 'review': pending,
            'impact': impact}
