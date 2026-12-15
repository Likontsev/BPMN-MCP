from pydantic import ValidationError

from bpmn_assistant.core.enums import BPMNElementType
from bpmn_assistant.core.schemas import (
    Association, BPMNEvent, BPMNPool, BPMNTask, DataObject, DataStore, ExclusiveGateway,
    InclusiveGateway, ParallelGateway, TextAnnotation,
    SubProcess, BoundaryEvent, TimerDefinition,
)
from bpmn_assistant.services.element_details import (
    ARTIFACT_TYPES, DATA_TYPES, DETAIL_FIELDS, REFERENCE_TYPES, data_definition_id, data_ids, is_link,
)
from bpmn_assistant.services.bpmn_process_transformer import BpmnProcessTransformer
from bpmn_assistant.services.pools import has_pools


def validate_bpmn(process: list, is_top_level: bool = True) -> None:
    """
    Validate the BPMN process.
    Args:
        process: The BPMN process in JSON format.
        is_top_level: Whether this is the top-level process (not a branch).
    Raises:
        ValueError: If the BPMN process, or any of its elements, is invalid.
    """
    if not isinstance(process, list):
        raise ValueError('Process must be an array.')
    if is_top_level:
        _validate_data_placement(process)
    if has_pools(process):
        if not is_top_level or any(element.get('type') not in {'pool', *ARTIFACT_TYPES} for element in process):
            raise ValueError('Use either top-level pools or a plain process; do not mix them. Annotations may accompany pools.')
        validate_pools(process)
        return
    seen_ids = set()
    start_event_count = 0

    for element in process:
        if element.get('type') == 'boundaryEvent':
            raise ValueError('Place boundary events in the attached activity boundary_events array.')
        if element.get('type') in ARTIFACT_TYPES and not is_top_level:
            raise ValueError('Place annotations and associations at the process level, outside branches.')
        validate_element(element)

        if element["id"] in seen_ids:
            raise ValueError(f"Duplicate element ID found: {element['id']}")
        seen_ids.add(element["id"])

        # Count start events at the top level; a start event inside a branch would get incoming flows
        if element["type"] == BPMNElementType.START_EVENT.value:
            if not is_top_level:
                raise ValueError(f"Start event '{element['id']}' is inside a branch; a scope starts only at its top level.")
            start_event_count += 1

        if element["type"] == BPMNElementType.EXCLUSIVE_GATEWAY.value:
            for branch in element["branches"]:
                validate_bpmn(branch["path"], is_top_level=False)
        if element["type"] == BPMNElementType.INCLUSIVE_GATEWAY.value:
            for branch in element["branches"]:
                validate_bpmn(branch["path"], is_top_level=False)
        if element["type"] == BPMNElementType.PARALLEL_GATEWAY.value:
            for branch in element["branches"]:
                validate_bpmn(branch, is_top_level=False)

    # Check for exactly one start event at the top level
    if is_top_level and start_event_count != 1:
        raise ValueError(f"Process must contain exactly one start event, found {start_event_count}")
    if is_top_level and not _process_has_end_event(process):
        raise ValueError("Process must contain at least one end event")
    if is_top_level:
        _validate_next_targets(process)
        # Ensure the process can be transformed into BPMN XML
        transformer = BpmnProcessTransformer()
        transformer.transform(process)
        validate_details(process)
        from bpmn_assistant.services.activity_support import validate_scope_tree
        validate_scope_tree(process)


def _data_kind(element_type: str) -> str:
    return 'data object' if element_type == 'dataObject' else 'data store'


def _validate_data_placement(items: list, place: str = '') -> None:
    """Data elements sit at the top level of a scope, data links only on activities.

    Runs before the pydantic models of pools, gateways and boundary events, whose errors
    would not name the misplaced element; everything else is left to the later checks.
    """
    def lists(value):
        return value if isinstance(value, list) else []

    for item in lists(items):
        if not isinstance(item, dict):
            continue
        if place and item.get('type') in DATA_TYPES:
            raise ValueError(f"{_data_kind(item['type'])} '{item.get('id')}' must be at the top level of a process, pool or subprocess, "
                             f"not inside {place}.")
        for branch in lists(item.get('branches')):
            path = branch.get('path') if isinstance(branch, dict) else branch
            _validate_data_placement(path, f"a branch of gateway '{item.get('id')}'")
        for boundary in lists(item.get('boundary_events')):
            if not isinstance(boundary, dict):
                continue
            if 'data_inputs' in boundary or 'data_outputs' in boundary:
                raise ValueError(f"data_inputs and data_outputs belong on tasks and subprocesses, not on '{boundary.get('id')}'.")
            _validate_data_placement(boundary.get('path'), f"the path of boundary event '{boundary.get('id')}'")
        if item.get('type') in ('pool', 'subProcess'):
            _validate_data_placement(item.get('process'))


