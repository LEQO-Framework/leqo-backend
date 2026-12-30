import asyncio
import json
import os
import re
import xml.etree.ElementTree as ET
from functools import reduce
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
from app.pauli_sum import parse_pauli_sum
from app.transformation_manager import WorkflowProcessor
from app.transformation_manager.frontend_graph import FrontendGraph
from app.transformation_manager.parameter_optimization import (
    OptimizationLoop,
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


def test_max_iterations_of_the_node() -> None:
    node = VQENode.model_validate({**VQE, "maxIterations": 7})
    assert vqe_loop(node).max_evaluations == 7  # noqa: PLR2004


def _hamiltonian(observable: str, num_qubits: int) -> dict[str, Any]:
    return {
        **VQE,
        "problem": "Hamiltonian",
        "observable": observable,
        "numQubits": num_qubits,
    }


def test_workflow_of_hamiltonian() -> None:
    root = _workflow(_request(_hamiltonian("Z0Z1 - 0.5*Z0", 2)))
    assert "vqe_vqe_1_energy" in {element.get("id") for element in root.iter()}


def test_workflow_sets_measurement_basis() -> None:
    root = _workflow(_request(_hamiltonian("Z0 + 0.5*X0X1", 2)))
    script = next(
        script.text or ""
        for script in root.iter("{http://www.omg.org/spec/BPMN/20100524/MODEL}script")
        if "vqe_vqe_1_basis" in (script.text or "")
    )
    assert '"basis": "ZZ"' in script  # of the first circuit
    assert 'if (node.id == "vqe-1_vqe_measurement")' in script


def test_connected_blocks_are_not_part_of_the_loop() -> None:
    """The optimization runs only the VQE, the last run all connected blocks."""
    edges = [{"source": ["vqe-1", 0], "target": ["m", 0]}]
    root = _workflow(_request(VQE, MEASUREMENT, edges=edges))
    script = next(
        script.text or ""
        for script in root.iter("{http://www.omg.org/spec/BPMN/20100524/MODEL}script")
        if "VQE parameters" in (script.text or "")
    )
    models = [
        [node["id"] for node in json.loads(model)["nodes"]]
        for model in re.findall(r"parseText\('(.*)'\)", script)
    ]
    assert models == [["vqe-1", "vqe-1_vqe_measurement"], ["vqe-1", "m"]]


@pytest.mark.parametrize(
    ("node", "message"),
    [
        ({"id": "b", "type": "qft", "size": 3}, "need a measurement"),
        ({**VQE, "id": "b"}, "cannot be connected to another VQE"),
    ],
)
def test_unsupported_connected_blocks(node: dict[str, Any], message: str) -> None:
    edges = [{"source": ["vqe-1", 0], "target": ["b", 0]}]
    with pytest.raises(ProcessingException, match=message):
        _workflow(_request(VQE, node, edges=edges))


def test_invalid_edges_are_rejected() -> None:
    with pytest.raises(ValueError, match="'abc' is not a list of edges"):
        _workflow(_request({**VQE, "edges": "abc"}))


def _simulate(node: VQENode, basis: str, rng: np.random.Generator) -> str:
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
    for qubit, pauli in enumerate(basis):
        if pauli == "Y":
            circuit.sdg(qubit)
        if pauli in "XY":
            circuit.h(qubit)
    counts = rng.multinomial(1024, Statevector(circuit).probabilities())
    data = {hex(sample): int(count) for sample, count in enumerate(counts) if count}
    return json.dumps([{"result_type": "COUNTS", "data": data}])


def _service(loop: OptimizationLoop) -> Any:
    """The run_user_code function of the generated optimizer service."""
    os.environ.setdefault("CAMUNDA_ENDPOINT", "http://localhost:8080/engine-rest")
    code = generate_service_code(
        "optimizer",
        "topic",
        parse_python_implementation(optimizer_code(loop)),
    )
    namespace: dict[str, Any] = {"__name__": "leqo_service"}
    exec(compile(code, "service.py", "exec"), namespace)
    return namespace["run_user_code"]


def _optimize(node: VQENode) -> tuple[dict[str, Any], list[float]]:
    """
    Run the whole loop on the real VQE circuits.

    :return: outputs of the last iteration, best cost after each iteration
    """
    loop = vqe_loop(node)
    prefix = variable_prefix(loop)
    run = _service(loop)

    rng = np.random.default_rng(1)
    state = None
    costs = []
    basis = loop.bases[0] if loop.bases else ""
    for _ in range(loop.max_evaluations * max(1, len(loop.bases))):
        outputs = run(
            {"resultExecution": _simulate(node, basis, rng), prefix + "state": state}
        )
        basis = outputs.get(prefix + "basis", "")
        state = json.dumps(outputs[prefix + "state"])
        costs.append(outputs[prefix + "best_cost"])
        node = node.model_copy(update={"parameters": outputs[prefix + "parameters"]})
        if outputs[prefix + "converged"] or outputs[prefix + "max_iterations_reached"]:
            return outputs, costs
    pytest.fail("optimization did not stop")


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
    outputs, costs = _optimize(node)
    assert costs[-1] < costs[0]
    assert outputs["vqe_vqe_1_solution_value"] == optimum


def test_energy_of_measured_counts() -> None:
    """Qubit i is bit i of a sample, constants are added."""
    run = _service(
        vqe_loop(VQENode.model_validate(_hamiltonian("Z0 - 0.5*Z1 + 2*Z0Z1 + 3", 2)))
    )
    counts = {"0x0": 500, "0x1": 300, "0x2": 200}  # 0x1: only qubit 0 is 1
    result = json.dumps([{"result_type": "COUNTS", "data": counts}])
    z0, z1, z0z1 = 0.4, 0.6, 0.0
    assert run({"resultExecution": result})["vqe_vqe_1_energy"] == pytest.approx(
        z0 - 0.5 * z1 + 2 * z0z1 + 3
    )


@pytest.mark.parametrize("max_iterations", [1, 2, 5])
def test_final_measurement(max_iterations: int) -> None:
    """The best parameters are measured again, within the limit of iterations."""
    run = _service(vqe_loop(VQENode.model_validate(_hamiltonian("Z0", 1))))
    state = None
    parameters = []
    for iteration in range(1, max_iterations + 1):
        # faked results that get worse: energies -1, -0.8, -0.6, ...
        zeros = 100 * (iteration - 1)
        counts = {"0x0": zeros, "0x1": 1000 - zeros}
        outputs = run(
            {
                "resultExecution": json.dumps(
                    [{"result_type": "COUNTS", "data": counts}]
                ),
                "vqe_vqe_1_state": state,
                "vqe_vqe_1_maxIterations": str(max_iterations),
            }
        )
        state = json.dumps(outputs["vqe_vqe_1_state"])
        parameters.append(outputs["vqe_vqe_1_parameters"])
        assert outputs["vqe_vqe_1_evaluations"] == iteration
        assert outputs["vqe_vqe_1_max_iterations_reached"] == (
            iteration == max_iterations
        )

    # the first parameters are the best ones, the energy is the one measured at last
    assert parameters[-1] == "0.5,0.5"
    assert outputs["vqe_vqe_1_best_cost"] == -1
    last_energy = -1 + 0.2 * (max_iterations - 1)
    assert outputs["vqe_vqe_1_energy"] == pytest.approx(last_energy)


def test_evaluation_with_several_circuits() -> None:
    """The costs of all circuits are added, the parameters change afterwards."""
    node = VQENode.model_validate(_hamiltonian("3*X0 + 2*Y0 + Z0", 1))
    run = _service(vqe_loop(node))
    state = None
    results = []
    for ones in [0, 1000, 500, 0]:  # <X> = 1, <Y> = -1, <Z> = 0, next evaluation
        result = [{"result_type": "COUNTS", "data": {"0x0": 1000 - ones, "0x1": ones}}]
        outputs = run({"resultExecution": json.dumps(result), "vqe_vqe_1_state": state})
        state = json.dumps(outputs["vqe_vqe_1_state"])
        results.append(
            [
                outputs["vqe_vqe_1_" + name]
                for name in ("basis", "iteration", "circuits", "best_cost")
            ]
        )
        assert not outputs["vqe_vqe_1_converged"]
        first_parameters = outputs["vqe_vqe_1_parameters"] == "0.5,0.5"
        assert first_parameters == (outputs["vqe_vqe_1_circuits"] in {1, 2})

    assert vqe_loop(node).bases == ("X", "Y", "Z")
    assert results == [
        ["Y", 0, 1, None],
        ["Z", 0, 2, None],
        ["X", 1, 3, 1],
        ["Y", 1, 4, 1],
    ]


def test_full_circuit_runs_once_at_the_end() -> None:
    loop = vqe_loop(VQENode.model_validate(_hamiltonian("Z0", 1)), full_circuit=True)
    run = _service(loop)
    state = None
    done = []
    for ones in [900, 800, 700, 0]:  # start, optimizer, best again, full circuit
        result = json.dumps(
            [{"result_type": "COUNTS", "data": {"0x0": 1000 - ones, "0x1": ones}}]
        )
        outputs = run(
            {
                "resultExecution": result,
                "vqe_vqe_1_state": state,
                "vqe_vqe_1_maxIterations": "3",
            }
        )
        state = json.dumps(outputs["vqe_vqe_1_state"])
        done.append(
            (
                outputs["vqe_vqe_1_full_circuit"],
                outputs["vqe_vqe_1_max_iterations_reached"],
            )
        )

    assert done == [(False, False), (False, False), (True, False), (True, True)]
    # the result of the full circuit does not change the result of the optimization
    assert outputs["vqe_vqe_1_energy"] == pytest.approx(-0.4)
    assert outputs["vqe_vqe_1_evaluations"] == 3  # noqa: PLR2004
    assert outputs["vqe_vqe_1_parameters"] == "0.5,0.5"
    assert outputs["vqe_vqe_1_full_circuit_result"] == result


def _exact_energy(observable: str, num_qubits: int) -> float:
    """Smallest eigenvalue of the Hamiltonian matrix."""
    paulis = {
        "I": np.eye(2),
        "X": np.array([[0, 1], [1, 0]]),
        "Y": np.array([[0, -1j], [1j, 0]]),
        "Z": np.diag([1, -1]),
    }
    matrix = sum(
        coefficient * reduce(np.kron, [paulis[pauli] for pauli in term])
        for term, coefficient in parse_pauli_sum(observable, num_qubits).items()
    )
    return float(np.linalg.eigvalsh(matrix)[0])


@pytest.mark.parametrize("optimizer", ["COBYLA", "NELDER_MEAD", "SPSA"])
@pytest.mark.parametrize(
    ("observable", "num_qubits", "ansatz"),
    [
        ("Z0 - 0.5*Z1", 2, "HardwareEfficient"),
        ("0.3 - Z0", 1, "HardwareEfficient"),
        ("0.4*Z0 - 0.4*Z1 + 0.2*X0X1 - 1", 2, "HardwareEfficient"),
        ("Y0 + 0.5*Z0", 1, "RyRz"),
    ],
)
def test_optimization_of_hamiltonian(
    observable: str, num_qubits: int, ansatz: str, optimizer: str
) -> None:
    node = VQENode.model_validate(
        {
            **_hamiltonian(observable, num_qubits),
            "ansatz": ansatz,
            "optimizer": optimizer,
        }
    )
    outputs, _ = _optimize(node)
    exact = _exact_energy(observable, num_qubits)
    assert outputs["vqe_vqe_1_energy"] == pytest.approx(exact, abs=0.1)


def test_model_for_group_measures_all_qubits() -> None:
    """The model compiled in the loop is valid for the backend."""
    loop = vqe_loop(VQENode.model_validate(VQE))
    model = model_for_group(_request(VQE).model_dump(), {"vqe-1"}, loop)
    CompileRequest.model_validate(model)
    measurement = next(node for node in model["nodes"] if node["type"] == "measure")
    assert measurement["indices"] == [0, 1, 2]
