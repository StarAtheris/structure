# Roadmap Integral de Profesionalizacion y Competitividad 2026

Este documento consolida todas las mejoras propuestas en la auditoria tecnica y define un mapa de progreso ejecutable para elevar PyStructCheck a estandar profesional competitivo.

Fecha base: 18-04-2026

## 1) Estado Base Confirmado

| Indicador | Estado actual |
|---|---|
| Lint (Ruff) | OK |
| Tipado (MyPy en src) | OK (incluye generative_pipeline) |
| Pruebas unitarias | 134 pruebas OK |
| Cobertura core (gate CI) | 88.02% |
| Cobertura global del paquete | 85.91% |
| API v1 | Operativa con versionado y correlacion |
| Benchmark 10k casos | Objetivo <120s cumplido |

## 2) Mapa de Progreso Global

| Linea de trabajo | Avance estimado | Estado | Prioridad |
|---|---:|---|---|
| Nucleo de calculo estructural | 80% | En curso | Alta |
| API y contratos funcionales | 65% | En curso | Alta |
| Seguridad productiva | 90% | En curso (hardening base + JWT/rotacion + perfiles seguros por entorno + limites/timeout batch) | Critica |
| Calidad integral del paquete | 90% | En curso (QLT-01/02/03/04/06 cerrados) | Alta |
| Rendimiento y escalabilidad | 50% | En curso | Alta |
| Observabilidad operativa | 45% | En curso | Media-alta |
| Interoperabilidad robusta | 40% | En curso | Media-alta |
| Optimizacion y ML aplicada | 25% | Inicial | Media |
| Productizacion y DX | 50% | En curso | Media |

## 3) Backlog Maestro de Mejoras Propuestas

| ID | Mejora | Impacto | Esfuerzo | Prioridad | Estado inicial |
|---|---|---|---|---|---|
| SEC-01 | Restringir profile_source/runtime_profile_source con allowlist de rutas | Alto | Medio | Critica | Completado (iteracion base) |
| SEC-02 | Autenticacion para API (API key/JWT) | Alto | Medio | Critica | Completado (API key + JWT + rotacion secretos) |
| SEC-03 | Rate limiting por cliente y endpoint | Alto | Medio | Critica | Completado (iteracion base) |
| SEC-04 | Limite de payload, timeout y validacion de tamano en endpoints batch | Alto | Bajo | Critica | Completado (payload + timeout + limites operativos) |
| SEC-05 | Endurecer parser XML (proteccion contra XML malicioso) | Alto | Bajo | Critica | Completado (defusedxml + limite tamano) |
| QLT-01 | Llevar gate de cobertura del core al paquete completo por etapas | Alto | Medio | Alta | Completado (gate global >= 85 configurado) |
| QLT-02 | Agregar pruebas para CLI principal y member CLI | Medio | Medio | Alta | Completado (iteracion base) |
| QLT-03 | Agregar pruebas de serviceability, fatigue, critical block path y weight optimizer | Alto | Medio | Alta | Completado (iteracion base) |
| QLT-04 | Incluir modulo generative_pipeline en el scope de MyPy | Alto | Alto | Alta | Completado (mypy src incluye modulo) |
| QLT-05 | Expandir reglas Ruff gradualmente (F completo, simplificaciones, orden imports) | Medio | Medio | Alta | Pendiente |
| QLT-06 | Normalizar taxonomia de errores de API y batch con codigos consistentes | Medio | Medio | Alta | Completado (matriz canonica publicada en /checks) |
| PERF-01 | Opcion ProcessPool para cargas CPU-bound en batch/GA | Alto | Medio | Alta | Pendiente |
| PERF-02 | Integrar benchmark matrix en CI (no solo local) | Alto | Medio | Alta | Pendiente |
| PERF-03 | Cache de catalogos y cargas de perfiles/materiales | Medio | Bajo | Media-alta | Pendiente |
| PERF-04 | Modo de ejecucion asincrona para lotes grandes (jobs) | Alto | Alto | Media-alta | Pendiente |
| PERF-05 | Salidas de batch con opcion de streaming/particion | Medio | Medio | Media | Pendiente |
| ARC-01 | Refactor modular de generative_pipeline en submodulos de dominio | Alto | Alto | Alta | Pendiente |
| ARC-02 | Refactor modular de member_batch (parser, normalizador, ejecutor, reporte) | Alto | Alto | Alta | Pendiente |
| ARC-03 | Refactor de API (schemas, services, mappers, middleware) | Alto | Alto | Alta | Pendiente |
| ARC-04 | Arquitectura plugin para nuevas normativas | Alto | Alto | Media-alta | Pendiente |
| OBS-01 | Configuracion central de logging estructurado y niveles por entorno | Medio | Bajo | Media-alta | Pendiente |
| OBS-02 | Exportador Prometheus y tablero operativo | Medio | Medio | Media-alta | Pendiente |
| OBS-03 | Trazas distribuidas con OpenTelemetry | Medio | Medio | Media | Pendiente |
| PROD-01 | Dockerfile y docker-compose para despliegue local/CI | Medio | Bajo | Media | Pendiente |
| PROD-02 | SDK cliente para API v1 (Python) | Medio | Medio | Media | Pendiente |
| PROD-03 | Soporte multi-norma inicial (siguiente codigo: Eurocode) | Alto | Alto | Media-alta | Pendiente |
| PROD-04 | Predictor ML funcional para preseleccion de perfiles | Alto | Alto | Media | Pendiente |
| PROD-05 | Reportes tecnicos enriquecidos (plantillas sin dependencia fuerte de LaTeX) | Medio | Medio | Media | Pendiente |

