import math
from typing import override

from openqasm3.ast import (
    Annotation,
    FloatLiteral,
    Identifier,
    Include,
    IndexedIdentifier,
    IntegerLiteral,
    QuantumGate,
    QubitDeclaration,
    Statement,
)

from app.enricher import (
    Constraints,
    EnricherStrategy,
    EnrichmentResult,
    ImplementationMetaData,
)
from app.enricher.utils import implementation, leqo_output
from app.graph_edges import check_edges, parse_edges
from app.model.CompileRequest import Node as FrontendNode
from app.model.CompileRequest import VQENode
from app.pauli_sum import parse_pauli_sum

DEFAULT_ANGLE = 0.5
"""Start value of all angles if the node has no parameters."""


def _get_q(q_reg: Identifier, idx: int) -> IndexedIdentifier:
    """Helper to generate indexed qubit identifiers."""
    return IndexedIdentifier(q_reg, [[IntegerLiteral(idx)]])


class VQEEnricherStrategy(EnricherStrategy):
    @override
    def _enrich_impl(
        self, node: FrontendNode, constraints: Constraints | None
    ) -> list[EnrichmentResult]:
        if not isinstance(node, VQENode):
            return []

        if node.problem == "Hamiltonian":
            if node.numQubits is None:
                raise ValueError("The number of qubits of the Hamiltonian is missing.")
            num_qubits = node.numQubits
            parse_pauli_sum(node.observable, num_qubits)
        else:
            check_edges(node.edges, node.problem)
            _, num_qubits, _ = parse_edges(node.edges, node.problem)

        if node.ansatz == "HardwareEfficient":
            return self._enrich_hardware_efficient(node, num_qubits, ["ry"])
        if node.ansatz == "RyRz":
            return self._enrich_hardware_efficient(node, num_qubits, ["ry", "rz"])

        raise ValueError(f"Ansatz '{node.ansatz}' is currently not supported.")

    def _enrich_hardware_efficient(
        self, node: VQENode, num_qubits: int, rotations: list[str]
    ) -> list[EnrichmentResult]:
        n = num_qubits
        p = node.layers

        try:
            params = (
                [float(x.strip()) for x in node.parameters.split(",")]
                if node.parameters
                else []
            )
        except ValueError as exc:
            raise ValueError("Malformed parameters provided for VQE.") from exc

        if not all(math.isfinite(param) for param in params):
            raise ValueError("Malformed parameters: The angles must be finite numbers.")

        expected_params = len(rotations) * n * (p + 1)

        if len(params) > 0 and len(params) != expected_params:
            raise ValueError(
                f"Malformed parameters: Expected {expected_params} parameters for a {n}-qubit, "
                f"{p}-layer {node.ansatz} ansatz, but got {len(params)}."
            )

        if len(params) == 0:
            # pad entirely with the default if left empty
            params = [DEFAULT_ANGLE] * expected_params

        statements: list[Statement] = [Include("stdgates.inc")]
        q_reg = Identifier(node.outputIdentifier)

        q_decl = QubitDeclaration(q_reg, IntegerLiteral(n))
        q_decl.annotations = []
        if node.optimizer:
            q_decl.annotations.append(Annotation("leqo.optimizer", node.optimizer))
        if node.problem == "Hamiltonian":
            q_decl.annotations.append(
                Annotation("leqo.observable", f'"{node.observable}"')
            )
        statements.append(q_decl)

        param_idx = 0

        # Initial Rotation Layer (Ry, then Rz for RyRz)
        statements.extend(
            [
                QuantumGate(
                    modifiers=[],
                    name=Identifier(rotation),
                    arguments=[FloatLiteral(params[param_idx + i * n + q])],
                    qubits=[_get_q(q_reg, q)],
                )
                for i, rotation in enumerate(rotations)
                for q in range(n)
            ]
        )
        param_idx += len(rotations) * n

        # Entanglement & Rotation Layers
        for _layer in range(p):
            # Entanglement (Linear CX chain)
            statements.extend(
                [
                    QuantumGate(
                        modifiers=[],
                        name=Identifier("cx"),
                        arguments=[],
                        qubits=[_get_q(q_reg, q), _get_q(q_reg, q + 1)],
                    )
                    for q in range(n - 1)
                ]
            )

            # Rotation block (Ry, then Rz for RyRz)
            statements.extend(
                [
                    QuantumGate(
                        modifiers=[],
                        name=Identifier(rotation),
                        arguments=[FloatLiteral(params[param_idx + i * n + q])],
                        qubits=[_get_q(q_reg, q)],
                    )
                    for i, rotation in enumerate(rotations)
                    for q in range(n)
                ]
            )
            param_idx += len(rotations) * n

        statements.append(leqo_output("out_0", 0, q_reg))
        calculated_depth = len(rotations) + p * (n - 1 + len(rotations))

        return [
            EnrichmentResult(
                implementation(node, statements),
                ImplementationMetaData(width=n, depth=calculated_depth),
            )
        ]
