# Versionado y Publicacion (P0-03)

## Objetivo
Definir un proceso reproducible de release con versionado semantico, validaciones automaticas y artefactos verificables.

## Esquema de Versionado
Se adopta Semantic Versioning (SemVer): MAJOR.MINOR.PATCH.

Reglas:
- MAJOR: cambios incompatibles hacia atras.
- MINOR: nuevas funcionalidades compatibles hacia atras.
- PATCH: correcciones de errores sin romper compatibilidad.

Pre-releases permitidos:
- Formato: X.Y.Z-rc.1, X.Y.Z-beta.1, X.Y.Z-alpha.1.

## Fuente de Verdad de Version
- La version del paquete se define en pyproject.toml, clave project.version.
- El tag de release debe coincidir con la version del paquete usando prefijo v.

Ejemplos validos:
- v0.3.0
- v1.2.0-rc.1

## Trazabilidad de Cambio de Version
Cada release debe cumplir:
- Entrada en CHANGELOG.md para esa version.
- Tag git alineado con project.version.
- Pipeline de release exitoso con artefactos adjuntos.

## Flujo de Release Reproducible
1. Actualizar project.version en pyproject.toml.
2. Actualizar CHANGELOG.md con entrada de la nueva version.
3. Crear y publicar tag git vX.Y.Z.
4. El workflow release.yml valida version/tag/changelog.
5. El workflow ejecuta calidad, pruebas, build y twine check.
6. El workflow publica release con artefactos:
   - wheel (.whl)
   - source distribution (.tar.gz)
   - SHA256SUMS.txt

## Validaciones Bloqueantes de Release
- Ruff (lint critico)
- MyPy (scope baseline)
- Pruebas unitarias
- Build (sdist y wheel)
- Twine check de artefactos
- Consistencia version/tag/changelog

## Comandos Locales Recomendados
Preparar entorno de release:

python -m pip install -e .[quality,release]

Validar version y changelog contra tag esperado:

python scripts/release/verify_release_version.py --tag v0.3.0

Construir artefactos:

python -m build --sdist --wheel
python -m twine check dist/*.whl dist/*.tar.gz
python scripts/release/generate_checksums.py --dist-dir dist --output dist/SHA256SUMS.txt
