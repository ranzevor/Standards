"""Read the selection and interface fields of existing Standards project records."""
from __future__ import annotations

from dataclasses import dataclass, field

from tools.verify_release_bundle import checked_path, is_digest, valid_release_version

DECISIONS = ('not-decided', 'adopted', 'rejected', 'withdrawn')
GOVERNANCE_DECISIONS = {'not-decided': 'not-decided', 'adopted': 'approved',
                        'rejected': 'rejected', 'withdrawn': 'withdrawn'}


class RecordError(ValueError):
    """A project record cannot be interpreted unambiguously."""


def _text(value, field_name):
    if type(value) is not str or not value.strip():
        raise RecordError('expected nonempty ' + field_name)
    try:
        value.encode('utf-8')
    except UnicodeEncodeError as error:
        raise RecordError('invalid Unicode in ' + field_name) from error
    return value


def _id(value):
    value = _text(value, 'identifier')
    if '::' in value or any(c.isspace() for c in value):
        raise RecordError('expected separate document and clause identifiers')
    return value


def _rows(obj, name):
    rows = obj.get(name) if type(obj) is dict else None
    if type(rows) is not list or any(type(item) is not dict for item in rows):
        raise RecordError('expected an array of objects in ' + name)
    return rows


def _choice(value, choices, name):
    if _text(value, name) not in choices:
        raise RecordError('unsupported ' + name)
    return value


def endpoint(obj, prefix=''):
    if type(obj) is not dict:
        raise RecordError('expected a dependency endpoint')
    doc, clause = (prefix + '_document', prefix + '_clause') if prefix else ('document_id', 'clause_id')
    return _id(obj.get(doc)) + '::' + _id(obj.get(clause))


def edge_key(edge):
    return (endpoint(edge, 'from'), endpoint(edge, 'to'), _text(edge.get('interface'), 'interface'))


@dataclass
class Selection:
    format: str = 'none'
    decision: str | None = None
    pins: dict = field(default_factory=dict)
    clauses: dict = field(default_factory=dict)
    links: dict = field(default_factory=dict)
    gaps: list = field(default_factory=list)

    def document(self, doc, key='id'):
        ident = _id(doc.get(key))
        if ident in self.pins:
            raise RecordError('duplicate selected document')
        pin = {k: doc[k] for k in ('version', 'sha256', 'path') if k in doc}
        if 'version' in pin and not valid_release_version(pin['version']):
            raise RecordError('invalid pinned document version')
        if 'sha256' in pin and not is_digest(pin['sha256']):
            raise RecordError('invalid pinned document digest')
        if 'path' in pin:
            try:
                checked_path(_text(pin['path'], 'document path'))
            except ValueError as exc:
                raise RecordError('invalid pinned document path') from exc
        if 'selection' in doc:
            pin['selection'] = _choice(doc['selection'], ('adopted', 'trial', 'technical-reference'), 'selection')
        self.pins[ident] = pin
        return ident

    def select(self, document, clause, status, checks=None):
        key = _id(document) + '::' + _id(clause)
        if key in self.clauses:
            raise RecordError('duplicate selected clause')
        status = _choice(status, ('applicable', 'not-applicable', 'undetermined'), 'applicability')
        self.clauses[key] = status
        if document not in self.pins:
            self.gaps.append({'code': 'missing-document-selection', 'id': key})
        if status == 'applicable' and checks is False:
            self.gaps.append({'code': 'missing-check-contract', 'id': key})

    def link(self, key, kind, trigger, condition=None):
        if key in self.links:
            raise RecordError('duplicate dependency binding')
        self.links[key] = {'kind': kind, 'trigger': trigger, 'condition': condition}
        if key[0] == key[1]:
            self.gaps.append({'code': 'self-dependency', 'id': key[0], 'interface': key[2]})
        if key[0] not in self.clauses:
            self.gaps.append({'code': 'missing-consumer', 'id': key[0], 'provider': key[1]})


