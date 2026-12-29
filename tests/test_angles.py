import pytest

from app.angles import parse_angles


@pytest.mark.parametrize(
    ("value", "angles"),
    [
        ("", []),
        ("[]", []),
        ("0.7", [0.7]),
        ("0.9, 0.8", [0.9, 0.8]),
        ("[0.9,0.8]", [0.9, 0.8]),
    ],
)
def test_parse_angles(value: str, angles: list[float]) -> None:
    assert parse_angles(value) == angles


@pytest.mark.parametrize("value", ["abc", "0.9;0.8", "[0.9", "0.9,,0.8", "nan"])
def test_parse_angles_error(value: str) -> None:
    with pytest.raises(ValueError, match="is not a list of angles"):
        parse_angles(value)
