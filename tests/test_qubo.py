import pytest

from app.qubo import parse_qubo, qubo_couplings, qubo_scale, qubo_to_ising


def test_parse_qubo() -> None:
    matrix = parse_qubo(" [[-1, 2.5, 1], [-0.5, 1e-1, 0], [-1, 0, 0]]\n")

    assert matrix == [[-1, 2.5, 1], [-0.5, 0.1, 0], [-1, 0, 0]]
    # Q[0][2] + Q[2][0] = 0 cancels out
    assert qubo_couplings(matrix) == {(0, 1): 2.0}


def test_parse_qubo_to_maximize() -> None:
    assert parse_qubo("[[-1, 2], [0, 3]]", "maximize") == [[1, -2], [0, -3]]


def test_qubo_scale() -> None:
    matrix = [[-1.0, 2.0], [0.0, 3.0]]
    assert qubo_to_ising(matrix) == ([(0, 1, 0.5)], [0.0, -2.0])
    assert qubo_scale(matrix) == 2 * 2.0


@pytest.mark.parametrize(
    ("qubo", "message"),
    [
        (" ", "needs a matrix"),
        ("abc", "'abc' is not a QUBO matrix"),
        ("[[1, 2]", "is not a QUBO matrix"),
        ("5", "'5' is not a QUBO matrix"),
        ("[1, 2]", "is not a QUBO matrix"),
        ("[[1, 'a'], [0, 1]]", "row 0 contains 'a'"),
        ("[[1, 2], [True, 1]]", "row 1 contains True"),
        ("[[1, 2], [0, 1e999]]", "row 1 contains non-finite values"),
        (f"[[1, 2], [0, {10**400}]]", "too large"),
        ("[]", "at least 2 variables"),
        ("[[1]]", "at least 2 variables"),
        ("[[1, 2], [3]]", "must be square: row 1 has 1 entries, expected 2"),
        ("[[1, 2], [-2, 1]]", "no quadratic couplings"),
    ],
)
def test_parse_qubo_error(qubo: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_qubo(qubo)
