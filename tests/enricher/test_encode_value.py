import re
from math import sqrt

import pytest
import pytest_asyncio
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from app.enricher import Constraints
from app.enricher.encode_value import EncodeValueEnricherStrategy
from app.enricher.exceptions import (
    EncodingNotSupported,
    ExactFloatEncodingNotSupported,
)
from app.enricher.models import (
    EncodeValueNode,
    EncodingType,
    Input,
    InputType,
    NodeType,
)
from app.model.CompileRequest import EncodeValueNode as FrontendEncodeValueNode
from app.model.CompileRequest import PrepareStateNode as FrontendPrepareStateNode
from app.model.CompileRequest import SingleInsertMetaData
from app.model.data_types import (
    ArrayType,
    BitType,
    BoolType,
    FloatType,
    IntType,
    QubitType,
)
from app.model.exceptions import InputCountMismatch, InputTypeMismatch
from app.openqasm3.printer import leqo_dumps
from tests.enricher.utils import assert_enrichments

ENCODE_REGISTER_SIZE = 32
LITERAL_ENCODE_DEPTH = 2
BELL_STATE_WIDTH = 2


@pytest_asyncio.fixture(autouse=True)
async def setup_database_data(session: AsyncSession) -> None:
    node1 = EncodeValueNode(
        type=NodeType.ENCODE,
        depth=1,
        width=1,
        implementation="amplitude_impl",
        encoding=EncodingType.AMPLITUDE,
        bounds=1,
        inputs=[Input(index=0, type=InputType.FloatType, size=32)],
    )
    node2 = EncodeValueNode(
        type=NodeType.ENCODE,
        depth=2,
        width=2,
        implementation="angle_impl",
        encoding=EncodingType.ANGLE,
        bounds=0,
        inputs=[Input(index=0, type=InputType.IntType, size=32)],
    )
    node3 = EncodeValueNode(
        type=NodeType.ENCODE,
        depth=3,
        width=3,
        implementation="matrix_impl",
        encoding=EncodingType.MATRIX,
        bounds=1,
        inputs=[Input(index=0, type=InputType.BitType, size=32)],
    )
    node4 = EncodeValueNode(
        type=NodeType.ENCODE,
        depth=4,
        width=4,
        implementation="schmidt_impl",
        encoding=EncodingType.SCHMIDT,
        bounds=1,
        inputs=[Input(index=0, type=InputType.BoolType, size=1)],
    )

    session.add_all([node1, node2, node3, node4])
    await session.commit()


@pytest.mark.asyncio
async def test_insert_enrichtment(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
    )

    result = await EncodeValueEnricherStrategy(engine).insert_enrichment(
        node=node,
        implementation="basis_impl",
        requested_inputs={0: FloatType(size=32)},
        meta_data=SingleInsertMetaData(width=1, depth=1),
    )

    assert result is True
    async with AsyncSession(engine) as session:
        db_result = await session.execute(
            select(EncodeValueNode).where(
                EncodeValueNode.implementation == "basis_impl",
                EncodeValueNode.type == NodeType.ENCODE,
                EncodeValueNode.encoding == EncodingType.BASIS,
                EncodeValueNode.depth == 1,
                EncodeValueNode.width == 1,
            )
        )
        node_in_db = db_result.scalar_one_or_none()
        assert node_in_db is not None


@pytest.mark.asyncio
async def test_enrich_amplitude_encode_value_rejects_float_input(
    engine: AsyncEngine,
) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="amplitude",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    with pytest.raises(InputTypeMismatch):
        await EncodeValueEnricherStrategy(engine).enrich(node, constraints)


