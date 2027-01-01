"""
Optimization loop for variational algorithms in workflows.

For the workflow target, a quantum group containing a variational algorithm (e.g. a QAOANode)
becomes one loop that optimizes the parameters of its circuit with the selected optimizer::

    +-> Set Parameters -> Compile (backend) -> Execute Job -> Get Results
    |       -> Optimize Parameters (python service)
    |       -> (converged or max iterations reached?) --yes--> Analyze Results
    +------------------------------------------------------no--+

* The first iteration uses the parameters of the node in the model.
* "Set Parameters" writes the current parameters into the node of the model, which is
  then compiled into OpenQASM by the backend and executed.
* "Optimize Parameters" is a generated python service (external task). It computes the
  value of the cost function from the measured counts and asks the optimizer for the
  next parameters, which are used at the start of the next iteration.
* The maximum number of iterations is an input of the workflow (start form).

The service is stateless: the evaluated parameters and costs are stored in a process
variable and the deterministic optimizer is replayed on this history to get the next
point (ask-and-tell on top of ``scipy.optimize.minimize``).
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from typing import Any

from app.angles import parse_angles
from app.enricher.vqe import DEFAULT_ANGLE
from app.model.CompileRequest import (
    ImplementationNode,
    MeasurementNode,
    QAOANode,
    VQENode,
)
from app.optimizers import OPTIMIZER_CODE, OPTIMIZER_NAMES
from app.qubo import qubo_scale
from app.transformation_manager.bpmn_templates import WRITE_TEXT, groovy_string
from app.transformation_manager.graph_problem import GraphProblem
from app.transformation_manager.hamiltonian_problem import HamiltonianProblem
from app.transformation_manager.qubo_problem import QuboProblem
from app.transformation_manager.utils import ProcessingException


@dataclass(frozen=True)
class OptimizationLoop:
    """
    Optimization loop of a node with a parametrized circuit.
    """

    node: QAOANode | VQENode
    name: str
    """Name of the algorithm in the labels of the workflow."""

    problem: GraphProblem | HamiltonianProblem | QuboProblem
    parameters: dict[str, list[float]]
    """Fields of the node that are optimized, with their initial values."""

    max_evaluations: int
    """Default of the maximum number of circuit evaluations."""

    cost_scale: float = 1.0
    """The optimizer gets the cost divided by this number."""

    nelder_mead_step: float | None = None
    """Size of the first steps of Nelder-Mead, None for the default of scipy."""

    final_measurement: bool = False
    """Measure the best parameters again at the end to get a more reliable cost."""

    bases: tuple[str, ...] = ()
    """Measurement bases if each evaluation needs its own circuits, one per basis."""

    full_circuit: bool = False
    """Run the circuit with all connected blocks once at the end."""


def find_optimization_loop(nodes: list[Any]) -> OptimizationLoop | None:
    """
    The loop of the first node (dict or frontend node) with a variational algorithm, or None.
    """
    _check_connected_blocks(nodes)
    for node in nodes:
        if isinstance(node, QAOANode):
            return qaoa_loop(node)
        if isinstance(node, dict) and node.get("type") == "qaoa":
            return qaoa_loop(QAOANode.model_validate(node))
        if isinstance(node, VQENode):
            return vqe_loop(node, full_circuit=len(nodes) > 1)
        if isinstance(node, dict) and node.get("type") == "vqe":
            return vqe_loop(VQENode.model_validate(node), full_circuit=len(nodes) > 1)
    return None


def _check_connected_blocks(nodes: list[Any]) -> None:
    """
    Blocks connected to QAOA or VQE need a measurement and no second variational algorithm.
    """
    algorithms = [node for node in nodes if isinstance(node, QAOANode | VQENode)]
    if len(nodes) == 1 or not algorithms:
        return
    name = algorithms[0].type.upper()
    if len(algorithms) > 1:
        raise ProcessingException(
            f"{name} cannot be connected to another VQE or QAOA in workflows."
        )
    if not any(
        isinstance(node, MeasurementNode)
        or "measure" in str(getattr(node, "implementation", ""))
        for node in nodes
    ):
        raise ProcessingException(
            f"The blocks connected to {name} need a measurement in workflows."
        )


def variable_prefix(loop: OptimizationLoop) -> str:
    """
    Prefix of the process variables of the optimization loop.
    """
    return f"{loop.node.type}_" + re.sub(r"\W", "_", loop.node.id) + "_"


def optimizer_node_id(group_id: str, loop: OptimizationLoop) -> str:
    """
    ID of the (generated) python node that optimizes the parameters of a quantum group.
    """
    return f"{group_id}_{variable_prefix(loop)}optimizer"


def measurement_node_id(loop: OptimizationLoop) -> str:
    """
    ID of the (generated) node that measures all qubits of the node.
    """
    return f"{loop.node.id}_{loop.node.type}_measurement"


def converged_variable(loop: OptimizationLoop) -> str:
    """
    Process variable that is true once the optimizer has converged.
    """
    return variable_prefix(loop) + "converged"


def iteration_variable(loop: OptimizationLoop) -> str:
    """
    Process variable with the number of the current iteration of the loop.
    """
    return variable_prefix(loop) + "iteration"


def max_iterations_reached_variable(loop: OptimizationLoop) -> str:
    """
    Process variable that is true once the maximum number of iterations is reached.
    """
    return variable_prefix(loop) + "max_iterations_reached"


def max_iterations_variable(loop: OptimizationLoop) -> str:
    """
    Workflow input (start form) with the maximum number of iterations of the loop.
    """
    return variable_prefix(loop) + "maxIterations"


def loop_condition(loop: OptimizationLoop) -> str:
    """
    Condition of the flow back to the start of the loop: neither converged nor the
    maximum number of iterations reached.
    """
    return (
        "${!"
        + converged_variable(loop)
        + " && !"
        + max_iterations_reached_variable(loop)
        + "}"
    )


def _max_evaluations(node: QAOANode | VQENode, num_angles: int) -> int:
    """
    The setting of the node, or automatically 10 evaluations per angle, at least 100.
    """
    return node.maxIterations or max(100, 10 * num_angles)


def qaoa_loop(qaoa: QAOANode) -> OptimizationLoop:
    """
    The optimization loop of a QAOA node.
    """
    problem: GraphProblem | QuboProblem
    cost_scale = 1.0
    if qaoa.problem == "QUBO":
        problem = QuboProblem.parse(qaoa.qubo, qaoa.goal)
        cost_scale = qubo_scale(problem.matrix)
    else:
        problem = GraphProblem.parse(qaoa.problem, qaoa.edges)
    return OptimizationLoop(
        node=qaoa,
        name="QAOA",
        problem=problem,
        parameters={
            "gamma": _parameters(qaoa.gamma, qaoa.p, 0.5),
            "beta": _parameters(qaoa.beta, qaoa.p, 0.2),
        },
        max_evaluations=_max_evaluations(qaoa, 2 * qaoa.p),
        cost_scale=cost_scale,
    )


def vqe_loop(vqe: VQENode, full_circuit: bool = False) -> OptimizationLoop:
    """
    The optimization loop of a VQE node.
    """
    problem: GraphProblem | HamiltonianProblem | QuboProblem
    bases: tuple[str, ...] = ()
    if vqe.problem == "Hamiltonian":
        problem = HamiltonianProblem.parse(vqe.observable, vqe.numQubits)
        bases = tuple(problem.groups)
    elif vqe.problem == "QUBO":
        problem = QuboProblem.parse(vqe.qubo, vqe.goal)
    else:
        problem = GraphProblem.parse(vqe.problem, vqe.edges)
    rotations = 2 if vqe.ansatz == "RyRz" else 1
    num_angles = rotations * problem.num_qubits * (vqe.layers + 1)
    return OptimizationLoop(
        node=vqe,
        name="VQE",
        problem=problem,
        parameters={
            "parameters": _parameters(vqe.parameters, num_angles, DEFAULT_ANGLE)
        },
        max_evaluations=_max_evaluations(vqe, num_angles),
        nelder_mead_step=1.0,
        final_measurement=vqe.problem == "Hamiltonian",
        bases=bases,
        full_circuit=full_circuit,
    )


def _parameters(value: str, layers: int, default: float) -> list[float]:
    """
    Initial parameters, filled up like in the QAOA enricher.
    """
    parsed = parse_angles(value)
    fill = parsed[-1] if parsed else default
    return (parsed + [fill] * layers)[:layers]


def model_for_group(
    request: dict[str, Any],
    group_node_ids: set[str],
    loop: OptimizationLoop,
) -> dict[str, Any]:
    """
    The model compiled in each iteration: the nodes of the quantum group and the data
    type nodes connected to them. If the group does not measure, all qubits of the node
    are measured, as the optimizer needs the counts.
    """
    nodes = list(request.get("nodes", []))
    edges = list(request.get("edges", []))
    inputs = {
        edge["source"][0]
        for edge in edges
        if edge["target"][0] in group_node_ids
        and edge["source"][0] not in group_node_ids
    }
    keep = group_node_ids | {
        node["id"]
        for node in nodes
        if node["id"] in inputs and node.get("type") not in {"implementation"}
    }
    group_nodes = [node for node in nodes if node["id"] in keep]
    group_edges = [
        edge
        for edge in edges
        if edge["source"][0] in keep and edge["target"][0] in keep
    ]

    has_measurement = any(node.get("type") == "measure" for node in group_nodes)
    output_used = any(edge["source"][0] == loop.node.id for edge in group_edges)
    if not has_measurement and not output_used:
        measurement_id = measurement_node_id(loop)
        group_nodes.append(
            {
                "id": measurement_id,
                "type": "measure",
                "label": f"{loop.name} Measurement",
                "indices": list(range(loop.problem.num_qubits)),
                **({"basis": loop.bases[0]} if loop.bases else {}),
            }
        )
        group_edges.append({"source": [loop.node.id, 0], "target": [measurement_id, 0]})

    return {
        **request,
        "compilation_target": "qasm",
        "nodes": group_nodes,
        "edges": group_edges,
    }


_SET_PARAMETERS_SCRIPT = """import groovy.json.JsonSlurper
import groovy.json.JsonBuilder

