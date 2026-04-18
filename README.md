# PyStructCheck

PyStructCheck is an open-source Python library for verification of steel members and connections under design codes such as AISC 360-16 / NSR-10 Title F.

This initial scaffold includes:

- Stateless verification architecture using strategy/factory pattern.
- Dynamic units with Pint for SI and US systems.
- Bolted shear connection checks (AISC J3/J4).
- Welded shear connection checks (AISC J2).
- Matrix analysis core for 2D frames/trusses (Direct Stiffness Method).
- Enterprise 3D sparse solver core for space frames (6 DOF/node, 12x12 element).
- Generative design pipeline: DXF parser + GA profile optimization over Enterprise3DSolver.
- Member resistance modules:
  - Tension (gross yielding and net rupture)
  - Compression (AISC E3 inelastic/elastic buckling)
  - Flexure + shear by family (W/C/L) with family-specific compactness and LTB limits
- Serviceability deflection checks (L/ratio).
- Extensible profile catalog loader for CSV/JSON with AISC + local Colombia datasets.
- Material grade module with stress-strain curve helpers.
- Interoperability tools:
	- SAP/ETABS XML + RTF parser
	- Markdown/LaTeX memo generator
	- PDF export from LaTeX (via pdflatex)

## Quick Start

```bash
pip install -e .
pystructcheck --check bolted_shear --unit-system si --material A36 --vu 180 --profile W12x26
pystructcheck --check welded_shear --unit-system us --material "A572 Gr 50" --vu 40 --profile IPE300 --weld-size 0.25 --weld-length 4.75 --fexx 70
pystructcheck --list-profiles
pystructcheck --list-materials
pystructcheck-members --input src/pystructcheck/data/member_batch_example.json --output member_results.json
pystructcheck-generate --dxf model.dxf --profiles profiles_3d.json --supports supports.json --loads loads.json
```

For CAD/BIM generative parsing support:

```bash
pip install -e .[generative]
pip install -e .[ifc]
# Or install all generative enterprise extras:
pip install -e .[generative-enterprise]
```

## Release Workflow

The project uses a tag-driven reproducible release pipeline:

- Semantic version source of truth: ``pyproject.toml`` -> ``project.version``
- Required release tag format: ``vX.Y.Z`` (for example, ``v0.3.0``)
- Changelog entry for the version must exist in ``CHANGELOG.md``

Local pre-release validation:

```bash
pip install -e .[quality,release]
python scripts/release/verify_release_version.py --tag v0.3.0
python -m mypy src
python -m coverage run -m unittest discover -s tests -v
python -m coverage report
python -m build --sdist --wheel
python -m twine check dist/*.whl dist/*.tar.gz
python scripts/release/generate_checksums.py --dist-dir dist --output dist/SHA256SUMS.txt
```

When a matching tag is pushed, ``.github/workflows/release.yml`` builds artifacts,
runs quality gates (including core coverage >=85%), and publishes a GitHub Release with checksums.

## Member Batch CLI

The dedicated member batch command supports massive verification from JSON payloads:

```bash
pystructcheck-members --input member_cases.json --unit-system si --output results.json
pystructcheck-members --input member_cases.json --unit-system us --single-system-report
pystructcheck-members --input member_cases.json --chunk-size 500 --max-workers 4
pystructcheck-members --input member_cases.json --use-runtime-profile
```

Scalability controls for large batches:

- --chunk-size: number of cases processed per block.
- --max-workers: maximum worker threads per chunk (controlled concurrency).
- --run-id: optional trace identifier reused in logs and report execution metadata.
- --use-runtime-profile: apply benchmark-recommended chunk_size/max_workers from packaged profile.
- --runtime-profile-source: optional path override for runtime profile JSON.

Accepted check types in JSON:

- tension
- compression
- flexure_shear
- combined_axial_flexure

Input values may be provided as:

- numeric values (interpreted in selected system defaults)
- unit strings (example: "180 kN", "35 kip*ft")
- objects with value and unit (example: {"value": 180, "unit": "kN"})

Batch parser compatibility features:

- Material aliases are normalized (example: A572_Gr50 -> A572 Gr 50).
- Legacy demand aliases are supported (example: moment_z/shear_y, pu, mu, vu).
- If profile is provided, batch runner can autofill selected member fields from profile catalogs.
- Wrapper payloads using payload.cases are supported for backward compatibility.

Sample payload:

- src/pystructcheck/data/member_batch_example.json

