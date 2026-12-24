import numpy as np
import pytest
from qiskit import qasm3
from qiskit.quantum_info import Statevector

from app.enricher import Constraints
from app.enricher.encode_value_handlers.schmidt import generate_schmidt_enrichment
from app.enricher.exceptions import EnricherException
from app.model.CompileRequest import EncodeValueNode
from app.model.data_types import ArrayType, FloatType
from app.model.exceptions import InputSizeMismatch, InputTypeMismatch
from app.openqasm3.printer import leqo_dumps

TWO_QUBITS = 2
THREE_QUBITS = 3
SIX_QUBITS = 6
TEN_QUBITS = 10


def _node(max_error: float | None = None) -> EncodeValueNode:
    return EncodeValueNode(
        id="schmidt-node",
        label=None,
        type="encode",
        encoding="schmidt",
        bounds=0,
        maxError=max_error,
    )


def _constraints(values: list[float]) -> Constraints:
    return Constraints(
        requested_inputs={0: ArrayType.with_size(1, len(values))},
        requested_input_values={0: values},
    )


def _prepares_state(implementation_str: str, expected: list[float]) -> bool:
    """
    Whether the implementation prepares the normalized state, up to a global phase
    (the global phase of the circuit is not exported to OpenQASM).
    """
    # qiskit.qasm3.loads needs the optional qiskit_qasm3_import package.
    pytest.importorskip("qiskit_qasm3_import")
    prepared = Statevector(qasm3.loads(implementation_str))
    return prepared.equiv(Statevector(np.array(expected) / np.linalg.norm(expected)))


def test_generate_schmidt_encoding_for_bell_state() -> None:
    result = generate_schmidt_enrichment(_node(), _constraints([1, 0, 0, 1]))
    implementation_str = leqo_dumps(result.enriched_node.implementation)

    assert 'include "stdgates.inc";' in implementation_str
    assert "qubit[2] encoded;" in implementation_str
    assert "@leqo.output 0" in implementation_str
    assert "let out = encoded;" in implementation_str
    assert result.meta_data.width == TWO_QUBITS
    assert result.meta_data.depth is not None
    assert _prepares_state(implementation_str, [1, 0, 0, 1])


def test_generate_schmidt_encoding_prepares_three_qubit_state() -> None:
    values = [0.5, -1.0, 0.0, 2.0, 1.5, 0.25, -0.75, 1.0]

    result = generate_schmidt_enrichment(_node(), _constraints(values))
    implementation_str = leqo_dumps(result.enriched_node.implementation)

    assert result.meta_data.width == THREE_QUBITS
    assert _prepares_state(implementation_str, values)


def test_generate_schmidt_encoding_fully_decomposes_large_state() -> None:
    ghz_state = [1.0] + [0.0] * (2**TEN_QUBITS - 2) + [1.0]

    result = generate_schmidt_enrichment(_node(), _constraints(ghz_state))
    implementation_str = leqo_dumps(result.enriched_node.implementation)

    assert "gate " not in implementation_str
    assert result.meta_data.width == TEN_QUBITS


def test_generate_schmidt_encoding_uses_max_error() -> None:
    constraints = _constraints((np.linspace(1, 2, 2**SIX_QUBITS) ** 3).tolist())

    default, exact, approximated = (
        leqo_dumps(
            generate_schmidt_enrichment(
                _node(max_error), constraints
            ).enriched_node.implementation
        )
        for max_error in (None, 0, 0.05)
    )

    assert default == exact
    assert approximated.count("cx ") < exact.count("cx ")


def test_generate_schmidt_encoding_rejects_non_array_input() -> None:
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32)},
        requested_input_values={0: [1, 0, 0, 1]},
    )

    with pytest.raises(InputTypeMismatch):
        generate_schmidt_enrichment(_node(), constraints)


def test_generate_schmidt_encoding_rejects_missing_constant_value() -> None:
    constraints = Constraints(requested_inputs={0: ArrayType.with_size(1, 4)})

    with pytest.raises(EnricherException, match="constant state vector"):
        generate_schmidt_enrichment(_node(), constraints)


def test_generate_schmidt_encoding_rejects_length_mismatch() -> None:
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, 8)},
        requested_input_values={0: [1, 0, 0, 1]},
    )

    with pytest.raises(InputSizeMismatch):
        generate_schmidt_enrichment(_node(), constraints)


def test_generate_schmidt_encoding_rejects_non_power_of_two_length() -> None:
    with pytest.raises(EnricherException, match="power of two"):
        generate_schmidt_enrichment(_node(), _constraints([1, 0, 0]))


def test_generate_schmidt_encoding_rejects_zero_vector() -> None:
    with pytest.raises(EnricherException, match="norm 0"):
        generate_schmidt_enrichment(_node(), _constraints([0, 0, 0, 0]))