// model of the quantum group with the __NAME__ node
def modelObj = new JsonSlurper().parseText('__MODEL__')
__SET_FULL_CIRCUIT__
modelObj.nodes.each { node ->
    // placeholders of int nodes, as in the placeholder flow
    if (node.type == "int" && (node.value instanceof String)) {
        def placeholderValue = execution.getVariable(node.value)
        if (placeholderValue != null && placeholderValue.toString().trim() != "") {
            node.value = placeholderValue
        } else {
            throw new RuntimeException("Missing value for placeholder: " + node.value)
        }
    }
    // current parameters of the optimization loop (unset in the first iteration)
    if (node.id == "__NODE_ID__") {
__SET_PARAMETERS__
    }
__SET_BASIS__}

execution.setVariable("model", writeText("model", new JsonBuilder(modelObj).toPrettyString()))

// number of the current iteration of the optimization loop (1 in the first one)
def iteration = execution.getVariable("__PREFIX__iteration")
iteration = iteration == null ? 1 : (iteration as int) + 1
execution.setVariable("__PREFIX__iteration", iteration)
println "__NAME__ iteration ${iteration} of ${execution.getVariable("__PREFIX__maxIterations")}"

// counter of the status polls of the compilation, reset in every iteration
execution.setVariable("iterations", 0)
"""


_SET_FULL_CIRCUIT_SCRIPT = """
// after the optimization: all connected blocks with the best parameters
if (execution.getVariable("__PREFIX__full_circuit") == true) {
    modelObj = new JsonSlurper().parseText('__FULL_MODEL__')
}
"""


_SET_BASIS_SCRIPT = """    // measurement basis of the next circuit (unset in the first iteration)
    if (node.id == "__MEASUREMENT_ID__") {
        def basis = execution.getVariable("__PREFIX__basis")
        if (basis != null) {
            node.basis = basis
        }
    }
