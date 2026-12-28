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