@pytest.mark.asyncio
async def test_enrich_angle_encode_value(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="angle",
        bounds=0,
    )
    constraints = Constraints(
        requested_inputs={0: IntType(size=32)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    result = await EncodeValueEnricherStrategy(engine).enrich(node, constraints)
    assert_enrichments(result, "angle_impl", 2, 2)


@pytest.mark.asyncio
async def test_enrich_matrix_encode_value_rejects_non_array_input(
    engine: AsyncEngine,
) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="matrix",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: BitType(size=32)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    with pytest.raises(InputTypeMismatch):
        await EncodeValueEnricherStrategy(engine).enrich(node, constraints)


@pytest.mark.asyncio
async def test_enrich_matrix_encode_value_dispatches_to_handler(
    engine: AsyncEngine,
) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="matrix",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, 4)},
        requested_input_values={0: [0, 1, 1, 0]},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = await EncodeValueEnricherStrategy(engine).enrich(node, constraints)
    result = next(iter(results))

    implementation_str = leqo_dumps(result.enriched_node.implementation)

    assert 'include "stdgates.inc";' in implementation_str
    assert "qubit[1] encoded;" in implementation_str
    assert "@leqo.output 0" in implementation_str
    assert "let out = encoded;" in implementation_str
    assert result.meta_data.width == 1


@pytest.mark.asyncio
async def test_enrich_schmidt_encode_value(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="schmidt",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: BoolType()},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    result = await EncodeValueEnricherStrategy(engine).enrich(node, constraints)
    assert_enrichments(result, "schmidt_impl", 4, 4)


@pytest.mark.asyncio
async def test_enrich_schmidt_encode_value_generates_circuit_for_array(
    engine: AsyncEngine,
) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="schmidt",
        bounds=0,
    )
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(1, 4)},
        requested_input_values={0: [1, 0, 0, 1]},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = await EncodeValueEnricherStrategy(engine).enrich(node, constraints)
    result = next(iter(results))

    implementation_str = leqo_dumps(result.enriched_node.implementation)

    assert "qubit[2] encoded;" in implementation_str
    assert "@leqo.output 0" in implementation_str
    assert "let out = encoded;" in implementation_str
    assert result.meta_data.width == BELL_STATE_WIDTH


@pytest.mark.asyncio
async def test_enrich_custom_encode_value(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="custom",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    with pytest.raises(
        EncodingNotSupported,
        match=r"^Encoding 'custom' not supported$",
    ):
        await EncodeValueEnricherStrategy(engine).enrich(node, constraints)


@pytest.mark.asyncio
async def test_enrich_unknown_node(engine: AsyncEngine) -> None:
    node = FrontendPrepareStateNode(
        id="1", label=None, type="prepare", quantumState="ghz", size=3
    )
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    result = await EncodeValueEnricherStrategy(engine).enrich(node, constraints)

    assert result == []


@pytest.mark.asyncio
async def test_enrich_encode_value_two_inputs(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=0,
    )
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32), 1: IntType(size=32)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    with pytest.raises(
        InputCountMismatch,
        match=r"^Node should have 1 inputs. Got 2.$",
    ):
        await EncodeValueEnricherStrategy(engine).enrich(node, constraints)


