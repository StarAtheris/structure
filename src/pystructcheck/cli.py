"""CLI entry point for bolted and welded connection verification examples."""

from __future__ import annotations

import argparse

from .catalogs import LocalProfileCatalog
from .checks import (
    Bolt,
    BoltedShearChecker,
    CheckerFactory,
    Material,
    Plate,
    Weld,
    WeldedShearChecker,
)
from .materials import SteelMaterialLibrary
from .models import Section
from .results import VerificationResult
from .units import UnitSystem, unit_set_for, ureg


def build_parser() -> argparse.ArgumentParser:
    """Build command-line parser for connection verification demos."""
    parser = argparse.ArgumentParser(
        description=(
            "Verify steel connections with AISC 360-16 / NSR-10 Title F. "
            "Available checks: bolted_shear, welded_shear."
        )
    )
    parser.add_argument(
        "--check",
        choices=("bolted_shear", "welded_shear"),
        default="bolted_shear",
        help="Connection check type (default: bolted_shear).",
    )
    parser.add_argument(
        "--vu",
        type=float,
        default=None,
        help=(
            "Factored shear demand Vu in selected unit system. "
            "Defaults: 180 (kN) for SI, 40 (kip) for US."
        ),
    )
    parser.add_argument(
        "--code",
        type=str,
        default=None,
        help="Optional code alias (default: AISC 360-16 / NSR-10 Title F).",
    )
    parser.add_argument(
        "--bearing-without-deformation-limit",
        action="store_true",
        help="Use Eq. J3-6b coefficients when service-load deformation is not a design limit.",
    )
    parser.add_argument(
        "--unit-system",
        choices=(UnitSystem.SI.value, UnitSystem.US.value),
        default=UnitSystem.SI.value,
        help="Unit system for input/output values (si or us).",
    )
    parser.add_argument(
        "--single-system-report",
        action="store_true",
        help="If provided, report only the selected unit system (no dual conversion).",
    )

    parser.add_argument(
        "--profile",
        type=str,
        default="W12x26",
        help="Section designation used as metadata context (default: W12x26).",
    )
    parser.add_argument(
        "--profile-source",
        type=str,
        default=None,
        help="Optional profile catalog path (.csv or .json). If omitted, built-in catalog is used.",
    )
    parser.add_argument(
        "--list-profiles",
        action="store_true",
        help="List available profile designations from selected catalog and exit.",
    )
    parser.add_argument(
        "--material",
        type=str,
        default="A36",
        help="Steel grade (for example: A36, A572 Gr 50, A992).",
    )
    parser.add_argument(
        "--list-materials",
        action="store_true",
        help="List available steel grades and exit.",
    )

    parser.add_argument(
        "--weld-size",
        type=float,
        default=None,
        help=(
            "Fillet weld size in selected length unit for welded_shear. "
            "Defaults: 6.0 mm (si), 0.25 in (us)."
        ),
    )
    parser.add_argument(
        "--weld-length",
        type=float,
        default=None,
        help=(
            "Effective weld length per line in selected length unit for welded_shear. "
            "Defaults: 120 mm (si), 4.75 in (us)."
        ),
    )
    parser.add_argument(
        "--weld-lines",
        type=int,
        default=2,
        help="Number of parallel weld lines for welded_shear (default: 2).",
    )
    parser.add_argument(
        "--fexx",
        type=float,
        default=None,
        help=(
            "Electrode strength FEXX in selected stress unit for welded_shear. "
            "Defaults: 490 MPa (si), 70 ksi (us)."
        ),
    )

    return parser


def _print_result(
    section: Section,
    result: VerificationResult,
    *,
    unit_system: str,
    include_alternate: bool,
) -> None:
    """Print a verification result with a consistent CLI layout."""
    print(f"Section context: {section.designation} ({section.profile_family})")
    for line in result.summary_lines(unit_system=unit_system, include_alternate=include_alternate):
        print(line)

    print("Step-by-step report:")
    for line in result.step_by_step_report:
        print(f"  {line}")


def main() -> None:
    """Run CLI examples for bolted or welded shear verification."""
    args = build_parser().parse_args()
    unit_set = unit_set_for(args.unit_system)
    catalog = LocalProfileCatalog.from_path(args.profile_source) if args.profile_source else LocalProfileCatalog.default()

    if args.list_materials:
        for grade in SteelMaterialLibrary.available_grades():
            print(grade)
        return

    if args.list_profiles:
        for section in catalog.all_sections():
            print(f"{section.designation} ({section.profile_family})")
        return

    section = catalog.get(args.profile)

    material_grade = SteelMaterialLibrary.create_material(args.material)
    material = Material(
        name=material_grade.name,
        fy=material_grade.fy,
        fu=material_grade.fu,
        elastic_modulus=material_grade.elastic_modulus,
    )
    demand_value = args.vu if args.vu is not None else (180.0 if args.unit_system == UnitSystem.SI.value else 40.0)
    shear_demand = demand_value * ureg(unit_set.force)

    if args.check == "bolted_shear":
        bolt = Bolt(
            diameter=(19.0 * ureg.mm).to(unit_set.length),
            ultimate_strength=(825.0 * ureg.MPa).to(unit_set.stress),
            number_of_bolts=4,
            shear_planes_per_bolt=1,
            threads_in_shear_plane=True,
        )
        plate = Plate(
            thickness=(10.0 * ureg.mm).to(unit_set.length),
            width=(140.0 * ureg.mm).to(unit_set.length),
            edge_distance=(40.0 * ureg.mm).to(unit_set.length),
            bolt_spacing=(70.0 * ureg.mm).to(unit_set.length),
            bolts_in_line=2,
        )

        checker = CheckerFactory.create("bolted_shear", code_name=args.code)
        if not isinstance(checker, BoltedShearChecker):
            raise TypeError("Factory returned unexpected checker for bolted_shear.")

        result = checker.verify(
            bolt=bolt,
            plate=plate,
            material=material,
            shear_demand=shear_demand,
            deformation_considered=not args.bearing_without_deformation_limit,
        )
        _print_result(
            section,
            result,
            unit_system=args.unit_system,
            include_alternate=not args.single_system_report,
        )
        return

    checker = CheckerFactory.create("welded_shear", code_name=args.code)
    if not isinstance(checker, WeldedShearChecker):
        raise TypeError("Factory returned unexpected checker for welded_shear.")

    weld_size_value = args.weld_size if args.weld_size is not None else (6.0 if args.unit_system == UnitSystem.SI.value else 0.25)
    weld_length_value = (
        args.weld_length if args.weld_length is not None else (120.0 if args.unit_system == UnitSystem.SI.value else 4.75)
    )
    fexx_value = args.fexx if args.fexx is not None else (490.0 if args.unit_system == UnitSystem.SI.value else 70.0)

    weld = Weld(
        size=weld_size_value * ureg(unit_set.length),
        effective_length=weld_length_value * ureg(unit_set.length),
        electrode_strength=fexx_value * ureg(unit_set.stress),
        number_of_lines=args.weld_lines,
    )

    result = checker.verify(
        weld=weld,
        shear_demand=shear_demand,
    )
    _print_result(
        section,
        result,
        unit_system=args.unit_system,
        include_alternate=not args.single_system_report,
    )


if __name__ == "__main__":
    main()
