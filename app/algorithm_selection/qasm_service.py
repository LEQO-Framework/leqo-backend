"""
Generate OpenQASM circuits for a QUBO with the existing enricher strategies
and analyze them with the NISQ Analyzer.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from app.algorithm_selection.models import (
    Candidate,
    CandidateEvaluation,
    QuantumAlgorithm,
    QUBOProblem,
)
from app.algorithm_selection.nisq_client import (
    NisqAnalyzerClient,
    NisqAnalyzerError,
    NoSuitableQpuError,
)
from app.enricher import EnricherStrategy, ParsedImplementationNode
from app.enricher.qaoa import QAOAEnricherStrategy
from app.enricher.vqe import VQEEnricherStrategy
from app.model.CompileRequest import Node as FrontendNode
from app.model.CompileRequest import QAOANode, VQENode
from app.openqasm3.printer import leqo_dumps

QUBIT_REGISTER = "q"


class UnsupportedCircuitError(Exception):
    """
    The enricher strategy did not generate a circuit.
    """


@dataclass(frozen=True)
class GeneratedCircuit:
    """
    OpenQASM 3 circuit of one candidate for a QUBO.
    """

    candidate: Candidate
    qasm: str
    width: int


def _qaoa_node(qubo: QUBOProblem, layers: int) -> QAOANode:
    """
    QAOA node whose cost layer is the Ising Hamiltonian of the QUBO.

    The "QUBO" cost layer of :class:`~app.enricher.qaoa.QAOAEnricherStrategy` maps
    ``x = (1 - z) / 2`` and has one weighted ZZ interaction per coupling
    and one RZ gate per non-zero local field.
    The angles are untrained, which is enough for the gate structure the NISQ Analyzer needs.
    """

    qubit_of = {variable: q for q, variable in enumerate(qubo.coupled_variables)}
    edges = [[qubit_of[i], qubit_of[j], w] for (i, j), w in qubo.couplings.items()]
    linear = [qubo.matrix[i][i] for i in qubo.coupled_variables]
    return QAOANode(
        id="qubo-qaoa",
        p=layers,
        problem="QUBO",
        optimizer="COBYLA",
        edges=str(edges),
        linear=str(linear),
        outputIdentifier=QUBIT_REGISTER,
    )


def _vqe_node(qubo: QUBOProblem, layers: int) -> VQENode:
    """
    VQE node with the hardware-efficient ansatz on one qubit per coupled variable.
    """

    return VQENode(
        id="qubo-vqe",
        numQubits=len(qubo.coupled_variables),
        ansatz="HardwareEfficient",
        layers=layers,
        parameters="",
        observable="Z0",
        optimizer="COBYLA",
        outputIdentifier=QUBIT_REGISTER,
    )


@dataclass(frozen=True)
class AlgorithmImplementation:
    """
    Builds the frontend node of an algorithm for a QUBO and names the strategy that enriches it.
    """

    build_node: Callable[[QUBOProblem, int], FrontendNode]
    strategy: EnricherStrategy


# All algorithms of this project that can be applied to an arbitrary QUBO.
ALGORITHM_IMPLEMENTATIONS: dict[QuantumAlgorithm, AlgorithmImplementation] = {
    QuantumAlgorithm.QAOA: AlgorithmImplementation(_qaoa_node, QAOAEnricherStrategy()),
    QuantumAlgorithm.VQE: AlgorithmImplementation(_vqe_node, VQEEnricherStrategy()),
}


DEFAULT_CANDIDATES = (
    Candidate(algorithm=QuantumAlgorithm.QAOA, layers=1),
    Candidate(algorithm=QuantumAlgorithm.VQE, layers=1),
)


class QuboCircuitService:
    """
    Generates the circuits of all candidates and analyzes them with the NISQ Analyzer.
    """

    def __init__(
        self,
        nisq_client: NisqAnalyzerClient,
        candidates: Sequence[Candidate] = DEFAULT_CANDIDATES,
    ):
        """
        :param nisq_client: Client of the NISQ Analyzer.
        :param candidates: Algorithms and circuit depths to choose from.
        """

        if not candidates:
            msg = "At least one candidate is needed."
            raise ValueError(msg)
        self.nisq_client = nisq_client
        self.candidates = list(candidates)

    async def generate(
        self, qubo: QUBOProblem, candidate: Candidate
    ) -> GeneratedCircuit:
        """
        Generate the OpenQASM 3 circuit of one candidate with its enricher strategy
        and measure all qubits.
        """

        implementation = ALGORITHM_IMPLEMENTATIONS[candidate.algorithm]
        node = implementation.build_node(qubo, candidate.layers)
        results = list(await implementation.strategy.enrich(node, None))
        if not results:
            msg = f"{type(implementation.strategy).__name__} did not enrich {node.id}."
            raise UnsupportedCircuitError(msg)

        enriched = results[0].enriched_node
        if not isinstance(enriched, ParsedImplementationNode):
            msg = f"Expected a parsed implementation for {node.id}."
            raise UnsupportedCircuitError(msg)
        program = enriched.implementation

        width = results[0].meta_data.width
        if width is None:
            width = len(qubo.coupled_variables)
        measurement = f"bit[{width}] c;\nc = measure {QUBIT_REGISTER};\n"
        return GeneratedCircuit(
            candidate=candidate,
            qasm=leqo_dumps(program) + measurement,
            width=width,
        )

    async def analyze(self, qubo: QUBOProblem) -> list[CandidateEvaluation]:
        """
        Generate the circuits of all candidates and select a QPU for each with the NISQ Analyzer.
        """

        circuits = [await self.generate(qubo, c) for c in self.candidates]
        return list(await asyncio.gather(*(self._evaluate(c) for c in circuits)))

    async def _evaluate(self, circuit: GeneratedCircuit) -> CandidateEvaluation:
        candidate = circuit.candidate
        evaluation = CandidateEvaluation(
            algorithm=candidate.algorithm,
            layers=candidate.layers,
            qasm=circuit.qasm,
            width=circuit.width,
        )
        try:
            evaluation.qpu_selection = await self.nisq_client.select_qpu(
                circuit.qasm, f"qubo-{candidate.algorithm.lower()}-{candidate.layers}"
            )
            evaluation.nisq_reachable = True
        except NoSuitableQpuError as ex:
            evaluation.nisq_reachable = True
            evaluation.nisq_error = str(ex)
        except NisqAnalyzerError as ex:
            evaluation.nisq_error = str(ex)
        return evaluation