def validate_element(element: dict) -> None:
    """
    Validate the BPMN element.
    Args:
        element: The BPMN element in JSON format.
    Raises:
        ValueError: If the BPMN element is invalid.
    """
    if "id" not in element:
        raise ValueError(f"Element is missing an ID: {element}")
    elif "type" not in element:
        raise ValueError(f"Element is missing a type: {element}")

    supported_elements = [e.value for e in BPMNElementType] + list(ARTIFACT_TYPES) + list(DATA_TYPES)

    if element["type"] not in supported_elements:
        raise ValueError(
            f"Unsupported element type: {element['type']}. Supported types: {supported_elements}"
        )

    if element.get('boundary_events') and element['type'] != 'subProcess' and not element['type'].lower().endswith('task'):
        raise ValueError('Boundary events may only attach to tasks or embedded subprocesses.')
    for boundary in element.get('boundary_events', []):
        BoundaryEvent.model_validate(boundary)
        if boundary['eventDefinition'] == 'errorEventDefinition' and not boundary.get('cancel_activity', True):
            raise ValueError('Error boundary events must interrupt their activity.')
        if boundary['eventDefinition'] == 'timerEventDefinition' and not boundary.get('timer'):
            raise ValueError('Timer boundary events require a timer date, duration, or cycle.')
        _validate_timer(boundary)
        if boundary.get('event_reference') and boundary['eventDefinition'] != 'errorEventDefinition':
            raise ValueError('Only error boundary events support event_reference.')
        validate_bpmn(boundary.get('path', []), is_top_level=False)
    if element['type'] == 'subProcess':
        SubProcess.model_validate(element)
        validate_bpmn(element['process'])
        if any(node.get('eventDefinition') for node in element['process'] if node['type'] == 'startEvent'):
            raise ValueError('Ordinary embedded subprocesses require a none start event.')
    elif element['type'] == 'textAnnotation':
        TextAnnotation.model_validate(element)
    elif element['type'] == 'association':
        Association.model_validate(element)
    elif element['type'] == 'dataObject':
        DataObject.model_validate(element)
    elif element['type'] == 'dataStore':
        DataStore.model_validate(element)
    elif element['type'].endswith('Event'):
        BPMNEvent.model_validate(element)
        _validate_event(element)
    elif element["type"] in [
        BPMNElementType.TASK.value,
        BPMNElementType.USER_TASK.value,
        BPMNElementType.SERVICE_TASK.value,
        BPMNElementType.SEND_TASK.value,
        BPMNElementType.RECEIVE_TASK.value,
        BPMNElementType.BUSINESS_RULE_TASK.value,
        BPMNElementType.MANUAL_TASK.value,
        BPMNElementType.SCRIPT_TASK.value,
    ]:
        _validate_task(element)

    elif element["type"] == BPMNElementType.EXCLUSIVE_GATEWAY.value:
        _validate_exclusive_gateway(element)

    elif element["type"] == BPMNElementType.INCLUSIVE_GATEWAY.value:
        _validate_inclusive_gateway(element)

    elif element["type"] == BPMNElementType.PARALLEL_GATEWAY.value:
        _validate_parallel_gateway(element)

    if element.get('loop') is not None and not element['type'].lower().endswith('task'):
        raise ValueError('Loop and multi-instance markers belong on tasks.')
    if not element['type'].endswith('Event') and any(
        element.get(field) is not None for field in ('eventDefinition', *DETAIL_FIELDS[1:])
    ):
        raise ValueError('Event details belong on events.')
    if (element.get('data_inputs') or element.get('data_outputs')) and element['type'] != 'subProcess' \
            and not element['type'].lower().endswith('task'):
        raise ValueError(f"data_inputs and data_outputs belong on tasks and subprocesses, not on '{element['id']}'.")


