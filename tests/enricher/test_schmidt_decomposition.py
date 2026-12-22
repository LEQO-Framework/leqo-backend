import numpy as np
import pytest
from qiskit import transpile
from qiskit.circuit import Gate, QuantumCircuit
from qiskit.exceptions import QiskitError
from qiskit.quantum_info import Statevector

from app.enricher import schmidt_decomposition
from app.enricher.schmidt_decomposition import (
    analyze_schmidt_decomposition,
    coerce_state_vector,
    schmidt_state_preparation,
    validate_qargs,
)

SEPARABLE_RANK = 1
BELL_STATE_RANK = 2
TWO_QUBITS = 2
FOUR_AMPLITUDES = 4

FIRST_QUBIT = 0
SECOND_QUBIT = 1
NEGATIVE_QUBIT = -1

ZERO_ENTROPY = 0.0
BELL_ENTROPY = 1.0
INVALID_TOLERANCE = 0
RANK_TOLERANCE = 1e-10
SMALL_AMPLITUDE = 1e-12
NORMALIZED_VECTOR_NORM = 1.0
ROUNDING = 1e-4


def test_product_state_is_separable() -> None:
    result = analyze_schmidt_decomposition([1, 0, 0, 0], qargs=[FIRST_QUBIT])

    assert result.rank == SEPARABLE_RANK
    assert result.is_separable is True
    assert np.isclose(result.entanglement_entropy, ZERO_ENTROPY)


def test_bell_state_is_entangled() -> None:
    bell_state = [1 / np.sqrt(TWO_QUBITS), 0, 0, 1 / np.sqrt(TWO_QUBITS)]

    result = analyze_schmidt_decomposition(bell_state, qargs=[FIRST_QUBIT])

    assert result.rank == BELL_STATE_RANK
    assert result.is_separable is False
    assert np.isclose(result.entanglement_entropy, BELL_ENTROPY)
    assert np.allclose(
        sorted(result.coefficients),
        [1 / np.sqrt(TWO_QUBITS), 1 / np.sqrt(TWO_QUBITS)],
    )


def test_state_vector_is_normalized() -> None:
    vector = coerce_state_vector([1, 1, 0, 0])

    assert np.isclose(np.linalg.norm(vector), BELL_ENTROPY)


def test_state_vector_accepts_string_input() -> None:
    vector = coerce_state_vector("1,0,0,1")

    assert vector.size == FOUR_AMPLITUDES
    assert np.isclose(np.linalg.norm(vector), BELL_ENTROPY)


def test_state_vector_accepts_semicolon_string_input() -> None:
    vector = coerce_state_vector("1;0;0;1")

    assert vector.size == FOUR_AMPLITUDES
    assert np.isclose(np.linalg.norm(vector), BELL_ENTROPY)


def test_rejects_missing_state_vector() -> None:
    with pytest.raises(RuntimeError, match="state vector input"):
        coerce_state_vector(None)


def test_rejects_too_short_state_vector() -> None:
    with pytest.raises(RuntimeError, match="at least 2 amplitudes"):
        coerce_state_vector([1])


def test_rejects_non_power_of_two_vector() -> None:
    with pytest.raises(RuntimeError, match="power of two"):
        coerce_state_vector([1, 0, 0])


def test_rejects_zero_vector() -> None:
    with pytest.raises(RuntimeError, match="norm 0"):
        coerce_state_vector([0, 0, 0, 0])


def test_validate_qargs_accepts_valid_partition() -> None:
    validate_qargs(num_qubits=TWO_QUBITS, qargs=[FIRST_QUBIT])


def test_rejects_empty_qargs() -> None:
    with pytest.raises(RuntimeError, match="at least one"):
        validate_qargs(num_qubits=TWO_QUBITS, qargs=[])


def test_rejects_duplicate_qargs() -> None:
    with pytest.raises(RuntimeError, match="duplicate"):
        validate_qargs(num_qubits=TWO_QUBITS, qargs=[FIRST_QUBIT, FIRST_QUBIT])


def test_rejects_qargs_out_of_range() -> None:
    with pytest.raises(RuntimeError, match="outside"):
        validate_qargs(num_qubits=TWO_QUBITS, qargs=[TWO_QUBITS])


def test_rejects_negative_qargs() -> None:
    with pytest.raises(RuntimeError, match="outside"):
        validate_qargs(num_qubits=TWO_QUBITS, qargs=[NEGATIVE_QUBIT])


def test_rejects_all_qubits_as_qargs() -> None:
    with pytest.raises(RuntimeError, match="all qubits"):
        validate_qargs(num_qubits=TWO_QUBITS, qargs=[FIRST_QUBIT, SECOND_QUBIT])


def test_rejects_invalid_tolerance() -> None:
    with pytest.raises(RuntimeError, match="tolerance"):
        analyze_schmidt_decomposition(
            [1, 0, 0, 0],
            qargs=[FIRST_QUBIT],
            tolerance=INVALID_TOLERANCE,
        )


