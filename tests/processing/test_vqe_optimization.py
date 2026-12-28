import asyncio
import json
import os
import re
import xml.etree.ElementTree as ET
from typing import Any

import numpy as np
import pytest
from openqasm3.ast import QuantumGate
from qiskit import QuantumCircuit
from qiskit.quantum_info import Statevector

from app.enricher import Enricher
from app.enricher.vqe import VQEEnricherStrategy
from app.model.CompileRequest import CompileRequest, VQENode
from app.openqasm3.printer import leqo_dumps
from app.transformation_manager import WorkflowProcessor
from app.transformation_manager.frontend_graph import FrontendGraph
from app.transformation_manager.parameter_optimization import (
    find_optimization_loop,
    max_iterations_variable,
    model_for_group,
    optimizer_code,
    variable_prefix,
    vqe_loop,
)
from app.transformation_manager.python_service import (
    generate_service_code,
    parse_python_implementation,
)
from app.transformation_manager.utils import ProcessingException

VQE = {
    "id": "vqe-1",
    "type": "vqe",
    "problem": "MaxCut",
    "edges": "[[0, 1], [1, 2]]",
    "ansatz": "HardwareEfficient",
    "layers": 1,
    "parameters": "",
    "optimizer": "COBYLA",
}
MEASUREMENT = {"id": "m", "type": "measure", "indices": [0, 1, 2]}


def _request(*nodes: dict[str, Any], edges: list[Any] | None = None) -> CompileRequest:
    return CompileRequest.model_validate(
        {
            "metadata": {
                "version": "1.0.0",
                "name": "vqe",
                "description": "",
                "author": "",
            },
            "compilation_target": "workflow",
            "nodes": list(nodes),
            "edges": edges or [],
        }
    )


def _workflow(request: CompileRequest) -> ET.Element:
    graph = FrontendGraph.create(request.nodes, request.edges)
    workflow = WorkflowProcessor(
        Enricher(), graph, request.metadata, result="", original_request=request
    )
    bpmn = asyncio.run(workflow.process())
    assert bpmn, "BPMN generation failed"
    return ET.fromstring(bpmn)


def test_workflow_contains_optimization_loop() -> None:
    root = _workflow(_request(VQE))
    names = {element.get("name") for element in root.iter()}
    assert {"Set VQE Parameters", "Optimize VQE Parameters (COBYLA)"} <= names

    loop = vqe_loop(VQENode.model_validate(VQE))
    fields = {
        field.get("id"): field
        for field in root.iter("{http://camunda.org/schema/1.0/bpmn}formField")
    }
    assert fields[max_iterations_variable(loop)].get("defaultValue") == "100"
    prefix = variable_prefix(loop)
    assert {prefix + "parameters", prefix + "partition"} <= fields.keys()


def test_max_evaluations_grow_with_the_angles() -> None:
    node = VQENode.model_validate({**VQE, "ansatz": "RyRz", "layers": 2})
    assert vqe_loop(node).max_evaluations == 10 * 18


def test_hamiltonian_has_no_loop_yet() -> None:
    node = {**VQE, "problem": "Hamiltonian", "observable": "Z0", "numQubits": 1}
    assert find_optimization_loop([node]) is None


def test_connected_blocks_are_rejected() -> None:
    edges = [{"source": ["vqe-1", 0], "target": ["m", 0]}]
    with pytest.raises(ProcessingException, match="connected to the output of VQE"):
        _workflow(_request(VQE, MEASUREMENT, edges=edges))


def test_invalid_edges_are_rejected() -> None:
    with pytest.raises(ValueError, match="'abc' is not a list of edges"):
        _workflow(_request({**VQE, "edges": "abc"}))


def _simulate(node: VQENode, rng: np.random.Generator) -> str:
    """Measured counts of the VQE circuit, returned like the results of qunicorn."""
    program = VQEEnricherStrategy()._enrich_impl(node, None)[0].enriched_node
    qasm = leqo_dumps(program.implementation)
    size = re.search(r"qubit\[(\d+)\]", qasm)
    assert size is not None
    circuit = QuantumCircuit(int(size[1]))
    for gate in program.implementation.statements:
        if isinstance(gate, QuantumGate):
            qubits = [qubit.indices[0][0].value for qubit in gate.qubits]
            arguments = [float(leqo_dumps(argument)) for argument in gate.arguments]
            getattr(circuit, gate.name.name)(*arguments, *qubits)
    counts = rng.multinomial(1024, Statevector(circuit).probabilities())
    data = {hex(sample): int(count) for sample, count in enumerate(counts) if count}
    return json.dumps([{"result_type": "COUNTS", "data": data}])


@pytest.mark.parametrize("optimizer", ["COBYLA", "NELDER_MEAD", "SPSA"])
@pytest.mark.parametrize(
    ("problem", "edges", "ansatz", "optimum"),
    [
        ("MaxCut", "[[0, 1], [1, 2], [2, 3], [3, 0], [0, 2]]", "HardwareEfficient", 4),
        ("MaxCut", "[[0, 1], [1, 2]]", "RyRz", 2),
        ("Max2SAT", "[[1, 2], [-1, 2], [1, -2], [-1, -3]]", "HardwareEfficient", 4),
        ("Max2SAT", "[[0, 1], [1, 2]]", "HardwareEfficient", 2),
        ("GraphColoring", "[[0, 1], [1, 2], [2, 3]]", "HardwareEfficient", 0),
    ],
)
def test_optimization_of_simulated_vqe(
    problem: str, edges: str, ansatz: str, optimum: int, optimizer: str
) -> None:
    """The whole loop on the real VQE circuits."""
    node = VQENode.model_validate(
        {
            **VQE,
            "problem": problem,
            "edges": edges,
            "ansatz": ansatz,
            "optimizer": optimizer,
        }
    )
    num_angles = len(vqe_loop(node).parameters["parameters"])
    node.parameters = ",".join(["0.5"] * num_angles)
    loop = vqe_loop(node)
    prefix = variable_prefix(loop)
    os.environ.setdefault("CAMUNDA_ENDPOINT", "http://localhost:8080/engine-rest")
    code = generate_service_code(
        "optimizer", "topic", parse_python_implementation(optimizer_code(loop))
    )
    namespace: dict[str, Any] = {"__name__": "leqo_service"}
    exec(compile(code, "service.py", "exec"), namespace)

    rng = np.random.default_rng(1)
    state = None
    costs = []
    for _ in range(loop.max_evaluations):
        outputs = namespace["run_user_code"](
            {
                "resultExecution": _simulate(node, rng),
                prefix + "state": state,
            }
        )
        state = json.dumps(outputs[prefix + "state"])
        costs.append(outputs[prefix + "best_cost"])
        node = node.model_copy(update={"parameters": outputs[prefix + "parameters"]})
        if outputs[prefix + "converged"] or outputs[prefix + "max_iterations_reached"]:
            break
    else:
        pytest.fail("optimization did not stop")

    assert costs[-1] < costs[0]
    assert outputs[prefix + "solution_value"] == optimum


def test_model_for_group_measures_all_qubits() -> None:
    """The model compiled in the loop is valid for the backend."""
    loop = vqe_loop(VQENode.model_validate(VQE))
    model = model_for_group(_request(VQE).model_dump(), {"vqe-1"}, loop)
    CompileRequest.model_validate(model)
    measurement = next(node for node in model["nodes"] if node["type"] == "measure")
    assert measurement["indices"] == [0, 1, 2]
