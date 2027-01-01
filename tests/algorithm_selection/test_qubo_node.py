import html
from collections.abc import AsyncGenerator, Iterator
from http import HTTPStatus
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pydantic import ValidationError
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from starlette.testclient import TestClient

from app.algorithm_selection import qubo_node
from app.algorithm_selection.nisq_client import NisqAnalyzerClient
from app.algorithm_selection.qubo_node import replace_qubo_nodes
from app.config import Settings
from app.enricher import Enricher
from app.main import app
from app.model.CompileRequest import CompileRequest, QAOANode, QUBONode, VQENode
from app.model.database_model import ExecutionRecord
from app.model.exceptions import DiagnosticError
from app.services import get_settings
from app.transformation_manager import MergingProcessor
from tests.algorithm_selection.fake_nisq_analyzer import (
    BASE_URL,
    FakeNisqAnalyzer,
    FakeQpu,
)

QUBO = "[[-1, 2], [0, 3]]"
QUBO_NODE = {
    "id": "solver",
    "label": "My QUBO",
    "type": "qubo",
    "qubo": QUBO,
    "goal": "maximize",
    "optimizer": "SPSA",
    "maxIterations": 42,
    "outputIdentifier": "my_reg",
}
SMALL, LARGE = 4, 18
NUM_NESTED = 5


def _chain(n: int) -> str:
    return str([[2 if j == i + 1 else -(i == j) for j in range(n)] for i in range(n)])


def _request(*nodes: dict[str, Any], target: str = "qasm") -> dict[str, Any]:
    return {
        "metadata": {"version": "1.0.0", "name": "m", "description": "", "author": ""},
        "compilation_target": target,
        "nodes": list(nodes),
        "edges": [],
    }


def _processor(*nodes: dict[str, Any]) -> MergingProcessor:
    return MergingProcessor.from_compile_request(
        CompileRequest.model_validate(_request(*nodes)), Enricher(), get_settings()
    )


async def _replace(engine: AsyncEngine, **fields: Any) -> Any:
    processor = _processor({**QUBO_NODE, **fields})
    await replace_qubo_nodes(processor, get_settings(), engine)
    assert processor.original_request is not None
    return processor.original_request.nodes[0]


async def _records(engine: AsyncEngine) -> int:
    async with AsyncSession(engine) as session:
        query = select(func.count()).select_from(ExecutionRecord)
        return (await session.execute(query)).scalar_one()


def _use_analyzer(
    monkeypatch: pytest.MonkeyPatch, http_client: httpx.AsyncClient
) -> None:
    async def fake_client(_: Settings) -> AsyncGenerator[NisqAnalyzerClient]:
        yield NisqAnalyzerClient(BASE_URL, http_client=http_client, poll_interval=0)

    monkeypatch.setattr(qubo_node, "get_nisq_analyzer_client", fake_client)


@pytest.fixture(autouse=True)
def analyzer(monkeypatch: pytest.MonkeyPatch) -> FakeNisqAnalyzer:
    analyzer = FakeNisqAnalyzer()
    _use_analyzer(monkeypatch, analyzer.client())
    return analyzer


@pytest_asyncio.fixture(autouse=True)
async def _empty_history(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(delete(ExecutionRecord))
        await session.commit()


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(app) as client:
        yield client


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("algorithms", "size", "algorithm", "layers"),
    [
        (["QAOA", "VQE"], SMALL, "vqe", 1),
        (["QAOA", "VQE"], LARGE, "qaoa", 2),
        (["VQE"], SMALL, "vqe", 1),
        (["VQE"], LARGE, "vqe", 1),
        (["QAOA"], SMALL, "qaoa", 1),
        (["QAOA"], LARGE, "qaoa", 2),
    ],
)
async def test_only_offered_algorithms_are_selected(
    engine: AsyncEngine, algorithms: list[str], size: int, algorithm: str, layers: int
) -> None:
    node = await _replace(engine, qubo=_chain(size), algorithms=algorithms)

    assert node.type == algorithm
    assert (node.p if isinstance(node, QAOANode) else node.layers) == layers


@pytest.mark.asyncio
@pytest.mark.parametrize("algorithm", ["QAOA", "VQE"])
@pytest.mark.parametrize(
    "qpu", [FakeQpu("too_small", 1), FakeQpu("too_noisy", 5, multi_qubit_error=0.9)]
)
async def test_only_offered_algorithm_without_a_feasible_candidate(
    engine: AsyncEngine, analyzer: FakeNisqAnalyzer, algorithm: str, qpu: FakeQpu
) -> None:
    analyzer.qpus = [qpu]

    node = await _replace(engine, algorithms=[algorithm], runOn="quantum_computer")

    assert node.type == algorithm.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize(("algorithm", "cls"), [("QAOA", QAOANode), ("VQE", VQENode)])
async def test_new_node_keeps_the_values(
    engine: AsyncEngine, algorithm: str, cls: type
) -> None:
    node = await _replace(engine, algorithms=[algorithm])

    assert isinstance(node, cls)
    values = node.model_dump()
    assert {**values, **QUBO_NODE, "type": algorithm.lower()} == values
    assert values["problem"] == "QUBO"
    assert values.get("ansatz", "HardwareEfficient") == "HardwareEfficient"


