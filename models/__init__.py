# models — Model versioning, feature specs, and metadata
# ---------------------------------------------------------------------------
# Every model must have:
#   - version
#   - feature specification
#   - training metadata
#   - validation methodology
#   - leakage checks
#   - reproducibility metadata
#   - performance tracking
#   - rollback path
# No unsupported performance claims.
# No claim such as "improves returns X%" unless reproducible evidence
# exists in the repository.

from typing import Dict, Any, Optional
import json
from datetime import datetime, timezone


class ModelMetadata:
    """Metadata container for a trained model.

    Every model in PHOENIX FINAL must carry an instance of this (or
    a subclass) so that versioning, feature specs, and provenance
    are always discoverable.
    """

    def __init__(
        self,
        model_id: str,
        version: str,
        feature_spec: Dict[str, Any],
        trained_at: Optional[datetime] = None,
        trained_on: Optional[str] = None,
        leakage_check: Optional[Dict[str, Any]] = None,
        performance: Optional[Dict[str, float]] = None,
        rollback_version: Optional[str] = None,
    ) -> None:
        self.model_id = model_id
        self.version = version
        self.feature_spec = feature_spec
        self.trained_at = trained_at or datetime.now(timezone.utc)
        self.trained_on = trained_on or "unknown"
        self.leakage_check = leakage_check or {}
        self.performance = performance or {}
        self.rollback_version = rollback_version

    def to_json(self) -> str:
        return json.dumps(
            {
                "model_id": self.model_id,
                "version": self.version,
                "feature_spec": self.feature_spec,
                "trained_at": self.trained_at.isoformat(),
                "trained_on": self.trained_on,
                "leakage_check": self.leakage_check,
                "performance": self.performance,
                "rollback_version": self.rollback_version,
            },
            default=str,
        )

    @classmethod
    def from_json(cls, s: str) -> "ModelMetadata":
        data = json.loads(s)
        return cls(
            model_id=data["model_id"],
            version=data["version"],
            feature_spec=data["feature_spec"],
            trained_at=datetime.fromisoformat(data["trained_at"])
            if "trained_at" in data
            else None,
            trained_on=data.get("trained_on"),
            leakage_check=data.get("leakage_check"),
            performance=data.get("performance"),
            rollback_version=data.get("rollback_version"),
        )


# Placeholder ML models for Batch 1 — no GARCH, no HMM, no VPIN
# (Those are Batch 2+. Batch 1 provides the container infrastructure.)

class PlaceholderGARCH:
    """Placeholder — GARCH models are Batch 2+.

    Do not instantiate for signal generation in Batch 1.
    """

    def __init__(self) -> None:
        raise RuntimeError(
            "GARCH is Batch 2+. Do not enable in Batch 1 scope."
        )


class PlaceholderHMM:
    """Placeholder — HMM models are Batch 2+.

    Do not instantiate for regime estimation in Batch 1.
    The 3-state Gaussian HMM for regime mapping is Batch 2+.
    """

    def __init__(self) -> None:
        raise RuntimeError(
            "HMM is Batch 2+. The 3-state Gaussian HMM for regime "
            "mapping is Batch 2+. Do not enable in Batch 1 scope."
        )
