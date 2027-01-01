import cmath

import pytest
from qiskit import qasm3
from qiskit.quantum_info import Statevector

from app.enricher import Constraints
from app.enricher.exceptions import EnricherException
from app.enricher.qaoa import QAOAEnricherStrategy
from app.model.CompileRequest import QAOANode
from app.openqasm3.printer import leqo_dumps


@pytest.mark.asyncio
async def test_qaoa_maxcut_ansatz():
    """
    Tests if the QAOA Strategy correctly unrolls the Cost and Mixer
    Hamiltonians for a 3-node graph with 2 layers (p=2) using MaxCut.
    """
    node = QAOANode(
        id="qaoa-1",
        type="qaoa",
        p=2,
        problem="MaxCut",
        optimizer="COBYLA",
        edges="[[0,1], [1,2]]",
        gamma="0.5, 0.6",
        beta="0.2, 0.3",
        outputIdentifier="q_qaoa",
    )
    strategy = QAOAEnricherStrategy()
    results = strategy._enrich_impl(node, Constraints(requested_inputs={}))
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    assert "qubit[3] q_qaoa;" in qasm
    assert "h q_qaoa[0];" in qasm

    # Layer 0 MaxCut: standard ZZ coupling
    assert "cx q_qaoa[0], q_qaoa[1];" in qasm
    assert "rz(0.5) q_qaoa[1];" in qasm

    # Layer 1 MaxCut
    assert "rz(0.6) q_qaoa[1];" in qasm
    assert "rx(0.6) q_qaoa[2];" in qasm


@pytest.mark.asyncio
async def test_qaoa_max2sat_ansatz():
    """
    Tests if Max-2-SAT injects single-qubit bias rotations along with the
    interacting ZZ gate sequences.
    """
    node = QAOANode(
        id="qaoa-2",
        type="qaoa",
        p=1,
        problem="Max2SAT",
        optimizer="SPSA",
        edges="[[0,1]]",
        gamma="0.4",
        beta="0.1",
        outputIdentifier="q_sat",
    )
    strategy = QAOAEnricherStrategy()
    results = strategy._enrich_impl(node, Constraints(requested_inputs={}))
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    # Verify single qubit bias rotations exist for the nodes in the clauses
    assert "rz(0.4) q_sat[0];" in qasm
    assert "rz(0.4) q_sat[1];" in qasm

    # Verify coupling collection accompanies it
    assert "cx q_sat[0], q_sat[1];" in qasm
    assert "rz(0.4) q_sat[1];" in qasm


@pytest.mark.asyncio
async def test_qaoa_graph_coloring_ansatz():
    """
    Tests if Graph Coloring produces inverted negative interactions phase angles
    to accurately implement structural conflict penalties.
    """
    node = QAOANode(
        id="qaoa-3",
        type="qaoa",
        p=1,
        problem="GraphColoring",
        optimizer="NELDER_MEAD",
        edges="[[0,1]]",
        gamma="0.7",
        beta="0.25",
        outputIdentifier="q_color",
    )
    strategy = QAOAEnricherStrategy()
    results = strategy._enrich_impl(node, Constraints(requested_inputs={}))
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    assert "rz(-0.7) q_color[1];" in qasm


@pytest.mark.asyncio
async def test_qaoa_parameter_fallback():
    """
    Tests the fallback mechanisms of the QAOA Strategy:
    Missing/short gamma and beta lists should pad themselves to length `p`.
    """
    node = QAOANode(
        id="qaoa-edge",
        type="qaoa",
        p=3,
        problem="MaxCut",
        optimizer="COBYLA",
        edges="[[0,1]]",
        gamma="0.7",  # Only 1 value provided for 3 layers
        beta="",  # No values provided, fallback to default 0.2
        outputIdentifier="q_edge",
    )

    strategy = QAOAEnricherStrategy()
    results = strategy._enrich_impl(node, Constraints(requested_inputs={}))
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    # 1. Gamma padding:
    expected_gamma_count = 3
    assert qasm.count("rz(0.7)") == expected_gamma_count

    # 2. Beta defaulting and padding:
    # Empty beta list falls back to 0.2.
    # Mixer multiplies by 2.0 (0.2 * 2.0 = 0.4).
    # Applied to 2 qubits across 3 layers = 6 total rx(0.4) gates.
    assert "rx(0.4) q_edge[0];" in qasm

    expected_beta_count = 6
    assert qasm.count("rx(0.4)") == expected_beta_count


@pytest.mark.parametrize("edges", ["", "an_invalid_edge_string", "[[0,1,2]]"])
def test_qaoa_invalid_edges(edges: str):
    node = QAOANode(
        id="qaoa", p=1, optimizer="COBYLA", edges=edges, outputIdentifier="q"
    )
    with pytest.raises(EnricherException, match="edge"):
        QAOAEnricherStrategy()._enrich_impl(node, None)


