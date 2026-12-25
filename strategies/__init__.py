"""Explainable PHOENIX strategy signals; strategies never submit orders."""
from .trend_momentum import SignalDirection, StrategySignal, generate_trend_signal

__all__ = ["SignalDirection", "StrategySignal", "generate_trend_signal"]