def _decision(record, result, decision, governance=False):
    """Compare recorded states and attribution without exporting personal details."""
    if type(decision) is not dict:
        raise RecordError('missing adoption decision state')
    if 'example_only' in record and type(record['example_only']) is not bool:
        raise RecordError('expected boolean example_only')
    if governance:
        state = _choice(decision.get('state'), GOVERNANCE_DECISIONS.values(), 'governance decision')
        if state != GOVERNANCE_DECISIONS[result.decision]:
            result.gaps.append({'code': 'decision-conflict', 'field': 'adoption.decision.state',
                                'recorded': state, 'expected': GOVERNANCE_DECISIONS[result.decision]})
    else:
        state = result.decision = _choice(decision.get('status'), DECISIONS, 'adoption decision')
    if record.get('example_only') and (result.decision != 'not-decided' or state != 'not-decided'):
        result.gaps.append({'code': 'decision-conflict', 'field': 'example_only'})
    fields = ('actor', 'at', 'reference' if governance else 'authority_reference')
    if state == 'not-decided':
        if any(k in decision if governance else decision.get(k) is not None for k in fields):
            result.gaps.append({'code': 'decision-conflict', 'field': 'attribution'})
    elif not all(type(decision.get(k)) is str and decision[k].strip() for k in fields):
        result.gaps.append({'code': 'missing-decision-attribution'})


def _governance(record, result):
    adoption = record.get('adoption')
    if type(adoption) is not dict:
        raise RecordError('missing governance adoption')
    result.decision = _choice(adoption.get('state'), DECISIONS, 'adoption state')
    _decision(record, result, adoption.get('decision'), governance=True)
    for doc in _rows(adoption, 'selections'):
        sid = result.document(doc, 'document_id')
        for clause in _rows(doc, 'clauses'):
            checks = any(type(clause.get(field)) is list and
                         any(type(value) is str and value.strip() for value in clause[field])
                         for field in ('acceptance_ids', 'manual_criteria'))
            result.select(sid, clause.get('id'), clause.get('applicability'), checks)
    for item in _rows(adoption, 'dependency_bindings'):
        trigger = _choice(item.get('applicability'), ('applies', 'not-triggered', 'undetermined'), 'trigger')
        result.link(edge_key(item), 'binding', trigger, _text(item.get('condition'), 'condition'))


def _contract(record, result):
    schema = result.format
    if schema == '1':
        result.document({key: record['standard_' + key] for key in ('id', 'version', 'sha256')
                         if 'standard_' + key in record})
    else:
        for doc in _rows(record, 'standards'):
            result.document(doc)
    default_id = next(iter(result.pins)) if len(result.pins) == 1 and schema != '1.0' else None
    for row in _rows(record, 'requirements'):
        status = row.get('applicability')
        if schema == '1.0':
            checks = _rows(row, 'checks')
            defined = bool(checks) and all(type(c.get(k)) is str and c[k].strip()
                                           for c in checks for k in ('command', 'expected'))
        else:
            if status == 'unknown':
                status = 'undetermined'
            defined = all(type(row.get(k)) is str and row[k].strip() for k in ('check', 'expected'))
        result.select(row.get('document_id', default_id), row.get('clause_id'), status, defined)
    if schema == '1.0':
        _decision(record, result, record.get('decision'))
        seen = set()
        for item in _rows(record, 'dependencies'):
            kind = _choice(item.get('kind'), ('required-consumption', 'technical-reference'), 'dependency kind')
            key = (endpoint(item.get('from')), endpoint(item.get('to')), _text(item.get('interface'), 'interface'))
            identity = (key[0], key[1], kind)
            if identity in seen:
                raise RecordError('duplicate dependency in adoption contract')
            seen.add(identity)
            if key in result.links:
                # A reference to the same interface cannot weaken a required consumption.
                result.links[key].update(kind='required-consumption', trigger='applies', also_referenced=True)
                continue
            result.link(key, kind, 'applies' if kind == 'required-consumption' else 'reference')


def read_selection(record):
    """Extract only the data used in analysis. Commands and evidence stay in the input."""
    if type(record) is not dict:
        raise RecordError('expected a project record')
    schema = record.get('schema_version')
    if 'schema_version' not in record and 'documents' in record:
        result = Selection('clause-list')
        for doc in _rows(record, 'documents'):
            sid = result.document(doc)
            if type(doc.get('clauses')) is not list:
                raise RecordError('expected an array of clause IDs')
            for cid in doc['clauses']:
                result.select(sid, cid, 'undetermined')
        return result
    result = Selection(schema)
    if schema == 'standards-governance-project/1':
        _governance(record, result)
    elif schema in ('1', '2', '1.0'):
        _contract(record, result)
    else:
        raise RecordError('unsupported project record format')
    return result
