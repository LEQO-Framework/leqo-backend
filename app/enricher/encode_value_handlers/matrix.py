"""
Matrix encoding as defined by Weigold et al., "Encoding patterns for quantum algorithms"
(https://doi.org/10.1049/qtc2.12032): a matrix A is represented as the operation
U = e^(-iHt) with H = A if A is Hermitian and H = [[0, A], [A^dagger, 0]] otherwise.
"""

from collections.abc import Iterable
from math import isqrt, log2
from typing import Any

import numpy as np
import openqasm3
from openqasm3 import ast
from qiskit import qasm3, transpile
from qiskit.circuit import QuantumCircuit, QuantumRegister
from qiskit.circuit.library import UnitaryGate

from app.enricher import Constraints, EnrichmentResult, ImplementationMetaData
from app.enricher.utils import implementation, leqo_output
from app.model import CompileRequest, data_types
from app.model.exceptions import InputSizeMismatch, InputTypeMismatch

MIN_MATRIX_DIMENSION = 2
REGISTER_INPUT = 1
HERMITIAN_ATOL = 1e-8


def _get_array_length(array_type: data_types.ArrayType | ast.ArrayType) -> int:
    if isinstance(array_type, data_types.ArrayType):
        length = array_type.length
    else:
        length = array_type.dimensions[0]

    if isinstance(length, list) and length:
        length = length[0]

    if hasattr(length, "value"):
        length = length.value

    return int(length)


def _coerce_matrix_array_value(raw_value: Any) -> list[complex]:
    actual_raw = raw_value.values if hasattr(raw_value, "values") else raw_value

    if isinstance(actual_raw, str):
        parts = [
            part.strip()
            for part in actual_raw.replace(";", ",").split(",")
            if part.strip()
        ]
        return [complex(part) for part in parts]

    if isinstance(actual_raw, Iterable) and not isinstance(
        actual_raw,
        (str, bytes, bytearray),
    ):
        return [
            complex(value.value if hasattr(value, "value") else value)
            for value in actual_raw
        ]

    if actual_raw is None:
        raise RuntimeError("Matrix encoding requires a constant array input.")

    return [complex(actual_raw.value if hasattr(actual_raw, "value") else actual_raw)]


def _reshape_matrix(flat_values: list[complex]) -> np.ndarray:
    total_length = len(flat_values)
    dimension = isqrt(total_length)

    if dimension * dimension != total_length:
        raise RuntimeError(
            "Matrix encoding expects a flat square matrix (length must be n^2)."
        )

    if dimension < MIN_MATRIX_DIMENSION:
        raise RuntimeError("Matrix encoding needs at least a 2x2 matrix.")

    if dimension & (dimension - 1) != 0:
        raise RuntimeError("Matrix encoding expects a 2^n x 2^n matrix.")

    matrix = np.asarray(flat_values, dtype=complex).reshape((dimension, dimension))
    if not np.isfinite(matrix).all():
        raise RuntimeError("Matrix encoding expects finite matrix entries.")
    return matrix


def hermitian_form(matrix: np.ndarray) -> np.ndarray:
    """
    Return the matrix itself if it is Hermitian and [[0, A], [A^dagger, 0]] otherwise.

    The larger matrix needs one more qubit. It is the last one of the register, because
    the first qubit of a register is the least significant one.
    """
    adjoint = matrix.conj().T
    if np.allclose(matrix, adjoint, rtol=0, atol=HERMITIAN_ATOL):
        return (matrix + adjoint) / 2

    zeros = np.zeros_like(matrix)
    return np.block([[zeros, matrix], [adjoint, zeros]])


def time_evolution(hermitian: np.ndarray, time: float) -> np.ndarray:
    """
    Return e^(-iHt), computed from the eigenvalues and eigenvectors of H.
    """
    eigenvalues, eigenvectors = np.linalg.eigh(hermitian)
    phases = np.exp(-1j * eigenvalues * time)
    return (eigenvectors * phases) @ eigenvectors.conj().T


def _validate_register(
    node: CompileRequest.EncodeValueNode,
    register: data_types.LeqoSupportedType,
    n_qubits: int,
) -> None:
    if not isinstance(register, data_types.QubitType):
        raise InputTypeMismatch(node, REGISTER_INPUT, actual=register, expected="qubit")

    size = 1 if register.size is None else register.size
    if size != n_qubits:
        raise InputSizeMismatch(node, REGISTER_INPUT, actual=size, expected=n_qubits)


def generate_matrix_enrichment(
    node: CompileRequest.EncodeValueNode,
    constraints: Constraints,
) -> EnrichmentResult:
    """
    Generate the operation e^(-iHt) for a constant matrix.

    It is applied to the register at input 1, or to new qubits in |0> without that input.
    """
    requested_input = constraints.requested_inputs[0]

    if not isinstance(requested_input, (data_types.ArrayType, ast.ArrayType)):
        raise InputTypeMismatch(
            node,
            input_index=0,
            actual=requested_input,
            expected="array",
        )

    input_value = constraints.requested_input_values.get(0)
    if input_value is None:
        raise RuntimeError("Matrix encoding requires a constant array input.")

    flat_values = _coerce_matrix_array_value(input_value)
    expected_length = _get_array_length(requested_input)

    if len(flat_values) != expected_length:
        raise InputSizeMismatch(
            node,
            input_index=0,
            actual=len(flat_values),
            expected=expected_length,
        )

    hermitian = hermitian_form(_reshape_matrix(flat_values))
    n_qubits = int(log2(len(hermitian)))

    register = constraints.requested_inputs.get(REGISTER_INPUT)
    if register is not None:
        _validate_register(node, register, n_qubits)

    qreg = QuantumRegister(n_qubits, "encoded")
    circuit = QuantumCircuit(qreg, name="matrix_encoding")
    circuit.append(UnitaryGate(time_evolution(hermitian, node.time)), qreg)

    circuit = transpile(circuit, basis_gates=["u", "cx"], optimization_level=0)

    qasm_text = qasm3.dumps(circuit)
    program = openqasm3.parse(qasm_text)
    statements = list(program.statements)

    if register is not None:
        for statement in statements:
            if isinstance(statement, ast.QubitDeclaration):
                statement.annotations = [
                    ast.Annotation("leqo.input", str(REGISTER_INPUT))
                ]

    if not any(isinstance(statement, ast.Include) for statement in statements):
        statements.insert(0, ast.Include("stdgates.inc"))

    statements.append(leqo_output("out", 0, ast.Identifier("encoded")))

    return EnrichmentResult(
        implementation(node, statements),
        ImplementationMetaData(
            width=n_qubits,
            depth=circuit.depth(),
        ),
    )
