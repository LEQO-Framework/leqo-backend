import numpy as np
import pytest
from pydantic import ValidationError
from qiskit import qasm3
from qiskit.quantum_info import Operator
from sqlalchemy.ext.asyncio import AsyncEngine

from app.enricher import Constraints
from app.enricher.encode_value import EncodeValueEnricherStrategy
from app.enricher.encode_value_handlers.matrix import generate_matrix_enrichment
from app.model.CompileRequest import EncodeValueNode
from app.model.data_types import ArrayType, FloatType, QubitType
from app.model.exceptions import InputNull, InputSizeMismatch, InputTypeMismatch
from app.openqasm3.printer import leqo_dumps

FIVE_QUBITS = 5


def _node(time: float = 1.0) -> EncodeValueNode:
    return EncodeValueNode(
        id="matrix-node",
        label=None,
        type="encode",
        encoding="matrix",
        bounds=0,
        time=time,
    )


def _constraints(matrix: list[list[float]], register: int | None = None) -> Constraints:
    values = [value for row in matrix for value in row]
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, len(values))},
        requested_input_values={0: values},
    )
    if register is not None:
        constraints.requested_inputs[1] = QubitType(register)
    return constraints


def _series(hermitian: np.ndarray, time: float) -> np.ndarray:
    """
    e^(-iHt) as its power series, independent of the implementation.
    """
    result = term = np.eye(len(hermitian), dtype=complex)
    for k in range(1, 60):
        term = term @ (-1j * time * hermitian) / k
        result = result + term
    return result


def test_generate_matrix_encoding_for_pauli_x() -> None:
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, 4)},
        requested_input_values={0: [0, 1, 1, 0]},
    )

    result = generate_matrix_enrichment(_node(), constraints)
    implementation_str = leqo_dumps(result.enriched_node.implementation)

    assert 'include "stdgates.inc";' in implementation_str
    assert "qubit[1] encoded;" in implementation_str
    assert "@leqo.output 0" in implementation_str
    assert "let out = encoded;" in implementation_str
    assert result.meta_data.width == 1
    assert result.meta_data.depth is not None


def test_generate_matrix_encoding_fully_decomposes_large_matrix() -> None:
    matrix = np.eye(2**FIVE_QUBITS)
    matrix[-1, -1] = -1
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, matrix.size)},
        requested_input_values={0: matrix.flatten().tolist()},
    )

    result = generate_matrix_enrichment(_node(), constraints)
    implementation_str = leqo_dumps(result.enriched_node.implementation)

    assert "gate " not in implementation_str
    assert result.meta_data.width == FIVE_QUBITS


def test_generate_matrix_encoding_rejects_non_array_input() -> None:
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32)},
        requested_input_values={0: [0, 1, 1, 0]},
    )

    with pytest.raises(InputTypeMismatch):
        generate_matrix_enrichment(_node(), constraints)


def test_generate_matrix_encoding_rejects_missing_constant_value() -> None:
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, 4)},
    )

    with pytest.raises(
        RuntimeError,
        match=r"Matrix encoding requires a constant array input\.",
    ):
        generate_matrix_enrichment(_node(), constraints)


def test_generate_matrix_encoding_rejects_non_square_length() -> None:
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, 3)},
        requested_input_values={0: [1, 0, 0]},
    )

    with pytest.raises(RuntimeError, match=r"flat square matrix"):
        generate_matrix_enrichment(_node(), constraints)


def test_generate_matrix_encoding_rejects_non_power_of_two_dimension() -> None:
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, 9)},
        requested_input_values={0: [1, 0, 0, 0, 1, 0, 0, 0, 1]},
    )

    with pytest.raises(RuntimeError, match=r"2\^n x 2\^n"):
        generate_matrix_enrichment(_node(), constraints)


@pytest.mark.parametrize("time", [0.1, 1.0, 2.5])
@pytest.mark.parametrize(
    ("matrix", "hermitian"),
    [
        ([[0, 1], [1, 0]], [[0, 1], [1, 0]]),
        # Hermitian, but not unitary
        ([[2, 1], [1, 3]], [[2, 1], [1, 3]]),
        # not Hermitian
        (
            [[1, 2], [0, 3]],
            [[0, 0, 1, 2], [0, 0, 0, 3], [1, 0, 0, 0], [2, 3, 0, 0]],
        ),
    ],
)
def test_matrix_encoding_is_the_time_evolution(
    matrix: list[list[float]], hermitian: list[list[float]], time: float
) -> None:
    result = generate_matrix_enrichment(_node(time), _constraints(matrix))
    circuit = qasm3.loads(
        "\n".join(
            line
            for line in leqo_dumps(result.enriched_node.implementation).splitlines()
            if not line.startswith(("@leqo", "let "))
        )
    )

    expected = Operator(_series(np.array(hermitian), time))
    assert Operator(circuit).equiv(expected)
    assert result.meta_data.width == expected.num_qubits


def test_matrix_encoding_is_applied_to_the_connected_register() -> None:
    result = generate_matrix_enrichment(
        _node(), _constraints([[2, 1], [1, 3]], register=1)
    )
    code = leqo_dumps(result.enriched_node.implementation)

    assert "@leqo.input 1\nqubit[1] encoded;" in code
    assert "@leqo.output 0" in code


def test_matrix_encoding_without_register_has_no_input() -> None:
    result = generate_matrix_enrichment(_node(), _constraints([[2, 1], [1, 3]]))
    assert "@leqo.input" not in leqo_dumps(result.enriched_node.implementation)


def test_matrix_encoding_rejects_a_register_of_the_wrong_size() -> None:
    # not Hermitian, so the operation needs two qubits
    with pytest.raises(InputSizeMismatch):
        generate_matrix_enrichment(_node(), _constraints([[1, 2], [0, 3]], register=1))


def test_matrix_encoding_rejects_a_classical_register() -> None:
    constraints = _constraints([[2, 1], [1, 3]])
    constraints.requested_inputs[1] = FloatType(size=32)
    with pytest.raises(InputTypeMismatch):
        generate_matrix_enrichment(_node(), constraints)


@pytest.mark.parametrize("time", [0, -1, float("nan"), float("inf")])
def test_matrix_encoding_rejects_an_invalid_time(time: float) -> None:
    with pytest.raises(ValidationError):
        _node(time)


@pytest.mark.asyncio
async def test_matrix_encoding_requires_the_matrix(engine: AsyncEngine) -> None:
    constraints = Constraints(requested_inputs={1: QubitType(1)})
    with pytest.raises(InputNull):
        await EncodeValueEnricherStrategy(engine).enrich(_node(), constraints)
