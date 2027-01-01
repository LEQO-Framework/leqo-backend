import itertools
import json
import xml.etree.ElementTree as ET
from typing import Any

import pytest

from app.model.CompileRequest import QAOANode, VQENode
from app.transformation_manager.parameter_optimization import (
    qaoa_loop,
    variable_prefix,
)
from tests.processing import test_qaoa_optimization as qaoa_tests
from tests.processing import test_vqe_optimization as vqe_tests

OPTIMIZERS = ["COBYLA", "NELDER_MEAD", "SPSA"]
QUBOS = [
    # entries on both sides of the diagonal, linear terms and x3 without couplings
    [[-1, 2.5, 0, 0], [-0.5, 1, -3, 0], [0, 0, 0.5, 0], [0, 0, 0, -2]],
    # no linear terms, entries that cancel out (x0 and x1)
    [[0, 1, -2], [-1, 0, 0], [0, 1.5, 0]],
]


def _value(matrix: list[list[float]], bits: str) -> float:
    n = len(matrix)
    return sum(
        matrix[i][j] * int(bits[i]) * int(bits[j]) for i in range(n) for j in range(n)
    )


def _optimum(matrix: list[list[float]]) -> float:
    """Brute force: the smallest value of the QUBO."""
    return min(
        _value(matrix, "".join(bits))
        for bits in itertools.product("01", repeat=len(matrix))
    )


def _qaoa(matrix: list[list[float]], **fields: Any) -> QAOANode:
    return QAOANode.model_validate(
        {
            **qaoa_tests.QAOA,
            "problem": "QUBO",
            "edges": "",
            "qubo": str(matrix),
            **fields,
        }
    )


def _vqe(matrix: list[list[float]], **fields: Any) -> VQENode:
    return VQENode.model_validate(
        {
            **vqe_tests.VQE,
            "problem": "QUBO",
            "edges": "",
            "qubo": str(matrix),
            **fields,
        }
    )


@pytest.mark.parametrize("matrix", QUBOS)
@pytest.mark.parametrize(("goal", "sign"), [("minimize", 1), ("maximize", -1)])
def test_cost_of_every_bitstring(
    matrix: list[list[float]], goal: str, sign: int
) -> None:
    node = _qaoa(matrix, goal=goal)
    run = qaoa_tests._service(node.model_dump())
    prefix = variable_prefix(qaoa_loop(node))
    for sample in range(2 ** len(matrix)):
        # qubit 0 is the last character of a measured bitstring
        bits = f"{sample:0{len(matrix)}b}"[::-1]
        outputs = run({"resultExecution": qaoa_tests._counts({hex(sample): 7})})
        assert outputs[prefix + "solution_bitstring"] == bits
        assert outputs[prefix + "solution_value"] == pytest.approx(_value(matrix, bits))
        assert outputs[prefix + "best_cost"] == pytest.approx(
            sign * _value(matrix, bits)
        )


def _optimize_qaoa(
    matrix: list[list[float]], **fields: Any
) -> tuple[dict[str, Any], list[float]]:
    """
    Run the whole loop on the real QAOA circuits.

    :return: outputs of the last iteration, best cost after each iteration
    """
    node = _qaoa(matrix, **fields)
    loop = qaoa_loop(node)
    prefix = variable_prefix(loop)
    run = qaoa_tests._service(node.model_dump())

    state = None
    costs = []
    for _ in range(loop.max_evaluations + 1):
        outputs = run(
            {"resultExecution": qaoa_tests._simulate(node), prefix + "state": state}
        )
        state = json.dumps(outputs[prefix + "state"])
        costs.append(outputs[prefix + "best_cost"])
        if qaoa_tests._finished(outputs, prefix):
            return outputs, costs
        node = node.model_copy(
            update={name: outputs[prefix + name] for name in ("gamma", "beta")}
        )
    pytest.fail("optimization did not stop")


@pytest.mark.parametrize("optimizer", OPTIMIZERS)
@pytest.mark.parametrize("matrix", QUBOS)
def test_optimization_of_simulated_qaoa(
    matrix: list[list[float]], optimizer: str
) -> None:
    outputs, costs = _optimize_qaoa(matrix, optimizer=optimizer)

    assert costs[-1] < costs[0]
    solution = outputs["qaoa_qaoa_1_solution_bitstring"]
    assert _value(matrix, solution) == pytest.approx(_optimum(matrix))
    assert outputs["qaoa_qaoa_1_solution_value"] == pytest.approx(_optimum(matrix))


@pytest.mark.parametrize("optimizer", OPTIMIZERS)
@pytest.mark.parametrize("factor", [256, 1 / 256])
def test_unit_of_the_entries_does_not_matter(optimizer: str, factor: float) -> None:
    """Same angles for large and small entries, the costs keep the unit of the QUBO."""
    matrix = QUBOS[0]
    scaled = [[factor * value for value in row] for row in matrix]
    outputs, costs = _optimize_qaoa(matrix, optimizer=optimizer)
    scaled_outputs, scaled_costs = _optimize_qaoa(scaled, optimizer=optimizer)

    for name in ("gamma", "beta", "iteration", "solution_bitstring"):
        assert scaled_outputs["qaoa_qaoa_1_" + name] == outputs["qaoa_qaoa_1_" + name]
    assert scaled_costs == pytest.approx([factor * cost for cost in costs])


@pytest.mark.parametrize("optimizer", OPTIMIZERS)
@pytest.mark.parametrize("matrix", QUBOS)
def test_optimization_of_simulated_vqe(
    matrix: list[list[float]], optimizer: str
) -> None:
    outputs, costs = vqe_tests._optimize(_vqe(matrix, optimizer=optimizer))

    assert costs[-1] < costs[0]
    solution = outputs["vqe_vqe_1_solution_bitstring"]
    assert _value(matrix, solution) == pytest.approx(_optimum(matrix))
    assert outputs["vqe_vqe_1_solution_value"] == pytest.approx(_optimum(matrix))


@pytest.mark.parametrize("algorithm", ["qaoa", "vqe"])
def test_maximize(algorithm: str) -> None:
    matrix = QUBOS[0]
    if algorithm == "qaoa":
        outputs, costs = _optimize_qaoa(matrix, goal="maximize")
    else:
        outputs, costs = vqe_tests._optimize(_vqe(matrix, goal="maximize"))
    maximum = -_optimum([[-value for value in row] for row in matrix])

    assert costs[-1] < costs[0]
    prefix = f"{algorithm}_{algorithm}_1_"
    solution = outputs[prefix + "solution_bitstring"]
    assert _value(matrix, solution) == pytest.approx(maximum)
    assert outputs[prefix + "solution_value"] == pytest.approx(maximum)


@pytest.mark.parametrize("algorithm", ["qaoa", "vqe"])
def test_workflow_shows_solution(algorithm: str) -> None:
    root: ET.Element
    if algorithm == "qaoa":
        root, _ = qaoa_tests._workflow(_qaoa(QUBOS[0]).model_dump())
    else:
        root = vqe_tests._workflow(vqe_tests._request(_vqe(QUBOS[0]).model_dump()))
    labels = {
        str(field.get("id")): field.get("label")
        for field in root.iter("{http://camunda.org/schema/1.0/bpmn}formField")
    }
    prefix = f"{algorithm}_{algorithm}_1_"
    assert (
        labels[prefix + "solution_bitstring"] == "Solution (character i = variable i)"
    )
    assert labels[prefix + "solution_value"] == "QUBO value of the solution"
    assert prefix + "partition" not in labels