## 4) Plan de Ejecucion por Horizonte

### Horizonte 0-30 dias (Bloqueante para produccion)

Objetivo: cerrar seguridad minima y controles operativos obligatorios.

Entregables:

- SEC-01, SEC-02, SEC-03, SEC-04, SEC-05.
- Pruebas de seguridad de contratos y rutas.
- Politica de despliegue: no exponer endpoint batch sin autenticacion.

Meta de cierre:

- Cero hallazgos criticos internos abiertos.
- 100% endpoints protegidos por autenticacion y controles de abuso.

### Horizonte 31-60 dias (Confiabilidad y mantenibilidad)

Objetivo: reducir riesgo de regresion y elevar estandar de calidad integral.

Entregables:

- QLT-01, QLT-02, QLT-03, QLT-05, QLT-06.
- Inicio de ARC-02 y ARC-03.
- PERF-02 en pipeline CI.

Meta de cierre:

- Cobertura global >= 82%.
- Suite extendida para modulos hoy con baja cobertura.

### Horizonte 61-90 dias (Escala y operacion)

Objetivo: mejorar throughput y operabilidad en escenarios reales de carga.

Entregables:

- PERF-01, PERF-03, PERF-04.
- OBS-01, OBS-02.
- Continuacion ARC-01, ARC-02, ARC-03.

Meta de cierre:

- 10k casos por debajo de 30s en entorno objetivo.
- Metricas operativas con tablero y SLOs definidos.

### Horizonte 91-180 dias (Diferenciacion competitiva)

Objetivo: construir ventajas frente a competencia y abrir mercado.

Entregables:

- ARC-04, PROD-03, PROD-04, PROD-05.
- OBS-03.
- PERF-05 y mejoras de DX/SDK.

Meta de cierre:

- Primera iteracion multi-norma funcional.
- Predictor ML operacional en flujo de pre-diseno.

## 5) Mapa de Progreso Operativo (Tablero)

### Completado

