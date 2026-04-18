"""PyStructCheck public API."""

from .analysis2d import Element2D, ElementInternalForces2D, Node, Structure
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
from .enterprise3d import Enterprise3DSolver, FrameElement3D, FrameEndForces3D, Node3D
from .generative_pipeline import (
    BIM_Parser,
    DesignDiagnostics,
    FitnessFunction,
    GAResult,
    GenerativeBatchRunner,
    GeneticOptimizer,
    GenerativeDesignEngine,
    GenerativeDesignProblem,
    OptimizationJobResult,
    OptimizationJobSpec,
    ParsedWireframeModel,
    ReliabilityReport,
    SectionProfile3D,
    SensitivityEntry,
    build_audit_report,
    load_job_specs_from_json,
    load_profiles_from_json,
)
from .interoperability import CalculationMemoGenerator, SapEtabsParser
from .codes import AISC36016NSR10FCode, DesignCode, get_code
from .materials import SteelGradeSpec, SteelMaterialLibrary, StressStrainCurve
from .member_batch import BatchRuntimeProfile, MemberBatchInputError, load_member_batch_runtime_profile, run_member_batch
from .members import (
    CombinedAxialFlexureChecker,
    CompressionMember,
    CompressionMemberChecker,
    DeflectionServiceabilityChecker,
    FlexureShearChecker,
    FlexureShearMember,
    MemberCheckerFactory,
    ServiceabilityResult,
    TensionMember,
    TensionMemberChecker,
)
from .models import Section, SteelMaterialModel
from .optimization import MinimumWeightOptimizer, ViabilityPrediction
from .phase3 import CriticalBlockPathEvaluator, FatigueMinerRuleChecker
from .phase3 import BasePlateChecker, ColumnBasePlate, EndPlateConnection, MomentConnectionChecker
from .results import VerificationResult
from .units import Q_, UnitSystem, ureg


def run_generative_cli(argv=None):
    """Lazy CLI import to avoid module re-import warnings with python -m."""
    from .generative_pipeline import run_cli

    return run_cli(argv)

__all__ = [
    "AISC36016NSR10FCode",
    "Bolt",
    "BoltedShearChecker",
    "CheckerFactory",
    "CombinedAxialFlexureChecker",
    "CompressionMember",
    "CompressionMemberChecker",
    "Element2D",
    "ElementInternalForces2D",
    "Enterprise3DSolver",
    "DesignCode",
    "DesignDiagnostics",
    "FitnessFunction",
    "FrameElement3D",
    "FrameEndForces3D",
    "GAResult",
    "GenerativeBatchRunner",
    "GeneticOptimizer",
    "GenerativeDesignEngine",
    "GenerativeDesignProblem",
    "BIM_Parser",
    "BasePlateChecker",
    "ParsedWireframeModel",
    "OptimizationJobResult",
    "OptimizationJobSpec",
    "ReliabilityReport",
    "SensitivityEntry",
    "MemberBatchInputError",
    "FlexureShearChecker",
    "FlexureShearMember",
    "LocalProfileCatalog",
    "Material",
    "MemberCheckerFactory",
    "Node",
    "Node3D",
    "Plate",
    "Q_",
    "Section",
    "ServiceabilityResult",
    "SectionProfile3D",
    "SteelGradeSpec",
    "SteelMaterialLibrary",
    "SteelMaterialModel",
    "Structure",
    "StressStrainCurve",
    "DeflectionServiceabilityChecker",
    "TensionMember",
    "TensionMemberChecker",
    "UnitSystem",
    "VerificationResult",
    "Weld",
    "WeldedShearChecker",
    "get_code",
    "ureg",
    "CalculationMemoGenerator",
    "CriticalBlockPathEvaluator",
    "ColumnBasePlate",
    "EndPlateConnection",
    "FatigueMinerRuleChecker",
    "MinimumWeightOptimizer",
    "MomentConnectionChecker",
    "SapEtabsParser",
    "ViabilityPrediction",
    "run_member_batch",
    "load_profiles_from_json",
    "load_job_specs_from_json",
    "build_audit_report",
    "BatchRuntimeProfile",
    "load_member_batch_runtime_profile",
    "run_generative_cli",
]