Benchmark 10k cases (runtime and throughput SLO tracking):

```bash
python scripts/benchmarks/member_batch_10k.py --cases 10000 --chunk-size 500 --max-workers 4 --repeats 3 --output scripts/benchmarks/results/member_batch_10k.json
```

Latest baseline artifact example:

- scripts/benchmarks/results/member_batch_10k.json

Tune chunk_size/max_workers matrix and refresh runtime profile:

```bash
python scripts/benchmarks/member_batch_tuner.py --cases 10000 --chunk-sizes 250,500,1000 --max-workers-options 1,2,4 --output scripts/benchmarks/results/member_batch_tuning_matrix.json --profile-output src/pystructcheck/data/member_batch_runtime_profile.json
```

## API HTTP v1

P1-01 introduces a versioned HTTP service for unitary checks and member batch execution.

Install API dependencies:

```bash
pip install -e .[api]
```

Run server:

```bash
pystructcheck-api --host 127.0.0.1 --port 8000
```

Available v1 endpoints:

- GET /api/v1/health
- GET /api/v1/version
- GET /api/v1/checks
- GET /api/v1/metrics
- POST /api/v1/checks/{check_type}
- POST /api/v1/member-checks/{check_type}
- POST /api/v1/member-batch

Supported connection check types for /api/v1/checks/{check_type}:

- bolted_shear
- welded_shear
- moment_connection
- base_plate

Sample moment connection request:

```json
{
	"contract_version": "2026-04-v1",
	"unit_system": "si",
	"inputs": {
		"connection": {
			"plate_thickness": 25,
			"bolt_row_spacing": 160,
			"lever_arm": 300
		},
		"moment_demand": 140
	}
}
```

Sample base plate request:

```json
{
	"contract_version": "2026-04-v1",
	"unit_system": "si",
	"inputs": {
		"base_plate": {
			"plate_width": 350,
			"plate_length": 400,
			"plate_thickness": 30,
			"anchor_diameter": 24
		},
		"axial_demand": 1200,
		"moment_demand": 45,
		"shear_demand": 120
	}
}
```

Supported member check types for /api/v1/member-checks/{check_type}:

- tension
- compression
- flexure_shear
- combined_axial_flexure

Sample member unitary request:

```json
{
	"contract_version": "2026-04-v1",
	"unit_system": "si",
	"include_alternate": true,
	"material": "A36",
	"member": {
		"gross_area": 3200,
		"net_area": 2800,
		"effective_net_factor": 0.9
	},
	"demand": {
		"tensile_demand": 380
	}
}
```

Contract compatibility:

- Current contract version: 2026-04-v1
- Supported versions are returned by GET /api/v1/version and GET /api/v1/checks
- Requests with unsupported contract_version return HTTP 422 with normalized error envelope
- GET /api/v1/checks now includes `error_code_matrix` with the canonical error taxonomy for API and batch flows.

Normalized API error envelope (HTTP 422 examples):

```json
{
	"success": false,
	"api_version": "v1",
	"contract_version": "2026-04-v1",
	"error": {
		"code": "PSC-VAL-001",
		"message": "Payload validation error.",
		"details": []
	}
}
```

Canonical error taxonomy (via `error_code_matrix`):

- contract: `PSC-CONTRACT-001`
- request_validation: `PSC-VAL-001`, `PSC-UNIT-001`, `PSC-REQ-001`, `PSC-REQ-002`
- authentication: `PSC-AUTH-001`
- rate_limit: `PSC-RATE-001`
- connection_checks: `PSC-CHECK-001`, `PSC-CHECK-INPUT-001`
- member_checks: `PSC-MEMBER-CHECK-001`, `PSC-MEMBER-CHECK-INPUT-001`
- member_batch: `PSC-MEMBER-BATCH-INPUT-001`, `PSC-MEMBER-BATCH-LIMIT-001`, `PSC-MEMBER-BATCH-LIMIT-002`, `PSC-MEMBER-BATCH-LIMIT-003`, `PSC-TIME-001`
- http_fallback: `PSC-HTTP-{status_code}`

Member batch scalability request fields:

- chunk_size: optional integer >= 1
- max_workers: integer >= 1
- run_id: optional explicit trace identifier for reproducible diagnostics
- use_runtime_profile: optional boolean to apply benchmark profile controls when chunk_size/max_workers are omitted
- runtime_profile_source: optional path to custom runtime profile JSON

