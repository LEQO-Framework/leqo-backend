"""
Graph problems that are optimized by variational algorithms in workflows.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.graph_edges import parse_edges

_COST_CODE = '''PROBLEM = __PROBLEM__
EDGES = __EDGES__
IS_DIMACS = __IS_DIMACS__


def literal(sample, value):
    """Truth value of a Max-2-SAT literal (a qubit in state 1 is true)."""
    if IS_DIMACS:
        return bit(sample, abs(value) - 1) == (1 if value > 0 else 0)
    return bit(sample, value) == 1


def cost(sample):
    """Cost of a measured sample, minimized by the optimizer."""
    if PROBLEM == "Max2SAT":
        return -sum(1 for u, v in EDGES if literal(sample, u) or literal(sample, v))
    if PROBLEM == "GraphColoring":
        return sum(1 for u, v in EDGES if bit(sample, u) == bit(sample, v))
    # MaxCut
    return -sum(1 for u, v in EDGES if bit(sample, u) != bit(sample, v))


def solution_value(sample):
    """Value of a sample: cut edges (MaxCut), satisfied clauses (Max2SAT), conflicts (GraphColoring)."""
    return cost(sample) if PROBLEM == "GraphColoring" else -cost(sample)
'''

SAMPLE_CODE = '''

def best_sample(counts):
    """Measured sample with the lowest cost, the most frequent one on ties."""
    return min(counts, key=lambda sample: (cost(sample), -counts[sample]))


def expectation(counts, circuit):
    shots = sum(counts.values())
    return sum(count * cost(sample) for sample, count in counts.items()) / shots


def update_solution(state, counts):
    """Keep the best sample measured in all iterations."""
    sample = best_sample(counts)
    if state.get("best_sample") is None or cost(sample) < cost(state["best_sample"]):
        state["best_sample"] = sample
'''
"""Functions of the optimizer service for problems with a cost for each sample."""

_SOLUTION_CODE = """# best sample measured in all iterations. For MaxCut: the bitstring
# (character i = node i), the cut value (number of cut edges) and the partition into
# the nodes with 0 and the nodes with 1. Max2SAT: the assignment and the number of
# satisfied clauses, GraphColoring: the coloring and the number of conflicts.
solution = state["best_sample"]
__P__solution_bitstring = "".join(str(bit(solution, q)) for q in range(NUM_QUBITS))
__P__solution_value = solution_value(solution)
# nodes (MaxCut, GraphColoring) or variables (Max2SAT, 1-based for DIMACS literals)
offset = 1 if IS_DIMACS else 0
__P__partition = [
    [q + offset for q in range(NUM_QUBITS) if bit(solution, q) == 0],
    [q + offset for q in range(NUM_QUBITS) if bit(solution, q) == 1],
]
"""


@dataclass(frozen=True)
class GraphProblem:
    """
    MaxCut, Max2SAT or GraphColoring on a list of edges (clauses for Max2SAT).
    """

    name: str
    edges: list[list[int]]
    num_qubits: int
    is_dimacs: bool
    """Whether the edges are DIMACS literals (Max2SAT, 1-based, negative = negated)."""

    @staticmethod
    def parse(name: str, edges: str) -> GraphProblem:
        """
        Same interpretation of the edges as in the QAOA enricher.
        """
        return GraphProblem(name, *parse_edges(edges, name))

    @property
    def cost_code(self) -> str:
        """
        Python functions ``expectation`` and ``update_solution`` of the optimizer service.
        """
        return (
            (_COST_CODE + SAMPLE_CODE)
            .replace("__PROBLEM__", repr(self.name))
            .replace("__EDGES__", repr([list(edge) for edge in self.edges]))
            .replace("__IS_DIMACS__", repr(self.is_dimacs))
        )

    @property
    def solution_code(self) -> str:
        """
        Python code of the optimizer service that sets the solution variables.
        """
        return _SOLUTION_CODE

    @property
    def solution_labels(self) -> dict[str, str]:
        """
        Output variables of the solution with their labels in "Analyze Results".
        """
        bitstring_label, value_label, partition_label = {
            "MaxCut": (
                "Maximum cut bitstring (character i = node i)",
                "Cut value (cut edges)",
                "Partition (nodes with 0 / nodes with 1)",
            ),
            "Max2SAT": (
                "Assignment (character i = qubit i, 1 = true)",
                "Satisfied clauses",
                "Variables (false / true)",
            ),
            "GraphColoring": (
                "Coloring (character i = node i)",
                "Conflicts (edges with the same color)",
                "Color classes (color 0 / color 1)",
            ),
        }[self.name]
        if self.name == "Max2SAT" and self.is_dimacs:
            bitstring_label = "Assignment (character i = variable i+1, 1 = true)"
        return {
            "solution_bitstring": bitstring_label,
            "solution_value": value_label,
            "partition": partition_label,
        }
