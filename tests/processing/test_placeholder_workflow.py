import asyncio
import json
import re
import xml.etree.ElementTree as ET

from app.enricher import Enricher
from app.model.CompileRequest import CompileRequest
from app.transformation_manager import WorkflowProcessor
from app.transformation_manager.frontend_graph import FrontendGraph

IMPLEMENTATION = """OPENQASM 3.1;
@leqo.input 0
qubit[2] q;
@note "it's $x \\n"
@leqo.output 0
let out = q;
"""


def test_placeholder_model_is_escaped() -> None:
    """The model in the script is the same as in the request."""
    request = CompileRequest.model_validate(
        {
            "metadata": {
                "version": "1.0.0",
                "name": "placeholder",
                "description": "",
                "author": "",
            },
            "compilation_target": "workflow",
            "nodes": [
                {"id": "n", "type": "int", "bitSize": 2, "value": "myValue"},
                {"id": "e", "type": "encode", "encoding": "basis", "bounds": 0},
                {"id": "i", "type": "implementation", "implementation": IMPLEMENTATION},
            ],
            "edges": [
                {"source": ["n", 0], "target": ["e", 0]},
                {"source": ["e", 0], "target": ["i", 0]},
            ],
        }
    )
    graph = FrontendGraph.create(request.nodes, request.edges)
    workflow = WorkflowProcessor(
        Enricher(), graph, request.metadata, result="", original_request=request
    )
    root = ET.fromstring(asyncio.run(workflow.process()) or "")

    script = next(
        el.text for el in root.iter() if "def modelStr = '" in (el.text or "")
    )
    literal = re.search(r"def modelStr = '((?:[^'\\]|\\.)*)'\n", script or "")
    assert literal is not None
    model = json.loads(re.sub(r"\\(.)", r"\1", literal[1]))
    assert model["nodes"][2]["implementation"] == IMPLEMENTATION
