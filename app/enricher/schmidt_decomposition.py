import logging
from collections.abc import Iterable
from dataclasses import dataclass
from math import log2
from typing import Any

import numpy as np
from qiskit import transpile
from qiskit.circuit import QuantumCircuit, QuantumRegister
from qiskit.circuit.library import Isometry, StatePreparation, UnitaryGate
from qiskit.exceptions import QiskitError
from qiskit.quantum_info import Operator, Statevector, schmidt_decomposition

logger = logging.getLogger(__name__)

DEFAULT_TOLERANCE = 1e-10
# Qiskit's two-qubit decomposition is only accurate to about 5e-5, wrong circuits are
# off by 0.1 or more (measured).
ACCURACY = 1e-4
MIN_STATE_VECTOR_LENGTH = 2
SEPARABLE_RANK = 1


@dataclass(frozen=True)
class SchmidtDecompositionResult:
    coefficients: list[float]
    u_vectors: list[list[complex]]
    v_vectors: list[list[complex]]
    rank: int
    entanglement_entropy: float
    is_separable: bool


def coerce_state_vector(raw_value: Any) -> np.ndarray:
    """Convert a raw input value into a normalized complex state vector."""
    if raw_value is None:
        raise RuntimeError("Schmidt decomposition needs a state vector input.")

    if isinstance(raw_value, Statevector):
        vector = np.asarray(raw_value.data, dtype=complex)

    elif isinstance(raw_value, str):
        parts = [
            part.strip()
            for part in raw_value.replace(";", ",").split(",")
            if part.strip() != ""
        ]
        values = [complex(part) for part in parts]
        vector = np.asarray(values, dtype=complex)

    elif isinstance(raw_value, Iterable) and not isinstance(
        raw_value, (bytes, bytearray)
    ):
        values = [complex(value) for value in raw_value]
        vector = np.asarray(values, dtype=complex)

    else:
        values = [complex(raw_value)]
        vector = np.asarray(values, dtype=complex)

    if vector.size < MIN_STATE_VECTOR_LENGTH:
        raise RuntimeError("State vector must contain at least 2 amplitudes.")

    if int(vector.size) & (int(vector.size) - 1) != 0:
        raise RuntimeError("State vector length must be a power of two.")

    norm = np.linalg.norm(vector)
    if norm == 0:
        raise RuntimeError("State vector has norm 0.")

    return vector / norm


def validate_qargs(num_qubits: int, qargs: list[int]) -> None:
    """Validate the subsystem indices used for Schmidt decomposition."""
    if not qargs:
        raise RuntimeError("qargs must contain at least one subsystem index.")

    if len(set(qargs)) != len(qargs):
        raise RuntimeError("qargs must not contain duplicate indices.")

    if any(qarg < 0 or qarg >= num_qubits for qarg in qargs):
        raise RuntimeError("qargs contains an index outside the state range.")

    if len(qargs) == num_qubits:
        raise RuntimeError("qargs must not contain all qubits.")


def analyze_schmidt_decomposition(
    raw_state_vector: Any,
    qargs: list[int],
    tolerance: float = DEFAULT_TOLERANCE,
) -> SchmidtDecompositionResult:
    """Analyze a bipartite pure quantum state using Schmidt decomposition."""
    if tolerance <= 0:
        raise RuntimeError("tolerance must be greater than 0.")

    vector = coerce_state_vector(raw_state_vector)
    num_qubits = int(vector.size).bit_length() - 1

    validate_qargs(num_qubits, qargs)

    state = Statevector(vector)
    decomposition = schmidt_decomposition(state, qargs)

    coefficients = [float(coefficient) for coefficient, _, _ in decomposition]
    u_vectors = [
        np.asarray(u_state.data, dtype=complex).tolist()
        for _, u_state, _ in decomposition
    ]
    v_vectors = [
        np.asarray(v_state.data, dtype=complex).tolist()
        for _, _, v_state in decomposition
    ]

    probabilities = [
        coefficient**2 for coefficient in coefficients if coefficient > tolerance
    ]
    rank = len(probabilities)
    entanglement_entropy = -sum(
        probability * log2(probability) for probability in probabilities
    )

    return SchmidtDecompositionResult(
        coefficients=coefficients,
        u_vectors=u_vectors,
        v_vectors=v_vectors,
        rank=rank,
        entanglement_entropy=entanglement_entropy,
        is_separable=rank == SEPARABLE_RANK,
    )