Member batch responses include execution metadata:

```json
"execution": {
	"run_id": "RUN-2026-04-001",
	"correlation_id": "RUN-2026-04-001",
	"chunk_size": 500,
	"max_workers": 4,
	"total_chunks": 20,
	"duration_ms": 1843.521,
	"throughput_cases_per_sec": 2711.642
}
```

Observability and tracing:

- Any request may include X-Correlation-ID header; if omitted, API generates one.
- API responses echo X-Correlation-ID in headers and include correlation_id in JSON envelopes.
- GET /api/v1/metrics provides a basic operational dashboard with request counts, error rates, latency summaries, and effective security policy values.

Security deployment profiles:

- The API resolves an effective security profile from `PYSTRUCTCHECK_SECURITY_PROFILE` (or infers it from `PYSTRUCTCHECK_ENV`).
- Supported profiles: `development`, `staging`, `production`.
- Profile defaults are intentionally stricter outside development:
	- development: rate limit disabled (0/min), 10 MB payload, batch timeout 120s.
	- staging: 120 req/min, 8 MB payload, batch timeout 90s.
	- production: 60 req/min, 5 MB payload, batch timeout 60s.

Operational override environment variables:

- `PYSTRUCTCHECK_MAX_PAYLOAD_BYTES`
- `PYSTRUCTCHECK_RATE_LIMIT_PER_MINUTE`
- `PYSTRUCTCHECK_MAX_BATCH_CASES`
- `PYSTRUCTCHECK_MAX_BATCH_CHUNK_SIZE`
- `PYSTRUCTCHECK_MAX_BATCH_WORKERS`
- `PYSTRUCTCHECK_BATCH_TIMEOUT_SECONDS`
- `PYSTRUCTCHECK_REQUIRE_AUTH_IN_PROD`

Interactive docs:

- /api/v1/docs
- /api/v1/redoc

## Matrix Analysis Core 2D

The package includes an elastic linear solver for 2D frame/truss systems with
3 DOF per node ([Ux, Uy, Rz]) using the Direct Stiffness Method.

Main classes:

- Node
- Element2D
- Structure

Minimal example:

```python
from pystructcheck import Element2D, Node, Structure

n1 = Node(0.0, 0.0)
n1.set_restraints([True, True, True])

n2 = Node(2.0, 0.0)
n2.set_loads([0.0, -1000.0, 0.0])

model = Structure()
model.add_node(n1)
model.add_node(n2)
model.add_element(
	Element2D(
		node_i=n1,
		node_j=n2,
		area=0.01,
		elastic_modulus=210e9,
		inertia=8.333e-6,
	)
)

model.solve()
forces = model.recover_internal_forces()
print(n2.displacements)
print(forces[0].as_dict())
```

## Enterprise Sparse Solver 3D

The package now includes a high-performance 3D core designed for large models:

- 6 DOF per node: [Ux, Uy, Uz, Rx, Ry, Rz]
- Frame element 3D with exact local elastic matrix 12x12
- Sparse global assembly with scipy.sparse.coo_matrix and CSC solve stage
- Boundary conditions via Penalty Method (no row/column elimination)
- Foundation for geometric nonlinearity using geometric stiffness updates

Main classes:

- Node3D
- FrameElement3D
- Enterprise3DSolver

Minimal example:

```python
from pystructcheck import Enterprise3DSolver, FrameElement3D, Node3D

n1 = Node3D(0.0, 0.0, 0.0)
n1.set_restraints([True, True, True, True, True, True])

n2 = Node3D(3.0, 0.0, 0.0)
n2.set_loads([0.0, -1200.0, 0.0, 0.0, 0.0, 0.0])

solver = Enterprise3DSolver(penalty_factor=1.0e15)
solver.add_element(
	FrameElement3D(
		node_i=n1,
		node_j=n2,
		area=0.012,
		elastic_modulus=210e9,
		shear_modulus=80e9,
		inertia_y=8.333e-6,
		inertia_z=8.333e-6,
		torsional_constant=2.0e-5,
	)
)

solver.solve()
forces = solver.recover_internal_forces()
print(n2.displacements)
print(forces[0].as_dict())
```

## Generative Design Engine (Enterprise: DXF/IFC/SAP XML + GA)

The enterprise generative pipeline is implemented in:

- src/pystructcheck/generative_pipeline.py

Current production capabilities:

