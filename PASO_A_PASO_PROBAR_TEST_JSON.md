# Paso a paso para probar test.json (Windows + PowerShell)

Este documento te guía para probar el archivo test.json en la raíz del proyecto, con comandos reales y verificación de resultados.

## 1) Ir a la carpeta del proyecto

En PowerShell:

    cd C:\Users\Jaider\OneDrive\Documents\A2\structure

Validar que estás en la carpeta correcta y que existe el archivo:

    Get-Location
    Test-Path .\test.json

Resultado esperado:
- Debe mostrar la ruta del proyecto.
- Test-Path debe devolver True.

## 2) Activar entorno virtual

Si usas el entorno .venv del proyecto:

    .\.venv\Scripts\Activate.ps1

Verificar Python activo:

    python --version

Opcional: verificar ejecutable usado:

    Get-Command python

## 3) Instalar el paquete en modo editable (si aún no lo hiciste)

    python -m pip install --upgrade pip
    python -m pip install -e .

Esto habilita el módulo pystructcheck.member_cli y el comando pystructcheck-members dentro del entorno.

## 4) Validar que test.json sea JSON válido

    python -m json.tool .\test.json > $null
    if ($LASTEXITCODE -eq 0) { "JSON válido" } else { "JSON inválido" }

Si sale JSON inválido, corrige primero la sintaxis del archivo.

## 5) Ejecutar la prueba directa con test.json

Comando recomendado (siempre funciona aunque el script no esté en PATH):

    python -m pystructcheck.member_cli --input .\test.json --unit-system si

Comando alternativo (si pystructcheck-members ya está disponible):

    pystructcheck-members --input .\test.json --unit-system si

## 6) Capturar salida en un log (recomendado)

Para guardar el mensaje completo de la ejecución:

    python -m pystructcheck.member_cli --input .\test.json --unit-system si 2>&1 | Tee-Object -FilePath .\log_test_json.txt

## 7) Qué resultado esperar hoy con el test.json actual

Con el contenido actual de test.json, la ejecución devuelve:

    Invalid batch input: payload.cases must be a non-empty list.

Esto ocurre porque el CLI de miembros espera un JSON con cases en la raíz (no dentro de payload), además de claves de caso con formato específico (check, member, demand).

## 8) Validar que el CLI funciona con un ejemplo oficial

Para confirmar que la herramienta está bien instalada y operativa:

    python -m pystructcheck.member_cli --input .\src\pystructcheck\data\member_batch_example.json --unit-system si --output .\resultado_ejemplo.json

Resultado esperado:
- Muestra un resumen tipo Batch summary.
- Crea el archivo resultado_ejemplo.json.

## 9) Comprobaciones rápidas después de ejecutar

Ver si se crearon archivos de salida/log:

    Get-ChildItem .\resultado_ejemplo.json, .\log_test_json.txt -ErrorAction SilentlyContinue

Ver últimas líneas del log:

    Get-Content .\log_test_json.txt -Tail 20

## 10) Errores comunes y solución

- Error: Input file not found
  - Verifica ruta y nombre: .\test.json

- Error: Invalid JSON payload
  - Ejecuta nuevamente python -m json.tool .\test.json

- Error: Invalid batch input: payload.cases must be a non-empty list
  - Significa que el formato de entrada no coincide con el contrato actual del CLI.
  - Usa el ejemplo oficial member_batch_example.json como referencia estructural.

- Error al activar scripts (ExecutionPolicy)
  - Ejecuta PowerShell como usuario normal y permite scripts para la sesión:

        Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
        .\.venv\Scripts\Activate.ps1

## 11) Flujo mínimo recomendado (copiar y pegar)

    cd C:\Users\Jaider\OneDrive\Documents\A2\structure
    .\.venv\Scripts\Activate.ps1
    python -m pip install -e .
    python -m json.tool .\test.json > $null
    python -m pystructcheck.member_cli --input .\test.json --unit-system si 2>&1 | Tee-Object -FilePath .\log_test_json.txt

Con este flujo ya puedes probar test.json de punta a punta y dejar evidencia en log_test_json.txt.
