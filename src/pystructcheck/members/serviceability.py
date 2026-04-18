"""Serviceability checks for deflection limits."""

from __future__ import annotations

from dataclasses import dataclass

from ..units import Q_, require_positive


@dataclass(frozen=True, slots=True)
class ServiceabilityResult:
    """Output data for serviceability checks."""

    demand_limit_ratio: float
    limit_state_reached: str
    step_by_step_report: list[str]


@dataclass(frozen=True, slots=True)
class DeflectionServiceabilityChecker:
    """Check member deflection against span-based limits (L/ratio)."""

    def verify(
        self,
        *,
        span: Q_,
        deflection: Q_,
        limit_ratio: float = 360.0,
    ) -> ServiceabilityResult:
        """Verify maximum deflection limit.

        Common limits include ``L/360`` and ``L/240``.
        """
        span_mm = span.to("mm")
        deflection_mm = deflection.to("mm")

        require_positive(span_mm, "span")
        if deflection_mm.magnitude < 0.0:
            raise ValueError("deflection must be non-negative.")
        if limit_ratio <= 0.0:
            raise ValueError("limit_ratio must be positive.")

        allowable = span_mm / limit_ratio
        ratio = deflection_mm.magnitude / allowable.magnitude if allowable.magnitude > 0.0 else float("inf")

        report = [
            f"Span L = {span_mm:~P}",
            f"Deflection delta = {deflection_mm:~P}",
            f"Allowable delta_max = L/{limit_ratio:.0f} = {allowable:~P}",
            f"Service DCR = delta / delta_max = {ratio:.4f}",
        ]

        return ServiceabilityResult(
            demand_limit_ratio=ratio,
            limit_state_reached=f"Deflection limit L/{limit_ratio:.0f}",
            step_by_step_report=report,
        )
