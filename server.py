"""MCP server: BPMN diagrams from a JSON process description.

The client model (Claude in Claude Code / Claude Desktop) writes the process JSON;
this server validates it, converts it to BPMN 2.0 XML with the vendored
bpmn-assistant code, adds coordinates with bpmn-auto-layout (Node) and writes
.bpmn, .json and a self-contained .html viewer. No LLM API keys are involved.

stdout is the MCP stream: nothing in this process may print to it.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import webbrowser
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "vendor"))

from jinja2 import Environment, FileSystemLoader  # noqa: E402
from mcp.server.mcpserver import MCPServer  # noqa: E402
from mcp.server.mcpserver.exceptions import ToolError  # noqa: E402

from bpmn_assistant.services.bpmn_json_generator import BpmnJsonGenerator  # noqa: E402
from bpmn_assistant.services.bpmn_xml_generator import BpmnXmlGenerator  # noqa: E402
from bpmn_lint import drawing_problems, lint, naming_problems  # noqa: E402
from layout_polish import count_crossings, order_branches, place_data, reduce_crossings  # noqa: E402

logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
log = logging.getLogger("bpmn-mcp")

LAYOUT_SCRIPT = ROOT / "layout" / "layout.mjs"
VIEWER_DIR = ROOT / "viewer"
PROMPTS_DIR = ROOT / "vendor" / "bpmn_assistant" / "prompts"
DEFAULT_OUTPUT_DIR = Path(os.environ.get("BPMN_MCP_OUTPUT_DIR") or Path.home() / "Documents" / "BPMN")
LAYOUT_TIMEOUT_S = 120

MODEL_NS = "http://www.omg.org/spec/BPMN/20100524/MODEL"
DI_NS = "http://www.omg.org/spec/BPMN/20100524/DI"
# Elements that must get a BPMNShape/BPMNEdge after layout.
DRAWABLE = {
    "task", "userTask", "serviceTask", "sendTask", "receiveTask", "businessRuleTask",
    "manualTask", "scriptTask", "callActivity", "subProcess",
    "startEvent", "endEvent", "intermediateThrowEvent", "intermediateCatchEvent", "boundaryEvent",
    "exclusiveGateway", "inclusiveGateway", "parallelGateway", "eventBasedGateway",
    "sequenceFlow", "messageFlow", "association", "textAnnotation", "participant", "lane",
    "dataObjectReference", "dataStoreReference", "dataInputAssociation", "dataOutputAssociation",
}

GUIDE_PREFACE = """\
# How to use this server

1. Write the process as JSON in the format below: {"process": [ ... ]}.
2. Call bpmn_render with that JSON and an output path. It validates the JSON, builds
   BPMN 2.0 XML, lays it out automatically and writes <name>.bpmn, <name>.json and
   <name>.html (an offline bpmn-js editor). If validation fails, fix the JSON using
   the error text and call bpmn_render again.
3. To change an existing diagram, load it with bpmn_import (prefer the sidecar
   <name>.json; use the .bpmn when the user edited it by hand or it came from
   elsewhere), modify the JSON yourself and send the WHOLE updated process to
   bpmn_render. Keep unchanged IDs stable.

The format text below comes from bpmn-assistant, which edits diagrams through
function calls. Wherever it mentions replace_process or other edit functions,
ignore that: with this server you always send the complete updated process.
Labels may be in any language (e.g. Russian); keep them short.

## BPMN 2.0 rules this server enforces (they override the text below where it differs)

- Every exclusive, inclusive and parallel gateway has at least two branches.
- Exclusive and inclusive branches: every branch has a non-empty "condition", except at
  most one branch with "is_default": true, which has no condition (it is taken when no
  other condition holds). The default works for exclusive gateways too. A default
  branch may carry "label" (for example "иначе"): it is shown on the arrow, not evaluated. Conditions are
  written as the flow name and as a conditionExpression.
- has_join: the join merges the branches that reach it. If only one branch reaches it,
  the join is dropped automatically. If no branch reaches it (all end in end events), the
  elements after the gateway are unreachable and the JSON is rejected: set has_join to
  false and put those elements into a branch. A gateway with has_join needs something
  after it (at least an end event).