@pytest.mark.asyncio
async def test_enrich_encode_value_quibit_input(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: QubitType(size=1)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    with pytest.raises(
        InputTypeMismatch,
        match=r"^Expected type 'classical' for input 0. Got 'QubitType\(size=1\)'.$",
    ):
        await EncodeValueEnricherStrategy(engine).enrich(node, constraints)


@pytest.mark.asyncio
async def test_enrich_encode_value_bit_literal(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=0,
    )
    constraints = Constraints(
        requested_inputs={0: BitType(size=None)},
        requested_input_values={0: 1},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1

    result = results[0]
    implementation = result.enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "qubit[1] encoded;" in implementation_str
    assert implementation_str.count("x encoded[0];") == 1
    assert "@leqo.output 0" in implementation_str
    assert result.meta_data.width == 1
    assert result.meta_data.depth == 1


@pytest.mark.asyncio
async def test_enrich_encode_value_node_not_in_db(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: IntType(size=32)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1

    result = results[0]
    implementation = result.enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.input 0" in implementation_str
    assert "int[32] value;" in implementation_str
    assert "qubit[32] encoded;" in implementation_str
    assert implementation_str.count("if") == ENCODE_REGISTER_SIZE
    assert "x encoded[0];" in implementation_str
    assert "x encoded[31];" in implementation_str
    assert "@leqo.output 0" in implementation_str
    assert "let out = encoded;" in implementation_str
    assert result.meta_data.width == ENCODE_REGISTER_SIZE
    assert result.meta_data.depth == ENCODE_REGISTER_SIZE


@pytest.mark.asyncio
async def test_enrich_encode_value_node_not_in_db_with_literal_value(
    engine: AsyncEngine,
) -> None:
    expected_width = 3
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: IntType(size=expected_width)},
        requested_input_values={0: 5},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1

    result = results[0]
    implementation = result.enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.input 0" not in implementation_str
    assert "int[32] value;" not in implementation_str
    assert "if" not in implementation_str
    assert f"qubit[{expected_width}] encoded;" in implementation_str
    assert implementation_str.count("x encoded[0];") == 1
    assert implementation_str.count("x encoded[2];") == 1
    assert "x encoded[1];" not in implementation_str
    assert "@leqo.output 0" in implementation_str
    assert "@leqo.twos_complement true" not in implementation_str
    assert "let out = encoded;" in implementation_str
    assert result.meta_data.width == expected_width
    assert result.meta_data.depth == LITERAL_ENCODE_DEPTH


@pytest.mark.asyncio
async def test_enrich_basis_encode_negative_literal_sets_signed_output(
    engine: AsyncEngine,
) -> None:
    expected_width = 4
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
    )
    constraints = Constraints(
        requested_inputs={0: IntType(size=expected_width)},
        requested_input_values={0: -3},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))
    assert len(results) == 1

    implementation = results[0].enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.output 0" in implementation_str
    assert "@leqo.twos_complement true" in implementation_str