@pytest.mark.asyncio
async def test_maximize_selects_for_the_negated_matrix(engine: AsyncEngine) -> None:
    await _replace(engine)

    async with AsyncSession(engine) as session:
        record = (await session.execute(select(ExecutionRecord))).scalar_one()
    assert record.input_qubo["matrix"] == [[1, -2], [0, -3]]


@pytest.mark.asyncio
async def test_analyzer_is_only_used_for_quantum_computers(
    engine: AsyncEngine, analyzer: FakeNisqAnalyzer
) -> None:
    await _replace(engine, runOn="simulator")
    assert analyzer.requests == []

    await _replace(engine, runOn="quantum_computer")
    assert analyzer.requests != []


@pytest.mark.asyncio
async def test_selection_without_a_reachable_analyzer(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    _use_analyzer(monkeypatch, httpx.AsyncClient(transport=httpx.MockTransport(refuse)))

    node = await _replace(engine, runOn="quantum_computer")

    assert node.type == "vqe"


@pytest.mark.asyncio
async def test_nested_nodes_are_replaced_once(engine: AsyncEngine) -> None:
    def block(name: str) -> dict[str, Any]:
        return {"nodes": [{**QUBO_NODE, "id": name}], "edges": []}

    condition = {
        "id": "if",
        "type": "if-then-else",
        "condition": "a == 1",
        "thenBlock": block("then"),
        "elseBlock": block("else"),
    }
    repeat = {"id": "repeat", "type": "repeat", "iterations": 2, "block": block("rep")}
    loop = {"id": "while", "type": "while", "condition": "a == 1", "block": block("wh")}
    processor = _processor(QUBO_NODE, condition, repeat, loop)
    before = processor.original_request
    assert before is not None

    await replace_qubo_nodes(processor, get_settings(), engine)

    after: Any = processor.original_request
    assert '"type":"qubo"' not in after.model_dump_json()
    _, condition_node, repeat_node, while_node = after.nodes
    assert condition_node.thenBlock.nodes[0].id == "then"
    assert condition_node.elseBlock.nodes[0].id == "else"
    assert repeat_node.block.nodes[0].id == "rep"
    assert while_node.block.nodes[0].id == "wh"
    assert list(processor.frontend_graph.node_data.values()) == after.nodes
    assert isinstance(before.nodes[0], QUBONode)
    assert before.model_dump_json().count('"type":"qubo"') == NUM_NESTED

    # as in a workflow, which compiles the new request in every iteration
    records = await _records(engine)
    processor = MergingProcessor.from_compile_request(after, Enricher(), get_settings())
    await replace_qubo_nodes(processor, get_settings(), engine)
    assert processor.original_request is after
    assert await _records(engine) == records == NUM_NESTED


@pytest.mark.asyncio
async def test_failed_selection(
    engine: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(DiagnosticError, match="must be square"):
        await _replace(engine, qubo="[[1, 2], [3]]")

    def fail(*_: Any) -> None:
        raise RuntimeError("no database")

    monkeypatch.setattr(qubo_node, "ExecutionRecordRepository", fail)
    with pytest.raises(DiagnosticError, match="selection for the QUBO failed"):
        await _replace(engine)


@pytest.mark.parametrize("algorithms", [[], ["Grover"]])
def test_invalid_algorithms(algorithms: list[str]) -> None:
    with pytest.raises(ValidationError):
        QUBONode.model_validate({**QUBO_NODE, "algorithms": algorithms})


def _compile(client: TestClient, request: dict[str, Any], path: str) -> dict[str, Any]:
    response = client.post(path, json=request)
    status: dict[str, Any] = client.get(f"/status/{response.json()['uuid']}").json()
    return status


def test_workflow_contains_the_selected_node(client: TestClient) -> None:
    status = _compile(client, _request(QUBO_NODE, target="workflow"), "/compile")
    assert status["status"] == "completed", status

    workflow = client.get(f"/results/{status['uuid']}").text
    workflow = html.unescape(workflow).replace("\\", "")
    assert '"type": "vqe"' in workflow
    assert '"type": "qubo"' not in workflow

    stored = client.get(f"/request/{status['uuid']}").json()
    assert stored["nodes"][0]["type"] == "qubo"


def test_compile_reports_a_failed_selection(client: TestClient) -> None:
    status = _compile(client, _request({**QUBO_NODE, "qubo": "[[1]]"}), "/compile")

    assert status["status"] == "failed"
    assert "at least 2 variables" in status["result"]["detail"]
    assert status["result"]["node"]["id"] == "solver"


def test_other_endpoints(client: TestClient) -> None:
    request = _request(QUBO_NODE)

    qasm = client.post("/debug/compile", json=request)
    assert qasm.status_code == HTTPStatus.OK
    assert "my_reg" in qasm.text
    assert client.post("/compileGroup", json=request).status_code == HTTPStatus.OK

    enriched = client.post("/debug/enrich", json=request).json()
    assert [node["id"] for node in enriched] == ["solver"]
    status = _compile(client, request, "/enrich")
    assert status["status"] == "completed", status
