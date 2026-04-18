"""Steel material grades and stress-strain curve helpers."""

from __future__ import annotations

from dataclasses import dataclass

from .models import SteelMaterialModel
from .units import Q_, require_positive, ureg


@dataclass(frozen=True, slots=True)
class SteelGradeSpec:
    """Canonical steel grade properties for catalog-driven material creation.

    Attributes:
        name: Grade identifier (for example, A36 or A572 Gr 50).
        fy: Yield stress.
        fu: Ultimate stress.
        elastic_modulus: Elastic modulus.
    """

    name: str
    fy: Q_
    fu: Q_
    elastic_modulus: Q_ = 200000.0 * ureg.MPa

    def __post_init__(self) -> None:
        fy = self.fy.to("MPa")
        fu = self.fu.to("MPa")
        elastic_modulus = self.elastic_modulus.to("MPa")

        require_positive(fy, "grade.fy")
        require_positive(fu, "grade.fu")
        require_positive(elastic_modulus, "grade.elastic_modulus")

        if fu.magnitude < fy.magnitude:
            raise ValueError("fu must be greater than or equal to fy for a steel grade.")

        object.__setattr__(self, "fy", fy)
        object.__setattr__(self, "fu", fu)
        object.__setattr__(self, "elastic_modulus", elastic_modulus)

    def to_material(self) -> SteelMaterialModel:
        """Create a material model from this grade specification."""
        return SteelMaterialModel(
            name=self.name,
            fy=self.fy,
            fu=self.fu,
            elastic_modulus=self.elastic_modulus,
        )


@dataclass(frozen=True, slots=True)
class StressStrainCurve:
    """Simple bilinear stress-strain curve for steel predesign checks.

    The response is elastic up to yielding and then hardens linearly with a
    configurable hardening ratio, capped by ultimate stress ``Fu``.

    Attributes:
        material: Material definition with Fy, Fu and E.
        hardening_ratio: ``E_t / E`` tangent modulus ratio after yielding.
    """

    material: SteelMaterialModel
    hardening_ratio: float = 0.01

    def __post_init__(self) -> None:
        if self.hardening_ratio < 0.0:
            raise ValueError("hardening_ratio must be non-negative.")

    @property
    def yield_strain(self) -> float:
        """Return elastic yield strain ``eps_y = Fy / E``."""
        return float((self.material.fy / self.material.elastic_modulus).to_base_units().magnitude)

    @property
    def tangent_modulus(self) -> Q_:
        """Return post-yield tangent modulus ``E_t``."""
        return (self.hardening_ratio * self.material.elastic_modulus).to("MPa")

    def stress(self, strain: float) -> Q_:
        """Evaluate stress for a given strain.

        Args:
            strain: Engineering strain (dimensionless).

        Returns:
            Stress in MPa with sign preserved for tension/compression.
        """
        sign = -1.0 if strain < 0.0 else 1.0
        eps = abs(strain)
        eps_y = self.yield_strain

        if eps <= eps_y:
            sigma = self.material.elastic_modulus * eps
        else:
            sigma = self.material.fy + self.tangent_modulus * (eps - eps_y)

        sigma_capped = min(sigma.to("MPa").magnitude, self.material.fu.to("MPa").magnitude) * ureg.MPa
        return sign * sigma_capped

    def sample(self, *, max_strain: float = 0.12, points: int = 9) -> list[tuple[float, Q_]]:
        """Generate a stress-strain sample table for reports and plotting.

        Args:
            max_strain: Maximum absolute strain for sampling.
            points: Number of sample points in ``[0, max_strain]``.

        Returns:
            List of ``(strain, stress)`` tuples.
        """
        if max_strain <= 0.0:
            raise ValueError("max_strain must be positive.")
        if points < 2:
            raise ValueError("points must be >= 2.")

        step = max_strain / (points - 1)
        return [(idx * step, self.stress(idx * step)) for idx in range(points)]


class SteelMaterialLibrary:
    """Open steel-grade registry for standard and local material catalogs."""

    _grades: dict[str, SteelGradeSpec] = {
        "a36": SteelGradeSpec(name="A36", fy=250.0 * ureg.MPa, fu=400.0 * ureg.MPa),
        "a572 gr 50": SteelGradeSpec(name="A572 Gr 50", fy=345.0 * ureg.MPa, fu=450.0 * ureg.MPa),
        "a992": SteelGradeSpec(name="A992", fy=345.0 * ureg.MPa, fu=450.0 * ureg.MPa),
    }

    @staticmethod
    def _normalize(name: str) -> str:
        return " ".join(name.strip().lower().split())

    @classmethod
    def register_grade(
        cls,
        *,
        name: str,
        fy: Q_,
        fu: Q_,
        elastic_modulus: Q_ = 200000.0 * ureg.MPa,
    ) -> None:
        """Register or override a steel grade in the global material library."""
        cls._grades[cls._normalize(name)] = SteelGradeSpec(
            name=name,
            fy=fy,
            fu=fu,
            elastic_modulus=elastic_modulus,
        )

    @classmethod
    def available_grades(cls) -> list[str]:
        """Return sorted grade names as human-readable labels."""
        return sorted(spec.name for spec in cls._grades.values())

    @classmethod
    def get_grade_spec(cls, name: str) -> SteelGradeSpec:
        """Return grade specification by name.

        Raises:
            KeyError: If the grade is not registered.
        """
        key = cls._normalize(name)
        if key not in cls._grades:
            available = ", ".join(cls.available_grades())
            raise KeyError(f"Unknown steel grade '{name}'. Available grades: {available}")
        return cls._grades[key]

    @classmethod
    def create_material(cls, name: str) -> SteelMaterialModel:
        """Create a ``SteelMaterialModel`` from a registered grade."""
        return cls.get_grade_spec(name).to_material()

    @classmethod
    def create_curve(cls, name: str, *, hardening_ratio: float = 0.01) -> StressStrainCurve:
        """Create a bilinear stress-strain curve from a registered grade."""
        return StressStrainCurve(material=cls.create_material(name), hardening_ratio=hardening_ratio)