def test_rank_uses_tolerance() -> None:
    almost_product_state = [1.0, 0.0, 0.0, SMALL_AMPLITUDE]

    result = analyze_schmidt_decomposition(
        almost_product_state,
        qargs=[FIRST_QUBIT],
        tolerance=RANK_TOLERANCE,
    )

    assert result.rank == SEPARABLE_RANK
    assert result.is_separable is True


def test_accepts_qiskit_statevector_input() -> None:
    state = Statevector([1, 0, 0, 0])

    result = analyze_schmidt_decomposition(state, qargs=[FIRST_QUBIT])

    assert result.rank == SEPARABLE_RANK
    assert result.is_separable is True
    assert np.isclose(result.entanglement_entropy, ZERO_ENTROPY)


def test_returns_orthonormal_u_and_v_vectors() -> None:
    bell_state = [1 / np.sqrt(TWO_QUBITS), 0, 0, 1 / np.sqrt(TWO_QUBITS)]

    result = analyze_schmidt_decomposition(bell_state, qargs=[FIRST_QUBIT])

    assert len(result.u_vectors) == BELL_STATE_RANK
    assert len(result.v_vectors) == BELL_STATE_RANK

    for vector in result.u_vectors + result.v_vectors:
        assert np.isclose(np.linalg.norm(vector), NORMALIZED_VECTOR_NORM)


@pytest.mark.parametrize(
    "state_vector",
    [
        pytest.param([0.6, 0.8], id="one-qubit"),
        pytest.param([1, 0, 0, 0], id="product-state"),
        pytest.param([1, 0, 0, 1], id="bell-state-unnormalized"),
        pytest.param([0, 1, 0, 0], id="basis-state"),
        pytest.param([1, -2, 3, 0, 0.5, 1, -1, 2], id="three-qubits"),
        pytest.param(
            [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 1], id="four-qubit-ghz"
        ),
        pytest.param("1,1,1,1", id="string-input"),
        # Qiskit changes the global phase of these
        pytest.param([-1, 0], id="negative-basis-state"),
        pytest.param([2, 0, 1, 0], id="phase-product-state"),
        pytest.param([-1, 0, 0, -1], id="phase-bell-state"),
        pytest.param([0] * 6 + [1] * 10, id="phase-four-qubits"),
    ],
)
def test_state_preparation_prepares_the_state(state_vector: object) -> None:
    circuit = schmidt_state_preparation(state_vector)

    assert np.allclose(
        Statevector(circuit).data,
        coerce_state_vector(state_vector),
    )


def test_state_preparation_prepares_random_complex_states() -> None:
    rng = np.random.default_rng(seed=7)

    for num_qubits in range(1, 6):
        size = 1 << num_qubits
        state_vector = rng.normal(size=size) + 1j * rng.normal(size=size)

        circuit = schmidt_state_preparation(state_vector)

        assert circuit.num_qubits == num_qubits
        assert np.allclose(
            Statevector(circuit).data,
            coerce_state_vector(state_vector),
        )


def test_state_preparation_uses_one_named_register() -> None:
    circuit = schmidt_state_preparation([1, 0, 0, 1], register_name="reg")

    assert [register.name for register in circuit.qregs] == ["reg"]
    assert circuit.num_qubits == TWO_QUBITS


def test_state_preparation_rejects_invalid_state_vector() -> None:
    with pytest.raises(RuntimeError, match="power of two"):
        schmidt_state_preparation([1, 0, 0])


def _cnots(circuit: QuantumCircuit) -> int:
    decomposed = transpile(circuit, basis_gates=["u", "cx"], optimization_level=0)
    return decomposed.count_ops().get("cx", 0)