def _validate_event(element):
    _validate_timer(element)
    allowed = {
        'startEvent': {'timer', 'message', 'signal', 'conditional'},
        'endEvent': {'message', 'signal', 'error', 'escalation', 'terminate', 'compensate'},
        'intermediateThrowEvent': {'message', 'signal', 'escalation', 'link', 'compensate'},
        'intermediateCatchEvent': {'timer', 'message', 'signal', 'conditional', 'link'},
    }
    definition = element.get('eventDefinition')
    if element['type'] == 'intermediateCatchEvent' and not definition:
        raise ValueError(f"Intermediate catch event '{element['id']}' needs an eventDefinition: BPMN has no catch event without a trigger.")
    if definition == 'timerEventDefinition' and element.get('timer') is None:
        raise ValueError(f"Timer event '{element['id']}' needs 'timer' with an ISO 8601 duration, date or cycle.")
    if definition and definition.removesuffix('EventDefinition') not in allowed[element['type']]:
        raise ValueError(f"Invalid event definition {definition} for {element['type']}.")
    for field, required_definition in (
        ('condition', 'conditionalEventDefinition'), ('link_name', 'linkEventDefinition'),
        ('activity_ref', 'compensateEventDefinition'), ('wait_for_completion', 'compensateEventDefinition'),
    ):
        if element.get(field) is not None and definition != required_definition:
            raise ValueError(f'{field} requires {required_definition}.')
    if definition == 'conditionalEventDefinition' and not (element.get('condition') or '').strip():
        raise ValueError('Conditional events require a condition.')
    if definition == 'linkEventDefinition' and not (element.get('link_name') or '').strip():
        raise ValueError('Link events require a link_name.')
    if element.get('event_reference') and definition not in REFERENCE_TYPES:
        raise ValueError('This event type does not support event_reference.')
    if (element.get('event_reference') or {}).get('code') is not None and definition not in (
        'errorEventDefinition', 'escalationEventDefinition',
    ):
        raise ValueError('Only error and escalation references support a code.')


def _validate_timer(element):
    if element.get('timer') is not None:
        TimerDefinition.model_validate(element['timer'])
        if element.get('eventDefinition') != 'timerEventDefinition':
            raise ValueError('Timer configuration requires a timer event definition.')
        if not element['timer']['value'].strip():
            raise ValueError('Timer expression must not be blank.')


def validate_details(process):
    """Validate artifact references and event links within a single process."""
    transformed = BpmnProcessTransformer().transform(process)
    nodes = {node['id']: node for node in transformed['elements']}
    artifacts = [item for item in process if item['type'] in ARTIFACT_TYPES]
    seen = set(nodes)
    seen.update(flow['id'] for flow in transformed['flows'])
    seen.update(f"{node['eventDefinition']}_{node['id']}" for node in nodes.values() if node.get('eventDefinition'))
    for artifact in artifacts:
        if artifact['id'] in seen:
            raise ValueError(f"Duplicate BPMN ID: {artifact['id']}")
        seen.add(artifact['id'])
    for identifier in event_references(nodes.values()):
        if identifier in seen or identifier in ('definitions_1', 'Process_1', 'Collaboration_1'):
            raise ValueError(f'Duplicate BPMN ID: {identifier}')
    data = {item['id']: item['type'] for item in process if item['type'] in DATA_TYPES}
    validate_associations(artifacts, set(nodes), data)
    for node in nodes.values():
        for field in ('data_inputs', 'data_outputs'):
            for reference in node.get(field) or []:
                if reference in nodes:
                    raise ValueError(f"{field} of '{node['id']}' refers to '{reference}', which is a {nodes[reference]['type']}, "
                                     "not a data object or data store.")
                if reference not in data:
                    raise ValueError(f"{field} of '{node['id']}' refers to '{reference}', which is not a data object or data store "
                                     "at the top level of the same process, pool or subprocess.")
    links = {}
    for node in nodes.values():
        if node.get('activity_ref'):
            target = nodes.get(node['activity_ref'])
            if not target or not target['type'].lower().endswith('task'):
                raise ValueError('Compensation activity_ref must reference a task in the same process.')
        if node.get('eventDefinition') == 'linkEventDefinition':
            links.setdefault(node['link_name'], []).append(node)
    for group in links.values():
        if sum(is_link(node, 'intermediateCatchEvent') for node in group) != 1 or sum(
            is_link(node, 'intermediateThrowEvent') for node in group
        ) != 1:
            raise ValueError('Each link name needs exactly one catch and one throw in the same process (layout requirement).')


