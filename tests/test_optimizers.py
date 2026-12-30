from typing import Any, get_args

import numpy as np
import pytest
from scipy.optimize import minimize

from app.optimizers import OPTIMIZER_CODE, OPTIMIZER_NAMES, Optimizer

BUDGET = 60


def _ask_optimizer() -> Any:
    namespace: dict[str, Any] = {"np": np, "minimize": minimize}
    exec(OPTIMIZER_CODE, namespace)
    return namespace["ask_optimizer"]


def test_every_optimizer_has_a_name() -> None:
    assert set(OPTIMIZER_NAMES) == set(get_args(Optimizer))


@pytest.mark.parametrize("optimizer", get_args(Optimizer))
def test_optimizer_minimizes(optimizer: str) -> None:
    ask = _ask_optimizer()
    initial = [0.5, 0.2]

    def cost(point: list[float]) -> float:
        return (point[0] - 1) ** 2 + (point[1] + 0.5) ** 2

    history = [[initial, cost(initial)]]
    while (point := ask(optimizer, history, initial, BUDGET, 42)) is not None:
        history.append([point, cost(point)])

    assert len(history) <= BUDGET
    assert min(value for _, value in history) == pytest.approx(0, abs=0.01)


def test_nelder_mead_step() -> None:
    ask = _ask_optimizer()
    history = [[[0.5, 0.5], 1.0]]
    assert ask("NELDER_MEAD", history, [0.5, 0.5], BUDGET, 42) == [0.525, 0.5]
    assert ask("NELDER_MEAD", history, [0.5, 0.5], BUDGET, 42, 1.0) == [1.5, 0.5]


def test_unknown_optimizer() -> None:
    with pytest.raises(ValueError, match="Unknown optimizer"):
        _ask_optimizer()("ParameterShift", [], [0.5], BUDGET, 42)