@pytest.mark.asyncio
async def test_enrich_angle_encode_value_node_not_in_db(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(
            delete(EncodeValueNode).where(
                EncodeValueNode.encoding == EncodingType.ANGLE
            )
        )
        await session.commit()

    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="angle",
        bounds=0,
    )
    constraints = Constraints(
        requested_inputs={0: IntType(size=32)},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1

    result = results[0]
    implementation = result.enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.input 0" in implementation_str
    assert "int[32] value;" in implementation_str
    assert "qubit[1] encoded;" in implementation_str
    assert implementation_str.count("ry(3.141592653589793)") == 1
    assert "@leqo.output 0" in implementation_str
    assert "let out = encoded;" in implementation_str
    assert result.meta_data.width == 1
    assert result.meta_data.depth == 1


@pytest.mark.asyncio
async def test_enrich_encode_value_array_literal(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
    )
    element_size = 3
    array_type = ArrayType.with_size(element_size, 2)
    array_values = [1, 6]
    constraints = Constraints(
        requested_inputs={0: array_type},
        requested_input_values={0: array_values},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1

    result = results[0]
    implementation = result.enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.input 0" not in implementation_str
    assert "array[int" not in implementation_str
    total_size = array_type.size
    assert f"qubit[{total_size}] encoded;" in implementation_str
    for index in (0, 4, 5):
        assert f"x encoded[{index}];" in implementation_str
    expected_depth = sum(
        (value & ((1 << element_size) - 1)).bit_count() for value in array_values
    )
    assert result.meta_data.width == total_size
    assert result.meta_data.depth == expected_depth


@pytest.mark.asyncio
async def test_enrich_encode_value_array_input(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
    )
    array_type = ArrayType.with_size(3, 2)
    constraints = Constraints(
        requested_inputs={0: array_type},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1

    result = results[0]
    implementation = result.enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.input 0" in implementation_str
    assert "array[int[3], 2] value;" in implementation_str
    assert f"qubit[{array_type.size}] encoded;" in implementation_str
    assert implementation_str.count("if") == array_type.size
    assert "@leqo.output 0" in implementation_str
    assert result.meta_data.width == array_type.size
    assert result.meta_data.depth == array_type.size


@pytest.mark.asyncio
async def test_enrich_angle_encode_value_array_literal(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="angle",
        bounds=0,
    )
    array_type = ArrayType.with_size(3, 2)
    array_values = [1, 6]
    constraints = Constraints(
        requested_inputs={0: array_type},
        requested_input_values={0: array_values},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1

    result = results[0]
    implementation = result.enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.input 0" not in implementation_str
    assert "array[int[3], 2] value;" not in implementation_str
    assert "if" not in implementation_str
    assert f"qubit[{array_type.length}] encoded;" in implementation_str

    float_values = [float(value) for value in array_values]
    norm = sqrt(sum(value**2 for value in float_values))
    expected_rotations = [2 * value / norm for value in float_values if value != 0.0]

    rotation_args = [
        arg.strip() for arg in re.findall(r"ry\(([^)]+)\)", implementation_str)
    ]
    assert len(rotation_args) == len(expected_rotations)
    for arg, expected in zip(rotation_args, expected_rotations, strict=True):
        assert float(arg) == pytest.approx(expected)
    assert "@leqo.output 0" in implementation_str
    assert result.meta_data.width == array_type.length
    assert result.meta_data.depth == len(expected_rotations)


@pytest.mark.asyncio
async def test_enrich_angle_encode_value_array_input(engine: AsyncEngine) -> None:
    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="angle",
        bounds=0,
    )
    array_type = ArrayType.with_size(3, 2)
    constraints = Constraints(
        requested_inputs={0: array_type},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1

    result = results[0]
    implementation = result.enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.input 0" in implementation_str
    assert "array[int[3], 2] value;" in implementation_str
    assert f"qubit[{array_type.length}] encoded;" in implementation_str
    assert implementation_str.count("if") == 0
    rotation_args = [
        arg.strip() for arg in re.findall(r"ry\(([^)]+)\)", implementation_str)
    ]
    expected_factor = 2.0
    assert len(rotation_args) == array_type.length
    for index, arg in enumerate(rotation_args):
        compact = arg.replace(" ", "").strip("()")
        factor_str, remainder = compact.split("*", 1)
        assert float(factor_str) == pytest.approx(expected_factor)
        assert remainder == f"value[{index}]"
    assert "@leqo.output 0" in implementation_str
    assert result.meta_data.width == array_type.length
    assert result.meta_data.depth == array_type.length


@pytest.mark.asyncio
async def test_enrich_encode_value_float_precision(engine: AsyncEngine) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(
            delete(EncodeValueNode).where(
                EncodeValueNode.encoding == EncodingType.BASIS
            )
        )
        await session.commit()

    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
        decimalPrecision=2,
    )
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32)},
        requested_input_values={0: -2.1},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))
    assert len(results) == 1

    implementation = results[0].enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.twos_complement true" in implementation_str
    assert "@leqo.length 1" in implementation_str
    assert "@leqo.fractional_bits 7" in implementation_str
    assert "qubit[10] encoded;" in implementation_str


@pytest.mark.asyncio
async def test_enrich_encode_value_float_array_precision(
    engine: AsyncEngine,
) -> None:
    async with AsyncSession(engine) as session:
        await session.execute(
            delete(EncodeValueNode).where(
                EncodeValueNode.encoding == EncodingType.BASIS
            )
        )
        await session.commit()

    node = FrontendEncodeValueNode(
        id="1",
        label=None,
        type="encode",
        encoding="basis",
        bounds=1,
        decimalPrecision=2,
    )
    array_type = ArrayType.with_size(32, 3, is_float=True)
    expected_width = 33
    constraints = Constraints(
        requested_inputs={0: array_type},
        requested_input_values={0: [-2.1, 0.4, 6.9]},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))
    assert len(results) == 1

    implementation = results[0].enriched_node.implementation
    implementation_str = (
        implementation
        if isinstance(implementation, str)
        else leqo_dumps(implementation)
    )

    assert "@leqo.twos_complement true" in implementation_str
    assert "@leqo.length 3" in implementation_str
    assert "@leqo.fractional_bits 7" in implementation_str
    assert f"qubit[{expected_width}] encoded;" in implementation_str
    assert results[0].meta_data.width == expected_width