def event_references(nodes):
    references = {}
    for node in nodes:
        reference = node.get('event_reference')
        if reference:
            value = (REFERENCE_TYPES[node['eventDefinition']][0], reference)
            if reference['id'] in references and references[reference['id']] != value:
                raise ValueError(f"Conflicting event reference: {reference['id']}")
            references[reference['id']] = value
    return references


def validate_associations(artifacts, node_ids, data=None):
    """data maps data ids of the scope to their type: annotations on them are deferred (tasks/plan.md)."""
    annotations = {item['id'] for item in artifacts if item['type'] == 'textAnnotation'}
    data = data or {}
    for item in artifacts:
        if item['type'] != 'association':
            continue
        endpoints = {item['source_ref'], item['target_ref']}
        annotation = next(iter(endpoints & annotations), None)
        linked = next(iter(endpoints & data.keys()), None)
        if annotation and linked:
            # bpmn-auto-layout 2.0.0-alpha.2 would leave such an association without DI.
            raise ValueError(f"association '{item['id']}' links annotation '{annotation}' to {_data_kind(data[linked])} '{linked}': "
                             "annotations on data objects and data stores are not supported yet.")
        if len(endpoints) != 2 or not endpoints <= (node_ids | annotations) or not endpoints & annotations:
            raise ValueError('Annotation associations must connect existing, distinct nodes/annotations in the same scope.')


def _validate_task(element: dict) -> None:
    if "label" not in element:
        raise ValueError(f"Task element is missing a label: {element}")

    try:
        BPMNTask.model_validate(element)
    except ValidationError:
        raise ValueError(f"Invalid task element: {element}")


def _validate_exclusive_gateway(element: dict) -> None:
    if "label" not in element:
        raise ValueError(f"Exclusive gateway is missing a label: {element}")
    if "branches" not in element or not isinstance(element["branches"], list):
        raise ValueError(
            f"Exclusive gateway is missing or has invalid 'branches': {element}"
        )
    branch_paths = []
    for branch in element["branches"]:
        if "path" not in branch or ("condition" not in branch and not branch.get("is_default")):
            raise ValueError(f"Invalid branch in exclusive gateway (each branch needs 'path' and a 'condition' unless it is the default): {branch}")
        if not isinstance(branch["path"], list):
            raise ValueError(f"Exclusive gateway branch 'path' must be a list: {branch}")
        branch_paths.append(branch["path"])

    _validate_branch_conditions(element, "Exclusive")
    if branch_paths and all(len(path) == 0 for path in branch_paths):
        raise ValueError(
            "Exclusive gateway must have at least one branch with elements; all branch paths are empty."
        )

    try:
        ExclusiveGateway.model_validate(element)
    except ValidationError:
        raise ValueError(f"Invalid exclusive gateway element: {element}")


def _validate_inclusive_gateway(element: dict) -> None:
    if "label" not in element:
        raise ValueError(f"Inclusive gateway is missing a label: {element}")
    if "branches" not in element or not isinstance(element["branches"], list):
        raise ValueError(
            f"Inclusive gateway is missing or has invalid 'branches': {element}"
        )
    for branch in element["branches"]:
        # Default branches don't require a condition, but all branches need a path
        if "path" not in branch:
            raise ValueError(f"Invalid branch in inclusive gateway (missing 'path'): {branch}")
        # Non-default branches must have a condition
        if not branch.get("is_default", False) and "condition" not in branch:
            raise ValueError(f"Invalid branch in inclusive gateway (non-default branch missing 'condition'): {branch}")
    _validate_branch_conditions(element, "Inclusive")

    try:
        InclusiveGateway.model_validate(element)
    except ValidationError:
        raise ValueError(f"Invalid inclusive gateway element: {element}")