- An empty branch ("path": []) goes to its "next", else into the join, else to the
  element after the gateway. If none of these exists the JSON is rejected.
- Inclusive gateway with has_join false: at most one branch may continue to the element
  after the gateway; the others end with end events or "next".
- A branch of a parallel gateway must not end in an exclusive/inclusive split without a
  join: give that split has_join true, or end its branches with end events.
- Start events only at the top level of a scope, never inside branches or as "next".
  "next" must name an existing element.
- intermediateCatchEvent always has an eventDefinition. Timer events always have "timer".
- Message flows reach events only if they are message events (messageEventDefinition);
  tasks, subprocesses and pools may take them without one.
- IDs are unique across the whole diagram, including branches and pools.
- Arrows merge and split only in gateways. A task or event reached by several flows
  (for example a loop back via "next") gets a merging exclusive gateway in front of it
  automatically.
- Naming (returned as naming_advice, not an error): tasks are a verb in the infinitive
  plus its object ("Выдать карту", "Принять согласованную заявку"); events say what
  happened, object plus past-tense verb ("Поступила заявка", "Истекло 15 минут");
  every start and end event is named (what starts the process, what result it ends
  with); splitting gateways are questions ending with "?". Show the advice to the user.
- Branch order matters only for the picture: the layout tries both the written order and
  "main branch first" and keeps the one with fewer crossing arrows.

The generated XML is checked against BPMN structure rules (every node reachable and able
to finish, gateways split or merge, conditions only where allowed, lanes complete). A
failure comes back as an error listing the problems; fix the JSON and render again.

