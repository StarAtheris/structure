"""Domain models intended for extension by future checks and profile catalogs."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .units import Q_, require_positive, ureg


@dataclass(frozen=True, slots=True)
class SteelMaterialModel:
    """Base steel material model.

    This model is intentionally generic so future modules can extend it for
    local grades and code-specific material definitions.

    Attributes:
        name: Material designation (for example, ASTM A36).
        fy: Yield stress.
        fu: Ultimate tensile stress.
        elastic_modulus: Modulus of elasticity.
    """

    name: str
    fy: Q_
    fu: Q_
    elastic_modulus: Q_ = 200000.0 * ureg.MPa

    def __post_init__(self) -> None:
        fy = self.fy.to("MPa")
        fu = self.fu.to("MPa")
        elastic_modulus = self.elastic_modulus.to("MPa")

        require_positive(fy, "fy")
        require_positive(fu, "fu")
        require_positive(elastic_modulus, "elastic_modulus")

        if fu.magnitude < fy.magnitude:
            raise ValueError("fu must be greater than or equal to fy.")

        object.__setattr__(self, "fy", fy)
        object.__setattr__(self, "fu", fu)
        object.__setattr__(self, "elastic_modulus", elastic_modulus)


@dataclass(frozen=True, slots=True)
class Section:
    """Generic steel section model.

    The ``profile_family`` field is intentionally open-ended so teams can add
    local Colombian profiles such as PHR, IPE, and custom cold-formed sections.

    Attributes:
        designation: Section label (for example, W12x26, IPE300, PHR200x75).
        profile_family: Family/category of the profile.
        area: Gross section area.
        depth: Overall section depth.
        metadata: Free-form data for local catalog integration.
    """

    designation: str
    profile_family: str
    area: Q_ | None = None
    depth: Q_ | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.area is not None:
            area = self.area.to("mm^2")
            require_positive(area, "section.area")
            object.__setattr__(self, "area", area)

        if self.depth is not None:
            depth = self.depth.to("mm")
            require_positive(depth, "section.depth")
            object.__setattr__(self, "depth", depth)
