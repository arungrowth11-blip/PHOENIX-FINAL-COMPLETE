# outcomes.py — PHOENIX data/decision outcome contract
# ---------------------------------------------------------------------------
# The outcome contract governs every decision point in PHOENIX FINAL.
#
# - OK  : Signal is valid, data is fresh, confidence above threshold → may TRADE
# - STALE : Data is stale, warm-up not met, or drift detected → must WAIT
# - UNKNOWN : Feature unavailable, data missing, or reliability unknown → UNKNOWN
#
# Fail-closed outcomes: no decision is ever "implied" or "manufactured".
# A missing or unreliable feature must be UNKNOWN, not silently converted
# to zero or a positive signal.
#
# Valid outcomes: OK, STALE, UNKNOWN, DATA_UNAVAILABLE.

from enum import Enum, auto
from typing import Final


class Outcome(Enum):
    """Result of a decision gate.

    Each gate must return one of these four outcomes. The outcome then
    maps to an action via the operating rule.
    """

    OK = auto()  # Data is fresh, confidence sufficient → proceed
    STALE = auto()  # Data too old, warm-up not met, drift detected → WAIT
    UNKNOWN = auto()  # Feature unavailable or reliability uncertain → UNKNOWN
    DATA_UNAVAILABLE = auto()  # Exchange data unavailable or indecipherable → UNKNOWN


# ---------------------------------------------------------------------------
# Convenience aliases used throughout the codebase
# ---------------------------------------------------------------------------

#: Short for Outcome.OK
OK: Final = Outcome.OK

#: Short for Outcome.STALE
STALE: Final = Outcome.STALE

#: Short for Outcome.UNKNOWN
UNKNOWN: Final = Outcome.UNKNOWN

#: Short for Outcome.DATA_UNAVAILABLE
DATA_UNAVAILABLE: Final = Outcome.DATA_UNAVAILABLE


# ---------------------------------------------------------------------------
# Action mapping: Outcome → permitted action per operating rule
# ---------------------------------------------------------------------------

_OUTCOME_TO_ACTION = {
    Outcome.OK: "TRADE",
    Outcome.STALE: "WAIT",
    Outcome.UNKNOWN: "UNKNOWN",
    Outcome.DATA_UNAVAILABLE: "UNKNOWN",
}

_ACTION_TO_OUTCOME = {
    "TRADE": Outcome.OK,
    "WAIT": Outcome.STALE,
    "CASH": Outcome.UNKNOWN,
    "UNKNOWN": Outcome.UNKNOWN,
}


def outcome_from_action(action: str) -> Outcome:
    """Map a trading action to its corresponding Outcome."""
    return _ACTION_TO_OUTCOME.get(action, Outcome.UNKNOWN)


def action_from_outcome(outcome: Outcome) -> str:
    """Map an Outcome to the permitted trading action."""
    return _OUTCOME_TO_ACTION.get(outcome, "WAIT")