- Interoperability and traceability:
	- Multi-format parser for DXF, IFC and SAP/ETABS-like XML.
	- Node merge cleanup by tolerance.
	- End-to-end traceability manifest from source entities to merged solver topology.
- Scalable optimization execution:
	- Threaded fitness evaluation per generation (`--parallel-workers`).
	- Persistent SQLite cache for genome fitness reuse across runs (`--cache-path`).
	- Batch queue execution for multiple projects (`--batch-jobs`, `--max-parallel-jobs`).
- Advanced engineering quality:
	- Multi-objective optimization with configurable weight, cost and CO2 coefficients.
	- Sensitivity analysis by element (`--sensitivity-top-k`).
	- Monte Carlo reliability diagnostics (`--reliability-samples`).
	- Auditable JSON outputs (`--audit-output`) for governance and reproducibility.

Install optional dependencies:

```bash
pip install -e .[generative]
pip install -e .[ifc]
# Or all enterprise extras together:
pip install -e .[generative-enterprise]
```

Single-project CLI example (DXF):

```bash
pystructcheck-generate \
	--model-path input_model.dxf \
	--input-format dxf \
	--profiles src/pystructcheck/data/generative_profiles_3d_template.json \
	--supports src/pystructcheck/data/generative_supports_template.json \
	--loads src/pystructcheck/data/generative_loads_template.json \
	--layer Estructura_Principal \
	--population 120 \
	--generations 60 \
	--parallel-workers 6 \
	--cache-path out/cache/generative_cache.sqlite \
	--objective-weight 1.0 \
	--objective-cost 0.25 \
	--objective-co2 0.15 \
	--sensitivity-top-k 10 \
	--reliability-samples 120 \
	--traceability-output out/traceability.json \
	--audit-output out/audit.json \
	--output out/optimization_result.json
```

Batch queue example:

```bash
pystructcheck-generate \
	--batch-jobs src/pystructcheck/data/generative_batch_jobs_template.json \
	--max-parallel-jobs 2 \
	--output out/batch_summary.json
```

Ready-to-use templates:

- src/pystructcheck/data/generative_profiles_3d_template.json
- src/pystructcheck/data/generative_supports_template.json
- src/pystructcheck/data/generative_loads_template.json
- src/pystructcheck/data/generative_batch_jobs_template.json
- src/pystructcheck/data/sap_model_template.xml

Template notes:

- Supports and loads are keyed by merged node index produced by parser cleanup.
- Loads use [Fx, Fy, Fz, Mx, My, Mz] in N and N*m.
- Profile template includes `cost_per_kg` and `co2_per_kg` to activate multi-objective runs.

## API Examples

```python
from pystructcheck import CompressionMember, CompressionMemberChecker, SteelMaterialLibrary, ureg

material = SteelMaterialLibrary.create_material("A992")
member = CompressionMember(
	area=7000.0 * ureg.mm**2,
	k_length=3000.0 * ureg.mm,
	radius_of_gyration=70.0 * ureg.mm,
)
checker = CompressionMemberChecker()
result = checker.verify(member=member, material=material, axial_demand=1200.0 * ureg.kN)
print(result.demand_capacity_ratio)
```

```python
from pystructcheck import CalculationMemoGenerator

memo = CalculationMemoGenerator()
latex = memo.to_latex(title="Connection Verification", result=result)
# Requires pdflatex in PATH:
# memo.latex_to_pdf(latex_content=latex, output_pdf_path="memo.pdf")
```

## Profile Catalogs

By default, CLI loads internal baseline catalogs from:

- src/pystructcheck/data/aisc_profiles.csv
- src/pystructcheck/data/colombia_profiles.csv

To use your own catalog file:

```bash
pystructcheck --profile-source my_profiles.csv --profile PHR200x75 --check bolted_shear
pystructcheck --profile-source my_profiles.json --profile IPE300 --check welded_shear
pystructcheck --profile-source my_catalog_folder --list-profiles
```

Supported fields:

- designation (required)
- profile_family (required)
- area_mm2 (optional)
- depth_mm (optional)
- any extra column/key is stored as metadata

## Expansion Phases

The full phased expansion plan is documented in:

- ROADMAP.md

## Run Tests

```bash
python -m unittest discover -s tests -v
```

## Scope

PyStructCheck is primarily a verification engine and currently includes foundational linear matrix-analysis cores (2D and enterprise sparse 3D). It is not yet a full nonlinear/dynamic global analysis platform.
