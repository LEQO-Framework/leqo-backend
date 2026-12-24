from types import SimpleNamespace

import numpy as np
import pytest
from pydantic import ValidationError
from qiskit.circuit import Gate
from qiskit.exceptions import QiskitError
from qiskit.quantum_info import Statevector

from app.enricher import Constraints
from app.enricher.encode_value_handlers.amplitude import (
    amplitude_state_preparation,
    generate_amplitude_enrichment,
)
from app.model import CompileRequest, data_types
from app.model.exceptions import InputSizeMismatch, InputTypeMismatch


def _amplitude_node(
    bounds: int = 0, max_error: float | None = None
) -> CompileRequest.EncodeValueNode:
    return CompileRequest.EncodeValueNode(
        id="amplitude-node",
        encoding="amplitude",
        bounds=bounds,
        maxError=max_error,
    )


class _FailingGate(Gate):
    """Gate that cannot be decomposed, as it happens for some qclib gates."""

    def __init__(self, params: list[complex], **_: object) -> None:
        super().__init__("failing", int(np.log2(len(params))), [])

    def _define(self) -> None:
        raise QiskitError("failed to diagonalize M2")


def _smooth_curve(num_qubits: int) -> np.ndarray:
    x = np.linspace(0, 1, 2**num_qubits)
    vector = 1 + 2 * x - 5 * x**2 + 4 * x**3
    return vector / np.linalg.norm(vector)


def _constraints(
    requested_input: data_types.LeqoSupportedType,
    values: list[float] | None,
) -> Constraints:
    requested_input_values = {}
    if values is not None:
        requested_input_values[0] = SimpleNamespace(values=values)

    return Constraints(
        requested_inputs={0: requested_input},
        requested_input_values=requested_input_values,
    )


def test_amplitude_encoding_rejects_float_input() -> None:
    node = _amplitude_node()
    constraints = _constraints(
        data_types.FloatType(size=32),
        [1.0, 0.0],
    )

    with pytest.raises(InputTypeMismatch):
        generate_amplitude_enrichment(node, constraints)


def test_amplitude_encoding_rejects_array_length_mismatch() -> None:
    node = _amplitude_node()
    constraints = _constraints(
        data_types.ArrayType(
            element_type=data_types.FloatType(size=32),
            length=4,
        ),
        [1.0, 0.0],
    )

    with pytest.raises(InputSizeMismatch):
        generate_amplitude_enrichment(node, constraints)


def test_amplitude_encoding_rejects_zero_vector() -> None:
    node = _amplitude_node()
    constraints = _constraints(
        data_types.ArrayType(
            element_type=data_types.FloatType(size=32),
            length=2,
        ),
        [0.0, 0.0],
    )

    with pytest.raises(RuntimeError, match="norm 0"):
        generate_amplitude_enrichment(node, constraints)


def test_amplitude_encoding_rejects_values_outside_bounds() -> None:
    node = _amplitude_node(bounds=1)
    constraints = _constraints(
        data_types.ArrayType(
            element_type=data_types.FloatType(size=32),
            length=2,
        ),
        [1.2, 0.0],
    )

    with pytest.raises(RuntimeError, match=r"\[0, 1\]"):
        generate_amplitude_enrichment(node, constraints)


def test_amplitude_encoding_generates_state_preparation_result() -> None:
    node = _amplitude_node()
    constraints = _constraints(
        data_types.ArrayType(
            element_type=data_types.FloatType(size=32),
            length=2,
        ),
        [1.0, 0.0],
    )

    result = generate_amplitude_enrichment(node, constraints)

    assert result.meta_data.width == 1
    assert result.meta_data.depth is not None
    assert result.enriched_node is not None


@pytest.mark.parametrize(
    "vector",
    [
        [0.6, 0.8],
        [0, 1],
        [1, 0, 0, 1],
        [0, 0, 0, 1, 0, 0, 0, 0],
        [1, -2, 3, -4, 5, -6, 7, -8],
        _smooth_curve(6),
    ],
)
def test_amplitude_encoding_is_exact_without_max_error(vector: list[float]) -> None:
    state = np.asarray(vector, dtype=float)
    state = state / np.linalg.norm(state)

    circuit = amplitude_state_preparation(state)

    assert abs(np.vdot(state, Statevector(circuit).data)) ** 2 == pytest.approx(1)


@pytest.mark.parametrize("max_error", [0.01, 0.05, 0.1, 0.2])
def test_amplitude_encoding_stays_within_max_error(max_error: float) -> None:
    state = _smooth_curve(6)

    circuit = amplitude_state_preparation(state, max_error)

    prepared = Statevector(circuit).data
    fidelity = abs(np.vdot(state, prepared)) ** 2
    assert 1 - fidelity <= max_error**2 + 1e-12
    assert np.max(np.abs(np.abs(prepared) ** 2 - state**2)) <= max_error


@pytest.mark.parametrize("num_qubits", [1, 2, 5])
def test_amplitude_encoding_falls_back_to_schmidt_circuit(
    num_qubits: int, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        "app.enricher.encode_value_handlers.amplitude.BaaLowRankInitialize",
        _FailingGate,
    )
    state = _smooth_curve(num_qubits)

    circuit = amplitude_state_preparation(state, max_error=0.1)

    assert abs(np.vdot(state, Statevector(circuit).data)) ** 2 == pytest.approx(1)
    assert set(circuit.count_ops()) <= {"u", "cx"}
    assert "qclib failed" in caplog.text


def test_amplitude_encoding_max_error_reduces_depth() -> None:
    values = _smooth_curve(6).tolist()
    constraints = _constraints(
        data_types.ArrayType(
            element_type=data_types.FloatType(size=32),
            length=len(values),
        ),
        values,
    )

    exact = generate_amplitude_enrichment(_amplitude_node(), constraints)
    zero_error = generate_amplitude_enrichment(
        _amplitude_node(max_error=0), constraints
    )
    approximated = generate_amplitude_enrichment(
        _amplitude_node(max_error=0.05), constraints
    )

    assert exact.meta_data.depth is not None
    assert approximated.meta_data.depth is not None
    assert approximated.meta_data.depth < exact.meta_data.depth
    assert zero_error.meta_data.depth == exact.meta_data.depth


@pytest.mark.parametrize("max_error", [-0.1, 1.1])
def test_amplitude_encoding_rejects_invalid_max_error(max_error: float) -> None:
    with pytest.raises(ValidationError):
        _amplitude_node(max_error=max_error)
