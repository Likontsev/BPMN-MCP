"""XML details for events, task repetition, text annotations, data objects, and data stores."""

import xml.etree.ElementTree as ET


ARTIFACT_TYPES = {'textAnnotation', 'association'}
# Data elements live at the top level of their scope, like annotations, but are not
# allowed beside pools or in the collaboration.
DATA_TYPES = {'dataObject', 'dataStore'}
REFERENCE_TYPES = {
    'signalEventDefinition': ('signal', 'signalRef', None),
    'errorEventDefinition': ('error', 'errorRef', 'errorCode'),
    'escalationEventDefinition': ('escalation', 'escalationRef', 'escalationCode'),
    'messageEventDefinition': ('message', 'messageRef', None),
}
DETAIL_FIELDS = ('loop', 'event_reference', 'condition', 'link_name',
                 'activity_ref', 'wait_for_completion', 'timer')


def is_link(node, kind):
    return node.get('eventDefinition') == 'linkEventDefinition' and node['type'] == kind


def write_event_details(definition, node, root):
    if node.get('timer'):
        timer = node['timer']
        tag = {'duration': 'timeDuration', 'date': 'timeDate', 'cycle': 'timeCycle'}[timer['type']]
        ET.SubElement(definition, tag).text = timer['value']
    reference = node.get('event_reference')
    if reference:
        kind, attribute, code = REFERENCE_TYPES[node['eventDefinition']]
        definition.set(attribute, reference['id'])
        if not any(child.get('id') == reference['id'] for child in root):
            attributes = {'id': reference['id']}
            if reference.get('name') is not None:
                attributes['name'] = reference['name']
            if code and reference.get('code') is not None:
                attributes[code] = reference['code']
            ET.SubElement(root, kind, attributes)
    if node.get('condition') is not None:
        ET.SubElement(definition, 'condition').text = node['condition']
    if node.get('link_name') is not None:
        definition.set('name', node['link_name'])
    if node.get('activity_ref') is not None:
        definition.set('activityRef', node['activity_ref'])
    if node.get('wait_for_completion') is not None:
        definition.set('waitForCompletion', str(node['wait_for_completion']).lower())


def write_loop(element, loop):
    if loop['type'] == 'standard':
        child = ET.SubElement(element, 'standardLoopCharacteristics')
        if loop.get('test_before') is not None:
            child.set('testBefore', str(loop['test_before']).lower())
        if loop.get('maximum') is not None:
            child.set('loopMaximum', str(loop['maximum']))
        if loop.get('condition') is not None:
            ET.SubElement(child, 'loopCondition').text = loop['condition']
    else:
        child = ET.SubElement(element, 'multiInstanceLoopCharacteristics', {
            'isSequential': str(loop['type'] == 'sequential').lower(),
        })
        for field, tag in (('cardinality', 'loopCardinality'),
                           ('completion_condition', 'completionCondition')):
            if loop.get(field) is not None:
                ET.SubElement(child, tag).text = loop[field]


def write_artifacts(process_element, process):
    for item in process:
        if item['type'] == 'textAnnotation':
            annotation = ET.SubElement(process_element, 'textAnnotation', {'id': item['id']})
            ET.SubElement(annotation, 'text').text = item['text']
        elif item['type'] == 'association':
            ET.SubElement(process_element, 'association', {
                'id': item['id'], 'sourceRef': item['source_ref'],
                'targetRef': item['target_ref'], 'associationDirection': item.get('direction', 'None'),
            })


def write_data_associations(element, node):
    """Data links of an activity: a placeholder property as the input target, then inputs, then outputs."""
    inputs, outputs = node.get('data_inputs') or [], node.get('data_outputs') or []
    if inputs:
        target = f"{node['id']}_data_target"
        ET.SubElement(element, 'property', {'id': target, 'name': '__targetRef_placeholder'})
        for source in inputs:
            association = ET.SubElement(element, 'dataInputAssociation', {'id': f"{node['id']}_in_{source}"})
            ET.SubElement(association, 'sourceRef').text = source
            ET.SubElement(association, 'targetRef').text = target
    for target in outputs:
        association = ET.SubElement(element, 'dataOutputAssociation', {'id': f"{node['id']}_out_{target}"})
        ET.SubElement(association, 'targetRef').text = target


def data_definition_id(item):
    """Id of the hidden element behind a data reference: <id>_object or <id>_store."""
    return f"{item['id']}_{'object' if item['type'] == 'dataObject' else 'store'}"


def write_data_objects(process_element, process, root):
    """Data references of a scope; a data object sits beside its reference, a data store goes to definitions."""
    for item in process:
        if item['type'] == 'dataObject':
            ET.SubElement(process_element, 'dataObjectReference', {
                'id': item['id'], 'name': item['label'], 'dataObjectRef': data_definition_id(item),
            })
            ET.SubElement(process_element, 'dataObject', {'id': data_definition_id(item)})
        elif item['type'] == 'dataStore':
            ET.SubElement(process_element, 'dataStoreReference', {
                'id': item['id'], 'name': item['label'], 'dataStoreRef': data_definition_id(item),
            })
            ET.SubElement(root, 'dataStore', {'id': data_definition_id(item), 'name': item['label']})


def data_ids(node):
    """Derived XML ids of an activity's data links, reserved like event definition ids."""
    inputs, outputs = node.get('data_inputs') or [], node.get('data_outputs') or []
    return ([f"{node['id']}_data_target"] if inputs else []) + [f"{node['id']}_in_{i}" for i in inputs] + [
        f"{node['id']}_out_{o}" for o in outputs]


