import pytest
from pydantic import ValidationError

from app.enricher.literals import LiteralEnricherStrategy
from app.model.CompileRequest import (
    ArrayLiteralNode,
    BitLiteralNode,
    BoolLiteralNode,
    FloatLiteralNode,
    IntLiteralNode,
    QubitNode,
)
from tests.enricher.utils import assert_enrichment


@pytest.mark.asyncio
async def test_qubit_literal() -> None:
    strategy = LiteralEnricherStrategy()
    result = list(await strategy.enrich(QubitNode(id="nodeId"), constraints=None))

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        qubit[1] literal;
        @leqo.output 0
        let out = literal;
        """,
    )

    result = list(
        await strategy.enrich(QubitNode(id="nodeId", size=42), constraints=None)
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        qubit[42] literal;
        @leqo.output 0
        let out = literal;
        """,
    )


@pytest.mark.asyncio
async def test_int_literal() -> None:
    strategy = LiteralEnricherStrategy()
    result = list(
        await strategy.enrich(IntLiteralNode(id="nodeId", value=123), constraints=None)
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        int[7] literal = 123;
        @leqo.output 0
        let out = literal;
        """,
    )

    result = list(
        await strategy.enrich(IntLiteralNode(id="nodeId", value=-123), constraints=None)
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        int[8] literal = -123;
        @leqo.output 0
        let out = literal;
        """,
    )

    result = list(
        await strategy.enrich(
            IntLiteralNode(id="nodeId", value=123, bitSize=64), constraints=None
        )
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        int[64] literal = 123;
        @leqo.output 0
        let out = literal;
        """,
    )


@pytest.mark.asyncio
async def test_float_literal() -> None:
    strategy = LiteralEnricherStrategy()
    result = list(
        await strategy.enrich(
            FloatLiteralNode(id="nodeId", value=123.5), constraints=None
        )
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        float[32] literal = 123.5;
        @leqo.output 0
        let out = literal;
        """,
    )

    result = list(
        await strategy.enrich(
            FloatLiteralNode(id="nodeId", value=-123.5), constraints=None
        )
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        float[32] literal = -123.5;
        @leqo.output 0
        let out = literal;
        """,
    )

    result = list(
        await strategy.enrich(
            FloatLiteralNode(id="nodeId", value=123.5, bitSize=64), constraints=None
        )
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        float[64] literal = 123.5;
        @leqo.output 0
        let out = literal;
        """,
    )


@pytest.mark.asyncio
async def test_bit_literal() -> None:
    strategy = LiteralEnricherStrategy()
    result = list(
        await strategy.enrich(BitLiteralNode(id="nodeId", value=0), constraints=None)
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        bit literal = 0;
        @leqo.output 0
        let out = literal;
        """,
    )

    result = list(
        await strategy.enrich(BitLiteralNode(id="nodeId", value=1), constraints=None)
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        bit literal = 1;
        @leqo.output 0
        let out = literal;
        """,
    )


@pytest.mark.asyncio
async def test_bool_literal() -> None:
    strategy = LiteralEnricherStrategy()
    result = list(
        await strategy.enrich(
            BoolLiteralNode(id="nodeId", value=False), constraints=None
        )
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        bool literal = false;
        @leqo.output 0
        let out = literal;
        """,
    )

    result = list(
        await strategy.enrich(
            BoolLiteralNode(id="nodeId", value=True), constraints=None
        )
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        bool literal = true;
        @leqo.output 0
        let out = literal;
        """,
    )


@pytest.mark.asyncio
async def test_array_literal() -> None:
    strategy = LiteralEnricherStrategy()
    result = list(
        await strategy.enrich(
            ArrayLiteralNode(id="nodeId", values=[1, 2], elementBitSize=3),
            constraints=None,
        )
    )

    assert len(result) == 1
    assert_enrichment(
        result[0].enriched_node,
        "nodeId",
        """\
        OPENQASM 3.1;
        array[int[3], 2] literal = {1, 2};
        @leqo.output 0
        let out = literal;
        """,
    )


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([1e-05, 1], [1e-05, 1]),
        ([[5e-05, 0], [0, 1]], [[5e-05, 0], [0, 1]]),
        ("1e-05, 2E3", [1e-05, 2000.0]),
    ],
)
def test_array_values_in_exponent_notation(
    values: object, expected: list[object]
) -> None:
    node = ArrayLiteralNode.model_validate({"id": "nodeId", "value": values})

    assert node.values == expected
    assert node.elementType == "float"


@pytest.mark.parametrize("value", ["1e999", "nan", "one", True])
def test_array_rejects_invalid_values(value: object) -> None:
    with pytest.raises(ValidationError):
        ArrayLiteralNode.model_validate({"id": "nodeId", "values": [value]})
