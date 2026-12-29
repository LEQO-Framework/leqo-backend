"""
Parser for QUBO matrices.
"""

import ast
import math

MIN_QUBO_VARIABLES = 2


def parse_qubo(qubo_str: str) -> list[list[float]]:
    """Extracts the matrix of a QUBO, e.g. '[[-1, 2], [0, -1]]'."""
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