"""


def _templates() -> Environment:
    return Environment(loader=FileSystemLoader(str(PROMPTS_DIR)), trim_blocks=True, lstrip_blocks=True)


def _node_executable() -> str:
    node = os.environ.get("BPMN_MCP_NODE") or shutil.which("node")
    if not node:
        raise ToolError("Node.js not found: install it or set BPMN_MCP_NODE to node.exe.")
    return node


def _normalize_process(process: Any) -> list[dict]:
    if isinstance(process, str):
        try:
            process = json.loads(process)
        except json.JSONDecodeError as exc:
            raise ToolError(f"process is not valid JSON: {exc}") from exc
    if isinstance(process, dict):
        if "process" not in process:
            raise ToolError('Expected {"process": [...]} or the array itself.')
        process = process["process"]
    if not isinstance(process, list) or not process:
        raise ToolError("process must be a non-empty array of elements.")
    return process


def _resolve_output(output_path: str) -> Path:
    path = Path(os.path.expandvars(os.path.expanduser(output_path.strip())))
    if not path.is_absolute():
        path = DEFAULT_OUTPUT_DIR / path
    if path.suffix.lower() in (".bpmn", ".json", ".html", ".xml"):
        path = path.with_suffix("")
    return path


def _layout(xml: str) -> tuple[str, list[dict]]:
    try:
        result = subprocess.run(
            [_node_executable(), str(LAYOUT_SCRIPT)],
            input=xml,
            capture_output=True,
            encoding="utf-8",
            timeout=LAYOUT_TIMEOUT_S,
            cwd=str(LAYOUT_SCRIPT.parent),
        )
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"Auto-layout timed out after {LAYOUT_TIMEOUT_S} s.") from exc
    if result.returncode != 0:
        detail = (result.stderr or "").strip().splitlines()
        # layout.mjs prints error.stack: keep the message ("LayoutError: ...", maybe several lines), drop the frames.
        message = [line.strip() for line in detail if line.strip() and not line.lstrip().startswith("at ")]
        raise ToolError("Auto-layout failed: " + (" | ".join(message or detail[-5:]) or f"exit code {result.returncode}"))
    data = json.loads(result.stdout)
    return data["xml"], data.get("warnings", [])


def _drawable(root: ET.Element):
    for el in root.iter():
        if el.tag.startswith(f"{{{MODEL_NS}}}"):
            local = el.tag.split("}", 1)[1]
            if local in DRAWABLE and el.get("id"):
                yield local, el.get("id")


def _missing_di(xml: str) -> list[str]:
    root = ET.fromstring(xml)
    with_di = {el.get("bpmnElement") for el in root.iter() if el.tag.startswith(f"{{{DI_NS}}}")}
    return [f"{local}:{ident}" for local, ident in _drawable(root) if ident not in with_di]


def _counts(xml: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for local, _ in _drawable(ET.fromstring(xml)):
        counts[local] = counts.get(local, 0) + 1
    return dict(sorted(counts.items()))


def _script_json(value: str) -> str:
    # JSON string literal that is safe to place inside <script>.
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("</", "<\\/")
        .replace(" ", "\\u2028")
        .replace(" ", "\\u2029")
    )


def build_viewer_html(xml: str, title: str, file_base: str) -> str:
    assets = VIEWER_DIR / "assets"
    css = "\n".join(
        (assets / name).read_text(encoding="utf-8")
        for name in ("diagram-js.css", "bpmn-js.css", "bpmn-embedded.css")
    )
    js = (assets / "bpmn-modeler.production.min.js").read_text(encoding="utf-8")
    html = (VIEWER_DIR / "template.html").read_text(encoding="utf-8")
    safe_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    # Small placeholders first, the large bundles last, so bundle text is never rescanned.
    html = html.replace("__TITLE__", safe_title)
    html = html.replace("__DIAGRAM_XML__", _script_json(xml))
    html = html.replace("__FILE_BASE__", _script_json(file_base))
    html = html.replace("/*__CSS__*/", css, 1)
    html = html.replace("/*__JS__*/", js, 1)
    return html


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8", newline="\n")


server = MCPServer(
    name="bpmn",
    instructions=(
        "Creates BPMN 2.0 diagrams from a JSON process description that you write. "
        "Call bpmn_format_guide once before writing the JSON, then bpmn_render. "
        "To edit, load the JSON with bpmn_import, change it, and render the whole process again."
    ),
)


@server.tool()
def bpmn_format_guide(include_examples: bool = False) -> str:
    """Return the JSON format for BPMN processes accepted by bpmn_render.

    Call this before writing a process for the first time in a conversation.
    include_examples=true adds several complete worked examples (about 9 KB more);
    use it for complex processes with gateways, loops or pools.
    """
    env = _templates()
    text = GUIDE_PREFACE + env.get_template("bpmn_representation.jinja2").render()
    if include_examples:
        text += "\n\n" + env.get_template("bpmn_examples.jinja2").render()
    return text


@server.tool()
def bpmn_render(
    process: list[dict[str, Any]] | dict[str, Any] | str,
    output_path: str,
    title: str | None = None,
    open_in_browser: bool = False,
) -> dict[str, Any]:
    """Validate a BPMN process JSON, lay it out and write .bpmn, .json and .html files.

    process: the process in the bpmn_format_guide format: the array, {"process": [...]},
             or the same as a JSON string.
             Always pass the complete process, also when editing.
    output_path: file path with or without the .bpmn extension. A relative path goes to the
                 default folder (BPMN_MCP_OUTPUT_DIR or ~/Documents/BPMN). Files with the same
                 name are overwritten, which is how edits are saved.
    title: heading of the HTML viewer (defaults to the file name).
    open_in_browser: open the HTML viewer in the default browser; use it when the user
                     wants to look at the diagram, not on every small edit.
    Validation errors come back as tool errors: fix the JSON and call again.
    """
    elements = _normalize_process(process)
    try:
        raw_xml = BpmnXmlGenerator().create_bpmn_xml(elements)
    except Exception as exc:  # pydantic, ValueError and upstream ProcessException subclasses
        raise ToolError(f"Invalid process JSON: {type(exc).__name__}: {exc}") from exc

    problems = lint(raw_xml, check_di=False)
    if problems:
        raise ToolError(
            "The process JSON is valid but the BPMN it produces breaks BPMN structure rules. "
            "Fix the JSON and call again:\n- " + "\n- ".join(problems)
        )

    # Lay out with the generator's flow order and with the main branch first; keep the variant
    # with fewer crossings after rerouting and moving data off other edges (ties keep the
    # generator's order).
    variants = []
    for source_xml in dict.fromkeys((raw_xml, order_branches(raw_xml))):
        xml_v, warn_v = _layout(source_xml)
        xml_v = place_data(reduce_crossings(xml_v))
        variants.append((count_crossings(xml_v), len(variants), xml_v, warn_v))
    _, _, laid_out_xml, layout_warnings = min(variants, key=lambda v: v[:2])
    missing = _missing_di(laid_out_xml)

    base = _resolve_output(output_path)
    base.parent.mkdir(parents=True, exist_ok=True)
    # base.name + suffix, not with_suffix(): "order.v2" must stay "order.v2.bpmn".
    bpmn_file, json_file, html_file = (base.parent / (base.name + s) for s in (".bpmn", ".json", ".html"))
    _write_text(bpmn_file, laid_out_xml)
    _write_text(json_file, json.dumps({"process": elements}, ensure_ascii=False, indent=2))
    _write_text(html_file, build_viewer_html(laid_out_xml, title or base.name, base.name))

    if open_in_browser:
        webbrowser.open(html_file.as_uri())

    warnings = [f"{w.get('code') or 'layout'}: {w.get('message')}" for w in layout_warnings]
    if missing:
        warnings.append("Not drawn by auto-layout (missing in diagram): " + ", ".join(missing))
    warnings += ["drawing: " + w for w in drawing_problems(laid_out_xml)]
    return {
        "bpmn": str(bpmn_file),
        "json": str(json_file),
        "html": str(html_file),
        "elements": _counts(laid_out_xml),
        "warnings": warnings,
        # style advice (naming conventions), not errors: show it to the user, fix if they agree
        "naming_advice": naming_problems(laid_out_xml),
        "opened_in_browser": open_in_browser,
    }


@server.tool()
def bpmn_import(path: str) -> dict[str, Any]:
    """Load an existing diagram as process JSON for editing.

    path: a .json file written by bpmn_render (exact, preferred) or any .bpmn file
          (converted from XML; use it when the .bpmn was edited by hand or came from
          another tool). Supported: tasks, events, exclusive/inclusive/parallel gateways,
          embedded subprocesses, timer/error boundary handlers, pools, flat lanes, message
          flows, text annotations, data objects and data stores with the data links of
          tasks and subprocesses (data_inputs / data_outputs). Positions are not kept:
          the next bpmn_render lays the diagram out again.
    Returns path, source, process and warnings. warnings is always present: a list of
    one line per thing the .bpmn has but the format cannot express, naming it by id and
    saying why it was skipped. Today these are data only: data states (on a reference or
    on its dataObject/dataStore) and the collection marker (the data object itself is
    kept), process-level dataInput/dataOutput, data links of events, data links without
    a data end or to data of another scope, the transformation/assignment of a data link
    (the link is kept), and associations of text annotations to data. Names from the file
    are quoted and cut to 80 characters. The rest of the process is imported. Show the warnings to the
    user before rendering the result again. For a .json file warnings is always empty.
    """
    file = Path(os.path.expandvars(os.path.expanduser(path.strip())))
    if not file.is_absolute():
        file = DEFAULT_OUTPUT_DIR / file
    if not file.is_file():
        raise ToolError(f"File not found: {file}")
    text = file.read_text(encoding="utf-8-sig")
    # what the import could not express; always present, empty when nothing was skipped
    warnings: list[str] = []
    if file.suffix.lower() == ".json":
        try:
            elements = _normalize_process(json.loads(text))
        except json.JSONDecodeError as exc:
            raise ToolError(f"Not valid JSON: {exc}") from exc
        source = "sidecar json"
    else:
        generator = BpmnJsonGenerator()
        try:
            elements = generator.create_bpmn_json(text)
        except Exception as exc:
            raise ToolError(f"Cannot convert this BPMN to JSON: {type(exc).__name__}: {exc}") from exc
        warnings = generator.warnings
        source = "converted from BPMN XML"
    return {"path": str(file), "source": source, "process": elements, "warnings": warnings}


if __name__ == "__main__":
    server.run("stdio")
