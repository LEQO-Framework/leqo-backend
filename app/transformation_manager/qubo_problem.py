"""
QUBOs that are optimized by variational algorithms in workflows.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.qubo import parse_qubo
from app.transformation_manager.graph_problem import SAMPLE_CODE

_COST_CODE = '''QUBO = __QUBO__


def cost(sample):
    """Value x^T Q x of a measured sample, minimized by the optimizer."""
    ones = [q for q in range(NUM_QUBITS) if bit(sample, q)]
    return sum(QUBO[i][j] for i in ones for j in ones)
'''

_SOLUTION_CODE = """# best sample measured in all iterations: values of the variables
# (character i = variable i) and the value of the QUBO
solution = state["best_sample"]
__P__solution_bitstring = "".join(str(bit(solution, q)) for q in range(NUM_QUBITS))
__P__solution_value = cost(solution)
"""


@dataclass(frozen=True)
class QuboProblem:
    """
    Minimize ``x^T Q x`` with one qubit per variable.
    """

    matrix: list[list[float]]

    @staticmethod
    def parse(qubo: str) -> QuboProblem:
        """
        The problem of a matrix like ``[[-1, 2], [0, -1]]``.
        """
        return QuboProblem(parse_qubo(qubo))

    @property
    def num_qubits(self) -> int:
        """
        Number of variables.
        """
        return len(self.matrix)

    @property
    def cost_code(self) -> str:
        """
        Python functions ``expectation`` and ``update_solution`` of the optimizer service.
        """
        return (_COST_CODE + SAMPLE_CODE).replace("__QUBO__", repr(self.matrix))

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
        return {
            "solution_bitstring": "Solution (character i = variable i)",
            "solution_value": "QUBO value of the solution",
        }
