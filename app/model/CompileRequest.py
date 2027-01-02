"""
This module defines the data models for compile requests.
It provides classes to model metadata, node data, and the complete compile request.
"""

from __future__ import annotations

import ast
import math
import re
from abc import ABC
from collections.abc import Iterable
from contextlib import suppress
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.algorithm_selection.models import QuantumAlgorithm
from app.openqasm3.stdgates import (
    OneQubitGate,
    OneQubitGateWithAngle,
    OneQubitGateWithParams,
    ThreeQubitGate,
    TwoQubitGate,
    TwoQubitGateWithAngle,
    TwoQubitGateWithParam,
    TwoQubitGateWithParams,
)
from app.optimizers import Optimizer
from app.qubo import QuboGoal


def _infer_int_bit_size(value: int) -> int:
    """
    Derive the minimal two's-complement bit width required to represent value.
    """

    if value >= 0:
        return max(1, value.bit_length())
    return max(1, (-value - 1).bit_length() + 1)


class OptimizeSettings(ABC):
    """
    Abstract base class providing optimization settings.
    """

    optimizeWidth: int | None
    """If set, enables circuit width optimization with a user-defined priority."""

    optimizeDepth: int | None
    """If set, enables circuit depth optimization with a user-defined priority."""


class MetaData(BaseModel, OptimizeSettings):
    """
    Contains metadata for a compile request, including versioning and optimization preferences.
    """

    version: str
    """Version identifier of the project or model."""

    name: str
    """Name of the quantum circuit or model."""

    description: str
    """Human-readable description of the model."""

    author: str
    """Author of the model."""

    optimizeWidth: Annotated[int, Field(gt=0)] | None = None
    """Optimization setting for reducing circuit width (optional)."""

    optimizeDepth: Annotated[int, Field(gt=0)] | None = None
    """Optimization setting for reducing circuit depth (optional)."""

    containsPlaceholder: bool | None = None
    """Specifies if the model contains placeholder."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class BaseNode(BaseModel):
    """
    Abstract base class for all node types used in a compile request.
    """

    id: str
    """Unique identifier for the node."""

    label: str | None = None
    """Optional label for the node used for display purposes."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class ImplementationNode(BaseNode):
    """
    Node containing a user-defined OpenQASM implementation.
    """

    type: Literal["implementation"] = "implementation"

    implementation: str
    """Raw code associated with the node."""

    language: Literal["openqasm", "python"] = "openqasm"
    """
    Language of :attr:`implementation`.
    Python implementations can only be compiled into a workflow (as external service task).
    """

    requirements: str | None = Field(default=None, exclude=True)
    """
    Content of a pip requirements file for python implementations.
    Merged with the packages detected from the imports of :attr:`implementation`.
    """

    files: dict[str, str] | None = Field(default=None, exclude=True)
    """
    Files of a python implementation (e.g. data it reads), as file name -> base64
    content. They are put next to the code of the generated service, which runs in that
    directory, so the code opens them by name.
    """

    propertyValues: dict[str, Any] | None = Field(default=None, exclude=True)
    """
    Values of the ``@property`` variables of a python implementation, set in the model.
    Properties without value become variables of the workflow.
    """

    environment: dict[str, Any] | str | None = Field(default=None, exclude=True)
    """
    Environment variables of the service container of a python implementation,
    as dict or as content of a ``.env`` file (``NAME=VALUE`` lines).
    """

    model_config = ConfigDict(use_attribute_docstrings=True)


# region Boundary Nodes
class EncodeValueNode(BaseNode):
    """
    Node representing quantum state encoding from classical values.
    """

    type: Literal["encode"] = "encode"

    encoding: Literal["amplitude", "angle", "basis", "custom", "matrix", "schmidt"]
    """Encoding scheme used (e.g. "amplitude", "basis", etc.)."""

    bounds: int = Field(ge=0, default=0, le=1)
    """Indicates whether values are clamped (0 or 1)."""

    decimalPrecision: int | None = Field(
        default=None, ge=0, json_schema_extra={"deprecated": True}
    )
    """
    Deprecated, use maxError. Number of decimal places for basis encoding of floats.
    Ignored if maxError is set.
    """

    errorTolerance: float | None = Field(
        default=None, gt=0, json_schema_extra={"deprecated": True}
    )
    """
    Deprecated, use maxError. Largest allowed deviation of each float in basis encoding.
    Ignored if maxError or decimalPrecision is set.
    """

    maxError: float | None = Field(default=None, ge=0, le=1)
    """
    Largest allowed error, a larger value allows a smaller circuit.
    Amplitude and Schmidt encoding: deviation of any measured probability, exact if not
    set or 0. Rounding in the circuit can add up to about 0.0001.
    Basis encoding of floats: deviation of each encoded value, must be above 0.
    If not set, the decimal places of the input are kept.
    Other encodings are always exact.
    """

    time: float = Field(default=1.0, gt=0, allow_inf_nan=False)
    """
    Matrix encoding: time t for which the operation e^(-iHt) is applied, usually small.
    Ignored by other encodings.
    """

    model_config = ConfigDict(use_attribute_docstrings=True)


