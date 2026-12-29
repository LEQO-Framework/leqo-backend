from typing import override

from openqasm3.ast import (
    FloatLiteral,
    Identifier,
    Include,
    IndexedIdentifier,
    IntegerLiteral,
    QuantumGate,
    QubitDeclaration,
    Statement,
)

from app.angles import parse_angles
from app.enricher import (
    Constraints,
    EnricherStrategy,
    EnrichmentResult,
    ImplementationMetaData,
)
from app.enricher.exceptions import EnricherException
from app.enricher.utils import implementation, leqo_output
from app.graph_edges import parse_edges
from app.model.CompileRequest import Node as FrontendNode
from app.model.CompileRequest import QAOANode
from app.qubo import parse_qubo, qubo_couplings


def _get_q(q_reg: Identifier, idx: int) -> IndexedIdentifier:
    """Helper to generate indexed qubit identifiers."""
    return IndexedIdentifier(q_reg, [[IntegerLiteral(idx)]])


def _build_max2sat_gates(
    q_reg: Identifier,
    u: int,
    v: int,
    gamma_float: float,
    is_dimacs: bool,
) -> list[QuantumGate]:
    """Generates cost gates for Max-2-SAT with optional literal polarity inversion."""
    if is_dimacs:
        sign_u = 1 if u > 0 else -1
        sign_v = 1 if v > 0 else -1
        idx_u = abs(u) - 1
        idx_v = abs(v) - 1

        val_u = FloatLiteral(sign_u * gamma_float)
        val_v = FloatLiteral(sign_v * gamma_float)
        val_uv = FloatLiteral(sign_u * sign_v * gamma_float)
    else:
        idx_u = u
        idx_v = v
        g_val = FloatLiteral(gamma_float)
        val_u = g_val
        val_v = g_val
        val_uv = g_val

    gates = [
        QuantumGate(
            modifiers=[],
            name=Identifier("rz"),
            arguments=[val_u],
            qubits=[_get_q(q_reg, idx_u)],
        ),
        QuantumGate(
            modifiers=[],
            name=Identifier("rz"),
            arguments=[val_v],
            qubits=[_get_q(q_reg, idx_v)],
        ),
    ]
    if idx_u == idx_v:
        # same variable twice: the coupling is constant
        return gates
    return [
        *gates,
        QuantumGate(
            modifiers=[],
            name=Identifier("cx"),
            arguments=[],
            qubits=[_get_q(q_reg, idx_u), _get_q(q_reg, idx_v)],
        ),
        QuantumGate(
            modifiers=[],
            name=Identifier("rz"),
            arguments=[val_uv],
            qubits=[_get_q(q_reg, idx_v)],
        ),
        QuantumGate(
            modifiers=[],
            name=Identifier("cx"),
            arguments=[],
            qubits=[_get_q(q_reg, idx_u), _get_q(q_reg, idx_v)],
        ),
    ]


def _build_coloring_gates(
    q_reg: Identifier, u_node: int, v_node: int, neg_g_val: FloatLiteral
) -> list[QuantumGate]:
    """Generates negative conflict penalty cost gates for Graph Coloring."""
    return [
        QuantumGate(
            modifiers=[],
            name=Identifier("cx"),
            arguments=[],
            qubits=[_get_q(q_reg, u_node), _get_q(q_reg, v_node)],
        ),
        QuantumGate(
            modifiers=[],
            name=Identifier("rz"),
            arguments=[neg_g_val],
            qubits=[_get_q(q_reg, v_node)],
        ),
        QuantumGate(
            modifiers=[],
            name=Identifier("cx"),
            arguments=[],
            qubits=[_get_q(q_reg, u_node), _get_q(q_reg, v_node)],
        ),
    ]


def _build_maxcut_gates(
    q_reg: Identifier, u_node: int, v_node: int, g_val: FloatLiteral
) -> list[QuantumGate]:
    """Generates standard ZZ interaction cost gates for MaxCut."""
    return [
        QuantumGate(
            modifiers=[],
            name=Identifier("cx"),
            arguments=[],
            qubits=[_get_q(q_reg, u_node), _get_q(q_reg, v_node)],
        ),
        QuantumGate(
            modifiers=[],
            name=Identifier("rz"),
            arguments=[g_val],
            qubits=[_get_q(q_reg, v_node)],
        ),
        QuantumGate(
            modifiers=[],
            name=Identifier("cx"),
            arguments=[],
            qubits=[_get_q(q_reg, u_node), _get_q(q_reg, v_node)],
        ),
    ]


