"""
Hamiltonians whose energy is minimized by VQE
"""

from __future__ import annotations

from dataclasses import dataclass

from app.pauli_sum import measurement_groups, parse_pauli_sum
from app.transformation_manager.utils import ProcessingException

_ENERGY_CODE = '''# terms measured by each circuit: Pauli string (character i = qubit i) -> coefficient
TERMS = __TERMS__


def expectation(counts, circuit):
    """Energy of the terms measured by a circuit, minimized by the optimizer."""
    shots = sum(counts.values())
    energy = 0.0
    for paulis, coefficient in TERMS[circuit].items():
        qubits = [i for i, pauli in enumerate(paulis) if pauli != "I"]
        signed = sum(
            count * (-1) ** sum(bit(sample, i) for i in qubits)
            for sample, count in counts.items()
        )
        energy += coefficient * signed / shots
    return energy


def update_solution(state, counts):
    """The solution is the energy, single samples are not needed."""
    state["circuits"] = state.get("circuits", 0) + 1
'''

_SOLUTION_CODE = """__P__energy = state.get("final_cost", best_cost)
__P__circuits = state["circuits"]
"""


@dataclass(frozen=True)
class HamiltonianProblem:
    """
    Minimize the energy of a Hamiltonian.
    """

    groups: dict[str, dict[str, float]]
    """Measurement basis of each circuit -> terms."""

    num_qubits: int

    @staticmethod
    def parse(observable: str, num_qubits: int | None) -> HamiltonianProblem:
        """
        The problem of a Hamiltonian like ``0.5*X0X1 - 1.0*Z0 + 0.3``.
        """
        if num_qubits is None:
            raise ProcessingException(
                "The number of qubits of the Hamiltonian is missing."
            )
        terms = parse_pauli_sum(observable, num_qubits)
        return HamiltonianProblem(measurement_groups(terms), num_qubits)

    @property
    def cost_code(self) -> str:
        """
        Python functions ``expectation`` and ``update_solution`` of the optimizer service.
        """
        return _ENERGY_CODE.replace("__TERMS__", repr(list(self.groups.values())))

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
        return {"energy": "Energy (final measurement)", "circuits": "Executed circuits"}
