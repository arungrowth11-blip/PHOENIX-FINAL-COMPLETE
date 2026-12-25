from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest

from models import ModelMetadata, PlaceholderGARCH, PlaceholderHMM


def test_model_metadata_default_timestamp_is_utc() -> None:
    model = ModelMetadata(
        model_id="foundation-test",
        version="0.0.1",
        feature_spec={"features": []},
    )

    assert isinstance(model.trained_at, datetime)
    assert model.trained_at.tzinfo is not None
    assert model.trained_at.utcoffset() == timezone.utc.utcoffset(
        model.trained_at
    )


def test_model_metadata_json_round_trip() -> None:
    original = ModelMetadata(
        model_id="foundation-test",
        version="0.0.1",
        feature_spec={"features": ["close", "volume"]},
        trained_on="test-dataset",
        leakage_check={"status": "PASS"},
        performance={"sample": 1.0},
        rollback_version="0.0.0",
    )

    encoded = original.to_json()
    decoded = ModelMetadata.from_json(encoded)

    assert isinstance(json.loads(encoded), dict)
    assert decoded.model_id == original.model_id
    assert decoded.version == original.version
    assert decoded.feature_spec == original.feature_spec
    assert decoded.trained_on == original.trained_on
    assert decoded.leakage_check == original.leakage_check
    assert decoded.performance == original.performance
    assert decoded.rollback_version == original.rollback_version
    assert decoded.trained_at == original.trained_at


def test_placeholder_garch_is_explicitly_disabled() -> None:
    with pytest.raises(RuntimeError, match="GARCH"):
        PlaceholderGARCH()


def test_placeholder_hmm_is_explicitly_disabled() -> None:
    with pytest.raises(RuntimeError, match="HMM"):
        PlaceholderHMM()


def test_features_is_an_explicit_package() -> None:
    import features

    assert features.__file__ is not None