def _validate_parallel_gateway(element: dict) -> None:
    if "branches" not in element or not isinstance(element["branches"], list):
        raise ValueError(
            f"Parallel gateway has missing or invalid 'branches': {element}"
        )

    if len(element["branches"]) < 2:
        raise ValueError(f"Parallel gateway '{element.get('id')}' needs at least two branches.")
    try:
        ParallelGateway.model_validate(element)
    except ValidationError:
        raise ValueError(f"Invalid parallel gateway element: {element}")

def _process_has_end_event(process: list[dict]) -> bool:
    """Recursively check whether a process (including branches) contains at least one end event."""
    for element in process:
        if element["type"] == BPMNElementType.END_EVENT.value:
            return True
        if element["type"] in [
            BPMNElementType.EXCLUSIVE_GATEWAY.value,
            BPMNElementType.INCLUSIVE_GATEWAY.value
        ]:
            for branch in element["branches"]:
                if _process_has_end_event(branch["path"]):
                    return True
        if element["type"] == BPMNElementType.PARALLEL_GATEWAY.value:
            for branch in element["branches"]:
                if _process_has_end_event(branch):
                    return True
    return False


def validate_pools(pools: list) -> None:
    """Validate pool contents, lane assignments, and diagram-wide IDs."""
    _validate_data_placement(pools)
    # id -> where a derived id comes from, so a clash with a hidden XML id explains itself
    seen = dict.fromkeys(('definitions_1', 'Collaboration_1'))
    endpoints = {}
    data = {}  # data ids of every pool and subprocess, for annotations beside the pools
    all_nodes = []
    artifacts = [item for item in pools if item.get('type') in ARTIFACT_TYPES]
    pools = [item for item in pools if item.get('type') not in ARTIFACT_TYPES]

    def reserve(identifier, origin=None):
        if not isinstance(identifier, str) or not identifier or identifier in seen:
            origin = origin or (seen.get(identifier) if isinstance(identifier, str) else None)
            raise ValueError(f'Duplicate or invalid BPMN ID: {identifier}' + (f' ({origin})' if origin else ''))
        seen[identifier] = origin

    def reserve_scope(scope, nodes):
        # Data ids and their derived ids are diagram-wide: <id>_store lands in the shared definitions.
        for item in scope:
            if item['type'] in ARTIFACT_TYPES:
                reserve(item['id'])
            elif item['type'] in DATA_TYPES:
                reserve(item['id'])
                reserve(data_definition_id(item), f"derived from {item['type']} '{item['id']}'")
                data[item['id']] = item['type']
        for node in nodes:
            for identifier in data_ids(node):
                reserve(identifier, f"derived from the data links of '{node['id']}'")

    for pool in pools:
        BPMNPool.model_validate(pool)
        reserve(pool['id'])
        endpoints[pool['id']] = (pool['id'], 'pool', None)
        reserve(pool['process_id'])
        lanes = pool.get('lanes', [])
        lane_ids = {lane['id'] for lane in lanes}
        if lanes:
            reserve(f"{pool['process_id']}_lanes")
        for lane in lanes:
            reserve(lane['id'])
        contents = pool['process']
        if has_pools(contents):
            raise ValueError('Pools must be top-level containers, not nested inside another pool.')
        if contents:
            validate_bpmn(contents)
        transformed = BpmnProcessTransformer().transform(contents)
        all_nodes.extend(transformed['elements'])
        reserve_scope(contents, transformed['elements'])
        node_ids = {node['id'] for node in transformed['elements']}
        for node in transformed['elements']:
            reserve(node['id'])
            endpoints[node['id']] = (pool['id'], node['type'], node.get('eventDefinition'))
            lane_id = node.get('lane_id')
            if lane_id is not None and lane_id not in lane_ids:
                raise ValueError(f"Element {node['id']} refers to an unknown lane: {lane_id}")
            if lanes and lane_id is None:
                raise ValueError(f"Assign element {node['id']} to a lane in pool {pool['id']}.")
            if node.get('eventDefinition'):
                reserve(f"{node['eventDefinition']}_{node['id']}")
        for flow in transformed['flows']:
            reserve(flow['id'])
            if flow['sourceRef'] not in node_ids or flow['targetRef'] not in node_ids:
                raise ValueError('Sequence flows must stay within their pool; use message flows between pools.')
        from bpmn_assistant.services.activity_support import scopes
        for nested, graph in list(scopes(contents))[1:]:
            all_nodes.extend(graph['elements'])
            for node in graph['elements']:
                reserve(node['id'])
                endpoints[node['id']] = (pool['id'], node['type'], node.get('eventDefinition'))
                if node.get('lane_id') is not None:
                    raise ValueError('Assign the subprocess to a lane; internal lanes are not supported yet.')
                if node.get('eventDefinition'):
                    reserve(f"{node['eventDefinition']}_{node['id']}")
            for flow in graph['flows']:
                reserve(flow['id'])
            reserve_scope(nested, graph['elements'])

    for identifier in event_references(all_nodes):
        reserve(identifier)
    for artifact in artifacts:
        validate_element(artifact)
        reserve(artifact['id'])
    validate_associations(artifacts, set(endpoints), data)
    for pool in pools:
        for flow in pool.get('message_flows', []):
            reserve(flow['id'])
            source = endpoints.get(flow['source_ref'])
            target = endpoints.get(flow['target_ref'])
            if source is None or target is None:
                raise ValueError('Message flow refers to a missing or unsupported endpoint.')
            if source[0] != pool['id']:
                raise ValueError('Store each message flow in its source pool.')
            if source[0] == target[0]:
                raise ValueError('Message flows must connect different pools, not lanes within a pool.')
            for endpoint, sending in ((source, True), (target, False)):
                kind = endpoint[1]
                if endpoint[2] not in (None, 'messageEventDefinition'):
                    raise ValueError('Message flows cannot connect to non-message event definitions.')
                if kind.endswith('Event') and endpoint[2] != 'messageEventDefinition':
                    raise ValueError(
                        f"Message flow '{flow['id']}' ends on an event without messageEventDefinition; "
                        "BPMN lets message flows reach events only when they are message events."
                    )
                allowed_events = {'endEvent', 'intermediateThrowEvent'} if sending else {'startEvent', 'intermediateCatchEvent'}
                if kind not in ('pool', 'subProcess') and not kind.lower().endswith('task') and kind not in allowed_events:
                    raise ValueError('Message flows must connect pools, tasks, or events with the correct sending/receiving direction.')