def _decode_basis(qasm: str, length: int) -> list[float]:
    """Read the encoded numbers back from the X gates (two's complement)."""
    size_match = re.search(r"qubit\[(\d+)\] encoded;", qasm)
    fraction_match = re.search(r"@leqo.fractional_bits (\d+)", qasm)
    assert size_match is not None
    assert fraction_match is not None

    bits = int(size_match[1]) // length
    raw = [0] * length
    for match in re.findall(r"x encoded\[(\d+)\];", qasm):
        element, bit = divmod(int(match), bits)
        raw[element] += -(1 << bit) if bit == bits - 1 else 1 << bit
    return [value / (1 << int(fraction_match[1])) for value in raw]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("values", "bits_per_number"),
    [
        ([3.999, -0.4, 1.0], 11),
        ([0.999, -0.4], 9),
        ([7.999, -7.999], 12),
        ([3.9, -0.4], 10),
    ],
)
async def test_basis_encode_float_array_does_not_overflow_after_rounding(
    engine: AsyncEngine, values: list[float], bits_per_number: int
) -> None:
    node = FrontendEncodeValueNode(id="1", encoding="basis", decimalPrecision=2)
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(32, len(values), is_float=True)},
        requested_input_values={0: values},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1
    assert results[0].meta_data.width == len(values) * bits_per_number
    qasm = leqo_dumps(results[0].enriched_node.implementation)
    assert _decode_basis(qasm, len(values)) == pytest.approx(values, abs=0.005)


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [3.999, 0.999, -3.999])
async def test_basis_encode_float_keeps_sign_bit_after_rounding(
    engine: AsyncEngine, value: float
) -> None:
    node = FrontendEncodeValueNode(id="1", encoding="basis", decimalPrecision=2)
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32)},
        requested_input_values={0: value},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1
    qasm = leqo_dumps(results[0].enriched_node.implementation)
    assert _decode_basis(qasm, 1) == pytest.approx([value], abs=0.005)


