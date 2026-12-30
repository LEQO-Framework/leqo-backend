"""
Parser for the edges of graph problems (clauses for Max2SAT).
"""

import ast


def parse_edges(edges_str: str, problem: str) -> tuple[list[list[int]], int, bool]:
    """Extracts edges, dynamic register width, and DIMACS status."""
    try:
        edges = ast.literal_eval(edges_str)
        if edges and isinstance(edges, list) and not isinstance(edges[0], list):
            edges = [edges[i : i + 2] for i in range(0, len(edges), 2)]

        flattened_edges = [lit for edge in edges for lit in edge]
        if any(lit < 0 for lit in flattened_edges) or (
            problem == "Max2SAT"
            and 0 not in flattened_edges
            and len(flattened_edges) > 0
        ):
            is_dimacs = True
            num_qubits = max(abs(lit) for lit in flattened_edges)
        else:
            is_dimacs = False
            num_qubits = max(flattened_edges) + 1 if flattened_edges else 2
    except Exception:
        edges = [[0, 1]]
        num_qubits = 2
        is_dimacs = False
    return edges, num_qubits, is_dimacs


def check_edges(edges_str: str, problem: str) -> None:
    """Raises a ValueError if the edges (clauses for Max2SAT) are missing or invalid."""
    name = "clause" if problem == "Max2SAT" else "edge"
    if not edges_str.strip():
        raise ValueError(f"{problem} needs a list of {name}s like [[0,1],[1,2]].")
    try:
        edges = ast.literal_eval(edges_str)
    except Exception as exc:
        raise ValueError(
            f"'{edges_str}' is not a list of {name}s like [[0,1],[1,2]]."
        ) from exc
    if not isinstance(edges, list | tuple):
        raise ValueError(f"'{edges_str}' is not a list of {name}s like [[0,1],[1,2]].")
    if not edges:
        raise ValueError(f"The list of {name}s for {problem} is empty.")
    if isinstance(edges, list) and not isinstance(edges[0], list):
        edges = [edges[i : i + 2] for i in range(0, len(edges), 2)]

    for edge in edges:
        if (
            not isinstance(edge, list | tuple)
            or len(edge) != 2  # noqa: PLR2004
            or any(type(value) is not int for value in edge)
        ):
            raise ValueError(f"The {name} {edge} is not a pair of integers like [0,1].")
        if problem != "Max2SAT" and (min(edge) < 0 or edge[0] == edge[1]):
            raise ValueError(
                f"The edge {edge} must connect two different, non-negative nodes."
            )
    values = [value for edge in edges for value in edge]
    if min(values) < 0 and 0 in values:
        raise ValueError(
            "Clauses with negated variables count from 1, so 0 is not allowed."
        )
