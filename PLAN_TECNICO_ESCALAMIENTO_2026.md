# Plan Tecnico de Escalamiento 2026 (30-60-90 dias)

## Objetivo
Escalar PyStructCheck a nivel profesional con foco en:
- calidad y confiabilidad operativa,
- capacidad de ejecucion para lotes grandes,
- gobernanza tecnica (versionado, trazabilidad, auditoria),
- y arquitectura lista para despliegue como servicio.

## Metas Medibles
- Tasa de fallos operativos menor a 0.5% en ejecuciones batch.
- Tiempo de proceso para 10,000 casos menor a 2 minutos en hardware de referencia.
- Cobertura de pruebas en modulos core mayor o igual a 85%.
- Pipeline CI ejecutado en cada PR con estado obligatorio en rama principal.

## Fase 0 (Dia 0-30): Plataforma de Ingenieria

### P0-01 CI Baseline (COMPLETADO)
Entregables:
- Pipeline de CI en GitHub Actions.
- Ejecucion automatica de pruebas unitarias.
- Verificacion de build (sdist y wheel).

Criterios de aceptacion:
- El workflow corre en push y pull_request.
- Falla automaticamente ante errores de pruebas o build.

### P0-02 Calidad de Codigo (COMPLETADO)
Entregables:
- Politica de lint y type-check.
- Configuracion inicial de calidad (reglas y umbrales).

Criterios de aceptacion:
- Reglas de calidad ejecutadas en CI.
- Violaciones criticas bloquean merge.

### P0-03 Versionado y Publicacion (COMPLETADO)
Entregables:
- Estrategia de versionado semantico.
- Flujo de release reproducible.

Criterios de aceptacion:
- Cambio de version trazable.
- Artefactos de release generados automaticamente.

## Fase 1 (Dia 31-60): API y Contratos

### P1-01 Servicio HTTP Productivo (COMPLETADO)
Entregables:
- API versionada (v1) para checks unitarios y batch.
- Endpoint de salud y endpoint de version.

Criterios de aceptacion:
- Contratos estables y documentados.
- Respuestas consistentes con el CLI actual.

### P1-02 Validacion de Contratos (COMPLETADO)
Entregables:
- Esquemas formales de request/response.
- Validacion estricta de payloads.

Criterios de aceptacion:
- Errores de entrada normalizados por codigo y mensaje.
- Compatibilidad explicita por version de contrato.

## Fase 2 (Dia 61-90): Escala, Observabilidad y Dominio

### P2-01 Escalabilidad de Ejecucion (COMPLETADO)
Entregables:
- Procesamiento por bloques para lotes grandes.
- Estrategia de concurrencia controlada para batch.

Criterios de aceptacion:
- Reduccion medible de tiempo en cargas altas.
- Sin degradar estabilidad numerica o funcional.

### P2-02 Observabilidad (COMPLETADO)
Entregables:
- Logging estructurado con correlation_id.
- Metricas de latencia, throughput y errores.

Criterios de aceptacion:
- Diagnostico reproducible por run_id.
- Tablero basico de salud operativa.

### P2-03 Cobertura Tecnica Avanzada (COMPLETADO)
Entregables:
- Completar modulos avanzados pendientes (Phase 3).
- Expandir cobertura normativa y casos de verificacion.

Criterios de aceptacion:
- Eliminacion de NotImplemented en caminos productivos.
- Nuevas pruebas de regresion para ecuaciones agregadas.

## Fase 3 (Dia 91-120): Hardening Operativo y Escala de Produccion

### P3-01 Tipado Global y Gate de Cobertura Core (COMPLETADO)
Entregables:
- Tipado global en todo src/pystructcheck.
- Gate de cobertura core >= 85% en CI.

Criterios de aceptacion:
- MyPy sin errores en alcance global de src.
- Cobertura core validada automaticamente con fail-under en pipeline.

### P3-02 Benchmark 10k Casos y SLO de Runtime (COMPLETADO)
Entregables:
- Harness reproducible para benchmark de 10,000 casos.
- Registro de runtime, throughput y cumplimiento de SLO (< 2 minutos).

Criterios de aceptacion:
- Ejecucion benchmark por comando unico.
- Evidencia de resultados exportable en JSON para auditoria.

### P3-03 Optimizacion Dirigida por Benchmark (COMPLETADO)
Entregables:
- Tuner de parametros chunk_size/max_workers por matriz de benchmark.
- Perfil de runtime recomendado reutilizable por CLI/API batch.

Criterios de aceptacion:
- Seleccion automatica del mejor candidato por tiempo objetivo y throughput.
- Perfil versionado y trazable para ejecucion productiva.

## Orden de Ejecucion Inmediato
1. Ejecutar P3-01: tipado global + gate de cobertura core.
2. Ejecutar P3-02: benchmark reproducible 10k casos.
3. Ejecutar P3-03: optimizacion dirigida por resultados de benchmark.

## Estado
- P0-01: completado en esta iteracion.
- P0-02: completado en esta iteracion.
- P0-03: completado en esta iteracion.
- P1-01: completado en esta iteracion.
- P1-02: completado en esta iteracion.
- P2-01: completado en esta iteracion.
- P2-02: completado en esta iteracion.
- P2-03: completado en esta iteracion.
- P3-01: completado en esta iteracion.
- P3-02: completado en esta iteracion.
- P3-03: completado en esta iteracion.
- Resto: completado.
