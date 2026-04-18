# Changelog

All notable changes to this project will be documented in this file.

The format is inspired by Keep a Changelog and follows Semantic Versioning.

## [Unreleased]

### Added
- P0-03 release pipeline with semantic version checks, artifact checksum generation, and automated GitHub Release publication.
- Release governance documents: VERSIONADO_Y_PUBLICACION.md and quality/release workflow definitions.
- Phase 0 hardening baseline: optional API key enforcement, configurable in-memory rate limiting, and request payload size limits for API endpoints.
- Safe-path allowlist enforcement for API profile/runtime profile sources.
- XML interoperability parser hardening with defusedxml and XML size-limit guard.
- Security regression tests for API key, rate limiting, payload limits, and path allowlist behavior.
- Extended test coverage for CLI flows (main CLI and member CLI) and quality-critical modules (serviceability, fatigue, critical block path, and weight optimizer).
- Added tests for security helper utilities and package entrypoint delegation (`pystructcheck.__main__`).
- Added extensive generative pipeline utility/CLI tests plus branch coverage for catalogs/profiles and SAP/ETABS parser fallback paths.
- Coverage gate migrated from core-only scope to full package scope in `pyproject.toml` ([tool.coverage.report] include set).
- Optional JWT authentication for protected API endpoints (HS256 Bearer tokens) with claim validation (`exp`, `nbf`, `iat`).
- JWT secret-rotation support via multi-secret verification (`PYSTRUCTCHECK_JWT_SECRETS`) and production policy guard requiring auth when `PYSTRUCTCHECK_ENV=production`.
- Security regression tests expanded for JWT required auth, expired tokens, and secret rotation scenarios.
- Member-batch operational guardrails: configurable case/chunk/worker limits and execution timeout budget.
- API member-batch timeout now maps to HTTP 408 (`PSC-TIME-001`) with structured timeout details.
- Environment security profiles (`development`, `staging`, `production`) with profile-based defaults for payload/rate-limit/member-batch controls.
- API metrics now expose effective `security_policy` snapshot for operational verification.
- Error taxonomy normalized via central code matrix and published in `GET /api/v1/checks` as `error_code_matrix`.
- Member-batch input validation errors now use canonical code `PSC-MEMBER-BATCH-INPUT-001`.
- Security and batch regression tests expanded for member-batch limits and timeout handling.
- MyPy scope now includes `src/pystructcheck/generative_pipeline.py` (removed from exclusion pattern).
- Quality baseline update: unittest suite now runs 134 tests; core coverage is 88.02% and global package coverage is 85.91%.

## [0.3.0] - 2026-04-18

### Added
- Member batch support for combined_axial_flexure.
- Alias normalization and profile-based hydration in batch member workflow.
- Dedicated member batch CLI and sample payload updates.
- CI baseline and code quality gates (Ruff and MyPy baseline scope).
