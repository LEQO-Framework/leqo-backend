import pytest

from app.graph_edges import check_edges


@pytest.mark.parametrize(
    ("problem", "edges", "message"),
    [
        ("MaxCut", " ", "MaxCut needs a list of edges"),
        ("Max2SAT", "", "Max2SAT needs a list of clauses"),
        ("MaxCut", "abc", "'abc' is not a list of edges"),
        ("MaxCut", "[[0,1]", "is not a list of edges"),
        ("MaxCut", "5", "'5' is not a list of edges"),
        ("MaxCut", "[]", "list of edges for MaxCut is empty"),
        ("MaxCut", "[[]]", "not a pair of integers"),
        ("MaxCut", "[0,1,2]", "not a pair of integers"),
        ("MaxCut", "[[0,1,2]]", "not a pair of integers"),
        ("MaxCut", "[[0,1],2]", "The edge 2 is not a pair of integers"),
        ("MaxCut", "[(0,1),(1,2)]", "not a pair of integers"),
        ("MaxCut", "[[0,1.5]]", "not a pair of integers"),
        ("MaxCut", "[['a','b']]", "not a pair of integers"),
        ("MaxCut", "[[0,-1]]", "two different, non-negative nodes"),
        ("GraphColoring", "[[1,1]]", "two different, non-negative nodes"),
        ("Max2SAT", "[[0,-1]]", "0 is not allowed"),
    ],
)
def test_check_edges_error(problem: str, edges: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        check_edges(edges, problem)