def _columns_circuit(unitary: np.ndarray, num_columns: int) -> QuantumCircuit:
    """
    Build the circuit with the fewest CNOTs that maps ``|j>`` to column ``j`` of the
    unitary for ``j < num_columns`` (a power of two). The other columns do not matter.
    """
    num_qubits = int(unitary.shape[0]).bit_length() - 1
    columns = unitary[:, :num_columns]
    gates = [UnitaryGate(unitary)]
    if num_columns == 1:
        gates.insert(0, StatePreparation(columns[:, 0]))
    elif num_columns < unitary.shape[0]:
        gates.insert(0, Isometry(columns, num_ancillas_zero=0, num_ancillas_dirty=0))

    circuits = []
    for gate in gates:
        circuit = QuantumCircuit(num_qubits)
        circuit.append(gate, circuit.qubits)
        try:
            circuit = transpile(circuit, basis_gates=["u", "cx"], optimization_level=0)
        except QiskitError:
            logger.warning("Qiskit could not decompose %s", gate.name, exc_info=True)
            continue

        # Qiskit may change the global phase and is rarely wrong for numerical reasons.
        actual = Operator(circuit).data[:, :num_columns]
        phase = float(np.angle(np.vdot(actual, columns)))
        circuit.global_phase += phase
        if np.allclose(actual * np.exp(1j * phase), columns, atol=ACCURACY, rtol=0):
            circuits.append(circuit)
        else:
            logger.warning("Qiskit decomposed %s inaccurately", gate.name)

    if not circuits:
        raise RuntimeError("Qiskit could not build an accurate circuit.")

    return min(circuits, key=lambda circuit: circuit.count_ops().get("cx", 0))


def schmidt_state_preparation(
    raw_state_vector: Any, register_name: str = "encoded", max_error: float = 0.0
) -> QuantumCircuit:
    """
    Build a circuit preparing the (normalized) state vector using Schmidt decomposition.

    The smallest Schmidt coefficients are left out, which needs fewer gates, as long as
    no measured probability changes by more than ``max_error`` (0 is exact).
    """
    vector = coerce_state_vector(raw_state_vector)
    num_qubits = int(vector.size).bit_length() - 1
    num_a = num_qubits // 2
    dim_a = 1 << num_a
    dim_b = 1 << (num_qubits - num_a)

    matrix = vector.reshape((dim_b, dim_a))
    u_b, coefficients, u_a_dagger = np.linalg.svd(matrix, full_matrices=True)

    # Each qubit pair linked by a CNOT doubles the number of possible coefficients.
    # The norm of the others is the trace distance to the exact state.
    num_pairs = 0
    tolerance = max(max_error, DEFAULT_TOLERANCE)
    while np.linalg.norm(coefficients[1 << num_pairs :]) > tolerance:
        num_pairs += 1
    num_kept = 1 << num_pairs

    qreg = QuantumRegister(num_qubits, register_name)
    circuit = QuantumCircuit(qreg, name="schmidt_state_preparation")
    qubits_a = list(qreg[:num_a])
    qubits_b = list(qreg[num_a:])

    if num_pairs > 0:
        kept = coefficients[:num_kept] / np.linalg.norm(coefficients[:num_kept])
        # Unitary with the coefficients as first column, QR may flip their sign.
        u_kept, _ = np.linalg.qr(kept.reshape(-1, 1), mode="complete")
        u_kept = u_kept * np.sign(u_kept[0, 0])
        circuit.append(_columns_circuit(u_kept, 1).to_gate(), qubits_a[:num_pairs])
        for qubit_a, qubit_b in zip(
            qubits_a[:num_pairs], qubits_b[:num_pairs], strict=True
        ):
            circuit.cx(qubit_a, qubit_b)

    if num_a > 0:
        circuit.append(_columns_circuit(u_a_dagger.T, num_kept).to_gate(), qubits_a)
    else:
        # A is empty, so the phase of u_a_dagger has to go into u_b
        u_b = u_b * u_a_dagger[0, 0]

    circuit.append(_columns_circuit(u_b, num_kept).to_gate(), qubits_b)

    return circuit