- CI con jobs de calidad, pruebas y build.
- Release pipeline con versionado, validaciones y checksums.
- API v1 con endpoints de checks, member-check y member-batch.
- Observabilidad basica con correlation_id y metrica runtime.
- Benchmark base de 10k casos con objetivo de runtime cumplido.
- Hardening base de API: API key opcional, rate limiting configurable y limite de payload.
- Restriccion de rutas de entrada para profile_source/runtime_profile_source con allowlist.
- Endurecimiento de parser XML con defusedxml y limite de tamano.
- Pruebas de seguridad agregadas para auth, rate limit, payload y rutas permitidas.
- Autenticacion JWT opcional en API (HS256) con validacion de claims temporales.
- Rotacion de secretos JWT con soporte multi-secret para transicion sin downtime.
- Politica de produccion: exigencia de auth cuando `PYSTRUCTCHECK_ENV=production`.
- Timeout configurable para ejecucion de member-batch con respuesta HTTP 408 por expiracion.
- Limites operativos configurables para member-batch (casos maximos, chunk_size maximo y max_workers maximo).
- Perfiles de seguridad por entorno (development/staging/production) con defaults operativos endurecidos fuera de desarrollo.
- `/api/v1/metrics` expone snapshot de `security_policy` efectivo para verificacion operativa.
- Taxonomia de errores normalizada en matriz canonica (`error_code_matrix`) publicada por `GET /api/v1/checks`.
- Cobertura de pruebas para CLI principal y member CLI.
- Cobertura de pruebas para serviceability, fatigue, critical block path y weight optimizer.
- Pruebas de utilidades de seguridad y entrypoint de paquete (__main__).
- Cobertura ampliada de generative_pipeline (utilidades, batch runner y CLI) con pruebas de contrato/mocks.
- Cobertura ampliada de catalogs/profiles y parser SAP/ETABS para ramas de validacion y parseo tolerante.
- Gate de coverage migrado a alcance global de paquete en pyproject (umbral 85%).
- Scope global de MyPy habilitado para `generative_pipeline` (sin exclusiones en pyproject).

### En curso

- Endurecimiento progresivo de validaciones de contratos.
- Ajuste de rendimiento por chunking y workers.

### Siguiente (inmediato)

- Endurecer reglas de lint (QLT-05).
- Consolidar endurecimiento de lint (QLT-05) con activacion gradual y remediacion incremental.
- Refactor inicial de API y member_batch para reducir acoplamiento.

### Backlog estrategico

- Arquitectura plugin de normas.
- Motor ML de preseleccion.
- Flujo asincrono de jobs y reportes de alto volumen.

## 6) KPIs y Metas de Seguimiento

| KPI | Base | Meta 60 dias | Meta 90 dias |
|---|---:|---:|---:|
| Cobertura global paquete | 85.91% | >= 82% | >= 85% |
| Cobertura core | 88.02% | >= 87% | >= 88% |
| Runtime 10k casos | 59.5s-71.8s | <= 45s | <= 30s |
| Error rate batch | Bajo (sin SLO formal) | <= 1.0% | <= 0.5% |
| Endpoints con auth | Opt-in (API key) | 100% | 100% |
| Endpoints con rate limit | Opt-in (configurable) | 100% | 100% |
| Modulos core tipados | Alto | Mantener | Mantener |
| Modulos no-core tipados | Alto (incluye generative_pipeline) | >= 80% | >= 95% |

## 7) Cadencia de Gestion del Progreso

- Revision semanal tecnica: avance por ID de backlog y bloqueos.
- Revision quincenal de KPI: cobertura, rendimiento, estabilidad.
- Revision mensual de roadmap: ajuste de prioridades por riesgo y mercado.

## 8) Criterio de Exito Competitivo

El roadmap se considera exitoso cuando se cumplen simultaneamente:

- Seguridad productiva cerrada sin pendientes criticos.
- Calidad integral sostenida con cobertura global >= 85%.
- Rendimiento de lotes grandes con SLO competitivo.
- Plataforma lista para expansion multi-norma y capacidades ML.
