import pytest
from pydantic import ValidationError

from app.enricher import Constraints
from app.enricher.exceptions import EnricherException
from app.enricher.vqe import VQEEnricherStrategy
from app.model.CompileRequest import VQENode
from app.openqasm3.printer import leqo_dumps


@pytest.mark.asyncio
async def test_vqe_ansatz_generation():
    """
    Tests if the VQE Strategy unrolls a Hardware-Efficient Ansatz for 2 qubits
    with 1 layer, using exact parameters.
    """
    node = VQENode(
        id="vqe-1",
        type="vqe",
        numQubits=2,
        ansatz="HardwareEfficient",
        layers=1,
        parameters="1.5, 2.5, 3.5, 4.5",  # 2 qubits * (1 + 1) layers = 4 required params
        observable="Z0Z1",
        optimizer="COBYLA",
        outputIdentifier="vqe_reg",
    )
    strategy = VQEEnricherStrategy()
    results = strategy._enrich_impl(node, Constraints(requested_inputs={}))
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    assert "qubit[2] vqe_reg;" in qasm

    assert "@leqo.optimizer COBYLA" in qasm
    assert '@leqo.observable "Z0Z1"' in qasm

    # Initial rotation layer
    assert "ry(1.5) vqe_reg[0];" in qasm
    assert "ry(2.5) vqe_reg[1];" in qasm

    # Entanglement chain
    assert "cx vqe_reg[0], vqe_reg[1];" in qasm

    # Next rotation layer
    assert "ry(3.5) vqe_reg[0];" in qasm
    assert "ry(4.5) vqe_reg[1];" in qasm

    # depth calculation: 1 + p * n -> 1 + 1 * 2 = 3
    assert results[0].meta_data.depth == 3  # noqa: PLR2004


@pytest.mark.asyncio
async def test_vqe_no_params_fallback():
    """
    Tests if providing NO parameters generates a fully 0.5 padded circuit.
    """
    node = VQENode(
        id="vqe-2",
        type="vqe",
        numQubits=3,
        ansatz="HardwareEfficient",
        layers=2,
        parameters="",
        observable="Z0",
        optimizer="COBYLA",
        outputIdentifier="vqe_reg",
    )
    strategy = VQEEnricherStrategy()
    results = strategy._enrich_impl(node, Constraints(requested_inputs={}))
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    # 3 Qubits, 2 Layers = 3 * (2+1) = 9 parameters expected.
    expected_param_count = 9
    assert qasm.count("ry(0.5)") == expected_param_count

    # Depth check: 1 + 2 * 3 = 7
    assert results[0].meta_data.depth == 7  # noqa: PLR2004


@pytest.mark.asyncio
async def test_vqe_malformed_params_error():
    """
    Tests if providing an incorrect number of parameters raises an EnricherException.
    """
    node = VQENode(
        id="vqe-3",
        type="vqe",
        numQubits=2,
        ansatz="HardwareEfficient",
        layers=1,
        parameters="1.5, 2.5",  # Only 2 provided, 4 expected
        observable="Z0Z1",
        optimizer="COBYLA",
        outputIdentifier="vqe_reg",
    )
    strategy = VQEEnricherStrategy()
    with pytest.raises(EnricherException, match="Malformed parameters"):
        strategy._enrich_impl(node, Constraints(requested_inputs={}))


@pytest.mark.asyncio
async def test_vqe_unsupported_ansatz_error():
    """
    Tests if providing an unsupported ansatz raises an EnricherException via the dispatcher.
    """
    node = VQENode(
        id="vqe-4",
        type="vqe",
        numQubits=2,
        ansatz="UCCSD",
        layers=1,
        parameters="",
        observable="Z0Z1",
        optimizer="COBYLA",
        outputIdentifier="vqe_reg",
    )
    strategy = VQEEnricherStrategy()
    with pytest.raises(EnricherException, match="is currently not supported"):
        strategy._enrich_impl(node, Constraints(requested_inputs={}))


