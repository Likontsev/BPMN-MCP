"""Scope-aware helpers for embedded activities and their exception handlers."""

from bpmn_assistant.services.bpmn_process_transformer import BpmnProcessTransformer
from bpmn_assistant.services.element_details import ARTIFACT_TYPES, DATA_TYPES, data_definition_id, data_ids, is_link


def has_activities(process):
    for item in process:
        if item.get('type') == 'subProcess' or item.get('boundary_events'):
            return True
        if item.get('type') == 'pool' and has_activities(item['process']):
            return True
        for branch in item.get('branches', []):
            if has_activities(branch if isinstance(branch, list) else branch['path']):
                return True
    return False


def scopes(process):
    """Yield each BPMN scope without flattening subprocess interiors into parents."""
    transformed = BpmnProcessTransformer().transform(process)
    yield process, transformed
    for node in transformed['elements']:
        if node['type'] == 'subProcess':
            yield from scopes(node['process'])


def validate_scope_tree(process):
    # Run for every process, not only ones with subprocesses or boundary events:
    # duplicate ids, flow-id collisions and misplaced start events exist everywhere.
    # id -> where a derived id comes from, so a clash with a hidden XML id explains itself
    seen = dict.fromkeys(('definitions_1', 'Process_1', 'Collaboration_1'))
    all_nodes = []

    def reserve(identifier, origin=None):
        if not identifier or identifier in seen:
            origin = origin or seen.get(identifier)
            raise ValueError(f'Duplicate or invalid BPMN ID: {identifier}' + (f' ({origin})' if origin else ''))
        seen[identifier] = origin

    for scope, graph in scopes(process):
        all_nodes.extend(graph['elements'])
        nodes = {node['id']: node for node in graph['elements']}
        for node in graph['elements']:
            reserve(node['id'])
            if node.get('eventDefinition'):
                reserve(f"{node['eventDefinition']}_{node['id']}")
            for identifier in data_ids(node):
                reserve(identifier, f"derived from the data links of '{node['id']}'")
        for item in scope:
            if item['type'] in ARTIFACT_TYPES:
                reserve(item['id'])
            elif item['type'] in DATA_TYPES:
                reserve(item['id'])
                reserve(data_definition_id(item), f"derived from {item['type']} '{item['id']}'")
        if sum(node['type'] == 'startEvent' for node in nodes.values()) != 1:
            raise ValueError('Each scope requires exactly one start; boundary paths cannot contain start events.')
        for flow in graph['flows']:
            reserve(flow['id'])
            if flow['sourceRef'] not in nodes or flow['targetRef'] not in nodes:
                raise ValueError('Sequence flows must stay inside their process or subprocess scope.')
            if nodes[flow['sourceRef']]['type'] == 'endEvent' or nodes[flow['targetRef']]['type'] == 'startEvent':
                raise ValueError('End events cannot have outgoing flows and start events cannot have incoming flows.')
        for node in nodes.values():
            if node['type'] != 'boundaryEvent':
                continue
            host = nodes.get(node['attached_to'])
            if not host or (host['type'] != 'subProcess' and not host['type'].lower().endswith('task')):
                raise ValueError('Boundary event must attach to an activity in the same scope.')
            if node['incoming'] or len(node['outgoing']) != 1:
                raise ValueError('Boundary events require no incoming and exactly one outgoing sequence flow.')
            if node.get('lane_id') != host.get('lane_id'):
                raise ValueError('Boundary events must use the same lane as their host activity.')
            # Every reachable handler exit must terminate or reconnect. Stop at
            # already visited nodes to allow explicit retry loops.
            pending = [node['id']]
            visited = set()
            while pending:
                current = nodes[pending.pop()]
                if current['id'] in visited:
                    continue
                visited.add(current['id'])
                if not current['outgoing'] and current['type'] != 'endEvent' and not is_link(current, 'intermediateThrowEvent'):
                    raise ValueError('Boundary paths must end in an end event or reconnect using next.')
                pending.extend(flow['targetRef'] for flow in graph['flows'] if flow['sourceRef'] == current['id'])
    from bpmn_assistant.services.validate_bpmn import event_references
    if set(event_references(all_nodes)) & seen.keys():
        raise ValueError('Event reference IDs must not collide with diagram element IDs.')
