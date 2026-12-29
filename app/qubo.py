"""
Parser for QUBO matrices.
"""

import ast
import math
from typing import Literal

MIN_QUBO_VARIABLES = 2

QuboGoal = Literal["minimize", "maximize"]


def parse_qubo(qubo_str: str, goal: QuboGoal = "minimize") -> list[list[float]]:
    """
    Extracts the matrix of a QUBO, e.g. '[[-1, 2], [0, -1]]'.

    For the goal "maximize" it is negated, so that the solution has the smallest value.
    """
    if not qubo_str.strip():
        raise ValueError("QUBO needs a matrix like [[-1, 2], [0, -1]].")
    try:
        rows = ast.literal_eval(qubo_str.strip())
    except Exception as exc:
        raise ValueError(
            f"'{qubo_str}' is not a QUBO matrix like [[-1, 2], [0, -1]]."
        ) from exc
    if not isinstance(rows, list) or not all(isinstance(row, list) for row in rows):
        raise ValueError(f"'{qubo_str}' is not a QUBO matrix like [[-1, 2], [0, -1]].")
    for index, row in enumerate(rows):
        for value in row:
            if type(value) not in (int, float):
                raise ValueError(
                    f"QUBO matrix row {index} contains {value!r}, which is not a number."
                )
    try:
        matrix = [[float(value) for value in row] for row in rows]
    except OverflowError as exc:
        raise ValueError("QUBO matrix contains a number that is too large.") from exc
    check_qubo(matrix)
    if goal == "maximize":
        return [[-value for value in row] for row in matrix]
    return matrix


def check_qubo(matrix: list[list[float]]) -> None:
    """Raises a ValueError if the matrix is not a valid QUBO."""
    n = len(matrix)
    if n < MIN_QUBO_VARIABLES:
        raise ValueError(f"QUBO needs at least {MIN_QUBO_VARIABLES} variables.")
    for index, row in enumerate(matrix):
        if len(row) != n:
            raise ValueError(
                f"QUBO matrix must be square: row {index} has {len(row)} entries, expected {n}."
            )
        if not all(math.isfinite(value) for value in row):
            raise ValueError(f"QUBO matrix row {index} contains non-finite values.")
    if not qubo_couplings(matrix):
        raise ValueError("QUBO has no quadratic couplings.")


def qubo_couplings(matrix: list[list[float]]) -> dict[tuple[int, int], float]:
    """Non-zero quadratic couplings ``(i, j) -> Q[i][j] + Q[j][i]`` with ``i < j``."""
    n = len(matrix)
    return {
        (i, j): matrix[i][j] + matrix[j][i]
        for i in range(n)
        for j in range(i + 1, n)
        if matrix[i][j] + matrix[j][i] != 0
    }


def qubo_to_ising(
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


def qubo_scale(matrix: list[list[float]]) -> float:
    """QAOA divides the QUBO by this number, so that the largest Ising coefficient is 1/2."""
    couplings, fields = qubo_to_ising(matrix)
    return 2 * max(abs(value) for value in [*(j for _, _, j in couplings), *fields])
