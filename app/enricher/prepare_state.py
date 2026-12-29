"""
Provides enricher strategy for enriching :class:`~app.model.CompileRequest.PrepareStateNode` from a database.
"""

import math
from typing import cast, override

from openqasm3.ast import (
    FloatLiteral,
    Identifier,
    Include,
    IndexedIdentifier,
    IntegerLiteral,
    QuantumGate,
    QubitDeclaration,
)
from sqlalchemy import Select, exists, select
from sqlalchemy.ext.asyncio import AsyncEngine

from app.enricher import Constraints, EnrichmentResult, ImplementationMetaData
from app.enricher.db_enricher import DataBaseEnricherStrategy
from app.enricher.exceptions import (
    PrepareStateSizeOutOfRange,
    QuantumStateNotSupported,
)
from app.enricher.models import BaseNode, Input, NodeType, QuantumStateType
from app.enricher.models import PrepareStateNode as PrepareStateTable
from app.enricher.utils import implementation, leqo_output
from app.model.CompileRequest import (
    Node as FrontendNode,
)
from app.model.CompileRequest import (
    PrepareStateNode,
)
from app.model.data_types import LeqoSupportedType
from app.model.exceptions import InputCountMismatch


class PrepareStateEnricherStrategy(DataBaseEnricherStrategy):
    """
    Strategy capable of enriching :class:`~app.model.CompileRequest.PrepareStateNode` from a database.
    """

    def __init__(self, engine: AsyncEngine):
        super().__init__(engine)

    def _check_constraints(
        self, node: PrepareStateNode, requested_inputs: dict[int, LeqoSupportedType]
    ) -> None:
        """
        Checks the constraints of the node and requested inputs.

        :param node: The frontend node to check.
        :param requested_inputs: The requested inputs to check.
        :raises QuantumStateNotSupported: If the quantum state is not supported.
        :raises PrepareStateSizeOutOfRange: If the size of the state is less than or equal to 0.
        :raises InputCountMismatch: If the number of requested inputs is not equal to 0.
        """
        if node.quantumState == "custom":
            raise QuantumStateNotSupported(node)

        if node.size <= 0:
            raise PrepareStateSizeOutOfRange(node)

        if len(requested_inputs) != 0:
            raise InputCountMismatch(
                node,
                actual=len(requested_inputs),
                should_be="equal",
                expected=0,
            )

    @override
    async def _enrich_impl(
        self, node: FrontendNode, constraints: Constraints | None
    ) -> list[EnrichmentResult]:
        # Handle Uniform Superposition explicitly without DB lookup
        if isinstance(node, PrepareStateNode) and node.quantumState == "uniform":
            self._check_constraints(
                node, {} if constraints is None else constraints.requested_inputs
            )

            size = node.size
            # Create a register of the requested size
            q_id = Identifier("q")
            statements = [
                Include("stdgates.inc"),
                QubitDeclaration(q_id, IntegerLiteral(size)),
            ]

            # Apply Hadamard to the entire register (broadcasting)
            statements.append(
                QuantumGate(
                    modifiers=[],
                    name=Identifier("h"),
                    arguments=[],
                    qubits=[q_id],
                    duration=None,
                )
            )

            # Output the register
            statements.append(leqo_output("out", 0, q_id))

            return [
                EnrichmentResult(
                    implementation(node, statements),
                    ImplementationMetaData(width=size, depth=1),
                )
            ]

        if isinstance(node, PrepareStateNode) and (
            str(node.quantumState).lower() in ("w", "quantumstatetype.w")
            or node.quantumState == QuantumStateType.W
        ):
            self._check_constraints(
                node, {} if constraints is None else constraints.requested_inputs
            )

            size = node.size
            q_id = Identifier("q")
            statements = [
                Include("stdgates.inc"),
                QubitDeclaration(q_id, IntegerLiteral(size)),
            ]

            statements.append(
                QuantumGate(
                    modifiers=[],
                    name=Identifier("x"),
                    arguments=[],
                    qubits=[IndexedIdentifier(q_id, [[IntegerLiteral(0)]])],
                    duration=None,
                )
            )

            for i in range(size - 1):
                prob = (size - i - 1) / (size - i)
                theta = 2 * math.asin(math.sqrt(prob))

                ctrl_qubit = IndexedIdentifier(q_id, [[IntegerLiteral(i)]])
                target_qubit = IndexedIdentifier(q_id, [[IntegerLiteral(i + 1)]])

                statements.append(
                    QuantumGate(
                        modifiers=[],
                        name=Identifier("cry"),
                        arguments=[FloatLiteral(theta)],
                        qubits=[ctrl_qubit, target_qubit],
                        duration=None,
                    )
                )

                statements.append(
                    QuantumGate(
                        modifiers=[],
                        name=Identifier("cx"),
                        arguments=[],
                        qubits=[target_qubit, ctrl_qubit],
                        duration=None,
                    )
                )

            statements.append(leqo_output("out", 0, q_id))

            return [
                EnrichmentResult(
                    implementation(node, statements),
                    ImplementationMetaData(width=size, depth=size * 2),
                )
            ]

        return await super()._enrich_impl(node, constraints)

    @override
    def _generate_database_node(
        self,
        node: FrontendNode,
        implementation: str,
        requested_inputs: dict[int, LeqoSupportedType],
        width: int,
        depth: int | None,
    ) -> BaseNode | None:
        if not isinstance(node, PrepareStateNode):
            return None

        if node.quantumState in {"uniform", "w"}:
            return None

        self._check_constraints(node, requested_inputs)

        return PrepareStateTable(
            type=NodeType(node.type),
            depth=depth,
            width=width,
            implementation=implementation,
            quantum_state=QuantumStateType(node.quantumState),
            size=node.size,
        )

    @override
    def _generate_query(
        self, node: FrontendNode, constraints: Constraints | None
    ) -> Select[tuple[BaseNode]] | None:
        if not isinstance(node, PrepareStateNode):
            return None

        if node.quantumState in {"uniform", "w"}:
            return None

        self._check_constraints(
            node,
            {} if constraints is None else constraints.requested_inputs,
        )

        no_inputs = ~exists().where(Input.node_id == PrepareStateTable.id)
        return cast(
            Select[tuple[BaseNode]],
            select(PrepareStateTable).where(
                PrepareStateTable.type == NodeType(node.type),
                no_inputs,
                PrepareStateTable.quantum_state == QuantumStateType(node.quantumState),
                PrepareStateTable.size == node.size,
            ),
        )
