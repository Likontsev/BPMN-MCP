// Reads BPMN XML (UTF-8) from stdin, adds BPMNDI coordinates with bpmn-auto-layout,
// writes {"xml": "...", "warnings": [...]} to stdout. Called by server.py.
// bpmn-auto-layout comes from the patched copy in vendor/ (see vendor/bpmn-auto-layout/PATCH.md);
// its dependencies bpmn-moddle and min-dash still resolve from node_modules.
import { layoutProcess } from './vendor/bpmn-auto-layout/index.js';

// stdout carries the JSON result only; anything the library logs goes to stderr.
console.log = (...args) => console.error(...args);
console.info = console.log;

const chunks = [];
for await (const chunk of process.stdin) chunks.push(chunk);
const input = Buffer.concat(chunks).toString('utf8');

try {
  const { xml, warnings = [] } = await layoutProcess(input);
  process.stdout.write(JSON.stringify({
    xml,
    warnings: warnings.map(({ message, code }) => ({ message: String(message), code })),
  }));
} catch (error) {
  console.error(error && error.stack ? error.stack : String(error));
  process.exitCode = 1;
}
