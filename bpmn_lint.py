"""Structural checks of generated BPMN 2.0 XML.

The generator turns structured JSON into a flat graph; mistakes there (a branch that skips
its join, a gateway with one way out, a node nobody reaches) produce XML that bpmn-js still
draws but that is wrong as BPMN. lint() reads the final XML and reports such problems as
plain strings, so bpmn_render can return them as warnings and tests can assert on them.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict, deque

BPMN = "http://www.omg.org/spec/BPMN/20100524/MODEL"
DI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"

GATEWAYS = {"exclusiveGateway", "inclusiveGateway", "parallelGateway", "eventBasedGateway", "complexGateway"}
ACTIVITIES = {"task", "userTask", "serviceTask", "sendTask", "receiveTask", "businessRuleTask",
              "manualTask", "scriptTask", "callActivity", "subProcess", "transaction"}
EVENTS = {"startEvent", "endEvent", "intermediateThrowEvent", "intermediateCatchEvent", "boundaryEvent"}
FLOW_NODES = GATEWAYS | ACTIVITIES | EVENTS
DATA = {"dataObjectReference", "dataStoreReference"}
DATA_LINKS = {"dataInputAssociation", "dataOutputAssociation"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _has_def(node: ET.Element, name: str) -> bool:
    return any(_local(c.tag) == name for c in node)


def _has_cond(flow: ET.Element) -> bool:
    return any(_local(c.tag) == "conditionExpression" for c in flow)


def _scope_check(scope: ET.Element, scope_name: str, out: list[str]) -> None:
    """Check one flow-element container: a process or a subprocess (not recursing into children)."""
    nodes = {n.get("id"): n for n in scope if _local(n.tag) in FLOW_NODES}
    flows = [f for f in scope if _local(f.tag) == "sequenceFlow"]
    inc: dict[str, list[ET.Element]] = defaultdict(list)
    outg: dict[str, list[ET.Element]] = defaultdict(list)

    for f in flows:
        src, tgt = f.get("sourceRef"), f.get("targetRef")
        for end, label in ((src, "source"), (tgt, "target")):
            if end not in nodes:
                out.append(f"{scope_name}: flow {f.get('id')} {label} {end} is not a node of this scope")
        if src == tgt:
            out.append(f"{scope_name}: flow {f.get('id')} loops on {src}")
        outg[src].append(f)
        inc[tgt].append(f)

    seen_pairs: dict[tuple, str] = {}
    for f in flows:
        key = (f.get("sourceRef"), f.get("targetRef"))
        # two branches of a split may lead to the same element under different conditions;
        # two unconditioned flows between the same pair say nothing new and are an error
        # (one of them may be the unnamed default flow)
        if key in seen_pairs and f.get("name") == seen_pairs[key][1]:
            out.append(f"{scope_name}: two flows {seen_pairs[key][0]} and {f.get('id')} join the same pair {key}")
        seen_pairs[key] = (f.get("id"), f.get("name"))

    for nid, n in nodes.items():
        kind = _local(n.tag)
        n_in, n_out = len(inc[nid]), len(outg[nid])
        is_link_catch = kind == "intermediateCatchEvent" and _has_def(n, "linkEventDefinition")
        is_link_throw = kind == "intermediateThrowEvent" and _has_def(n, "linkEventDefinition")
        is_compensation = n.get("isForCompensation") == "true"

        if kind == "startEvent" and n_in:
            out.append(f"{scope_name}: start event {nid} has incoming flows")
        if kind == "endEvent" and n_out:
            out.append(f"{scope_name}: end event {nid} has outgoing flows")
        if kind == "boundaryEvent" and n_in:
            out.append(f"{scope_name}: boundary event {nid} has incoming flows")
        if kind not in {"startEvent", "boundaryEvent"} and not is_link_catch and not is_compensation and n_in == 0:
            out.append(f"{scope_name}: {kind} {nid} has no incoming flow")
        if kind != "endEvent" and not is_link_throw and not is_compensation and n_out == 0:
            out.append(f"{scope_name}: {kind} {nid} has no outgoing flow (dead end)")
        if is_link_catch and n_in:
            out.append(f"{scope_name}: link catch {nid} has incoming flows")
        if is_link_throw and n_out:
            out.append(f"{scope_name}: link throw {nid} has outgoing flows")

        if kind not in GATEWAYS and not is_compensation:
            # arrows merge and branch only in gateways (no uncontrolled flow)
            if n_in > 1:
                out.append(f"{scope_name}: {kind} {nid} has {n_in} incoming flows; merge them in a gateway")
            if n_out > 1:
                out.append(f"{scope_name}: {kind} {nid} has {n_out} outgoing flows; split them in a gateway")

        if kind in GATEWAYS:
            if n_in >= 2 and n_out >= 2:
                out.append(f"{scope_name}: gateway {nid} both merges ({n_in} in) and splits ({n_out} out)")
            elif n_in <= 1 and n_out <= 1:
                out.append(f"{scope_name}: gateway {nid} neither splits nor merges ({n_in} in, {n_out} out)")
            default = n.get("default")
            if default and default not in {f.get("id") for f in outg[nid]}:
                out.append(f"{scope_name}: gateway {nid} default {default} is not one of its outgoing flows")
            if kind in {"exclusiveGateway", "inclusiveGateway"} and n_out >= 2:
                for f in outg[nid]:
                    if f.get("id") == default:
                        if _has_cond(f):
                            out.append(f"{scope_name}: default flow {f.get('id')} of {nid} has a condition")
                    elif not _has_cond(f) and not f.get("name"):
                        out.append(f"{scope_name}: flow {f.get('id')} out of split {nid} has neither condition nor name")
            if n_in >= 2 and n_out == 1 and _has_cond(outg[nid][0]):
                out.append(f"{scope_name}: flow {outg[nid][0].get('id')} out of merging gateway {nid} has a condition")
            if kind == "parallelGateway":
                for f in outg[nid]:
                    if _has_cond(f):
                        out.append(f"{scope_name}: flow {f.get('id')} out of parallel gateway {nid} has a condition")

        # incoming/outgoing child refs, when written, must match the flows
        refs_in = {c.text for c in n if _local(c.tag) == "incoming"}
        refs_out = {c.text for c in n if _local(c.tag) == "outgoing"}
        if refs_in and refs_in != {f.get("id") for f in inc[nid]}:
            out.append(f"{scope_name}: {nid} <incoming> refs do not match its flows")
        if refs_out and refs_out != {f.get("id") for f in outg[nid]}:
            out.append(f"{scope_name}: {nid} <outgoing> refs do not match its flows")

        if kind == "boundaryEvent" and n.get("attachedToRef") not in nodes:
            out.append(f"{scope_name}: boundary event {nid} is attached to {n.get('attachedToRef')} outside this scope")

    # Reachability: from starts, boundary events and link catches; to end events and link throws.
    roots = [nid for nid, n in nodes.items()
             if _local(n.tag) in {"startEvent", "boundaryEvent"}
             or (_local(n.tag) == "intermediateCatchEvent" and _has_def(n, "linkEventDefinition"))
             or n.get("isForCompensation") == "true"]
    link_catch = {}
    for nid, n in nodes.items():
        for c in n:
            if _local(c.tag) == "linkEventDefinition" and _local(n.tag) == "intermediateCatchEvent":
                link_catch[c.get("name")] = nid
    succ: dict[str, list[str]] = {nid: [f.get("targetRef") for f in outg[nid]] for nid in nodes}
    for nid, n in nodes.items():
        for c in n:
            if (_local(c.tag) == "linkEventDefinition" and _local(n.tag) == "intermediateThrowEvent"
                    and c.get("name") in link_catch):
                succ[nid].append(link_catch[c.get("name")])
        if _local(n.tag) == "boundaryEvent" and n.get("attachedToRef") in succ:
            succ[n.get("attachedToRef")].append(nid)

    def walk(starts, step):
        seen, q = set(starts), deque(starts)
        while q:
            for nxt in step(q.popleft()):
                if nxt in nodes and nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        return seen

    reached = walk(roots, lambda x: succ.get(x, []))
    for nid in nodes:
        if nid not in reached:
            out.append(f"{scope_name}: {nid} is not reachable from any start")
    pred: dict[str, list[str]] = defaultdict(list)
    for a, bs in succ.items():
        for b in bs:
            pred[b].append(a)
    sinks = [nid for nid, n in nodes.items()
             if _local(n.tag) == "endEvent"
             or (_local(n.tag) == "intermediateThrowEvent" and _has_def(n, "linkEventDefinition"))]
    finishing = walk(sinks, lambda x: pred.get(x, []))
    for nid in nodes:
        if nid in reached and nid not in finishing:
            out.append(f"{scope_name}: from {nid} no end event can be reached")

    # Parallel split/join pairs written as <id> / <id>-join must match in width.
    for nid, n in nodes.items():
        if _local(n.tag) == "parallelGateway" and f"{nid}-join" in nodes:
            width, merged = len(outg[nid]), len(inc[f"{nid}-join"])
            # fewer incoming than branches is fine (a branch ended); more means a token never comes
            if merged > width:
                out.append(f"{scope_name}: parallel split {nid} opens {width} branches, but its join {nid}-join waits "
                           f"for {merged} flows; it would wait forever")

    for n in scope:
        if _local(n.tag) == "subProcess":
            _scope_check(n, f"{scope_name}/{n.get('id')}", out)


def lint(xml: str, check_di: bool = True) -> list[str]:
    root = ET.fromstring(xml)
    out: list[str] = []

    ids: dict[str, int] = defaultdict(int)
    for el in root.iter():
        if el.get("id") and el.tag.startswith("{" + BPMN):
            ids[el.get("id")] += 1
    for i, count in ids.items():
        if count > 1:
            out.append(f"id {i} is used {count} times")

    processes = {p.get("id"): p for p in root if _local(p.tag) == "process"}
    for pid, proc in processes.items():
        _scope_check(proc, pid, out)

        lane_nodes: dict[str, int] = defaultdict(int)
        lanes = [l for l in proc.iter() if _local(l.tag) == "lane"]
        for lane in lanes:
            for ref in lane:
                if _local(ref.tag) == "flowNodeRef":
                    lane_nodes[ref.text] += 1
        if lanes:
            all_nodes = [n.get("id") for n in proc if _local(n.tag) in FLOW_NODES]
            for nid in all_nodes:
                if lane_nodes[nid] == 0:
                    out.append(f"{pid}: {nid} is in no lane")
                elif lane_nodes[nid] > 1:
                    out.append(f"{pid}: {nid} is in {lane_nodes[nid]} lanes")
            for ref in lane_nodes:
                if ref not in all_nodes:
                    out.append(f"{pid}: lane refers to {ref}, which is not a top-level node of the process")

    # Message flows: both ends exist, sit in different pools, never on a gateway.
    by_id = {el.get("id"): el for el in root.iter() if el.get("id")}
    owner: dict[str, str] = {}
    for collab in (c for c in root if _local(c.tag) == "collaboration"):
        for p in collab:
            if _local(p.tag) == "participant":
                owner[p.get("id")] = p.get("processRef")
    for pid, proc in processes.items():
        for el in proc.iter():
            if el.get("id") and el is not proc:
                owner.setdefault(el.get("id"), pid)
    for collab in (c for c in root if _local(c.tag) == "collaboration"):
        for mf in collab:
            if _local(mf.tag) != "messageFlow":
                continue
            s, t = mf.get("sourceRef"), mf.get("targetRef")
            if s not in owner or t not in owner:
                out.append(f"message flow {mf.get('id')} has an unknown end ({s} -> {t})")
            elif owner[s] == owner[t]:
                out.append(f"message flow {mf.get('id')} connects {s} and {t} inside one pool")
            for end in (s, t):
                if end in by_id and _local(by_id[end].tag) in GATEWAYS:
                    out.append(f"message flow {mf.get('id')} ends on gateway {end}")

    # Every drawable element has a shape or an edge (only when the file has a diagram at all).
    if check_di and root.find(f".//{{{DI}}}BPMNDiagram") is not None:
        drawn = {d.get("bpmnElement") for d in root.iter()
                 if d.tag in (f"{{{DI}}}BPMNShape", f"{{{DI}}}BPMNEdge")}
        drawable = FLOW_NODES | DATA | DATA_LINKS | {"sequenceFlow", "messageFlow", "lane", "participant",
                                                     "textAnnotation", "association"}
        for el in root.iter():
            if el.tag.startswith("{" + BPMN) and _local(el.tag) in drawable and el.get("id") not in drawn:
                out.append(f"{_local(el.tag)} {el.get('id')} is not drawn")
    return out


def edge_ends(root: ET.Element) -> dict[str, tuple[str | None, str | None]]:
    """Source and target of every edge element by id.

    A data association has no sourceRef/targetRef attributes: its ends are the data element
    (a sourceRef child of an input, a targetRef child of an output) and the activity that holds it.
    """
    ends = {}
    for owner in root.iter():
        for el in owner:
            kind, ident = _local(el.tag), el.get("id")
            if kind == "dataInputAssociation":
                ends[ident] = (next((c.text for c in el if _local(c.tag) == "sourceRef"), None), owner.get("id"))
            elif kind == "dataOutputAssociation":
                ends[ident] = (owner.get("id"), next((c.text for c in el if _local(c.tag) == "targetRef"), None))
            elif el.get("sourceRef") is not None:
                ends[ident] = (el.get("sourceRef"), el.get("targetRef"))
    return ends


def segment_enters(a, b, rect, margin=1.0) -> bool:
    """Segment a-b (any direction) passes through the interior of rect (x, y, w, h) shrunk by margin."""
    x0, y0 = a
    dx, dy = b[0] - x0, b[1] - y0
    left, top = rect[0] + margin, rect[1] + margin
    right, bottom = rect[0] + rect[2] - margin, rect[1] + rect[3] - margin
    lo, hi = 0.0, 1.0
    for p, q in ((-dx, x0 - left), (dx, right - x0), (-dy, y0 - top), (dy, bottom - y0)):
        if abs(p) < 1e-9:
            if q <= 0:
                return False
        elif p < 0:
            lo = max(lo, q / p)
        else:
            hi = min(hi, q / p)
    return hi - lo > 1e-9


def shared_length(a, b, c, d) -> float:
    """Length along which segment c-d lies on segment a-b (both may be oblique)."""
    ux, uy = b[0] - a[0], b[1] - a[1]
    length = (ux * ux + uy * uy) ** 0.5
    if length < 1e-9:
        return 0.0

    def along(p):
        return ((p[0] - a[0]) * ux + (p[1] - a[1]) * uy) / length

    def off(p):
        return abs((p[0] - a[0]) * uy - (p[1] - a[1]) * ux) / length

    if off(c) > 0.5 or off(d) > 0.5:
        return 0.0
    t1, t2 = sorted((along(c), along(d)))
    return max(0.0, min(length, t2) - max(0.0, t1))


def data_collisions(shapes, edges) -> list[tuple[str, str, str]]:
    """Edges that run through a data element or along a data link, on one diagram plane.

    shapes: {id: (kind, (x, y, w, h))}; edges: [(id, kind, source, target, waypoints)] in DI order.
    Returns (edge, "through", data element) when an edge passes through a data element that is
    not one of its ends, and (data link, "along", other edge) when a segment of a data link lies
    on a segment of another edge. Two edges between the same pair of elements are not compared.
    """
    out = []
    data = [(i, r) for i, (kind, r) in shapes.items() if kind in DATA]
    for k, (ident, kind, s, t, pts) in enumerate(edges):
        segs = list(zip(pts, pts[1:]))
        for did, r in data:
            if did not in (s, t) and any(segment_enters(a, b, r) for a, b in segs):
                out.append((ident, "through", did))
        if kind not in DATA_LINKS:
            continue
        for j, (other, kind2, s2, t2, pts2) in enumerate(edges):
            if j == k or (kind2 in DATA_LINKS and j < k) or {s, t} == {s2, t2}:
                continue
            if any(shared_length(a, b, c, d) > 1 for a, b in segs for c, d in zip(pts2, pts2[1:])):
                out.append((ident, "along", other))
    return out


def plane_geometry(root: ET.Element):
    """(shapes, edges) of every BPMNPlane in the form data_collisions takes."""
    kinds = {el.get("id"): _local(el.tag) for el in root.iter() if el.get("id") and el.tag.startswith("{" + BPMN)}
    ends = edge_ends(root)
    for plane in root.iter(f"{{{DI}}}BPMNPlane"):
        shapes, edges = {}, []
        for sh in plane.iter(f"{{{DI}}}BPMNShape"):
            b = sh.find(f"{{{DC}}}Bounds")
            if b is not None:
                shapes[sh.get("bpmnElement")] = (kinds.get(sh.get("bpmnElement"), ""),
                                                 tuple(float(b.get(k)) for k in ("x", "y", "width", "height")))
        for ed in plane.iter(f"{{{DI}}}BPMNEdge"):
            ident = ed.get("bpmnElement")
            s, t = ends.get(ident, (None, None))
            pts = [(float(w.get("x")), float(w.get("y"))) for w in ed if _local(w.tag) == "waypoint"]
            edges.append((ident, kinds.get(ident, ""), s, t, pts))
        yield shapes, edges


def drawing_problems(xml: str) -> list[str]:
    """Drawing rules for the laid-out file: arrows only horizontal or vertical; no edge runs
    through a data element and no data link runs along another edge."""
    root = ET.fromstring(xml)
    out = []
    # undirected associations to text annotations and links to data are dotted links, not arrows
    plain = {el.get("id") for el in root.iter() if (_local(el.tag) == "association"
             and el.get("associationDirection", "None") == "None") or _local(el.tag) in DATA_LINKS}
    for edge in root.iter(f"{{{DI}}}BPMNEdge"):
        if edge.get("bpmnElement") in plain:
            continue
        pts = [(float(w.get("x")), float(w.get("y"))) for w in edge if _local(w.tag) == "waypoint"]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            if abs(x1 - x2) > 0.5 and abs(y1 - y2) > 0.5:
                out.append(f"edge {edge.get('bpmnElement')} has an oblique segment ({x1:g},{y1:g})-({x2:g},{y2:g})")
                break
    for shapes, edges in plane_geometry(root):
        for edge, how, other in data_collisions(shapes, edges):
            if how == "through":
                out.append(f"edge {edge} passes through data element {other}")
            else:
                out.append(f"data link {edge} runs along edge {other}")
    return out


_INFINITIVE = re.compile(r"(ть|ти|чь|ться|тись)$")
# past tense ("поступила", "истекло", "вернулся") or short passive participle
# ("отклонён", "продлена", "закрыт", "взята")
_PAST = re.compile(r"(л|ла|ло|ли|лся|лась|лось|лись|[еёая]н|[еёая]н[аоы]|[ыяи]т|[ыяи]т[аоы])$")


def naming_problems(xml: str) -> list[str]:
    """
    Naming conventions for Russian labels (only labels with Cyrillic letters are checked):
    activities - verb in the infinitive + object ("Выдать карту");
    events - object + past-tense verb or short participle ("Поступила заявка", "Заявка отклонена");
    start and end events always named (what starts the process, what result it ends with);
    splitting gateways - a question ending with "?".
    """
    root = ET.fromstring(xml)
    out = []
    for el in root.iter():
        kind = _local(el.tag)
        name = (el.get("name") or "").strip()
        nid = el.get("id")
        cyr = bool(re.search("[а-яА-ЯёЁ]", name))
        if kind in ACTIVITIES and kind != "subProcess" and cyr:
            first = re.split(r"[\s:,«»\"]+", name.lower())[0]
            if not _INFINITIVE.search(first):
                out.append(f"task {nid} «{name}»: start with a verb in the infinitive plus its object, e.g. «Выдать карту»")
        if kind in {"startEvent", "endEvent"} and not name:
            out.append(f"{kind} {nid} has no name: name what {'starts the process' if kind == 'startEvent' else 'result the process ends with'}")
        if kind in EVENTS and kind != "boundaryEvent" and cyr:
            words = re.findall("[а-яё]+", name.lower())
            if not any(_PAST.search(w) and len(w) > 3 for w in words):
                out.append(f"{kind} {nid} «{name}»: name what happened - object plus past-tense verb, e.g. «Поступила заявка»")
        if kind in GATEWAYS and name and not name.endswith("?"):
            out.append(f"gateway {nid} «{name}»: phrase the split as a question ending with «?»")
    return out
