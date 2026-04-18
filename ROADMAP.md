# PyStructCheck Expansion Roadmap

This roadmap follows a phased strategy to grow PyStructCheck from a connection MVP to a full structural verification ecosystem.

## Phase 1 - Verification Core (Current Focus)

Status: In progress (substantial baseline implemented)

Implemented:

- Dynamic unit engine with SI/US report conversion support.
- Matrix-analysis core 2D (direct stiffness, elastic linear).
- Enterprise sparse solver core 3D (6 DOF/node, frame 12x12, penalty BC).
- Generative design engine with DXF wireframe parser and GA profile optimization pipeline.
- Open profile catalog loader for CSV/JSON and package datasets.
- Baseline catalogs for AISC (W/L/C) and local Colombia profiles (PHR, welded sections).
- Material module with registered grades and bilinear stress-strain curves.
- Connection checks implemented:
  - Bolted shear (AISC J3/J4)
  - Welded shear (AISC J2)

Next in phase:

- Expand local profile datasets and metadata normalization.
- Add validations for catalog schema versions.

## Phase 2 - Member Resistance Modules

Status: Active implementation

Implemented:

- Tension member verification module (gross yielding and net rupture).
- Compression member module with AISC E3 inelastic/elastic buckling branches.
- Flexure + shear module with family-specific behavior (W/C/L), compactness limits and LTB branches.
- Serviceability deflection checker (L/ratio).
- Dedicated batch CLI for member checks with JSON payloads.

Next in phase:

- Expand flexure implementation to full AISC Chapter F clause coverage by section family.
- Add interaction checks for combined axial + flexure.

## Phase 3 - Advanced Connections and Geometry

Status: Scaffolded

Implemented:

- Moment connection and base plate module scaffolds.
- Fatigue checker with Miner's cumulative damage rule.
- Critical block shear path evaluator for candidate path selection.

Next in phase:

- Complete end-plate and full-penetration weld design equations.
- Concrete bearing and anchor design for base plates.

## Phase 4 - Interoperability and Reporting

Status: Active implementation

Implemented:

- XML parser for SAP2000/ETABS style exports.
- RTF parser for SAP/ETABS tabular exports.
- Calculation memo generator (Markdown and LaTeX output).
- PDF export from LaTeX source via pdflatex.
- REST request/response contracts.

Next in phase:

- Add schema-specific adapters for native SAP2000/ETABS report layouts.
- Add direct PDF template rendering without external LaTeX engine dependency.
- Deployable REST service wrapper and Docker packaging.

## Phase 5 - Optimization and Machine Learning

Status: Scaffolded

Implemented:

- Minimum-weight profile optimizer contract and baseline implementation.
- ML viability predictor protocol.

Next in phase:

- End-to-end optimization pipeline over Phase 2 + 3 checks.
- Lightweight ML baseline model for fast pre-screening.
