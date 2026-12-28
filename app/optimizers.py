"""
Classical optimizers for the parameters of variational circuits.

To add an optimizer, extend the list, the names and the code below.
"""

from __future__ import annotations

from typing import Literal

Optimizer = Literal["COBYLA", "SPSA", "NELDER_MEAD"]
"""Optimizers selectable in the nodes of variational algorithms."""

OPTIMIZER_NAMES: dict[Optimizer, str] = {
    "COBYLA": "COBYLA",
    "SPSA": "SPSA",
    "NELDER_MEAD": "Nelder-Mead",
}
"""Display names of the optimizers."""

OPTIMIZER_CODE = '''class Ask(Exception):
    """Raised by the replayed objective at the first point without a known cost."""

    def __init__(self, point):
        super().__init__()
        self.point = [float(x) for x in point]


def spsa(objective, x0, iterations, rng):
    """
    Simultaneous perturbation stochastic approximation. Standard exponents, but larger
    steps than usual, as only few iterations fit into the evaluation budget.
    """
    x = np.array(x0, dtype=float)
    objective(x)  # like the scipy optimizers, start with the initial point
    for k in range(iterations):
        ak = 0.6 / (k + 1 + 3) ** 0.602
        ck = 0.1 / (k + 1) ** 0.101
        delta = rng.choice([-1.0, 1.0], size=len(x))
        plus = objective(x + ck * delta)
        minus = objective(x - ck * delta)
        x = x - ak * (plus - minus) / (2 * ck) * delta
    return x


def ask_optimizer(optimizer, history, initial, budget, seed, nelder_mead_step=None):
    """
    Next point to evaluate, None if the optimizer converged or the budget is used up.

    Replays the optimizer: points that were already executed are answered with their
    known cost, the first new point is asked for. So every iteration of the loop
    executes a new parameter set, also if the optimizer revisits a point.

    Without nelder_mead_step, the first steps of Nelder-Mead are 5 % of the initial values.
    """

    def objective(point):
        for known_point, known_cost in history:
            if np.allclose(point, known_point, rtol=0, atol=1e-12):
                return known_cost
        raise Ask(point)

    if len(history) >= budget:
        return None
    try:
        if optimizer == "COBYLA":
            minimize(objective, np.array(initial), method="COBYLA", options={"maxiter": max(budget, len(initial) + 2)})
        elif optimizer == "SPSA":
            spsa(objective, initial, budget // 2, np.random.default_rng(seed))
        elif optimizer == "NELDER_MEAD":
            options = {"maxfev": budget}
            if nelder_mead_step is not None:
                steps = nelder_mead_step * np.eye(len(initial))
                options["initial_simplex"] = np.vstack([initial, np.array(initial) + steps])
            minimize(objective, np.array(initial), method="Nelder-Mead", options=options)
        else:
            raise ValueError("Unknown optimizer: " + optimizer)
    except Ask as ask:
        return ask.point
    return None
'''
"""
Python code of the optimizers for the generated optimizer services, which have to
import ``numpy as np`` and ``scipy.optimize.minimize``.
"""
