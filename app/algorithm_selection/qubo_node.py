"""
Replace the ``qubo`` nodes of a model by nodes of the selected algorithms.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import asynccontextmanager
from typing import Any

from sqlalchemy.ext.asyncio import AsyncEngine

from app.algorithm_selection.models import AlgorithmSelectionResult, QUBOProblem
from app.algorithm_selection.qasm_service import ALGORITHM_IMPLEMENTATIONS
from app.algorithm_selection.repository import ExecutionRecordRepository
from app.algorithm_selection.router import (
    get_algorithm_selection_workflow,
    get_nisq_analyzer_client,
)
from app.config import Settings
from app.model.CompileRequest import (
    ForNode,
    IfThenElseNode,
    QUBONode,
    RepeatNode,
    WhileNode,
)
from app.model.CompileRequest import Node as FrontendNode
from app.model.exceptions import DiagnosticError
from app.qubo import parse_qubo
from app.transformation_manager import CommonProcessor
from app.transformation_manager.frontend_graph import FrontendGraph


async def replace_qubo_nodes(
    processor: CommonProcessor, settings: Settings, engine: AsyncEngine
) -> None:
    """
    Select an algorithm for every ``qubo`` node, also in nested blocks, and replace the node.

    The processor gets a new graph and a new request, the request it had before is not changed.
    Workflows contain the new request, so they do not select again.
    """

    if processor.original_request is None:
        return
    request = processor.original_request.model_copy(deep=True)
    qubo_nodes = [
        (nodes, index, node)
        for nodes in _node_lists(request.nodes)
        for index, node in enumerate(nodes)
        if isinstance(node, QUBONode)
    ]
    if not qubo_nodes:
        return

    for nodes, index, node in qubo_nodes:
        nodes[index] = await _select_node(node, settings, engine)
    processor.original_request = request
    processor.frontend_graph = FrontendGraph.create(request.nodes, request.edges)


def _node_lists(nodes: list[Any]) -> Iterator[list[Any]]:
    """
    The list itself and the node lists of all nested blocks.
    """

    yield nodes
    for node in nodes:
        match node:
            case IfThenElseNode():
                yield from _node_lists(node.thenBlock.nodes)
                yield from _node_lists(node.elseBlock.nodes)
            case RepeatNode() | WhileNode() | ForNode():
                yield from _node_lists(node.block.nodes)


async def _select_node(
    node: QUBONode, settings: Settings, engine: AsyncEngine
) -> FrontendNode:
    """
    Node of the selected algorithm with the values of the ``qubo`` node.
    """

    try:
        qubo = QUBOProblem(matrix=parse_qubo(node.qubo, node.goal))
    except ValueError as exc:
        raise DiagnosticError(str(exc), node) from None
    try:
        result = await _select(node, qubo, settings, engine)
    except Exception as exc:
        msg = "The algorithm selection for the QUBO failed."
        raise DiagnosticError(msg, node) from exc

    implementation = ALGORITHM_IMPLEMENTATIONS[result.selected_algorithm]
    selected = implementation.build_node(qubo, result.selected_layers)
    shared_fields = type(node).model_fields.keys() & type(selected).model_fields.keys()
    return selected.model_copy(
        update={name: getattr(node, name) for name in shared_fields - {"type"}}
    )


async def _select(
    node: QUBONode, qubo: QUBOProblem, settings: Settings, engine: AsyncEngine
) -> AlgorithmSelectionResult:
    async with asynccontextmanager(get_nisq_analyzer_client)(settings) as nisq_client:
        workflow = get_algorithm_selection_workflow(
            settings, nisq_client, ExecutionRecordRepository(engine)
        )
        return await workflow.run(
            qubo,
            algorithms=node.algorithms,
            use_nisq_analyzer=node.runOn == "quantum_computer",
        )
