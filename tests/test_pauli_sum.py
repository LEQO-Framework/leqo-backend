import pytest

from app.pauli_sum import measurement_groups, parse_pauli_sum


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("0.5*X0X1 - 1.0*Z0 + 0.3", {"XX": 0.5, "ZI": -1.0, "II": 0.3}),
        ("Z1", {"IZ": 1.0}),
        ("-Y0", {"YI": -1.0}),
        ("2 Z0 Z1", {"ZZ": 2.0}),
        (" 2*Z1*X0 ", {"XZ": 2.0}),
        ("1e-3*Z0+.5Z1", {"ZI": 0.001, "IZ": 0.5}),
        ("Z0 + 2*Z0 + 1 - 1", {"ZI": 3.0}),
    ],
)
def test_parse_pauli_sum(text: str, expected: dict[str, float]) -> None:
    assert parse_pauli_sum(text, 2) == expected


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "empty"),
        ("hello Q9", "Invalid Hamiltonian at 'hello Q9'"),
        ("Z0 X", "Invalid Hamiltonian at 'X'"),
        ("Z0 0.5", "Invalid Hamiltonian at '0.5'"),
        ("Z0 +", "Invalid Hamiltonian at '\\+'"),
        ("0.5*", "Invalid Hamiltonian"),
        ("*Z0", "Invalid Hamiltonian"),
        ("Z0\nZ1", "Invalid Hamiltonian"),
        ("Z0\n", "Invalid Hamiltonian"),
        ("nan*Z0", "Invalid Hamiltonian"),
        ("1e999*Z0", "too large"),
        ("Z7", "'Z7' in the Hamiltonian uses qubit 7, but there are only 2 qubits"),
        ("Z0X0", "Qubit 0 is used twice"),
        ("0.3", "at least one Pauli term"),
        ("Z0 - Z0", "at least one Pauli term"),
    ],
)
def test_invalid_pauli_sum(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_pauli_sum(text, 2)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Z0 - 0.5*Z1 + Z0Z1 + 3", {"ZZ": {"II": 3, "ZI": 1, "ZZ": 1, "IZ": -0.5}}),
        ("X0", {"XZ": {"XI": 1}}),
        ("X0 + 0.5*Z1", {"XZ": {"XI": 1, "IZ": 0.5}}),
        ("0.1*Z0 + X0 + 2*Y1", {"XY": {"IY": 2, "XI": 1}, "ZZ": {"ZI": 0.1}}),
        (
            "X0X1 + Y0Y1 + Z0Z1",
            {"XX": {"XX": 1}, "YY": {"YY": 1}, "ZZ": {"ZZ": 1}},
        ),
    ],
)
def test_measurement_groups(text: str, expected: dict[str, dict[str, float]]) -> None:
    assert measurement_groups(parse_pauli_sum(text, 2)) == expected