class PrepareStateNode(BaseNode):
    """
    Node for preparing known quantum states like Bell or GHZ.
    """

    type: Literal["prepare"] = "prepare"

    quantumState: Literal["ϕ+", "ϕ-", "ψ+", "ψ-", "custom", "ghz", "uniform", "w"]
    """Type of quantum state to prepare (e.g. "ψ+", "ghz")."""

    size: int = Field(gt=0)
    """Number of qubits involved in state preparation."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="before")
    @classmethod
    def _normalize_state(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        normalized = data.copy()
        if normalized.get("type") == "statePreparationNode":
            normalized["type"] = "prepare"

        node_data = normalized.get("data")
        if isinstance(node_data, dict):
            if "quantumState" not in normalized:
                state_name = node_data.get("quantumStateName")
                if state_name is not None:
                    normalized["quantumState"] = str(state_name)

            if "size" not in normalized:
                size_value = node_data.get("size")
                if size_value is not None:
                    normalized["size"] = size_value

        if "quantumState" in normalized and normalized["quantumState"] is not None:
            normalized["quantumState"] = str(normalized["quantumState"]).lower()

        size_field = normalized.get("size")
        if isinstance(size_field, str):
            stripped = size_field.strip()
            if stripped:
                with suppress(ValueError):
                    normalized["size"] = int(stripped)

        return normalized


class SplitterNode(BaseNode):
    """
    Node that splits qubits into multiple branches.
    """

    type: Literal["splitter"] = "splitter"

    numberOutputs: int = Field(ge=2)
    """Number of output branches created."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class MergerNode(BaseNode):
    """
    Node that merges multiple input branches into a single stream.
    """

    type: Literal["merger"] = "merger"

    numberInputs: int = Field(ge=2)
    """Number of input branches merged."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class MeasurementNode(BaseNode):
    """
    Node performing quantum measurement on specified qubit indices.
    """

    type: Literal["measure"] = "measure"

    indices: list[Annotated[int, Field(ge=0)]]
    """List of qubit indices to measure."""

    basis: str = "Z"
    """Measurement basis or composite Pauli basis string. Defaults to Z-basis."""

    pauliStrings: list[str] = Field(default_factory=list)
    """Optional list of Pauli strings to measure in one measurement node."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="before")
    @classmethod
    def _normalize_measurement(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        normalized = data.copy()
        if normalized.get("type") == "measurementNode":
            normalized["type"] = "measure"

        node_data = normalized.get("data")
        node_dict = node_data if isinstance(node_data, dict) else None

        indices = cls._parse_indices(normalized.get("indices"))
        if indices is None and node_dict is not None:
            indices = cls._parse_indices(node_dict.get("indices"))
            if indices is None:
                indices = cls._infer_indices_from_inputs(node_dict.get("inputs"))

        if indices is not None:
            normalized["indices"] = indices

        basis = cls._parse_basis(normalized.get("basis"))
        if basis is None and node_dict is not None:
            basis = cls._parse_basis(
                cls._first_existing_value(
                    node_dict,
                    (
                        "basis",
                        "measurementBasis",
                        "basisType",
                        "measurementBasisType",
                    ),
                )
            )

        if basis is not None:
            normalized["basis"] = basis

        pauli_strings = cls._parse_pauli_strings(normalized.get("pauliStrings"))
        if pauli_strings is None:
            pauli_strings = cls._parse_pauli_strings(normalized.get("pauli_strings"))

        if pauli_strings is None and node_dict is not None:
            pauli_strings = cls._parse_pauli_strings(
                cls._first_existing_value(
                    node_dict,
                    (
                        "pauliStrings",
                        "pauli_strings",
                        "pauliString",
                        "pauli_string",
                        "measurementPauliStrings",
                    ),
                )
            )

        if pauli_strings is not None:
            normalized["pauliStrings"] = pauli_strings

        return normalized

    @staticmethod
    def _first_existing_value(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
        for key in keys:
            value = data.get(key)
            if value is not None:
                return value

        return None

    @staticmethod
    def _parse_basis(value: Any) -> str | None:
        if not isinstance(value, str):
            return None

        normalized = value.strip().upper()
        alias = normalized.replace("_", " ").replace("-", " ")

        match alias:
            case "X BASIS":
                return "X"
            case "Y BASIS":
                return "Y"
            case "Z BASIS":
                return "Z"

        compact = normalized.replace(" ", "")
        if compact and all(char in {"I", "X", "Y", "Z"} for char in compact):
            return compact

        return None

    @classmethod
    def _parse_pauli_strings(cls, value: Any) -> list[str] | None:
        if isinstance(value, list):
            parsed_strings: list[str] = []
            for item in value:
                parsed = cls._parse_basis(item)
                if parsed is None:
                    return None
                parsed_strings.append(parsed)

            return parsed_strings or None

        if isinstance(value, str):
            parts = [
                part.strip()
                for part in value.replace(";", ",").split(",")
                if part.strip()
            ]

            parsed_parts: list[str] = []
            for part in parts:
                parsed = cls._parse_basis(part)
                if parsed is None:
                    return None
                parsed_parts.append(parsed)

            return parsed_parts or None

        return None

    @staticmethod
    def _coerce_indices(values: Iterable[Any]) -> list[int]:
        coerced: list[int] = []
        for raw in values:
            if isinstance(raw, int):
                coerced.append(raw)
                continue

            if isinstance(raw, str):
                stripped = raw.strip()
                if stripped:
                    with suppress(ValueError):
                        coerced.append(int(stripped))

        return coerced

    @classmethod
    def _parse_indices(cls, value: Any) -> list[int] | None:
        if isinstance(value, list):
            parsed = cls._coerce_indices(value)
            return parsed or None

        if isinstance(value, str):
            segments = [segment.strip() for segment in value.split(",")]
            parsed = cls._coerce_indices(segments)
            return parsed or None

        if isinstance(value, int):
            return [value]

        return None

    @staticmethod
    def _infer_indices_from_inputs(value: Any) -> list[int] | None:
        if not isinstance(value, list):
            return None

        logical_inputs = [
            entry
            for entry in value
            if not (isinstance(entry, dict) and "outputIdentifier" in entry)
        ]
        return list(range(len(logical_inputs))) if logical_inputs else None


BoundaryNode = (
    EncodeValueNode | PrepareStateNode | SplitterNode | MergerNode | MeasurementNode
)
# endregion


class QubitNode(BaseNode):
    """
    Node representing qubit allocation.
    """

    type: Literal["qubit"] = "qubit"

    size: int = Field(default=1, ge=1)
    """Number of qubits to allocate."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class GateNode(BaseNode):
    """
    Node representing application of a quantum gate.
    """

    type: Literal["gate"] = "gate"

    gate: OneQubitGate | TwoQubitGate | ThreeQubitGate | Literal["cnot", "toffoli"]
    """The gate to apply (e.g., "x", "cnot", etc.)."""

    controlCount: int = Field(default=0, ge=0)
    """Number of control qubits used for controlled gate application."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class ParameterizedGateNode(BaseNode):
    """
    Node representing a gate that requires one or more parameters.
    """

    type: Literal["gate-with-param"] = "gate-with-param"

    gate: (
        OneQubitGateWithAngle
        | OneQubitGateWithParams
        | TwoQubitGateWithParam
        | TwoQubitGateWithAngle
        | TwoQubitGateWithParams
    )
    """The parameterized gate to apply."""

    parameter: float | None = None
    """Single parameter value for one-parameter gates."""

    parameters: list[float] | None = None
    """Ordered angles in radians: u2 [phi, lambda], u3 [theta, phi, lambda],
    cu [theta, phi, lambda, gamma]. Also accepts [lambda] for u1.
    """

    controlCount: int = Field(default=0, ge=0)
    """Number of control qubits used for controlled gate application."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class MCMTGateNode(BaseNode):
    """
    Node representing a Multi-Controlled Multi-Target (MCMT) gate.
    """

    type: Literal["mcmt-gate"] = "mcmt-gate"

    baseGate: Literal["x", "y", "z", "h", "rx", "ry", "rz", "s", "sdg", "t", "tdg"]
    """The base gate to be controlled and applied to targets."""

    numControls: int = Field(gt=0)
    """Number of control qubits."""

    numTargets: int = Field(gt=0)
    """Number of target qubits."""

    parameter: float | None = None
    """Parameter for rotation gates (rx, ry, rz)."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class QFTNode(BaseNode):
    """
    Node representing the Quantum Fourier Transform on a qubit register.
    """

    type: Literal["qft"] = "qft"

    size: int | None = Field(default=None, gt=0)
    """Number of qubits the QFT acts on."""

    inverse: bool = False
    """Whether to generate the inverse Quantum Fourier Transform."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class QAOANode(BaseNode):
    """
    Node representing a Quantum Approximate Optimization Algorithm (QAOA) Ansatz generator.
    """

    type: Literal["qaoa"] = "qaoa"

    p: int = Field(gt=0)
    """Number of layers in the QAOA ansatz."""

    problem: Literal["MaxCut", "Max2SAT", "GraphColoring", "QUBO"] = "MaxCut"
    """The optimization problem to solve (defines the Cost Hamiltonian)."""

    optimizer: Optimizer
    """Classical optimizer intended for downstream execution."""

    maxIterations: Annotated[int, Field(gt=0)] | None = None
    """Default maximum of iterations of the optimizer in workflows, automatic if not set."""

    edges: str = ""
    """String representation of the graph edge list, e.g., '[[0,1], [1,2]]'."""

    qubo: str = ""
    """Square matrix Q of the problem "QUBO", e.g., '[[-1, 2], [0, -1]]'."""

    goal: QuboGoal = "minimize"
    """Only for "QUBO", whether x^T Q x is minimized or maximized."""

    gamma: str = ""
    beta: str = ""
    """Optimizer parameters."""

    outputIdentifier: str
    """The identifier for the generated quantum register."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class QPENode(BaseNode):
    """
    Node representing a first Quantum Phase Estimation implementation.
    """

    type: Literal["qpe"] = "qpe"

    estimationSize: int = Field(gt=0)
    """Number of qubits in the phase estimation register."""

    phase: float = Field(ge=0, lt=1)
    """Eigenphase used for the controlled phase unitary in QPE V1."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class ControlledUNode(BaseNode):
    """
    Node representing a controlled unitary matrix operation.
    """

    type: Literal["controlled-u"] = "controlled-u"

    matrix: list[list[float]]
    """Unitary matrix applied to the target qubits."""

    controlValue: Literal[0, 1] = 1
    """Control value that activates the unitary operation."""

    model_config = ConfigDict(use_attribute_docstrings=True)


# region Literals
class BitLiteralNode(BaseNode):
    """
    Node representing a fixed classical bit value (0 or 1).
    """

    type: Literal["bit"] = "bit"

    value: Literal[0, 1]
    """Bit value."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class BoolLiteralNode(BaseNode):
    """
    Node representing a boolean literal.
    """

    type: Literal["bool"] = "bool"

    value: bool
    """Boolean value."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class IntLiteralNode(BaseNode):
    """
    Node representing an integer literal.
    """

    type: Literal["int"] = "int"

    bitSize: int | None = Field(default=None, ge=1)

    """"Bit size of the integer (optional)."""

    value: int | str
    """Integer value."""

    @model_validator(mode="after")
    def _default_bit_size(self) -> IntLiteralNode:
        try:
            int_v = int(self.value)
            self.value = int_v

            if self.bitSize is None:
                self.bitSize = _infer_int_bit_size(int_v)

        except (ValueError, TypeError):
            # Not an integer literal (e.g. "a")
            # Leave value as-is and don't infer bitSize
            pass

        return self

    model_config = ConfigDict(use_attribute_docstrings=True)


class FloatLiteralNode(BaseNode):
    """
    Node representing a floating-point literal.
    """

    type: Literal["float"] = "float"

    bitSize: int | None = Field(default=None, ge=1)

    """Bit size of the float (optional)."""

    value: int | str | float
    """Float value."""

    @model_validator(mode="after")
    def _default_bit_size(self) -> FloatLiteralNode:
        if self.bitSize is None:
            self.bitSize = 32
        return self

    model_config = ConfigDict(use_attribute_docstrings=True)


class ArrayLiteralNode(BaseNode):
    """
    Node representing an array of values (integers or floats).
    """

    type: Literal["array"] = "array"

    values: list[int | float | list[int | float]]
    """Ordered list of values in the array (flattened for OpenQASM compatibility)."""

    elementBitSize: int | None = Field(default=None, ge=1)
    """Bit width of each element in the array (only used for integers)."""

    elementType: Literal["int", "float"] | None = None
    """Explicitly declare the type of the array elements."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="before")
    @classmethod
    def _coerce_values(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        normalized = data.copy()
        raw_values = normalized.get("values", normalized.get("value"))

        def parse_num(s: Any) -> int | float:
            str_s = str(s).strip()
            if not str_s:
                return 0
            if "." not in str_s and "e" not in str_s.lower():
                return int(str_s)
            number = float(str_s)
            if not math.isfinite(number):
                raise ValueError(f"Array value {str_s} is too large.")
            return number

        # Process elements while preserving 2D structures
        def process_element(val: Any) -> Any:
            if isinstance(val, (list, tuple)):
                # Keep the inner list structure intact, just parse its numbers
                return [process_element(item) for item in val]
            if isinstance(val, (int, float, str)):
                return parse_num(val)
            return val

        if isinstance(raw_values, str):
            try:
                parsed = ast.literal_eval(raw_values)
                processed = process_element(parsed)
            except (ValueError, SyntaxError):
                # Fallback for comma-separated single strings
                parts = [
                    p.strip()
                    for p in raw_values.replace(";", ",").split(",")
                    if p.strip()
                ]
                processed = [parse_num(p) for p in parts]
        elif isinstance(raw_values, Iterable) and not isinstance(
            raw_values, (str, bytes)
        ):
            processed = [process_element(v) for v in raw_values]
        else:
            processed = [process_element(raw_values)] if raw_values is not None else []

        normalized["values"] = processed

        if "elementType" not in normalized and processed:

            def has_float(v: Any) -> bool:
                if isinstance(v, list):
                    return any(has_float(i) for i in v)
                return isinstance(v, float)

            normalized["elementType"] = "float" if has_float(processed) else "int"

        return normalized

    @model_validator(mode="after")
    def _default_bit_size(self) -> ArrayLiteralNode:
        if self.elementType != "float" and self.elementBitSize is None:
            if self.values:
                # Make sure we only calculate bit_size for ints, ignoring floats
                ints_only = [v for v in self.values if isinstance(v, int)]
                if ints_only:
                    self.elementBitSize = max(
                        (_infer_int_bit_size(v) for v in ints_only), default=1
                    )
                else:
                    self.elementBitSize = 1
            else:
                self.elementBitSize = 1
        return self


class FileLiteralNode(BaseNode):
    """
    Node representing a file as a url.
    """

    type: Literal["file"] = "file"

    value: str
    """The url navigating to the file."""


class EditableNode(BaseNode):
    """
    Node representing an editable node for domain profiles.
    """

    type: Literal["editableNode"] = "editableNode"

    label: str | None = None
    """label of node"""

    propertyValues: dict[str, Any] = {}
    """Possible properties"""

    mapping: list[list[Any]] = [[]]  # is actually a nested list of lists of string
    """Possible mappings to valid other nodes"""

    isDataType: bool = True
    """true if node is a data type, false if it is an operator node"""

    model_config = ConfigDict(use_attribute_docstrings=True)


class StringLiteralNode(BaseNode):
    """
    Node representing a string literal.
    """

    type: Literal["string"] = "string"

    bitSize: int = Field(default=32, ge=1)
    """"Bit size of the string (optional)."""

    value: str
    """String value."""

    model_config = ConfigDict(use_attribute_docstrings=True)


LiteralNode = (
    BitLiteralNode
    | BoolLiteralNode
    | IntLiteralNode
    | FloatLiteralNode
    | ArrayLiteralNode
    | StringLiteralNode
    | FileLiteralNode
)
# endregion


class AncillaNode(BaseNode):
    """
    Node allocating ancillary qubits for temporary computation.
    """

    type: Literal["ancilla"] = "ancilla"

    size: int = Field(default=1, ge=1)
    """Number of ancilla qubits allocated."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class DeutschJozsaNode(BaseNode):
    """
    Node representing the Deutsch-Jozsa algorithm with a parameterized oracle.
    """

    type: Literal["deutsch-jozsa"] = "deutsch-jozsa"

    numQubits: Annotated[int, Field(gt=0)]
    """The number of query qubits (n) for the oracle."""

    oracleType: Literal["constant", "balanced"]
    """The type of hidden oracle to generate."""

    constantValue: Literal[0, 1] | None = None
    """The value to return if the oracle is constant."""

    balancedMask: Annotated[int, Field(ge=1)] | None = None
    """Integer mask dictating CNOT controls for a balanced oracle."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="after")
    def _validate_oracle_params(self) -> DeutschJozsaNode:
        if self.oracleType == "constant" and self.constantValue is None:
            raise ValueError("constantValue must be 0 or 1 for constant oracles.")

        if self.oracleType == "balanced":
            if self.balancedMask is None:
                raise ValueError("balancedMask must be provided for balanced oracles.")
            # Ensure the mask isn't larger than the available qubits can handle
            if self.balancedMask >= (1 << self.numQubits):
                raise ValueError(
                    f"balancedMask {self.balancedMask} is too large for {self.numQubits} query qubits."
                )

        return self


class UniversalOracleNode(BaseNode):
    """
    Arbitrary Oracle defined by a Truth Table.
    """

    type: Literal["universal-oracle"] = "universal-oracle"

    numQubits: Annotated[int, Field(gt=0)]
    """Number of query qubits (n). The truth table must be length 2^n."""

    targetStates: list[int]
    """List of integer indices representing the states where f(x)=1."""

    mode: Literal["boolean", "phase"]
    """
    'boolean': Flips a target qubit if f(x)=1 (Used for Deutsch-Jozsa).
    'phase': Flips the phase of the state if f(x)=1 (Used for Grover).
    """

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="before")
    @classmethod
    def _parse_target_states(cls, data: Any) -> Any:
        if isinstance(data, dict):
            ts = data.get("targetStates", "")
            if isinstance(ts, str):
                if not ts.strip():
                    data["targetStates"] = []
                else:
                    data["targetStates"] = [
                        int(x.strip()) for x in ts.split(",") if x.strip().isdigit()
                    ]
        return data

    @model_validator(mode="after")
    def _validate_bounds(self) -> UniversalOracleNode:
        max_val = (1 << self.numQubits) - 1
        for state in self.targetStates:
            if state < 0 or state > max_val:
                raise ValueError(
                    f"Target state {state} is out of bounds for {self.numQubits} qubits (max {max_val})."
                )
        return self


class GroverDiffuserNode(BaseNode):
    """
    Standard Grover Diffuser (Inversion about the mean).
    """

    type: Literal["grover-diffuser"] = "grover-diffuser"

    numQubits: Annotated[int, Field(gt=0)]
    """Number of qubits to apply the diffuser to."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class GroverNode(BaseNode):
    """
    Complete Grover's Algorithm node (State Prep + Oracle + Diffuser).
    """

    type: Literal["grover"] = "grover"

    numQubits: Annotated[int, Field(gt=0)]
    """Number of query qubits (n)."""

    targetStates: list[int]
    """Truth table representing the target states to search for."""

    numIterations: int | None = None
    """Number of times to repeat the Oracle and Diffuser. If None, optimally computed."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="before")
    @classmethod
    def _parse_target_states(cls, data: Any) -> Any:
        if isinstance(data, dict):
            ts = data.get("targetStates", "")
            if isinstance(ts, str):
                if not ts.strip():
                    data["targetStates"] = []
                else:
                    data["targetStates"] = [
                        int(x.strip()) for x in ts.split(",") if x.strip().isdigit()
                    ]

            # Handle optional iterations from frontend empty string
            iters = data.get("numIterations")
            if iters in {"", "Auto"}:
                data["numIterations"] = None
        return data

    @model_validator(mode="after")
    def _validate_bounds(self) -> GroverNode:
        max_val = (1 << self.numQubits) - 1
        for state in self.targetStates:
            if state < 0 or state > max_val:
                raise ValueError(
                    f"Target state {state} is out of bounds for {self.numQubits} qubits."
                )
        return self


class VQENode(BaseNode):
    """
    Models a Variational Quantum Eigensolver (VQE) node.
    """

    type: Literal["vqe"] = "vqe"

    problem: Literal["Hamiltonian", "MaxCut", "Max2SAT", "GraphColoring", "QUBO"] = (
        "Hamiltonian"
    )
    """The problem to solve, either the observable, a graph problem on the edges or a QUBO."""

    numQubits: Annotated[int, Field(gt=0)] | None = None
    """Only for "Hamiltonian", graph problems use the number of qubits of the edges
    and a QUBO has one qubit per variable."""

    ansatz: str

    """e.g., "HardwareEfficient", "RyRz" """
    layers: Annotated[int, Field(gt=0)]

    parameters: str
    """Comma-separated list of initial theta values """

    observable: str = ""
    """Weighted Pauli sum, e.g., "Z0Z1", "0.5*X0X1 - 1.0*Z0 + 0.3" """

    edges: str = ""
    """Edge list of the graph problem, e.g., '[[0,1], [1,2]]'."""

    qubo: str = ""
    """Square matrix Q of the problem "QUBO", e.g., '[[-1, 2], [0, -1]]'."""

    goal: QuboGoal = "minimize"
    """Only for "QUBO", whether x^T Q x is minimized or maximized."""

    optimizer: Optimizer
    """e.g., "COBYLA" """

    maxIterations: Annotated[int, Field(gt=0)] | None = None
    """Default maximum of iterations of the optimizer in workflows, automatic if not set."""

    outputIdentifier: str = "vqe_reg"

    model_config = ConfigDict(use_attribute_docstrings=True)


class QUBONode(BaseNode):
    """
    Models a QUBO whose algorithm is selected by the backend.

    The node is replaced by the node of the selected algorithm before the model is processed.
    """

    type: Literal["qubo"] = "qubo"

    qubo: str
    """Square matrix Q, e.g., '[[-1, 2], [0, -1]]'."""

    goal: QuboGoal = "minimize"
    """Whether x^T Q x is minimized or maximized."""

    algorithms: list[QuantumAlgorithm] = Field(
        default=list(QuantumAlgorithm), min_length=1
    )
    """Algorithms to select from."""

    runOn: Literal["simulator", "quantum_computer"] = "simulator"
    """For "quantum_computer", the NISQ Analyzer removes algorithms with a too high error chance."""

    optimizer: Optimizer
    """Classical optimizer of the selected algorithm."""

    maxIterations: Annotated[int, Field(gt=0)] | None = None
    """Default maximum of iterations of the optimizer in workflows, automatic if not set."""

    outputIdentifier: str = "qubo_reg"

    model_config = ConfigDict(use_attribute_docstrings=True)


# region ControlFlow
class NestedBlock(BaseModel):
    """
    Represents a subgraph or code block used inside control flow nodes.
    """

    nodes: list[NestableNode]
    """List of nodes within the block."""

    edges: list[Edge]
    """Connections between the nodes."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class IfThenElseNode(BaseNode):
    """
    Node representing conditional execution.
    """

    type: Literal["if-then-else"] = "if-then-else"

    condition: str
    """Condition expression used to branch execution."""

    thenBlock: NestedBlock
    """Code block executed if the condition is true."""

    elseBlock: NestedBlock
    """Code block executed if the condition is false."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class RepeatNode(BaseNode):
    """
    Node representing a repeat loop structure.
    """

    type: Literal["repeat"] = "repeat"

    iterations: int | None = Field(default=None, gt=0)
    """Number of loop iterations."""

    condition: str | None = None
    """
    Loop condition (e.g. ``a >= 1``), the block is repeated while it holds.
    Only supported for the workflow target, used instead of ``iterations``.
    """

    block: NestedBlock
    """Code block to repeat."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="after")
    def _iterations_or_condition(self) -> RepeatNode:
        if self.iterations is None and not self.condition:
            msg = "RepeatNode needs either iterations or a condition."
            raise ValueError(msg)
        return self


class WhileNode(BaseNode):
    """
    Node representing a native classical while loop structure.
    """

    type: Literal["while"] = "while"

    condition: str
    """Condition expression used to evaluate loop continuation."""

    block: NestedBlock
    """Code block to execute as long as the condition is true."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class ForNode(BaseNode):
    """
    Node representing a native classical for loop structure.
    """

    type: Literal["for"] = "for"

    iterator: str
    """The iterator variable name (e.g., 'i')."""

    range_start: int
    """Start of the loop range."""

    range_end: int
    """End of the loop range."""

    step: int = Field(default=1)
    """Step size for the loop."""

    block: NestedBlock
    """Code block to execute for each iteration."""

    model_config = ConfigDict(use_attribute_docstrings=True)


ControlFlowNode = IfThenElseNode | RepeatNode | WhileNode | ForNode
# endregion


class OperatorNode(BaseNode):
    """
    Node representing a classical operation (arithmetic, bitwise, comparison).
    """

    type: Literal["operator"] = "operator"

    operator: Literal[
        "+",
        "-",
        "*",
        "/",
        "**",
        "|",
        "&",
        "~",
        "^",
        "<",
        "<=",
        ">",
        ">=",
        "==",
        "!=",
        "min",
        "max",
    ]
    """Type of operator (e.g., "+", "&", "==")."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class PluginNode(BaseNode):
    """
    Node representing a plugin.
    """

    type: Literal["plugin"] = "plugin"

    pluginName: str
    """Name of the plugin"""

    clusteringAlgorithm: str | None = None
    """Selected clustering algorithm of the ML Node."""

    variant: str | None = None

    initEnum: str | None = None

    algorithmEnum: str | None = None

    methodEnum: str | None = None

    metricEnum: str | None = None

    minkowskiP: float | None = Field(default=None, ge=1)
    """Parameter p of the Minkowski metric (OPTICS), 2 if not set."""

    parameters: dict[str, str | int | float | bool] = {}
    """Settings of the block with the names and values that QHAna expects."""

    inputs: list[Any] = []
    """Possible inputs."""

    outputs: list[Any] = []
    """Possible outputs."""


class ApiConnectorOutput(BaseModel):
    """
    Output of an :class:`ApiConnectorNode`, extracted from the HTTP response.
    """

    name: str
    """Name of the process variable the output is stored in."""

    script: str
    """Script extracting the output from the connector variable ``response``."""

    model_config = ConfigDict(use_attribute_docstrings=True)


class ApiConnectorNode(BaseNode):
    """
    Custom operator implemented by an external HTTP API.
    Becomes a service task with a Camunda http-connector in the workflow.
    """

    type: Literal["api-connector"] = "api-connector"

    method: Literal["GET", "POST", "PUT", "PATCH", "DELETE"] = "POST"
    """HTTP method of the request."""

    url: str
    """URL of the API, absolute or relative to the deployment (e.g. ``/execution-service``)."""

    headers: dict[str, str] = {}
    """HTTP headers of the request."""

    payload: str | None = None
    """Script building the request body from the process variables (None = no body)."""

    outputs: list[ApiConnectorOutput] = []
    """Outputs extracted from the response, in order of the output ports."""

    scriptFormat: str = "groovy"
    """Script language of :attr:`payload` and the output scripts."""

    model_config = ConfigDict(use_attribute_docstrings=True)


NestableNode = (
    ImplementationNode
    | BoundaryNode
    | GateNode
    | QFTNode
    | QAOANode
    | QPENode
    | ControlledUNode
    | ParameterizedGateNode
    | MCMTGateNode
    | LiteralNode
    | AncillaNode
    | OperatorNode
    | DeutschJozsaNode
    | UniversalOracleNode
    | GroverDiffuserNode
    | GroverNode
    | PluginNode
    | ApiConnectorNode
    | EditableNode
    | VQENode
    | QUBONode
)

Node = NestableNode | QubitNode | ControlFlowNode


class Edge(BaseModel):
    """
    Represents a connection between two ports of nodes.
    """

    source: tuple[
        Annotated[str, Field(description="Source node Id")],
        Annotated[int, Field(ge=0, description="Output index of source node")],
    ]
    """Tuple of (node_id, output_index)."""

    target: tuple[
        Annotated[str, Field(description="Target node id")],
        Annotated[int, Field(ge=0, description="Input index of target node")],
    ]
    """Tuple of (node_id, input_index)."""

    size: int | None = None
    """Optional size override for the edge"""

    identifier: str | None = None
    """Optional name or alias of the connection."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="before")
    @classmethod
    def _normalize_edge(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        normalized = data.copy()

        def _convert_endpoint(field: str, handle_field: str) -> None:
            value = normalized.get(field)
            if isinstance(value, str):
                node_id = value
                index = 0
                handle = normalized.get(handle_field)

                if isinstance(handle, str):
                    if handle.endswith(node_id):
                        prefix = handle[: -len(node_id)]
                    else:
                        prefix = handle

                    match = re.search(r"(\d+)(?!.*\d)", prefix)
                    if match is not None:
                        index = int(match.group(1))

                normalized[field] = (node_id, index)

        _convert_endpoint("source", "sourceHandle")
        _convert_endpoint("target", "targetHandle")

        size_value = normalized.get("size")
        if isinstance(size_value, str):
            stripped = size_value.strip()
            if stripped:
                with suppress(ValueError):
                    normalized["size"] = int(stripped)

        return normalized


def _normalize_schmidt_encoding_name(value: Any) -> str | None:
    if not isinstance(value, str):
        return None

    normalized = value.strip().lower().replace("_", " ").replace("-", " ")

    if normalized in {"schmidt", "schmidt decomposition"}:
        return "schmidt"

    return None


def _first_existing_value(data: dict[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        value = data.get(key)
        if value is not None:
            return value

    return None


def _normalize_state_preparation_node(converted: dict[str, Any]) -> None:
    data_field = converted.get("data")

    if isinstance(data_field, dict):
        encoding = _normalize_schmidt_encoding_name(data_field.get("encodingType"))
        if encoding is not None:
            converted["type"] = "encode"
            converted["encoding"] = encoding
            converted.setdefault("label", data_field.get("label"))
            return

    converted["type"] = "prepare"


def _normalize_data_type_node(converted: dict[str, Any]) -> None:
    data_field = converted.get("data")
    if not isinstance(data_field, dict):
        return

    data_type = data_field.get("dataType")
    if not isinstance(data_type, str):
        return

    match data_type.lower():
        case "array":
            converted["type"] = "array"
            converted.setdefault("label", data_field.get("label"))

            if "values" not in converted and "value" in data_field:
                converted["values"] = data_field["value"]

            if "elementBitSize" not in converted and "bitSize" in data_field:
                converted["elementBitSize"] = data_field["bitSize"]

        case "qubit":
            converted["type"] = "qubit"
            converted.setdefault("label", data_field.get("label"))

            if "size" not in converted:
                size_value = _first_existing_value(
                    data_field,
                    ("size", "numberQubits", "numberOutputs", "value"),
                )
                if size_value is not None:
                    converted["size"] = size_value


class CompileRequest(BaseModel):
    """
    Top-level object representing a full graph-based quantum compile request.
    """

    metadata: MetaData
    """General information and optimization preferences."""

    compilation_target: Literal["qasm", "workflow", "qiskit", "braket"] = "qasm"
    """Compilation target. Either "qasm" (default), "workflow" or "qiskit"."""

    nodes: list[Annotated[Node, Field(discriminator="type")]]
    """List of all nodes forming the program graph."""

    edges: list[Edge]
    """Directed edges defining input-output relationships between nodes."""

    model_config = ConfigDict(use_attribute_docstrings=True)

    @model_validator(mode="before")
    @classmethod
    def _normalize_nodes(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data

        normalized = data.copy()
        nodes = normalized.get("nodes")
        if not isinstance(nodes, list):
            return normalized

        converted_nodes: list[Any] = []
        for node in nodes:
            if not isinstance(node, dict):
                converted_nodes.append(node)
                continue

            converted = node.copy()
            node_type = converted.get("type")

            if node_type == "statePreparationNode":
                _normalize_state_preparation_node(converted)
            elif node_type == "measurementNode":
                converted["type"] = "measure"
            elif node_type == "dataTypeNode":
                _normalize_data_type_node(converted)

            converted_nodes.append(converted)

        normalized["nodes"] = converted_nodes
        return normalized


EnrichableNode = (
    BoundaryNode
    | GateNode
    | ParameterizedGateNode
    | MCMTGateNode
    | QFTNode
    | QAOANode
    | QPENode
    | ControlledUNode
    | LiteralNode
    | AncillaNode
    | OperatorNode
    | QubitNode
    | DeutschJozsaNode
    | UniversalOracleNode
    | GroverDiffuserNode
    | GroverNode
    | VQENode
)


class SingleInsertMetaData(BaseModel):
    """
    Models the metadata of a single insert.
    """

    width: Annotated[int, Field(gt=0)] | None = None
    depth: Annotated[int, Field(gt=0)] | None = None


class SingleInsert(BaseModel):
    """
    Single insertion of an implementation for the enricher.
    """

    node: Annotated[EnrichableNode, Field(discriminator="type")]

    implementation: str

    metadata: SingleInsertMetaData


class InsertRequest(BaseModel):
    """
    Models a request for an implementation insert into the enricher.
    """

    inserts: list[SingleInsert]