def _validate_branch_conditions(element: dict, kind: str) -> None:
    branches = element["branches"]
    if len(branches) < 2:
        raise ValueError(f"{kind} gateway '{element.get('id')}' needs at least two branches.")
    defaults = [b for b in branches if b.get("is_default")]
    if len(defaults) > 1:
        raise ValueError(f"{kind} gateway '{element.get('id')}' has {len(defaults)} default branches; BPMN allows one.")
    for branch in branches:
        if branch.get("is_default"):
            if (branch.get("condition") or "").strip():
                raise ValueError(f"The default branch of gateway '{element.get('id')}' must not have a condition: it is taken when no other condition holds.")
        elif not (branch.get("condition") or "").strip():
            raise ValueError(f"Every non-default branch of gateway '{element.get('id')}' needs a non-empty condition.")


def _validate_next_targets(process: list) -> None:
    """Every 'next' points to an element of the same tree that may have incoming flows."""
    kinds = {}

    def collect(items):
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("id"):
                kinds[item["id"]] = item.get("type")
            for branch in item.get("branches", []):
                collect(branch if isinstance(branch, list) else branch.get("path", []))
            for boundary in item.get("boundary_events", []):
                collect(boundary.get("path", []))

    def check(items):
        for item in items:
            if not isinstance(item, dict):
                continue
            targets = [b.get("next") for b in item.get("branches", []) if isinstance(b, dict)]
            targets += [b.get("next") for b in item.get("boundary_events", [])]
            for target in filter(None, targets):
                if target not in kinds and not target.endswith("-join"):
                    raise ValueError(f"'next' of '{item.get('id')}' points to unknown element '{target}'.")
                if kinds.get(target) == "startEvent":
                    raise ValueError(f"'next' of '{item.get('id')}' points to start event '{target}', which cannot have incoming flows.")
            for branch in item.get("branches", []):
                check(branch if isinstance(branch, list) else branch.get("path", []))
            for boundary in item.get("boundary_events", []):
                check(boundary.get("path", []))

    collect(process)
    check(process)
