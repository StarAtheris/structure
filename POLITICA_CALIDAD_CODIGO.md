# Politica de Calidad de Codigo (P0-02)

## Objetivo
Definir un baseline de calidad automatizado y bloqueante para evitar regresiones en integridad de codigo y tipado.

## Alcance Inicial
- Lint critico con Ruff.
- Type-check baseline con MyPy en modulos core de verificacion.
- Ejecucion automatica en CI para push y pull_request.

## Reglas de Lint (Ruff)
Reglas activas:
- E9: errores sintacticos y de parseo.
- F63, F7, F82: errores criticos de Pyflakes.

Notas:
- Se ignora F401 en __init__.py para permitir re-export de API publica.

## Reglas de Tipado (MyPy)
Configuracion baseline:
- python_version = 3.10
- ignore_missing_imports = true
- warn_unused_ignores = true
- warn_redundant_casts = true

Scope inicial del type-check:
- src/pystructcheck/checks
- src/pystructcheck/members
- src/pystructcheck/member_batch.py
- src/pystructcheck/codes.py

## Ejecucion Local
Instalar herramientas de calidad:

python -m pip install -e .[quality]

Correr lint:

ruff check . --no-cache

Correr type-check:

mypy

## Criterio de Bloqueo en CI
El merge debe bloquearse si falla cualquiera de estos pasos:
- Ruff
- MyPy
- Pruebas unitarias
- Build (sdist/wheel)

## Evolucion Planeada
- Fase siguiente: ampliar reglas Ruff gradualmente (ejemplo: F completo, import order, simplificaciones).
- Fase siguiente: ampliar cobertura MyPy al resto de modulos del paquete.
- Meta: elevar estandar sin introducir deuda de adopcion abrupta.