"""


def set_parameters_script(
    model: dict[str, Any],
    loop: OptimizationLoop,
    full_model: dict[str, Any] | None = None,
) -> str:
    """
    Groovy script that writes the current parameters into the model to compile.
    """
    lines = [
        f'        def {name} = execution.getVariable("__PREFIX__{name}")'
        for name in loop.parameters
    ]
    for name in loop.parameters:
        lines += [
            f"        if ({name} != null) {{",
            f"            node.{name} = {name}.toString()",
            "        }",
        ]
    values = ", ".join(f"{name}=${{node.{name}}}" for name in loop.parameters)
    lines.append(f'        println "__NAME__ parameters: {values}"')
    return (
        _SET_PARAMETERS_SCRIPT.replace("__MODEL__", groovy_string(json.dumps(model)))
        .replace("__SET_FULL_CIRCUIT__", _SET_FULL_CIRCUIT_SCRIPT if full_model else "")
        .replace("__FULL_MODEL__", groovy_string(json.dumps(full_model)))
        .replace("__SET_PARAMETERS__", "\n".join(lines))
        .replace("__SET_BASIS__", _SET_BASIS_SCRIPT if loop.bases else "")
        .replace("__MEASUREMENT_ID__", measurement_node_id(loop))
        .replace("__NAME__", loop.name)
        .replace("__NODE_ID__", loop.node.id)
        .replace("__PREFIX__", variable_prefix(loop))
        + WRITE_TEXT
    )


_OPTIMIZER_CODE = '''# Generated by LEQO: optimizes the parameters of the __NAME__ node __NODE_ID__.
# @output __P__optimizer, __PARAMETER_NAMES__, __P__converged, __P__max_iterations_reached
# @output __P__best_cost, __P__evaluations, __P__iteration, __P__state
# @output __SOLUTION_NAMES__
#
# The loop ends when the optimizer converged or __P__maxIterations parameter sets were
# evaluated (workflow input, defaults to __MAX_EVALUATIONS__).
import json

import numpy as np
from scipy.optimize import minimize

# @input
resultExecution = None
# @input
__P__state = None
# @input
__P__maxIterations = None

OPTIMIZER = __OPTIMIZER__
OPTIMIZER_NAME = __OPTIMIZER_NAME__
NUM_QUBITS = __NUM_QUBITS__
INITIAL_PARAMETERS = __INITIAL_PARAMETERS__
COST_SCALE = __COST_SCALE__
NELDER_MEAD_STEP = __NELDER_MEAD_STEP__
FINAL_MEASUREMENT = __FINAL_MEASUREMENT__
BASES = __BASES__
FULL_CIRCUIT = __FULL_CIRCUIT__
SEED = 42


def max_evaluations(value):
    """Iteration budget of the loop: the workflow input, if it is a positive number."""
    try:
        budget = int(str(value).strip())
    except (TypeError, ValueError):
        return __MAX_EVALUATIONS__
    return budget if budget > 0 else __MAX_EVALUATIONS__


MAX_EVALUATIONS = max_evaluations(__P__maxIterations)
# evaluations of the optimizer, one is reserved for the final measurement
BUDGET = max(1, MAX_EVALUATIONS - 1) if FINAL_MEASUREMENT else MAX_EVALUATIONS


def parse_counts(raw):
    """Counts of the qunicorn results as {sample (int): count}."""
    results = json.loads(raw) if isinstance(raw, str) else raw
    if isinstance(results, dict):
        results = [results]
    for result in results or []:
        if not isinstance(result, dict):
            continue
        result_type = str(result.get("result_type", result.get("resultType", "")))
        if result_type.upper() != "COUNTS":
            continue
        registers = (result.get("metadata") or result.get("meta") or {}).get(
            "registers"
        ) or []
        counts = {}
        for key, value in (result.get("data") or {}).items():
            tokens = str(key).split()
            if not tokens:
                continue
            index = 0
            if len(tokens) > 1:
                # several classical registers: take the one measuring the __NAME__ qubits
                sizes = [register.get("size") for register in registers]
                if NUM_QUBITS in sizes and len(sizes) == len(tokens):
                    index = sizes.index(NUM_QUBITS)
            token = tokens[index]
            sample = int(token, 16) if token.startswith("0x") else int(token, 2)
            counts[sample] = counts.get(sample, 0) + value
        if counts:
            return counts
    raise RuntimeError("The execution result does not contain measurement counts")


def bit(sample, qubit):
    return (sample >> qubit) & 1


__COST_CODE__

__OPTIMIZER_CODE__

state = __P__state
if isinstance(state, str):
    state = json.loads(state) if state.strip() else None
if not state:
    # the first circuit was executed with the initial parameters of the node
    state = {"history": [], "pending": INITIAL_PARAMETERS}

if state.get("pending") is not None:
    counts = parse_counts(resultExecution)
    update_solution(state, counts)
    # an evaluation is complete when all of its circuits were executed
    costs = state.setdefault("costs", [])
    costs.append(expectation(counts, len(costs)))
    if len(costs) >= len(BASES):
        if state.get("final"):
            state["final_cost"] = sum(costs)
        else:
            state["history"].append([state["pending"], sum(costs)])
        state["pending"] = None
        state["costs"] = []

history = state["history"]
scaled_history = [[point, value / COST_SCALE] for point, value in history]
next_point = state["pending"] or ask_optimizer(
    OPTIMIZER, scaled_history, INITIAL_PARAMETERS, BUDGET, SEED, NELDER_MEAD_STEP
)

best_point, best_cost = min(history, key=lambda entry: entry[1], default=(None, None))
# stop: the optimizer converged, or the iteration budget is used up
__P__max_iterations_reached = next_point is None and len(history) >= BUDGET
__P__converged = next_point is None and not __P__max_iterations_reached
if (
    FINAL_MEASUREMENT
    and next_point is None
    and "final_cost" not in state
    and len(history) < MAX_EVALUATIONS
):
    # one more iteration with the best parameters
    state["final"] = True
    next_point = best_point
    __P__max_iterations_reached = __P__converged = False
if FULL_CIRCUIT and next_point is None and not state.get("full_circuit"):
    # one more run with all connected blocks, not part of the optimization
    state["full_circuit"] = True
    __P__max_iterations_reached = __P__converged = False
if next_point is None:
    parameters = best_point
else:
    parameters = next_point
    state["pending"] = next_point

__PARAMETER_OUTPUTS__
__P__best_cost = best_cost
__P__evaluations = __P__iteration = len(history) + ("final_cost" in state)
__SOLUTION_CODE__
__P__state = state
__P__optimizer = OPTIMIZER_NAME
print(
    "__NAME__", OPTIMIZER_NAME, "iteration", __P__evaluations, "of", MAX_EVALUATIONS, "cost", history[-1][1] if history else None,
    "best", best_cost, "converged", __P__converged,
    "max iterations reached", __P__max_iterations_reached,
)
'''


def optimizer_code(loop: OptimizationLoop) -> str:
    """
    Python implementation (with @input/@output annotations) of the optimizer service.
    """
    initial: list[float] = []
    parameter_outputs = []
    for name, values in loop.parameters.items():
        start, end = len(initial), len(initial) + len(values)
        parameter_outputs.append(
            f'__P__{name} = ",".join(repr(float(x)) for x in parameters[{start}:{end}])'
        )
        initial += values
    parameter_names = [f"__P__{name}" for name in loop.parameters]
    if loop.bases:
        parameter_outputs.append('__P__basis = BASES[len(state["costs"])]')
        parameter_names.append("__P__basis")
    if loop.full_circuit:
        parameter_outputs += [
            '__P__full_circuit = state.get("full_circuit", False)',
            "__P__full_circuit_result = resultExecution",
        ]
        parameter_names += ["__P__full_circuit", "__P__full_circuit_result"]
    replacements = {
        "__OPTIMIZER_CODE__\n": OPTIMIZER_CODE,
        "__COST_CODE__\n": loop.problem.cost_code,
        "__SOLUTION_CODE__\n": loop.problem.solution_code,
        "__SOLUTION_NAMES__": ", ".join(
            f"__P__{name}" for name in loop.problem.solution_labels
        ),
        "__PARAMETER_OUTPUTS__": "\n".join(parameter_outputs),
        "__PARAMETER_NAMES__": ", ".join(parameter_names),
        "__NAME__": loop.name,
        "__NODE_ID__": loop.node.id,
        "__OPTIMIZER__": repr(loop.node.optimizer),
        "__OPTIMIZER_NAME__": repr(OPTIMIZER_NAMES[loop.node.optimizer]),
        "__NUM_QUBITS__": repr(loop.problem.num_qubits),
        "__INITIAL_PARAMETERS__": repr(initial),
        "__COST_SCALE__": repr(loop.cost_scale),
        "__NELDER_MEAD_STEP__": repr(loop.nelder_mead_step),
        "__FINAL_MEASUREMENT__": repr(loop.final_measurement),
        "__BASES__": repr(loop.bases),
        "__FULL_CIRCUIT__": repr(loop.full_circuit),
        "__MAX_EVALUATIONS__": repr(loop.max_evaluations),
        "__P__": variable_prefix(loop),
    }
    code = _OPTIMIZER_CODE
    for key, value in replacements.items():
        code = code.replace(key, value)
    ast.parse(code)  # generated code must be valid
    return code


def optimizer_node(group_id: str, loop: OptimizationLoop) -> ImplementationNode:
    """
    The python node of the optimizer service of a quantum group.
    """
    return ImplementationNode(
        id=optimizer_node_id(group_id, loop),
        label=f"Optimize {loop.name} Parameters ({OPTIMIZER_NAMES[loop.node.optimizer]})",
        language="python",
        implementation=optimizer_code(loop),
    )