def _qubo_to_ising(
    matrix: list[list[float]],
) -> tuple[list[tuple[int, int, float]], list[float]]:
    """
    Ising coefficients of ``x^T Q x``.

    With ``x = (1 - z) / 2`` the QUBO equals ``sum J_ij z_i z_j + sum h_i z_i`` up to a constant,
    where ``J_ij = w_ij / 4`` and ``h_i = -Q_ii / 2 - sum_j w_ij / 4`` for the couplings
    ``w_ij = Q_ij + Q_ji``.
    """
    couplings = qubo_couplings(matrix)
    fields = [-row[i] / 2 for i, row in enumerate(matrix)]
    for (i, j), w in couplings.items():
        fields[i] -= w / 4
        fields[j] -= w / 4
    return [(i, j, w / 4) for (i, j), w in couplings.items()], fields


def _build_qubo_gates(
    q_reg: Identifier,
    ising_couplings: list[tuple[int, int, float]],
    fields: list[float],
    gamma_float: float,
) -> list[QuantumGate]:
    """Generates the cost layer ``exp(-i gamma H_C)`` of the Ising Hamiltonian of a QUBO."""
    statements: list[QuantumGate] = []
    for u, v, coupling in ising_couplings:
        statements.extend(
            _build_maxcut_gates(q_reg, u, v, FloatLiteral(2.0 * gamma_float * coupling))
        )
    statements.extend(
        QuantumGate(
            modifiers=[],
            name=Identifier("rz"),
            arguments=[FloatLiteral(2.0 * gamma_float * field)],
            qubits=[_get_q(q_reg, q)],
        )
        for q, field in enumerate(fields)
        if field != 0
    )
    return statements


class QAOAEnricherStrategy(EnricherStrategy):
    @override
    def _enrich_impl(
        self, node: FrontendNode, constraints: Constraints | None
    ) -> list[EnrichmentResult]:
        if not isinstance(node, QAOANode):
            return []

        problem_type = getattr(node, "problem", "MaxCut")
        try:
            if problem_type == "QUBO":
                matrix = parse_qubo(node.qubo)
                num_qubits = len(matrix)
                ising_couplings, fields = _qubo_to_ising(matrix)
            else:
                edges, num_qubits, is_dimacs = parse_edges(node.edges, problem_type)
            gammas = parse_angles(node.gamma)
            betas = parse_angles(node.beta)
        except ValueError as exc:
            raise EnricherException(str(exc), node) from None

        default_gamma = gammas[-1] if gammas else 0.5
        default_beta = betas[-1] if betas else 0.2

        gammas = (gammas + [default_gamma] * node.p)[: node.p]
        betas = (betas + [default_beta] * node.p)[: node.p]

        statements: list[Statement] = [Include("stdgates.inc")]
        q_reg = Identifier(node.outputIdentifier)

        # 1. Declare the Quantum Register
        statements.append(QubitDeclaration(q_reg, IntegerLiteral(num_qubits)))

        # 2. Initial Superposition
        statements.extend(
            [
                QuantumGate(
                    modifiers=[],
                    name=Identifier("h"),
                    arguments=[],
                    qubits=[_get_q(q_reg, q)],
                )
                for q in range(num_qubits)
            ]
        )

        # 3. Apply the QAOA Layers
        for i in range(node.p):
            gamma_val = FloatLiteral(gammas[i])
            beta_val = FloatLiteral(betas[i])

            # Cost Hamiltonian
            if problem_type == "QUBO":
                beta_val = FloatLiteral(2.0 * betas[i])
                statements.extend(
                    _build_qubo_gates(q_reg, ising_couplings, fields, gammas[i])
                )
            elif problem_type == "Max2SAT":
                for u, v in edges:
                    statements.extend(
                        _build_max2sat_gates(q_reg, u, v, gammas[i], is_dimacs)
                    )
            elif problem_type == "GraphColoring":
                neg_gamma_val = FloatLiteral(-gammas[i])
                for u, v in edges:
                    statements.extend(_build_coloring_gates(q_reg, u, v, neg_gamma_val))
            else:
                # Default / MaxCut
                beta_val = FloatLiteral(2.0 * betas[i])
                for u, v in edges:
                    statements.extend(_build_maxcut_gates(q_reg, u, v, gamma_val))

            # Mixer Hamiltonian
            statements.extend(
                [
                    QuantumGate(
                        modifiers=[],
                        name=Identifier("rx"),
                        arguments=[beta_val],
                        qubits=[_get_q(q_reg, q)],
                    )
                    for q in range(num_qubits)
                ]
            )

        # 4. Route Output
        statements.append(leqo_output("out_0", 0, q_reg))

        return [
            EnrichmentResult(
                implementation(node, statements),
                ImplementationMetaData(width=num_qubits, depth=node.p * 3 + 1),
            )
        ]
