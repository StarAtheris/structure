"""Machine learning pre-check contracts (Phase 5 scaffold)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class ViabilityPrediction:
    """Prediction result for fast pre-design viability checks."""

    viability_probability: float
    predicted_dcr: float


class ConnectionViabilityPredictor(Protocol):
    """Protocol for ML models that estimate connection viability."""

    def predict(self, *, features: dict[str, float]) -> ViabilityPrediction:
        """Return predicted viability and approximate DCR."""
