"""Small deterministic univariate Gaussian HMM estimator.

The model estimates three hidden return states. State IDs are sorted by
estimated mean return (bearish, neutral, bullish). It is a research
component, not an independent trade trigger.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np


@dataclass(frozen=True, slots=True)
class HMMState:
    state_id: int
    mean: float
    variance: float
    posterior: float


def _logsumexp(values: np.ndarray, axis: int | None = None) -> np.ndarray:
    maximum = np.max(values, axis=axis, keepdims=True)
    result = maximum + np.log(np.sum(np.exp(values - maximum), axis=axis, keepdims=True))
    if axis is None:
        return np.asarray(result.squeeze())
    return np.squeeze(result, axis=axis)


class HMMEstimator:
    """Gaussian HMM fitted by Baum-Welch in the log domain."""

    def __init__(
        self,
        n_states: int = 3,
        max_iter: int = 100,
        tolerance: float = 1e-6,
        variance_floor: float = 1e-8,
    ) -> None:
        if n_states != 3:
            raise ValueError("PHOENIX regime model requires exactly three hidden states")
        if max_iter < 1 or tolerance <= 0 or variance_floor <= 0:
            raise ValueError("invalid HMM training parameters")
        self.n_states = n_states
        self.max_iter = max_iter
        self.tolerance = tolerance
        self.variance_floor = variance_floor
        self.means: np.ndarray | None = None
        self.variances: np.ndarray | None = None
        self.transition: np.ndarray | None = None
        self.initial: np.ndarray | None = None
        self.log_likelihood: float | None = None
        self.converged = False

    @staticmethod
    def _observations(values: Sequence[float]) -> np.ndarray:
        data = np.asarray(values, dtype=float).reshape(-1)
        if data.size < 30:
            raise ValueError("at least 30 observations are required")
        if not np.all(np.isfinite(data)):
            raise ValueError("observations must be finite")
        return data

    def _emission(self, data: np.ndarray) -> np.ndarray:
        assert self.means is not None and self.variances is not None
        variance = np.maximum(self.variances, self.variance_floor)
        delta = data[:, None] - self.means[None, :]
        return -0.5 * (
            np.log(2.0 * math.pi * variance)[None, :]
            + (delta * delta) / variance[None, :]
        )

    def fit(self, observations: Sequence[float]) -> "HMMEstimator":
        data = self._observations(observations)
        quantiles = np.quantile(data, [0.2, 0.5, 0.8])
        self.means = np.asarray(quantiles, dtype=float)
        base_variance = max(float(np.var(data)), self.variance_floor)
        self.variances = np.full(3, base_variance, dtype=float)
        self.transition = np.full((3, 3), 0.075, dtype=float)
        np.fill_diagonal(self.transition, 0.85)
        self.initial = np.full(3, 1.0 / 3.0, dtype=float)
        previous_ll = -math.inf

        for _ in range(self.max_iter):
            log_a = np.log(np.maximum(self.transition, 1e-300))
            log_pi = np.log(np.maximum(self.initial, 1e-300))
            log_b = self._emission(data)
            t_count = data.size
            alpha = np.empty((t_count, 3), dtype=float)
            beta = np.zeros((t_count, 3), dtype=float)
            alpha[0] = log_pi + log_b[0]
            for t in range(1, t_count):
                alpha[t] = log_b[t] + _logsumexp(alpha[t - 1][:, None] + log_a, axis=0)
            ll = float(_logsumexp(alpha[-1], axis=0))
            for t in range(t_count - 2, -1, -1):
                beta[t] = _logsumexp(
                    log_a + log_b[t + 1][None, :] + beta[t + 1][None, :],
                    axis=1,
                )

            log_gamma = alpha + beta - ll
            gamma = np.exp(np.clip(log_gamma, -745.0, 0.0))
            gamma_sum = np.maximum(gamma.sum(axis=0), 1e-12)
            new_means = (gamma * data[:, None]).sum(axis=0) / gamma_sum
            new_variances = (
                gamma * (data[:, None] - new_means[None, :]) ** 2
            ).sum(axis=0) / gamma_sum
            new_variances = np.maximum(new_variances, self.variance_floor)

            expected = np.zeros((3, 3), dtype=float)
            for t in range(t_count - 1):
                log_xi = (
                    alpha[t][:, None] + log_a
                    + log_b[t + 1][None, :] + beta[t + 1][None, :] - ll
                )
                expected += np.exp(np.clip(log_xi, -745.0, 0.0))
            row_sum = expected.sum(axis=1, keepdims=True)
            new_transition = np.divide(
                expected, row_sum, out=self.transition.copy(), where=row_sum > 1e-12
            )
            new_initial = gamma[0]
            new_initial = new_initial / max(float(new_initial.sum()), 1e-12)

            self.means = new_means
            self.variances = new_variances
            self.transition = new_transition
            self.initial = new_initial
            self.log_likelihood = ll
            if math.isfinite(previous_ll) and abs(ll - previous_ll) <= self.tolerance:
                self.converged = True
                break
            previous_ll = ll

        order = np.argsort(self.means)
        self.means = self.means[order]
        self.variances = self.variances[order]
        self.transition = self.transition[np.ix_(order, order)]
        self.initial = self.initial[order]
        return self

    def predict_proba(self, observations: Sequence[float]) -> np.ndarray:
        """Return filtered posterior probabilities using past/current data only."""
        if any(x is None for x in (self.means, self.variances, self.transition, self.initial)):
            raise RuntimeError("HMM must be fitted before prediction")
        data = np.asarray(observations, dtype=float).reshape(-1)
        if data.size == 0 or not np.all(np.isfinite(data)):
            raise ValueError("prediction observations must be non-empty and finite")
        assert self.transition is not None and self.initial is not None
        log_a = np.log(np.maximum(self.transition, 1e-300))
        log_b = self._emission(data)
        alpha = np.empty((data.size, 3), dtype=float)
        alpha[0] = np.log(np.maximum(self.initial, 1e-300)) + log_b[0]
        for t in range(1, data.size):
            alpha[t] = log_b[t] + _logsumexp(alpha[t - 1][:, None] + log_a, axis=0)
        normalizer = _logsumexp(alpha, axis=1)[:, None]
        probs = np.exp(np.clip(alpha - normalizer, -745.0, 0.0))
        return probs / np.maximum(probs.sum(axis=1, keepdims=True), 1e-12)

    def current_state(self, observations: Sequence[float]) -> HMMState:
        posterior = self.predict_proba(observations)[-1]
        assert self.means is not None and self.variances is not None
        index = int(np.argmax(posterior))
        return HMMState(index, float(self.means[index]), float(self.variances[index]), float(posterior[index]))


# Backward-compatible spelling used by the original package initializer.
HHMEstimator = HMMEstimator
