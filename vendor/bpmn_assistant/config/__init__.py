# Replaces upstream config: no console/file handlers, because stdout is the MCP stream.
import logging

logger = logging.getLogger("bpmn_assistant")
logger.addHandler(logging.NullHandler())
logger.propagate = False
