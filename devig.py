"""Ways to remove the bookmaker margin (vig) from a set of decimal odds.

Every function takes the decimal odds for ALL outcomes of one market
(e.g. [home, draw, away] or [over, under]) and returns fair probabilities
that sum to 1.
"""

from __future__ import annotations

import math


def _implied(odds: list[float]) -> list[float]:
    return [1.0 / o for o in odds]


def multiplicative(odds: list[float]) -> list[float]:
    """Scale every implied probability by the same factor (a.k.a. normalisation)."""
    q = _implied(odds)
    s = sum(q)
    return [x / s for x in q]


def additive(odds: list[float]) -> list[float]:
    """Subtract an equal share of the overround from each outcome."""
    q = _implied(odds)
    over = (sum(q) - 1.0) / len(q)
    p = [max(x - over, 1e-9) for x in q]
    s = sum(p)
    return [x / s for x in p]


def power(odds: list[float]) -> list[float]:
    """Find k so that sum(q_i ** k) == 1. Puts more margin on longshots."""
    q = _implied(odds)
    if abs(sum(q) - 1.0) < 1e-12:
        return q
    lo, hi = 0.5, 3.0
    for _ in range(200):
        k = (lo + hi) / 2
        if sum(x**k for x in q) > 1.0:
            lo = k
        else:
            hi = k
    k = (lo + hi) / 2
    p = [x**k for x in q]
    s = sum(p)
    return [x / s for x in p]


def shin(odds: list[float]) -> list[float]:
    """Shin (1993) model: assumes part of the margin protects against insiders.

    Solves for the insider share z such that the Shin probabilities sum to 1.
    """
    q = _implied(odds)
    s = sum(q)
    if s <= 1.0:
        return [x / s for x in q]

    def probs(z: float) -> list[float]:
        return [
            (math.sqrt(z * z + 4 * (1 - z) * (x * x) / s) - z) / (2 * (1 - z))
            for x in q
        ]

    lo, hi = 0.0, 0.99  # sum(probs) falls as z rises
    for _ in range(200):
        z = (lo + hi) / 2
        if sum(probs(z)) > 1.0:
            lo = z
        else:
            hi = z
    p = probs((lo + hi) / 2)
    t = sum(p)
    return [x / t for x in p]


METHODS = {
    "multiplicative": multiplicative,
    "additive": additive,
    "power": power,
    "shin": shin,
}


def worst_case(odds: list[float]) -> list[list[float]]:
    """Return the result of every method so the caller can take the most
    conservative fair probability for the outcome it is betting on."""
    return [f(odds) for f in METHODS.values()]


def fair_probs(odds: list[float], method: str) -> list[float]:
    """Fair probabilities for one market.

    method == "worst" returns, per outcome, the LOWEST fair probability any
    method gives. That is the conservative choice when you are betting that
    outcome (the numbers then no longer sum to 1, which is intended).
    """
    if method == "worst":
        results = worst_case(odds)
        return [min(r[i] for r in results) for i in range(len(odds))]
    if method not in METHODS:
        raise ValueError(f"unknown devig method {method!r}; pick from {list(METHODS) + ['worst']}")
    return METHODS[method](odds)