def _state_with_coefficients(coefficients: list[float], num_qubits: int) -> np.ndarray:
    """Random complex state with the given Schmidt coefficients between its halves."""
    rng = np.random.default_rng(seed=3)
    dim_a = 1 << (num_qubits // 2)
    dim_b = (1 << num_qubits) // dim_a
    halves = [
        np.linalg.qr(rng.normal(size=(dim, dim)) + 1j * rng.normal(size=(dim, dim)))[0]
        for dim in (dim_b, dim_a)
    ]
    rank = len(coefficients)
    matrix = halves[0][:, :rank] @ np.diag(coefficients) @ halves[1][:, :rank].T
    return np.asarray(matrix.reshape(-1) / np.linalg.norm(coefficients))


@pytest.mark.parametrize("num_qubits", [4, 5, 6, 7])
@pytest.mark.parametrize("rank", [1, 2, 3, 4])
def test_state_preparation_leaves_out_zero_coefficients(
    num_qubits: int, rank: int
) -> None:
    state = _state_with_coefficients([1.0, 0.8, 0.5, 0.3][:rank], num_qubits)
    max_rank = 1 << (num_qubits // 2)
    full_rank = _state_with_coefficients(
        np.linspace(1.0, 0.5, max_rank).tolist(), num_qubits
    )

    circuit = schmidt_state_preparation(state)

    assert np.allclose(Statevector(circuit).data, state)
    if rank <= max_rank // 2:
        assert _cnots(circuit) < _cnots(schmidt_state_preparation(full_rank))


def test_state_preparation_of_product_state_does_not_link_the_halves() -> None:
    state = _state_with_coefficients([1.0], num_qubits=6)

    circuit = schmidt_state_preparation(state)

    half_a = set(circuit.qubits[:3])
    for instruction in circuit.data:
        qubits = set(instruction.qubits)
        assert qubits <= half_a or not qubits & half_a


def test_state_preparation_keeps_small_nonzero_coefficients() -> None:
    state = _state_with_coefficients([1.0, 1e-6], num_qubits=4)

    circuit = schmidt_state_preparation(state)

    assert np.allclose(Statevector(circuit).data, state, atol=1e-9, rtol=0)


class _FailingGate(Gate):
    """Gate that cannot be decomposed, as it happens for some Qiskit gates."""

    def __init__(self, columns: np.ndarray, **_: int) -> None:
        super().__init__("failing", int(np.log2(len(columns))), [])

    def _define(self) -> None:
        raise QiskitError("Input matrix is not unitary.")


class _WrongGate(_FailingGate):
    """Gate that silently prepares something else."""

    def _define(self) -> None:
        self.definition = QuantumCircuit(self.num_qubits)
        self.definition.h(0)


@pytest.mark.parametrize("gate", ["Isometry", "StatePreparation"])
@pytest.mark.parametrize("replacement", [_FailingGate, _WrongGate])
def test_state_preparation_uses_full_unitary_if_qiskit_gate_fails(
    monkeypatch: pytest.MonkeyPatch, gate: str, replacement: type[Gate]
) -> None:
    monkeypatch.setattr(schmidt_decomposition, gate, replacement)
    state = _state_with_coefficients([1.0, 0.5], num_qubits=6)

    circuit = schmidt_state_preparation(state)

    assert np.allclose(Statevector(circuit).data, state)


def test_state_preparation_builds_only_the_needed_columns(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = _state_with_coefficients([1.0, 0.5], num_qubits=6)
    needed_columns = _cnots(schmidt_state_preparation(state))

    monkeypatch.setattr(schmidt_decomposition, "Isometry", _FailingGate)
    full_unitaries = _cnots(schmidt_state_preparation(state))

    assert needed_columns < full_unitaries


def test_state_preparation_reports_if_no_circuit_is_accurate(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(schmidt_decomposition, "Isometry", _FailingGate)
    monkeypatch.setattr(schmidt_decomposition, "UnitaryGate", _WrongGate)
    state = _state_with_coefficients([1.0, 0.5], num_qubits=6)

    with pytest.raises(RuntimeError, match="accurate circuit"):
        schmidt_state_preparation(state)


def _trace_distance(circuit: QuantumCircuit, state: np.ndarray) -> float:
    overlap = abs(np.vdot(Statevector(circuit).data, state))
    return float(np.sqrt(max(0.0, 1 - overlap**2)))


@pytest.mark.parametrize("num_qubits", [2, 5, 6])
@pytest.mark.parametrize("max_error", [0.01, 0.05, 0.1, 0.3, 1.0])
def test_state_preparation_stays_within_max_error(
    num_qubits: int, max_error: float
) -> None:
    num_coefficients = 1 << (num_qubits // 2)
    state = _state_with_coefficients(
        [0.2**index for index in range(num_coefficients)], num_qubits
    )

    circuit = schmidt_state_preparation(state, max_error=max_error)

    assert _trace_distance(circuit, state) <= max_error + ROUNDING
    probabilities = np.abs(Statevector(circuit).data) ** 2
    assert np.max(np.abs(probabilities - np.abs(state) ** 2)) <= max_error + ROUNDING


def test_state_preparation_uses_the_max_error_for_a_smaller_circuit() -> None:
    # Leaving out the last two coefficients costs an error of 0.044, the last three 0.2.
    state = _state_with_coefficients([1.0, 0.2, 0.04, 0.02], num_qubits=6)

    exact, one_pair, no_pair = (
        schmidt_state_preparation(state, max_error=max_error)
        for max_error in (0.04, 0.05, 0.21)
    )

    assert np.allclose(Statevector(exact).data, state)
    assert _trace_distance(one_pair, state) == pytest.approx(0.0438, abs=1e-3)
    assert _trace_distance(no_pair, state) == pytest.approx(0.2005, abs=1e-3)
    assert _cnots(no_pair) < _cnots(one_pair) < _cnots(exact)