async def _enrich_basis(
    engine: AsyncEngine, values: list[float], **fields: float | None
) -> tuple[str, int]:
    """Encode a constant float array, return its QASM and the bits per number."""
    node = FrontendEncodeValueNode.model_validate(
        {"id": "1", "type": "encode", "encoding": "basis", **fields}
    )
    constraints = Constraints(
        requested_inputs={0: ArrayType.with_size(32, len(values), is_float=True)},
        requested_input_values={0: values},
        optimizeDepth=True,
        optimizeWidth=True,
    )
    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))
    assert len(results) == 1
    qasm = leqo_dumps(results[0].enriched_node.implementation)
    return qasm, results[0].meta_data.width // len(values)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("max_error", "fractional_bits"),
    [(0.25, 1), (0.1, 3), (0.05, 4), (0.005, 7), (0.001, 9), (1e-6, 19)],
)
async def test_basis_encode_float_stays_within_max_error(
    engine: AsyncEngine, max_error: float, fractional_bits: int
) -> None:
    values = [-2.1, 0.4, 6.9, 3.999, 1 / 3]

    qasm, _ = await _enrich_basis(engine, values, maxError=max_error)

    assert f"@leqo.fractional_bits {fractional_bits}\n" in qasm
    assert _decode_basis(qasm, len(values)) == pytest.approx(
        values, abs=max_error, rel=0
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("max_error", [0.5, 1])
async def test_basis_encode_float_with_large_max_error_rounds_to_integers(
    engine: AsyncEngine, max_error: float
) -> None:
    qasm, _ = await _enrich_basis(engine, [2.6], maxError=max_error)

    assert "@leqo.fractional_bits" not in qasm
    assert "qubit[3] encoded;" in qasm
    assert re.findall(r"x encoded\[(\d+)\];", qasm) == ["0", "1"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fields", "fractional_bits"),
    [
        ({"maxError": None, "decimalPrecision": None, "errorTolerance": None}, 4),
        ({"errorTolerance": 0.01}, 6),
        ({"decimalPrecision": 2}, 7),
        ({"decimalPrecision": 2, "errorTolerance": 0.1}, 7),
        ({"maxError": 0.1, "decimalPrecision": 2, "errorTolerance": 0.01}, 3),
    ],
)
async def test_basis_encode_float_deprecated_precision_fields(
    engine: AsyncEngine, fields: dict[str, float | None], fractional_bits: int
) -> None:
    qasm, _ = await _enrich_basis(engine, [-2.1, 0.4], **fields)

    assert f"@leqo.fractional_bits {fractional_bits}\n" in qasm


@pytest.mark.asyncio
@pytest.mark.parametrize("decimal_places", [0, 1, 2, 3, 6])
async def test_basis_encode_float_decimal_places_match_max_error(
    engine: AsyncEngine, decimal_places: int
) -> None:
    values = [-2.1, 0.4, 6.9]

    old = await _enrich_basis(engine, values, decimalPrecision=decimal_places)
    new = await _enrich_basis(engine, values, maxError=0.5 * 10**-decimal_places)

    assert old == new


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("requested_input", "value"),
    [
        (FloatType(size=32), 0.1),
        (ArrayType.with_size(32, 2, is_float=True), [0.1, 0.5]),
    ],
)
async def test_basis_encode_float_rejects_zero_max_error(
    engine: AsyncEngine,
    requested_input: FloatType | ArrayType,
    value: float | list[float],
) -> None:
    node = FrontendEncodeValueNode(id="1", encoding="basis", maxError=0)
    constraints = Constraints(
        requested_inputs={0: requested_input},
        requested_input_values={0: value},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    with pytest.raises(ExactFloatEncodingNotSupported):
        await EncodeValueEnricherStrategy(engine).enrich(node, constraints)


@pytest.mark.asyncio
async def test_basis_encode_integer_accepts_zero_max_error(
    engine: AsyncEngine,
) -> None:
    node = FrontendEncodeValueNode(id="1", encoding="basis", maxError=0)
    constraints = Constraints(
        requested_inputs={0: IntType(size=4)},
        requested_input_values={0: 5},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1
    qasm = leqo_dumps(results[0].enriched_node.implementation)
    assert "qubit[4] encoded;" in qasm


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("values", "decimal_places", "fractional_bits"),
    [
        ([0.1], 1, 4),
        ([-2.1, 0.4, 6.9], 1, 4),
        ([3.14, 0.5], 2, 7),
        ([3.999], 3, 10),
        ([0.0004], 4, 14),
        ([1e-5], 5, 17),
        ([0.123456789012345], 15, 50),
    ],
)
async def test_basis_encode_float_keeps_decimal_places_by_default(
    engine: AsyncEngine,
    values: list[float],
    decimal_places: int,
    fractional_bits: int,
) -> None:
    qasm, _ = await _enrich_basis(engine, values)

    assert f"@leqo.fractional_bits {fractional_bits}\n" in qasm
    decoded = _decode_basis(qasm, len(values))
    assert [round(value, decimal_places) for value in decoded] == values


@pytest.mark.asyncio
async def test_basis_encode_whole_floats_need_no_fractional_bits(
    engine: AsyncEngine,
) -> None:
    qasm, _ = await _enrich_basis(engine, [2.0, 1.0])

    assert "@leqo.fractional_bits" not in qasm
    assert re.findall(r"x encoded\[(\d+)\];", qasm) == ["1", "3"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("value", "fractional_bits"), [(2.5, 4), ("2.50", 4), (0.0004, 14)]
)
async def test_basis_encode_float_scalar_keeps_decimal_places_by_default(
    engine: AsyncEngine, value: float | str, fractional_bits: int
) -> None:
    node = FrontendEncodeValueNode(id="1", encoding="basis")
    constraints = Constraints(
        requested_inputs={0: FloatType(size=32)},
        requested_input_values={0: value},
        optimizeDepth=True,
        optimizeWidth=True,
    )

    results = list(await EncodeValueEnricherStrategy(engine).enrich(node, constraints))

    assert len(results) == 1
    qasm = leqo_dumps(results[0].enriched_node.implementation)
    assert f"@leqo.fractional_bits {fractional_bits}\n" in qasm
    assert _decode_basis(qasm, 1) == pytest.approx(
        [float(value)], abs=2 ** -(fractional_bits + 1), rel=0
    )