@pytest.mark.asyncio
async def test_qaoa_max2sat_with_polarity_cnf():
    """
    Tests if Max-2-SAT supports DIMACS signed literals convention to declare
    variable polarities (e.g., negative integers invert the RZ rotation angles).
    """
    node = QAOANode(
        id="qaoa-polarity",
        type="qaoa",
        p=1,
        problem="Max2SAT",
        optimizer="SPSA",
        edges="[[1, -2]]",  # x0 OR NOT x1
        gamma="0.4",
        beta="0.1",
        outputIdentifier="q_polar",
    )
    strategy = QAOAEnricherStrategy()
    results = strategy._enrich_impl(node, Constraints(requested_inputs={}))
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    # (1) maps to positive rotation on qubit 0
    assert "rz(0.4) q_polar[0];" in qasm

    # (-2) maps to inverted negative rotation on qubit 1
    assert "rz(-0.4) q_polar[1];" in str(qasm)

    # sign_u * sign_v (1 * -1 = -1)
    assert "rz(-0.4) q_polar[1];" in qasm


# x3 has no couplings
QUBO_MATRIX = [
    [-1.0, 2.5, 0.0, 0.0],
    [-0.5, 1.0, -3.0, 0.0],
    [0.0, 0.0, 0.5, 0.0],
    [0.0, 0.0, 0.0, -2.0],
]


def qubo_node(p: int, gamma: str, beta: str) -> QAOANode:
    return QAOANode(
        id="qaoa-qubo",
        type="qaoa",
        p=p,
        problem="QUBO",
        optimizer="COBYLA",
        qubo=str(QUBO_MATRIX),
        gamma=gamma,
        beta=beta,
        outputIdentifier="q",
    )


def qubo_value(x: list[int]) -> float:
    n = len(QUBO_MATRIX)
    return sum(QUBO_MATRIX[i][j] * x[i] * x[j] for i in range(n) for j in range(n))


@pytest.mark.asyncio
@pytest.mark.parametrize(("goal", "sign"), [("minimize", 1), ("maximize", -1)])
async def test_qaoa_qubo_cost_layer_has_qubo_phases(goal: str, sign: int):
    """
    Tests if the QUBO cost layer applies the phase exp(-i gamma f(x) / 2) to every basis state |x>,
    up to a global phase, so that the circuit encodes the weights and linear terms of the QUBO.
    The scale is 2, as the largest Ising coefficient is h_3 = 1.
    The goal "maximize" uses -f(x).
    """
    gamma = 0.3
    strategy = QAOAEnricherStrategy()
    results = strategy._enrich_impl(
        qubo_node(1, str(gamma), "0").model_copy(update={"goal": goal}),
        Constraints(requested_inputs={}),
    )
    circuit = qasm3.loads(leqo_dumps(results[0].enriched_node.implementation))
    amplitudes = Statevector(circuit).data

    n = len(QUBO_MATRIX)
    for k, amplitude in enumerate(amplitudes):
        x = [(k >> i) & 1 for i in range(n)]
        expected = cmath.exp(
            -1j * gamma * sign * (qubo_value(x) - qubo_value([0] * n)) / 2
        )
        assert amplitude / amplitudes[0] == pytest.approx(expected)


@pytest.mark.asyncio
async def test_qaoa_qubo_gate_structure():
    """
    Tests if every QUBO layer has one ZZ interaction per coupling, one RZ per local field
    and the mixer rx(2 beta).
    """
    layers = 2
    strategy = QAOAEnricherStrategy()
    results = strategy._enrich_impl(
        qubo_node(layers, "0.5, 0.6", "0.2, 0.3"), Constraints(requested_inputs={})
    )
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    assert "qubit[4] q;" in qasm
    assert qasm.count("cx ") == 2 * 2 * layers
    # J_01 = 2 / 4, scale 2 -> rz(2 * 0.5 * 0.5 / 2)
    assert "rz(0.25) q[1];" in qasm
    # h_0 = 1 / 2 - 2 / 4 = 0 needs no gate, h_1 = -1 / 2 - 2 / 4 + 3 / 4,
    # h_2 = -1 / 4 + 3 / 4 and h_3 = 2 / 2
    assert qasm.count("rz(") == (2 + 3) * layers
    assert "rx(0.4) q[0];" in qasm
    assert "rx(0.6) q[2];" in qasm


def test_qaoa_qubo_rejects_malformed_input():
    node = qubo_node(1, "", "").model_copy(update={"qubo": "[[1, 2], [3]]"})
    with pytest.raises(EnricherException, match="must be square"):
        QAOAEnricherStrategy()._enrich_impl(node, Constraints(requested_inputs={}))


@pytest.mark.parametrize(
    ("edges", "angles"), [("[[1,1]]", [0.4, 0.4]), ("[[1,-1]]", [0.4, -0.4])]
)
def test_qaoa_max2sat_same_variable_twice(edges: str, angles: list[float]):
    node = QAOANode(
        id="qaoa",
        p=1,
        problem="Max2SAT",
        optimizer="COBYLA",
        edges=edges,
        gamma="0.4",
        outputIdentifier="q",
    )
    results = QAOAEnricherStrategy()._enrich_impl(node, None)
    qasm = leqo_dumps(results[0].enriched_node.implementation)

    assert "cx" not in qasm
    for angle in angles:
        assert f"rz({angle}) q[0];" in qasm
