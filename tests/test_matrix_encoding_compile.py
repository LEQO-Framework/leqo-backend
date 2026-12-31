"""
Compiles whole models with a matrix encoding and runs the resulting circuits.
"""

from time import sleep
from typing import Any

import numpy as np
import pytest
from qiskit import transpile
from qiskit_aer import AerSimulator
from starlette.testclient import TestClient

from app.main import app

SHOTS = 20_000
HERMITIAN = [[2.0, 1.0], [1.0, 3.0]]
NOT_HERMITIAN = [[1.0, 2.0], [0.0, 3.0]]


def _compile(
    target: str, matrix: list[list[float]], time: float, register: bool
) -> dict[str, Any]:
    n_qubits = 1 if matrix == HERMITIAN else 2
    nodes: list[dict[str, Any]] = [
        {"id": "a", "type": "array", "values": [v for row in matrix for v in row]},
        {"id": "u", "type": "encode", "encoding": "matrix", "time": time},
        {"id": "m", "type": "measure", "indices": list(range(n_qubits))},
    ]
    edges = [
        {"source": ["a", 0], "target": ["u", 0]},
        {"source": ["u", 0], "target": ["m", 0]},
    ]
    if register:
        nodes += [
            {"id": "q", "type": "qubit"},
            {"id": "h", "type": "gate", "gate": "h"},
        ]
        edges += [
            {"source": ["q", 0], "target": ["h", 0]},
            {"source": ["h", 0], "target": ["u", 1]},
        ]
    request = {
        "metadata": {
            "version": "1.0.0",
            "name": "Matrix Encoding",
            "description": "",
            "author": "",
        },
        "compilation_target": target,
        "nodes": nodes,
        "edges": edges,
    }
    with TestClient(app) as client:
        uuid = client.post("/compile", json=request).json()["uuid"]
        for _ in range(100):
            status: dict[str, Any] = client.get(f"/status/{uuid}").json()
            if status["status"] in {"completed", "failed"}:
                break
            sleep(0.1)
        if status["status"] == "completed":
            status["code"] = client.get(f"/results/{uuid}").text
    return status


@pytest.mark.parametrize(
    ("matrix", "hermitian", "register"),
    [
        (HERMITIAN, HERMITIAN, False),
        (HERMITIAN, HERMITIAN, True),
        (
            NOT_HERMITIAN,
            [[0, 0, 1, 2], [0, 0, 0, 3], [1, 0, 0, 0], [2, 3, 0, 0]],
            False,
        ),
    ],
)
def test_compiled_circuit_applies_the_time_evolution(
    matrix: list[list[float]], hermitian: list[list[float]], register: bool
) -> None:
    time = 0.7
    assert _compile("qasm", matrix, time, register)["status"] == "completed"
    status = _compile("qiskit", matrix, time, register)
    assert status["status"] == "completed", status

    namespace: dict[str, Any] = {}
    exec(status["code"], namespace)
    simulator = AerSimulator(seed_simulator=1)
    circuit = transpile(namespace["qc"], simulator)
    counts = simulator.run(circuit, shots=SHOTS).result().get_counts()

    # e^(-iHt) applied to |0...0>, or to the state after the Hadamard gate
    values, vectors = np.linalg.eigh(np.array(hermitian))
    start = np.zeros(len(hermitian))
    start[0] = 1
    if register:
        start[:] = 1 / np.sqrt(2)
    state = vectors @ (np.exp(-1j * values * time) * (vectors.T @ start))

    measured = np.zeros(len(state))
    for bits, count in counts.items():
        measured[int(bits.replace(" ", ""), 2)] += count / SHOTS
    np.testing.assert_allclose(measured, np.abs(state) ** 2, atol=0.02)


def test_register_must_fit_the_matrix() -> None:
    status = _compile("qasm", NOT_HERMITIAN, 0.7, register=True)
    assert status["status"] == "failed"
    assert "Expected size 2 for input 1" in str(status["result"])