def _node(**fields: object) -> VQENode:
    return VQENode.model_validate(
        {
            "id": "vqe-5",
            "numQubits": 2,
            "ansatz": "HardwareEfficient",
            "layers": 1,
            "parameters": "",
            "observable": "Z0Z1",
            "optimizer": "COBYLA",
            **fields,
        }
    )


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"observable": "hello Q9"}, "Invalid Hamiltonian"),
        ({"observable": "Z7"}, "uses qubit 7"),
        ({"observable": ""}, "Hamiltonian is empty"),
        ({"numQubits": None}, "number of qubits"),
        ({"problem": "MaxCut"}, "MaxCut needs a list of edges"),
        ({"parameters": "nan, 1, 1, 1"}, "not a list of angles"),
        ({"parameters": "1, inf, 1, 1"}, "not a list of angles"),
        ({"ansatz": "RyRz", "parameters": "1, 1, 1, 1"}, "Expected 8 parameters"),
    ],
)
def test_vqe_invalid_input_error(fields: dict[str, str], message: str) -> None:
    with pytest.raises(EnricherException, match=message):
        VQEEnricherStrategy()._enrich_impl(
            _node(**fields), Constraints(requested_inputs={})
        )


def test_vqe_unknown_optimizer_error() -> None:
    with pytest.raises(ValidationError, match="optimizer"):
        _node(optimizer="foo bar")


@pytest.mark.parametrize(
    ("problem", "edges", "num_qubits"),
    [
        ("MaxCut", "[[0,1], [1,2]]", 3),
        ("GraphColoring", "[0,1],[1,3]", 4),
        ("Max2SAT", "[[0,1], [1,2]]", 3),
        ("Max2SAT", "[[1,-2], [2,3]]", 3),
    ],
)
def test_vqe_graph_problem(problem: str, edges: str, num_qubits: int) -> None:
    """The number of qubits comes from the edges, not from the Hamiltonian fields."""
    node = _node(problem=problem, edges=edges, numQubits=7, observable="old text")
    result = VQEEnricherStrategy()._enrich_impl(node, None)[0]
    qasm = leqo_dumps(result.enriched_node.implementation)

    assert f"qubit[{num_qubits}] vqe_reg;" in qasm
    assert qasm.count("ry(") == 2 * num_qubits
    assert "@leqo.observable" not in qasm


def test_vqe_qubo() -> None:
    """Every variable gets a qubit, also x1 without couplings."""
    qubo = "[[-1, 0, 2], [0, 3, 0], [0, 0, -1]]"
    node = _node(problem="QUBO", qubo=qubo, numQubits=7, observable="old text")
    result = VQEEnricherStrategy()._enrich_impl(node, None)[0]
    qasm = leqo_dumps(result.enriched_node.implementation)

    assert "qubit[3] vqe_reg;" in qasm
    assert "@leqo.observable" not in qasm


def test_vqe_qubo_rejects_malformed_input() -> None:
    node = _node(problem="QUBO", qubo="[[1, 2], [3]]")
    with pytest.raises(EnricherException, match="must be square"):
        VQEEnricherStrategy()._enrich_impl(node, None)


def test_vqe_ryrz_ansatz() -> None:
    """Every rotation layer has all Ry gates first, then all Rz gates."""
    node = _node(ansatz="RyRz", parameters="1, 2, 3, 4, 5, 6, 7, 8")
    result = VQEEnricherStrategy()._enrich_impl(node, None)[0]
    qasm = leqo_dumps(result.enriched_node.implementation)

    gates = [line for line in qasm.splitlines() if line.startswith(("r", "cx"))]
    assert gates == [
        "ry(1.0) vqe_reg[0];",
        "ry(2.0) vqe_reg[1];",
        "rz(3.0) vqe_reg[0];",
        "rz(4.0) vqe_reg[1];",
        "cx vqe_reg[0], vqe_reg[1];",
        "ry(5.0) vqe_reg[0];",
        "ry(6.0) vqe_reg[1];",
        "rz(7.0) vqe_reg[0];",
        "rz(8.0) vqe_reg[1];",
    ]
    assert result.meta_data.depth == 5  # noqa: PLR2004
