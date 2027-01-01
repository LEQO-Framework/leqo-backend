"""
Generates the circuit of an encode value node with Schmidt decomposition encoding.
"""

from collections.abc import Iterable
from typing import Any

import openqasm3
from openqasm3 import ast
from qiskit import qasm3, transpile

from app.enricher import Constraints, EnrichmentResult, ImplementationMetaData
from app.enricher.exceptions import EnricherException
from app.enricher.schmidt_decomposition import schmidt_state_preparation
from app.enricher.utils import implementation, leqo_output
from app.model import CompileRequest, data_types
from app.model.exceptions import InputSizeMismatch, InputTypeMismatch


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


def _coerce_state_vector_value(raw_value: Any) -> Any:
    actual_raw = raw_value.values if hasattr(raw_value, "values") else raw_value

    if isinstance(actual_raw, Iterable) and not isinstance(
        actual_raw,
        (str, bytes, bytearray),
    ):
        return [
            value.value if hasattr(value, "value") else value for value in actual_raw
        ]

    return actual_raw.value if hasattr(actual_raw, "value") else actual_raw


def generate_schmidt_enrichment(
    node: CompileRequest.EncodeValueNode,
    constraints: Constraints,
) -> EnrichmentResult:
    """
    Prepare the state vector given by the constant array input from ``|0...0>``
    with a circuit built from its Schmidt decomposition.

    :param node: The encode value node with encoding ``schmidt``.
    :param constraints: Constraints with the array input and its constant value.
    :return: Implementation with one output register of ``log2(len(array))`` qubits.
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
        raise EnricherException(
            "Schmidt decomposition needs a constant state vector input.",
            node,
        )

    state_vector = _coerce_state_vector_value(input_value)
    if isinstance(state_vector, list):
        expected_length = _get_array_length(requested_input)
        if len(state_vector) != expected_length:
            raise InputSizeMismatch(
                node,
                input_index=0,
                actual=len(state_vector),
                expected=expected_length,
            )

    try:
        circuit = schmidt_state_preparation(
            state_vector, register_name="encoded", max_error=node.maxError or 0.0
        )
    except (RuntimeError, ValueError, TypeError) as exc:
        raise EnricherException(
            f"Schmidt decomposition cannot encode the input: {exc}",
            node,
        ) from exc

    num_qubits = circuit.num_qubits

    circuit = transpile(circuit, basis_gates=["u", "cx"], optimization_level=0)

    qasm_text = qasm3.dumps(circuit)
    program = openqasm3.parse(qasm_text)
    statements = list(program.statements)

    if not any(isinstance(statement, ast.Include) for statement in statements):
        statements.insert(0, ast.Include("stdgates.inc"))

    statements.append(leqo_output("out", 0, ast.Identifier("encoded")))

    return EnrichmentResult(
        implementation(node, statements),
        ImplementationMetaData(
            width=num_qubits,
            depth=circuit.depth(),
        ),
    )
