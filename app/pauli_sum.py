"""
Parser for Hamiltonians given as weighted sum of Pauli strings.
"""

import math
import re

_TERM_REGEX = re.compile(
    r"(?P<sign>[+-]?)[ \t]*"
    r"(?P<coefficient>(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)?"
    r"(?P<times>[ \t]*\*)?[ \t]*"
    r"(?P<paulis>(?:[XYZ][0-9]+(?:[ \t]*\*?[ \t]*(?=[XYZ]))?)*)[ \t]*"
)
_PAULI_REGEX = re.compile(r"([XYZ])([0-9]+)")


def parse_pauli_sum(text: str, num_qubits: int) -> dict[str, float]:
    """
    Parse a Hamiltonian like ``0.5*X0X1 - 1.0*Z0 + 0.3``.

    :param text: The weighted Pauli strings, a plain number is a constant term.
    :param num_qubits: Number of qubits the Hamiltonian acts on.
    :return: Pauli string (character i = qubit i, e.g. ``XX``) -> coefficient.
    :raises ValueError: If the Hamiltonian is invalid.
    """
    text = text.strip(" \t")
    if not text:
        raise ValueError("The Hamiltonian is empty.")

    terms: dict[str, float] = {}
    position = 0
    while position < len(text):
        match = _TERM_REGEX.match(text, position)
        if (
            match is None
            or not (match["coefficient"] or match["paulis"])
            or (match["times"] and not (match["coefficient"] and match["paulis"]))
            or (position > 0 and not match["sign"])
        ):
            raise ValueError(
                f"Invalid Hamiltonian at '{text[position:]}'. "
                "Expected a sum like '0.5*X0X1 - 1.0*Z0 + 0.3'."
            )
        position = match.end()

        coefficient = float(match["sign"] + (match["coefficient"] or "1"))
        if not math.isfinite(coefficient):
            raise ValueError(f"The coefficient in '{match[0].strip()}' is too large.")
        paulis = _pauli_string(match["paulis"], num_qubits)
        terms[paulis] = terms.get(paulis, 0.0) + coefficient

    terms = {paulis: value for paulis, value in terms.items() if value != 0}
    if not terms.keys() - {"I" * num_qubits}:
        raise ValueError("The Hamiltonian needs at least one Pauli term like 'Z0'.")
    return terms


def _pauli_string(paulis: str, num_qubits: int) -> str:
    result = ["I"] * num_qubits
    for pauli, index in _PAULI_REGEX.findall(paulis):
        qubit = int(index)
        if qubit >= num_qubits:
            raise ValueError(
                f"'{pauli}{index}' in the Hamiltonian uses qubit {qubit}, but there are "
                f"only {num_qubits} qubits (counted from 0)."
            )
        if result[qubit] != "I":
            raise ValueError(f"Qubit {qubit} is used twice in '{paulis.strip()}'.")
        result[qubit] = pauli
    return "".join(result)


def measurement_groups(terms: dict[str, float]) -> dict[str, dict[str, float]]:
    """
    Groups terms that can be measured with one circuit, largest coefficients first.

    :param terms: Terms from function parse_pauli_sum
    :return: Measurement basis (e.g. ``XZ``) -> terms of the group.
    """
    groups: list[tuple[str, dict[str, float]]] = []
    for paulis, coefficient in sorted(terms.items(), key=lambda term: -abs(term[1])):
        for i, (basis, group) in enumerate(groups):
            pairs = list(zip(basis, paulis, strict=True))
            if all("I" in pair or pair[0] == pair[1] for pair in pairs):
                merged = "".join(p if b == "I" else b for b, p in pairs)
                groups[i] = (merged, {**group, paulis: coefficient})
                break
        else:
            groups.append((paulis, {paulis: coefficient}))
    return {basis.replace("I", "Z"): group for basis, group in groups}