DATA_REFERENCES = {'dataObjectReference': ('dataObject', 'dataObjectRef'),
                   'dataStoreReference': ('dataStore', 'dataStoreRef')}
# XML that the data of a scope and the data links of an activity bring into a process or subprocess
DATA_XML_TAGS = {'dataObjectReference', 'dataObject', 'dataStoreReference'}
DATA_LINK_TAGS = {'property', 'dataInputAssociation', 'dataOutputAssociation'}


def read_data_objects(scope, root):
    """Data references of a scope in file order; the label is the reference's name, else its definition's."""
    data = []
    for child in scope:
        kind = child.tag.split('}')[-1]
        if kind not in DATA_REFERENCES:
            continue
        item_type, attribute = DATA_REFERENCES[kind]
        label = child.get('name')
        if not label:
            definition = next((element for element in root.iter() if element.get('id') == child.get(attribute)
                               and element.tag.split('}')[-1] == item_type), None)
            label = definition.get('name') if definition is not None else None
        data.append({'type': item_type, 'id': child.get('id'), 'label': label or ''})
    return data


def read_data_links(element, node, scope_data):
    """data_inputs / data_outputs of an activity, in file order, limited to data of its own scope."""
    links = {'data_inputs': [], 'data_outputs': []}
    for child in element:
        kind = child.tag.split('}')[-1]
        field, end = {'dataInputAssociation': ('data_inputs', 'sourceRef'),
                      'dataOutputAssociation': ('data_outputs', 'targetRef')}.get(kind, (None, None))
        if field is None:
            continue
        for reference in child.findall(f'{{*}}{end}'):
            identifier = (reference.text or '').strip()
            if identifier in scope_data and identifier not in links[field]:
                links[field].append(identifier)
    for field, identifiers in links.items():
        if identifiers:
            node[field] = identifiers


def read_artifacts(process):
    artifacts = []
    for child in process:
        kind = child.tag.split('}')[-1]
        if kind == 'textAnnotation':
            text = child.find('{*}text')
            artifacts.append({'type': kind, 'id': child.get('id'),
                              'text': text.text or '' if text is not None else ''})
        elif kind == 'association':
            artifacts.append({'type': kind, 'id': child.get('id'),
                              'source_ref': child.get('sourceRef'), 'target_ref': child.get('targetRef'),
                              'direction': child.get('associationDirection', 'None')})
    return artifacts


def read_details(element, node, root):
    definitions = [child for child in element if child.tag.endswith('EventDefinition')]
    if len(definitions) > 1:
        raise ValueError('Multiple event definitions on one event are not supported.')
    if definitions:
        definition = definitions[0]
        kind = definition.tag.split('}')[-1]
        node['eventDefinition'] = kind
        timers = [child for child in definition if child.tag.split('}')[-1] in
                  ('timeDuration', 'timeDate', 'timeCycle')]
        if len(timers) > 1:
            raise ValueError('A timer must have exactly one date, duration, or cycle.')
        if timers:
            timer = timers[0]
            node['timer'] = {'type': {'timeDuration': 'duration', 'timeDate': 'date',
                                    'timeCycle': 'cycle'}[timer.tag.split('}')[-1]],
                             'value': timer.text or ''}
        if kind in REFERENCE_TYPES:
            reference_kind, attribute, code = REFERENCE_TYPES[kind]
            reference_id = definition.get(attribute)
            if reference_id:
                referenced = next((child for child in root if child.get('id') == reference_id
                                   and child.tag.split('}')[-1] == reference_kind), None)
                if referenced is None:
                    raise ValueError(f'Missing event reference: {reference_id}')
                reference = {'id': reference_id}
                if referenced.get('name') is not None:
                    reference['name'] = referenced.get('name')
                if code and referenced.get(code) is not None:
                    reference['code'] = referenced.get(code)
                node['event_reference'] = reference
        if kind == 'conditionalEventDefinition':
            condition = definition.find('{*}condition')
            node['condition'] = condition.text if condition is not None else None
        if kind == 'linkEventDefinition':
            node['link_name'] = definition.get('name')
        if kind == 'compensateEventDefinition':
            if definition.get('activityRef') is not None:
                node['activity_ref'] = definition.get('activityRef')
            if definition.get('waitForCompletion') is not None:
                node['wait_for_completion'] = definition.get('waitForCompletion') in ('true', '1')
    for child in element:
        kind = child.tag.split('}')[-1]
        if kind not in ('standardLoopCharacteristics', 'multiInstanceLoopCharacteristics'):
            continue
        if 'loop' in node:
            raise ValueError('A task can have only one loop marker.')
        if kind == 'standardLoopCharacteristics':
            loop = {'type': 'standard'}
            if child.get('testBefore') is not None:
                loop['test_before'] = child.get('testBefore') in ('true', '1')
            if child.get('loopMaximum') is not None:
                loop['maximum'] = int(child.get('loopMaximum'))
            fields = {'loopCondition': 'condition'}
        else:
            loop = {'type': 'sequential' if child.get('isSequential') in ('true', '1') else 'parallel'}
            fields = {'loopCardinality': 'cardinality', 'completionCondition': 'completion_condition'}
        for expression in child:
            tag = expression.tag.split('}')[-1]
            if tag not in fields:
                raise ValueError(f'Unsupported loop configuration: {tag}')
            loop[fields[tag]] = expression.text or ''
        node['loop'] = loop
