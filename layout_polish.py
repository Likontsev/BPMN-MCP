"""Layout rules on top of bpmn-auto-layout.

bpmn-auto-layout draws the first outgoing flow of a split gateway as the straight line and
routes every edge by fixed rules, so it often leaves crossings that a different route would
avoid. Two passes fix the common cases without touching node_modules:

- order_branches(xml), before layout: the outgoing flows of each split are reordered in the
  XML so that the branch carrying most of the process comes first (and stays straight), short
  branches that end on their own follow, and loops back come last. Flow order in the XML has no
  meaning in BPMN 2.0, so semantics do not change.
- reduce_crossings(xml), after layout: every edge that crosses others is offered alternative
  orthogonal routes (other docking sides, one or two bends through free channels). A route is
  taken only if it crosses fewer edges, enters no shape, stays inside its pool and is not much
  longer. The edge label moves with the edge.
- place_data(xml), after reduce_crossings: a data object or data store that an edge runs through,
  or whose link runs along another edge (bpmn_lint.drawing_problems names both), moves to a free
  spot next to its task, and its links are drawn again as short straight lines.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from io import BytesIO

from bpmn_lint import DATA, DATA_LINKS, data_collisions, edge_ends, segment_enters

BPMN = "http://www.omg.org/spec/BPMN/20100524/MODEL"
BPMNDI = "http://www.omg.org/spec/BPMN/20100524/DI"
DC = "http://www.omg.org/spec/DD/20100524/DC"
DI = "http://www.omg.org/spec/DD/20100524/DI"
XSI = "http://www.w3.org/2001/XMLSchema-instance"

PREFIXES = (("", BPMN), ("bpmndi", BPMNDI), ("dc", DC), ("di", DI), ("xsi", XSI))

GATEWAYS = {"exclusiveGateway", "inclusiveGateway", "parallelGateway", "eventBasedGateway", "complexGateway"}
SCOPES = {"process", "subProcess", "transaction", "adHocSubProcess"}


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _dump(root: ET.Element) -> str:
    # Prefixes are registered only for this write: ElementTree keeps them in a global map,
    # and the generator writes some of the same prefixes as plain attributes.
    saved = dict(ET._namespace_map)
    try:
        for prefix, uri in PREFIXES:
            ET.register_namespace(prefix, uri)
        buf = BytesIO()
        ET.ElementTree(root).write(buf, encoding="UTF-8", xml_declaration=True)
        return buf.getvalue().decode("utf-8")
    finally:
        ET._namespace_map.clear()
        ET._namespace_map.update(saved)


# ---------------------------------------------------------------------------------------------
# 1. Branch order


def order_branches(xml: str) -> str:
    root = ET.fromstring(xml)
    for scope in list(root.iter()):
        if _local(scope.tag) in SCOPES:
            _order_scope(scope)
    return _dump(root)


def _order_scope(scope: ET.Element) -> None:
    flows = [c for c in scope if _local(c.tag) == "sequenceFlow"]
    nodes = {c.get("id"): c for c in scope if c.get("id") and _local(c.tag) not in {"sequenceFlow", "laneSet"}}
    out: dict[str, list[ET.Element]] = defaultdict(list)
    for f in flows:
        out[f.get("sourceRef")].append(f)

    def reach(start: str, blocked: str) -> tuple[set[str], bool]:
        seen, q, loops = {start}, deque([start]), False
        while q:
            for f in out[q.popleft()]:
                t = f.get("targetRef")
                if t == blocked:
                    loops = True
                    continue
                if t not in seen:
                    seen.add(t)
                    q.append(t)
        return seen, loops

    for gid, node in nodes.items():
        if _local(node.tag) not in GATEWAYS or len(out[gid]) < 2:
            continue
        default = node.get("default")
        keyed = []
        for pos, f in enumerate(out[gid]):
            seen, loops = reach(f.get("targetRef"), gid)
            # loops back last, then the branch that reaches the most nodes first;
            # ties keep document order.
            keyed.append(((loops, -len(seen), pos), f))
        ordered = [f for _, f in sorted(keyed, key=lambda kv: kv[0])]
        if default and ordered[0].get("id") != default:
            # bpmn-auto-layout keeps the default flow straight whatever the order; nothing to gain
            continue
        if ordered == out[gid]:
            continue
        children = list(scope)
        slots = sorted(children.index(f) for f in out[gid])
        for f in out[gid]:
            scope.remove(f)
        for slot, f in zip(slots, ordered):
            scope.insert(slot, f)


# ---------------------------------------------------------------------------------------------
# 2. Crossing reduction

STUB = 18          # how far an edge leaves a shape before its first bend
CLEAR = 22         # distance of a channel from a shape side
MAX_GROWTH = 1.8   # a new route may be at most this much longer ...
MAX_EXTRA = 260    # ... plus this many pixels


class _Rect:
    __slots__ = ("x", "y", "w", "h")

    def __init__(self, x, y, w, h):
        self.x, self.y, self.w, self.h = x, y, w, h

    @property
    def r(self):
        return self.x + self.w

    @property
    def b(self):
        return self.y + self.h

    def dock(self, side):
        cx, cy = self.x + self.w / 2, self.y + self.h / 2
        return {"left": (self.x, cy), "right": (self.r, cy), "top": (cx, self.y), "bottom": (cx, self.b)}[side]


OUTWARD = {"left": (-1, 0), "right": (1, 0), "top": (0, -1), "bottom": (0, 1)}


def _segments(pts):
    return list(zip(pts, pts[1:]))


def _seg_hits_rect(a, b, r: _Rect, m=1.0) -> bool:
    """Axis-parallel segment a-b passes through the interior of r (shrunk by m)."""
    (x1, y1), (x2, y2) = a, b
    if abs(y1 - y2) < 0.01:
        lo, hi = sorted((x1, x2))
        return r.y + m < y1 < r.b - m and lo < r.r - m and hi > r.x + m
    if abs(x1 - x2) < 0.01:
        lo, hi = sorted((y1, y2))
        return r.x + m < x1 < r.r - m and lo < r.b - m and hi > r.y + m
    for i in range(1, 20):  # diagonal: sample
        t = i / 20
        px, py = x1 + (x2 - x1) * t, y1 + (y2 - y1) * t
        if r.x + m < px < r.r - m and r.y + m < py < r.b - m:
            return True
    return False


def _cross(a, b, c, d) -> bool:
    """Proper crossing of two segments (touching at ends does not count)."""
    def orient(p, q, r):
        v = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
        return 0 if abs(v) < 1e-6 else (1 if v > 0 else -1)
    o1, o2, o3, o4 = orient(a, b, c), orient(a, b, d), orient(c, d, a), orient(c, d, b)
    return o1 * o2 < 0 and o3 * o4 < 0


def _overlap(a, b, c, d) -> float:
    """Length of collinear overlap of two axis-parallel segments."""
    if abs(a[1] - b[1]) < 0.01 and abs(c[1] - d[1]) < 0.01 and abs(a[1] - c[1]) < 0.5:
        lo1, hi1 = sorted((a[0], b[0]))
        lo2, hi2 = sorted((c[0], d[0]))
        return max(0.0, min(hi1, hi2) - max(lo1, lo2))
    if abs(a[0] - b[0]) < 0.01 and abs(c[0] - d[0]) < 0.01 and abs(a[0] - c[0]) < 0.5:
        lo1, hi1 = sorted((a[1], b[1]))
        lo2, hi2 = sorted((c[1], d[1]))
        return max(0.0, min(hi1, hi2) - max(lo1, lo2))
    return 0.0


def _clean(pts):
    res = []
    for p in pts:
        p = (round(p[0], 1), round(p[1], 1))
        if res and abs(res[-1][0] - p[0]) < 0.01 and abs(res[-1][1] - p[1]) < 0.01:
            continue
        res.append(p)
    i = 1
    while i < len(res) - 1:  # drop collinear middle points
        (x0, y0), (x1, y1), (x2, y2) = res[i - 1], res[i], res[i + 1]
        if (abs(x0 - x1) < 0.01 and abs(x1 - x2) < 0.01) or (abs(y0 - y1) < 0.01 and abs(y1 - y2) < 0.01):
            res.pop(i)
        else:
            i += 1
    return res


def _length(pts):
    return sum(abs(a[0] - b[0]) + abs(a[1] - b[1]) for a, b in _segments(pts))


def _bends(pts):
    return max(0, len(pts) - 2)


def reduce_crossings(xml: str, passes: int = 3) -> str:
    root = ET.fromstring(xml)
    sem = {el.get("id"): el for el in root.iter() if el.get("id") and el.tag.startswith("{" + BPMN)}

    for plane in root.iter(f"{{{BPMNDI}}}BPMNPlane"):
        shapes: dict[str, _Rect] = {}
        labels: list[_Rect] = []
        pools: dict[str, _Rect] = {}
        for sh in plane.iter(f"{{{BPMNDI}}}BPMNShape"):
            b = sh.find(f"{{{DC}}}Bounds")
            if b is None:
                continue
            rect = _Rect(*(float(b.get(k)) for k in ("x", "y", "width", "height")))
            el = sem.get(sh.get("bpmnElement"))
            kind = _local(el.tag) if el is not None else ""
            if kind == "participant":
                pools[sh.get("bpmnElement")] = rect
            elif kind == "lane" or (kind in {"subProcess", "transaction"} and sh.get("isExpanded") == "true"):
                pass  # containers, not obstacles
            else:
                shapes[sh.get("bpmnElement")] = rect
            lb = sh.find(f"{{{BPMNDI}}}BPMNLabel/{{{DC}}}Bounds")
            if lb is not None:
                labels.append(_Rect(*(float(lb.get(k)) for k in ("x", "y", "width", "height"))))

        pool_of: dict[str, str] = {}
        for pid, pr in pools.items():
            for sid, r in shapes.items():
                if pr.x <= r.x and r.r <= pr.r and pr.y <= r.y and r.b <= pr.b:
                    pool_of[sid] = pid

        edges = []  # [edge element, semantic kind, source, target, points]
        for ed in plane.iter(f"{{{BPMNDI}}}BPMNEdge"):
            el = sem.get(ed.get("bpmnElement"))
            if el is None:
                continue
            pts = [(float(w.get("x")), float(w.get("y"))) for w in ed.findall(f"{{{DI}}}waypoint")]
            edges.append([ed, _local(el.tag), el.get("sourceRef"), el.get("targetRef"), pts])

        gateways = {k for k, v in sem.items() if _local(v.tag).endswith("Gateway")}

        def cost(i, pts):
            _, _, s, t, _ = edges[i]
            crossings, overlap = 0, 0.0
            for j, (_, _, s2, t2, pts2) in enumerate(edges):
                if j == i:
                    continue
                # arrows may meet only at a gateway they both leave or both enter;
                # anywhere else touching lines read as a merged or branched arrow
                same_way = (s == s2 and s in gateways) or (t == t2 and t in gateways)
                for a, b in _segments(pts):
                    for c, d in _segments(pts2):
                        if _cross(a, b, c, d):
                            crossings += 1
                        elif not same_way:
                            overlap += _overlap(a, b, c, d)
                if not same_way and (pts[0] in (pts2[0], pts2[-1]) or pts[-1] in (pts2[0], pts2[-1])):
                    overlap += 10  # an arrow docking where another one of the opposite way docks
            label_hits = sum(1 for a, b in _segments(pts) for lr in labels if _seg_hits_rect(a, b, lr, 0))
            return (crossings + (1 if overlap > 4 else 0), label_hits, _bends(pts), _length(pts))

        def legal(i, pts):
            _, _, s, t, _ = edges[i]
            segs = _segments(pts)
            for k, (a, b) in enumerate(segs):
                for sid, r in shapes.items():
                    if (sid == s and k == 0) or (sid == t and k == len(segs) - 1):
                        continue
                    if _seg_hits_rect(a, b, r):
                        return False
            pool = pool_of.get(s)
            if pool and pool_of.get(t) == pool:
                pr = pools[pool]
                # 30 px on the left is the pool's name band
                if any(not (pr.x + 30 < x < pr.r - 2 and pr.y + 2 < y < pr.b - 2) for x, y in pts):
                    return False
            return True

        def candidates(i):
            _, _, s, t, _ = edges[i]
            if s not in shapes or t not in shapes:
                return []
            A, B = shapes[s], shapes[t]
            lo_x, hi_x = min(A.x, B.x) - 260, max(A.r, B.r) + 260
            lo_y, hi_y = min(A.y, B.y) - 260, max(A.b, B.b) + 260
            near = [r for r in shapes.values() if r.r > lo_x and r.x < hi_x and r.b > lo_y and r.y < hi_y]
            xs = {A.x - CLEAR, A.r + CLEAR, B.x - CLEAR, B.r + CLEAR}
            ys = {A.y - CLEAR, A.b + CLEAR, B.y - CLEAR, B.b + CLEAR}
            for r in near:
                xs.update((r.x - CLEAR, r.r + CLEAR))
                ys.update((r.y - CLEAR, r.b + CLEAR))
            res = []
            for sa, (dx, dy) in OUTWARD.items():
                for sb, (ex, ey) in OUTWARD.items():
                    S, T = A.dock(sa), B.dock(sb)
                    S1 = (S[0] + dx * STUB, S[1] + dy * STUB)
                    T1 = (T[0] + ex * STUB, T[1] + ey * STUB)
                    middles = [[(S1[0], T1[1])], [(T1[0], S1[1])]]
                    middles += [[(c, S1[1]), (c, T1[1])] for c in xs]
                    middles += [[(S1[0], c), (T1[0], c)] for c in ys]
                    for mid in middles:
                        path = _clean([S, S1, *mid, T1, T])
                        if len(path) >= 2 and _leaves_and_enters(path, sa, sb):
                            res.append(path)
            return res

        for _ in range(passes):
            changed = False
            order = sorted(range(len(edges)), key=lambda i: -cost(i, edges[i][4])[0])
            for i in order:
                ed, kind, s, t, pts = edges[i]
                if kind != "sequenceFlow":
                    continue
                current = cost(i, pts)
                if current[0] == 0:
                    continue
                budget = _length(pts) * MAX_GROWTH + MAX_EXTRA
                best, best_cost = None, current
                for cand in candidates(i):
                    if _length(cand) > budget:
                        continue
                    c = cost(i, cand)
                    if c < best_cost and c[0] < current[0] and legal(i, cand):
                        best, best_cost = cand, c
                if best is not None:
                    _write_edge(ed, best)
                    edges[i][4] = best
                    changed = True
            if not changed:
                break
    return _dump(root)


def _leaves_and_enters(path, sa, sb) -> bool:
    """The first segment goes out of the chosen source side, the last one into the target side."""
    (x0, y0), (x1, y1) = path[0], path[1]
    (u0, v0), (u1, v1) = path[-2], path[-1]
    dx, dy = OUTWARD[sa]
    ex, ey = OUTWARD[sb]
    out_ok = (x1 - x0) * dx + (y1 - y0) * dy > 0 and (abs(x1 - x0) < 0.01 or abs(y1 - y0) < 0.01)
    in_ok = (u0 - u1) * ex + (v0 - v1) * ey > 0 and (abs(u1 - u0) < 0.01 or abs(v1 - v0) < 0.01)
    return out_ok and in_ok


def _write_edge(ed: ET.Element, pts) -> None:
    for w in ed.findall(f"{{{DI}}}waypoint"):
        ed.remove(w)
    for k, (x, y) in enumerate(pts):
        ed.insert(k, ET.Element(f"{{{DI}}}waypoint", {"x": f"{x:g}", "y": f"{y:g}"}))
    label = ed.find(f"{{{BPMNDI}}}BPMNLabel")
    b = label.find(f"{{{DC}}}Bounds") if label is not None else None
    if b is None:
        return
    # put the label next to the first segment long enough to carry it
    segs = _segments(pts)
    a, c = next(((p, q) for p, q in segs if abs(p[0] - q[0]) + abs(p[1] - q[1]) >= 40), segs[0])
    mx, my = (a[0] + c[0]) / 2, (a[1] + c[1]) / 2
    w, h = float(b.get("width")), float(b.get("height"))
    if abs(a[1] - c[1]) < 0.01:  # horizontal: label above the line
        b.set("x", f"{mx - w / 2:g}")
        b.set("y", f"{my - h - 4:g}")
    else:  # vertical: label right of the line
        b.set("x", f"{mx + 6:g}")
        b.set("y", f"{my - h / 2:g}")


def count_crossings(xml: str) -> int:
    root = ET.fromstring(xml)
    edges = [[(float(w.get("x")), float(w.get("y"))) for w in e.findall(f"{{{DI}}}waypoint")]
             for e in root.iter(f"{{{BPMNDI}}}BPMNEdge")]
    return sum(1 for i in range(len(edges)) for j in range(i + 1, len(edges))
               for a, b in _segments(edges[i]) for c, d in _segments(edges[j]) if _cross(a, b, c, d))


# ---------------------------------------------------------------------------------------------
# 3. Data placement

GAP = 20    # a data element to its task, as bpmn-auto-layout leaves it
ROOM = 8    # free margin around a moved data element
BAND = 30   # name band on the left of a pool or a lane


def place_data(xml: str) -> str:
    """Move data elements caught in bpmn_lint.data_collisions next to their task.

    The candidates are a few spots around the task the first link leads to (above, below and
    beside it, centred, aligned with its corners or diagonal) and the same columns and rows
    through the element's old spot. A spot is taken only if the element, its label and its new
    links enter no shape, label or other edge, the element stays in (or out of) the same pools
    and subprocesses and crosses no lane border, and the linter has fewer remarks than before.
    Among those the links cross the fewest edges, then they are shortest, then the element moves
    least. The file comes back unchanged when nothing has to move.
    """
    root = ET.fromstring(xml)
    kinds = {el.get("id"): _local(el.tag) for el in root.iter() if el.get("id") and el.tag.startswith("{" + BPMN)}
    if not any(kind in DATA for kind in kinds.values()):
        return xml
    ends = edge_ends(root)
    moved = False
    for plane in root.iter(f"{{{BPMNDI}}}BPMNPlane"):
        moved |= _place_plane(plane, kinds, ends)
    return _dump(root) if moved else xml


def _bounds(el):
    return tuple(float(el.get(k)) for k in ("x", "y", "width", "height"))


def _set_bounds(el, x, y):
    el.set("x", f"{x:g}")
    el.set("y", f"{y:g}")


def _grow(r, m):
    return (r[0] - m, r[1] - m, r[2] + 2 * m, r[3] + 2 * m)


def _apart(a, b) -> bool:
    return a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0] or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1]


def _inside(a, b) -> bool:
    return b[0] <= a[0] and a[0] + a[2] <= b[0] + b[2] and b[1] <= a[1] and a[1] + a[3] <= b[1] + b[3]


def _relation(a, box) -> str:
    return "inside" if _inside(a, box) else "apart" if _apart(a, box) else "across"


def _rim(r, frm, to):
    """Point where the line from frm (inside r) towards to leaves r."""
    dx, dy = to[0] - frm[0], to[1] - frm[1]
    ts = []
    if dx:
        ts.append(((r[0] + r[2] if dx > 0 else r[0]) - frm[0]) / dx)
    if dy:
        ts.append(((r[1] + r[3] if dy > 0 else r[1]) - frm[1]) / dy)
    t = min(ts)
    return (round(frm[0] + dx * t, 1), round(frm[1] + dy * t, 1))


def _link_route(a, b):
    """A straight link from rect a to rect b: orthogonal where they face each other, else centre to centre."""
    lo, hi = max(a[0], b[0]), min(a[0] + a[2], b[0] + b[2])
    if hi - lo >= 10:
        x = round((lo + hi) / 2)
        if a[1] + a[3] <= b[1]:
            return [(x, a[1] + a[3]), (x, b[1])]
        if b[1] + b[3] <= a[1]:
            return [(x, a[1]), (x, b[1] + b[3])]
    lo, hi = max(a[1], b[1]), min(a[1] + a[3], b[1] + b[3])
    if hi - lo >= 10:
        y = round((lo + hi) / 2)
        if a[0] + a[2] <= b[0]:
            return [(a[0] + a[2], y), (b[0], y)]
        if b[0] + b[2] <= a[0]:
            return [(a[0], y), (b[0] + b[2], y)]
    ca = (a[0] + a[2] / 2, a[1] + a[3] / 2)
    cb = (b[0] + b[2] / 2, b[1] + b[3] / 2)
    return [_rim(a, ca, cb), _rim(b, cb, ca)]


def _spots(task, old, w, h):
    tx, ty, tw, th = task
    xs = [tx + tw / 2 - w / 2, tx, tx + tw - w, tx - GAP - w, tx + tw + GAP]
    ys = [ty + th / 2 - h / 2, ty, ty + th - h, ty - GAP - h, ty + th + GAP]
    spots = [(x, y) for x in xs for y in (ty - GAP - h, ty + th + GAP)]
    spots += [(x, y) for y in ys for x in (tx - GAP - w, tx + tw + GAP)]
    # the old row and column keep clear of the pool borders the layout respected
    spots += [(x, old[1]) for x in xs] + [(old[0], y) for y in ys]
    return [(round(x, 1), round(y, 1)) for x, y in dict.fromkeys(spots)]


def _place_plane(plane, kinds, ends) -> bool:
    shapes, shape_el, labels, label_el = {}, {}, {}, {}
    for sh in plane.iter(f"{{{BPMNDI}}}BPMNShape"):
        b = sh.find(f"{{{DC}}}Bounds")
        if b is None:
            continue
        ident = sh.get("bpmnElement")
        shapes[ident] = (kinds.get(ident, ""), _bounds(b))
        shape_el[ident] = b
        lb = sh.find(f"{{{BPMNDI}}}BPMNLabel/{{{DC}}}Bounds")
        if lb is not None:
            labels[ident], label_el[ident] = _bounds(lb), lb
    edges, edge_el = [], {}
    for ed in plane.iter(f"{{{BPMNDI}}}BPMNEdge"):
        ident = ed.get("bpmnElement")
        s, t = ends.get(ident, (None, None))
        edges.append((ident, kinds.get(ident, ""), s, t,
                      [(float(w.get("x")), float(w.get("y"))) for w in ed.findall(f"{{{DI}}}waypoint")]))
        edge_el[ident] = ed
        lb = ed.find(f"{{{BPMNDI}}}BPMNLabel/{{{DC}}}Bounds")
        if lb is not None:
            labels[ident] = _bounds(lb)
    expanded = {sh.get("bpmnElement") for sh in plane.iter(f"{{{BPMNDI}}}BPMNShape") if sh.get("isExpanded") == "true"}
    containers = {i: (k, r) for i, (k, r) in shapes.items() if k in {"participant", "lane"} or i in expanded}
    by_id = {e[0]: e for e in edges}

    def data_end(edge):
        _, kind, s, t, _ = by_id[edge]
        if kind in DATA_LINKS:
            return s if shapes.get(s, ("",))[0] in DATA else t
        return None

    tried, moved = [], False
    while True:
        found = data_collisions(shapes, edges)
        # an edge through a data element first: move the data end of a link that pierces,
        # else the element pierced; then the data end of a link that runs along another edge
        order = sorted(found, key=lambda f: f[1] != "through")
        target = next((d for edge, how, other in order
                       for d in (data_end(edge), other if how == "through" else None)
                       if d is not None and d in shapes and d not in tried), None)
        if target is None:
            return moved
        tried.append(target)
        spot = _best_spot(target, shapes, edges, labels, containers, len(found))
        if spot is None:
            continue
        rect, label, routes = spot
        kind = shapes[target][0]
        shapes[target] = (kind, rect)
        _set_bounds(shape_el[target], rect[0], rect[1])
        if label is not None:
            labels[target] = label
            _set_bounds(label_el[target], label[0], label[1])
        for k, e in enumerate(edges):
            if e[0] in routes:
                edges[k] = (*e[:4], routes[e[0]])
                by_id[e[0]] = edges[k]
                _write_edge(edge_el[e[0]], routes[e[0]])
        moved = True


def _best_spot(target, shapes, edges, labels, containers, problems):
    kind, old = shapes[target]
    links = [e for e in edges if target in (e[2], e[3])]
    partners = [e[3] if e[2] == target else e[2] for e in links]
    if not links or any(p not in shapes for p in partners):
        return None
    obstacles = {i: r for i, (k, r) in shapes.items() if i != target and i not in containers}
    other_labels = [r for i, r in labels.items() if i != target]
    others = [e for e in edges if target not in (e[2], e[3])]
    own_label = labels.get(target)
    best, best_cost = None, None
    for n, (x, y) in enumerate(_spots(shapes[partners[0]][1], old, old[2], old[3])):
        rect = (x, y, old[2], old[3])
        room = _grow(rect, ROOM)
        if not _fits(old, rect, containers) or any(not _apart(room, shapes[p][1]) for p in partners):
            continue
        if any(not _apart(room, r) for r in obstacles.values()) or any(not _apart(room, r) for r in other_labels):
            continue
        if any(segment_enters(a, b, room, 0) for e in others for a, b in _segments(e[4])):
            continue
        routes = {e[0]: _link_route(rect, shapes[e[3]][1]) if e[2] == target else _link_route(shapes[e[2]][1], rect)
                  for e in links}
        if any(segment_enters(a, b, r) for e, p in zip(links, partners) for a, b in _segments(routes[e[0]])
               for i, r in obstacles.items() if i != p):
            continue
        if any(segment_enters(a, b, r, 0) for pts in routes.values() for a, b in _segments(pts) for r in other_labels):
            continue
        label = None
        if own_label is not None:
            label = _free_label(own_label, old, rect, obstacles, other_labels, others, routes)
            if label is None:
                continue
        trial_shapes = {**shapes, target: (kind, rect)}
        trial_edges = [(*e[:4], routes[e[0]]) if e[0] in routes else e for e in edges]
        found = data_collisions(trial_shapes, trial_edges)
        if len(found) >= problems or any(target in (edge, other) or edge in routes or other in routes
                                         for edge, _, other in found):
            continue
        crossings = sum(1 for pts in routes.values() for a, b in _segments(pts)
                        for e in others for c, d in _segments(e[4]) if _cross(a, b, c, d))
        length = sum(((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5 for pts in routes.values() for a, b in _segments(pts))
        cost = (crossings, round(length), abs(x - old[0]) + abs(y - old[1]), n)
        if best_cost is None or cost < best_cost:
            best, best_cost = (rect, label, routes), cost
    return best


def _fits(old, rect, containers) -> bool:
    """Same pools and subprocesses as before, no new lane border crossed, clear of name bands."""
    for kind, box in containers.values():
        was, now = _relation(old, box), _relation(rect, box)
        if now == "across" and was != "across":
            return False
        if kind != "lane" and was != "across" and now != was:
            return False
        if now == "inside" and kind in {"participant", "lane"} and rect[0] < box[0] + BAND:
            return False
    return True


def _free_label(label, old, rect, obstacles, other_labels, others, routes):
    """The label where it was relative to its element, else below, above, right or left of it."""
    x, y, w, h = rect
    lw, lh = label[2], label[3]
    options = [(label[0] - old[0] + x, label[1] - old[1] + y), (x + w / 2 - lw / 2, y + h + 5),
               (x + w / 2 - lw / 2, y - 5 - lh), (x + w + 5, y + h / 2 - lh / 2), (x - 5 - lw, y + h / 2 - lh / 2)]
    for lx, ly in options:
        spot = (round(lx, 1), round(ly, 1), lw, lh)
        room = _grow(spot, 2)
        if not _apart(room, rect) or any(not _apart(room, r) for r in obstacles.values()):
            continue
        if any(not _apart(room, r) for r in other_labels):
            continue
        if any(segment_enters(a, b, spot, 0) for pts in [e[4] for e in others] + list(routes.values())
               for a, b in _segments(pts)):
            continue
        return spot
    return None
