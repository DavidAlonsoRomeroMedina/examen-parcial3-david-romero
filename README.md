# Parcial III · Dashboard financiero corregido

**Estudiante:** David Alonso Romero Medina
**Repositorio:** https://github.com/DavidAlonsoRomeroMedina/examen-parcial3-david-romero

Este repositorio contiene el proyecto base del examen con las correcciones de
seguridad, cálculo financiero, idempotencia y concurrencia en el navegador,
además de tres pruebas propias.

## Contenido

1. [Cómo ejecutarlo](#1-cómo-ejecutarlo)
2. [Diagnóstico inicial](#2-diagnóstico-inicial-todo-0)
3. [Correcciones](#3-correcciones)
4. [Resultados](#4-resultados)
5. [Decisión arquitectónica](#5-decisión-arquitectónica)
6. [Uso de IA](#6-uso-responsable-de-ia)

---

## 1. Cómo ejecutarlo

**Requisitos:** Git y Python 3.10+ (versión utilizada: Python 3.14). No se
necesitan variables de ambiente, Docker ni base de datos; todo está en memoria.

```bash
# 1. Clonar
git clone https://github.com/DavidAlonsoRomeroMedina/examen-parcial3-david-romero.git
cd examen-parcial3-david-romero

# 2. Ambiente virtual
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate

# 3. Dependencias
python -m pip install -r requirements.txt

# 4. Pruebas
pytest

# 5. Servidor
uvicorn app.main:app --reload
```

Abrir **http://127.0.0.1:8000** (dashboard). GraphiQL está en
**http://127.0.0.1:8000/graphql**. Si el puerto está ocupado, usar
`--port 8001` y cambiar la URL.

**Resultado esperado de `pytest`:** `15 passed` — ninguna fallida ni omitida
(solo aparece un aviso de deprecación de Starlette/HTTPX, que no es falla).

### Sesiones de demostración

Tokens ficticios de prueba (definidos en `app/store.py`, no son secretos).
En el dashboard se eligen en el selector; en GraphiQL van en **Headers**:

```json
{ "Authorization": "Bearer consulta-empresa-a" }
```

- `admin-empresa-a` — Empresa A, lee y escribe.
- `consulta-empresa-a` — Empresa A, solo lectura.
- `admin-empresa-b` — Empresa B, lee y escribe.
- `sin-lectura-empresa-a` — token válido sin permisos.

> Los datos se reinician al reiniciar `uvicorn`. El botón **Ejecutar doble
> envío** agrega un ingreso de 10.00 a la cuenta seleccionada.

---

## 2. Diagnóstico inicial (TODO 0)

Corrí `pytest` en el proyecto sin cambios → `8 failed, 4 passed, 3 skipped`
(ver `evidencias/pytest_inicial.txt`). Luego reproduje cada síntoma a mano:

**Síntoma 1 — saldo y días incorrectos.**
Evidencia: GraphiQL, Banco del 1 al 7 de noviembre → `openingBalance: 1000.00`,
solo 4 puntos (faltan 3, 5, 6 y 7) y el día 3 trae un ingreso de `9999.00`.
Hipótesis: la serie no considera movimientos previos, no filtra inactivos y
arma los días a partir de los movimientos en lugar del calendario.

**Síntoma 2 — acceso a otra empresa.**
Evidencia: con `admin-empresa-a` pedí `account-b-private` y respondió con su
serie (cierre `7500.00`); `account-a-closed` también respondía.
Hipótesis: `get_account_for_session` no compara `company_id` ni `is_active`.

**Síntoma 3 — llave repetida crea dos movimientos.**
Evidencia: enviar dos veces `exam-key-001` dio `tx-100` y `tx-101`.
Hipótesis: el almacén no consulta la llave antes de insertar.

**Síntoma 4 — respuesta lenta pisa a la reciente.**
Evidencia: en el navegador, 1–7 nov con 1.2 s y luego 4–7 nov sin retraso: la
gráfica muestra 4–7 y regresa a 1–7 (`evidencias/todo4_bug_antes.png`).
Hipótesis: `loadSeries` pinta todas las respuestas sin saber cuál es la última.

**Orden elegido:** seguridad primero (síntoma 2), porque la serie usa la misma
función para obtener la cuenta; después la serie (más puntos en la rúbrica),
luego idempotencia, luego el dashboard y al final pruebas y README.
Las cuatro hipótesis resultaron correctas.

---

## 3. Correcciones

### TODO 1 · Aislamiento entre empresas — `app/services.py`

| | |
|---|---|
| **Causa** | Solo se rechazaban cuentas inexistentes. |
| **Solución** | Tres validaciones explícitas (no existe / es de otra empresa / está inactiva) que lanzan el mismo error desde `_cuenta_no_disponible()`: `ValidationError("Cuenta no disponible")`. La empresa se toma de la sesión. La función la usan la consulta y la mutación, así que ambas quedan protegidas. |
| **Descartada** | Filtrar la cuenta en el resolver GraphQL: habría que repetir la regla en cada resolver y es fácil olvidarla en uno nuevo. La regla vive en la capa de servicios. |
| **Evidencia** | 3 pruebas visibles de cuentas + mi `test_valid_token_without_permissions_gets_permission_error_not_account_data` (Empresa B no ve Banco de A). |

### TODO 2 · Serie financiera — `app/services.py`

| | |
|---|---|
| **Causa** | Saldo inicial = solo saldo base; inactivos incluidos; días vacíos omitidos. |
| **Solución** | 1) se filtra una lista `active` con `is_active`; 2) `openingBalance = saldo base + Σ importes con signo (helper _signed) de los activos con fecha < fromDate`; 3) se crea un diccionario con **todos** los días de `fromDate` a `toDate` en `0.00`; 4) cada activo dentro del período se suma a su día (los de fuera se ignoran); 5) se acumula el saldo día por día. Todo en `Decimal`. |
| **Descartada** | Usar `float` o restar al final el net del período al saldo actual: con `float` aparecen errores de redondeo y el segundo cálculo dependería de que no haya movimientos futuros. |
| **Evidencia** | 4 pruebas visibles de serie, mi prueba de saldo negativo y un script que revisó 500 períodos aleatorios contra un cálculo independiente. |

### TODO 3 · Idempotencia — `app/store.py`

| | |
|---|---|
| **Causa** | `create_transaction` ignoraba la llave. |
| **Solución** | Índice `self._idempotency: {(empresa, llave): id}` que se reinicia en `reset()`. Dentro del mismo `with self._lock`: se busca la llave; si existe se compara la "huella" `(cuenta, fecha, tipo, importe Decimal)`. Igual → se devuelve la misma transacción. Distinta → `ValidationError("La llave de idempotencia ya fue utilizada con otros datos")`. No existe → se inserta y se registra en el índice. |
| **Alcance** | **Única por empresa.** La empresa se obtiene de la cuenta, que ya fue validada contra la sesión. Así dos empresas pueden generar la misma llave sin bloquearse y una empresa no puede saber si otra ya usó una llave. |
| **Descartada** | Recorrer toda la lista de transacciones buscando la llave (O(n) en cada envío) y comparar el importe como texto (`"25.0"` ≠ `"25.00"`). |
| **Evidencia** | 2 pruebas visibles + `test_retries_with_normalized_type_reuse_id_and_key_on_other_account_is_rejected`; captura `evidencias/todo3_doble_envio_mismo_id.png`. |

### TODO 4 · Respuestas fuera de orden — `dashboard/app.js`

**Estrategia: número de secuencia.** Variable global `latestSeriesRequest`.
Cada llamada a `loadSeries()` toma `requestId = ++latestSeriesRequest`. Cuando
llega la respuesta, solo se pinta si `requestId` sigue siendo el último; si no,
se descarta y se registra en consola `Respuesta #N descartada (obsoleta)`.
El `catch` también revisa la secuencia: un error de una petición vieja no
muestra mensaje ni ejecuta `clearDashboard()`.

**¿Qué pasa con la petición anterior?** No se cancela: el servidor la termina
y el navegador la recibe, pero su resultado se ignora. Es inofensivo porque es
una consulta de solo lectura.

**Alternativa descartada:** `AbortController`. Cancela la conexión, pero obliga
a distinguir `AbortError` de los errores reales y a pasar el `signal` por la
función `graphql()`. El número de secuencia es más simple, no toca la función
compartida y también protege si en el futuro hay otra fuente de respuestas.

**Comprobación (manual en navegador):** con los pasos del examen la etiqueta se
queda en `2026-11-04 — 2026-11-07` y el saldo inicial en `$1,400.00`; en la
consola aparece `Respuesta #2 descartada (obsoleta).`
(`evidencias/todo4_periodo_reciente.png`). `delayMs` se conservó.

### TODO 5 · Pruebas propias — `tests/test_student.py`

1. **Financiera** — `test_large_expense_turns_bank_negative_and_last_balance_equals_opening_plus_nets`:
   crea un egreso de 2,000.00 el 5 de noviembre y comprueba que Banco pasa a
   `-550.00`, que el 3 de noviembre queda en cero (su único movimiento está
   inactivo) y que `opening + Σ net == closing == último balance` usando `Decimal`.
2. **Seguridad** — `test_valid_token_without_permissions_gets_permission_error_not_account_data`:
   `sin-lectura-empresa-a` recibe `Permiso insuficiente` (no `No autorizado`)
   en `accounts` y en la serie, sin datos; y `admin-empresa-b` no puede ver la
   cuenta Banco de la Empresa A.
3. **Idempotencia** — `test_retries_with_normalized_type_reuse_id_and_key_on_other_account_is_rejected`:
   tres reintentos (uno con `expense` en minúsculas) devuelven un solo id; la
   misma llave con otra cuenta de la misma empresa se rechaza con "otros datos"
   y no agrega filas.

---

## 4. Resultados

```text
pytest  →  15 passed, 1 warning
```

(detalle en `evidencias/pytest_final.txt`)

- **Banco, 1 al 7 de noviembre de 2026:** saldo inicial **$1,200.00**, saldo
  final **$1,450.00**.
- **Día sin movimientos:** el 5 de noviembre no tiene movimientos; aparece con
  ingresos 0.00, egresos 0.00, net 0.00 y conserva el saldo del día anterior
  (1,450.00). Lo mismo el 3 de noviembre: el ingreso de 9,999.00 está inactivo.
- **Llave repetida (`exam-key-001`):** primer envío `tx-100`, segundo envío
  `tx-100` (antes de corregir: `tx-100` y `tx-101`). Con importe distinto:
  `La llave de idempotencia ya fue utilizada con otros datos`. En el
  dashboard, el doble envío mostró `firstId: tx-101`, `secondId: tx-101`,
  `sameId: true`.

---

## 5. Decisión arquitectónica

**Pregunta:** avisar al navegador cuando una cuenta entre en números rojos,
con el cálculo en segundo plano. ¿Polling, SSE, WebSocket, cola, pub/sub o
combinación?

**Respuesta: combinación.** Cola para el trabajo en segundo plano,
publicación/suscripción para repartir el resultado entre instancias del
servidor, y **WebSocket** como transporte al navegador.

### Flujo

```text
createTransaction ──► BD (movimiento + evento en outbox, misma transacción)
                         │
                         ▼
                   Cola "saldos" ──► Worker recalcula saldo
                                            │ (pasa de >=0 a <0)
                                            ▼
                          Tópico pub/sub "cuenta.numeros-rojos"
                                            │
                       ┌────────────────────┴───────────────┐
                 Instancia API 1                     Instancia API 2
                       │ WebSocket (solo sesiones de esa empresa)
                       ▼
                   Navegador
```

### Comunicación interna vs. transporte al navegador

- **Interna (backend ↔ backend):** la cola reparte el trabajo de cálculo entre
  workers y guarda los mensajes si nadie los atiende; el pub/sub permite que
  todas las instancias del API se enteren del evento, porque el navegador puede
  estar conectado a cualquiera de ellas.
- **Transporte al navegador:** WebSocket mantiene un canal abierto para empujar
  la alerta. Lo elijo porque el dashboard podría, en el futuro, confirmar
  ("visto") las alertas por el mismo canal. Si solo se necesitara un sentido,
  SSE sería suficiente y más simple. Polling solo lo usaría como respaldo.
- La autorización se valida al abrir el WebSocket con la sesión, y solo se
  envían eventos de la `companyId` de esa sesión (misma regla del TODO 1).

### Si el consumidor está desconectado

- **Worker caído:** la cola es durable; el mensaje se confirma (ack) solo
  después de procesarlo, así que se reintenta cuando el worker vuelve.
- **Navegador cerrado:** la alerta se guarda en una tabla `notificaciones`
  con estado "pendiente". Al reconectar, el navegador pide las pendientes desde
  la última que vio y después sigue escuchando en vivo.

### Evento duplicado

La entrega es "al menos una vez", así que cada evento lleva un `eventId`
(UUID). El worker y el servicio de notificaciones guardan los `eventId` ya
procesados con una restricción única y, si llega repetido, lo ignoran.
Igual que la llave de idempotencia del TODO 3: misma llave → mismo efecto,
una sola vez. Además solo se notifica la **transición** a negativo, no cada
recálculo con saldo negativo.

---

## 6. Uso responsable de IA

- **Tareas con IA:** usé un asistente de IA (Claude Code) para analizar el
  código base, proponer las correcciones, redactar borradores de las pruebas y
  de este README y automatizar la prueba del navegador.
- **Qué revisé o ajusté:** que el `catch` del dashboard no limpiara el
  resultado nuevo cuando falla una petición vieja; que la idempotencia
  comparara el importe como `Decimal` y el tipo ya normalizado (`expense` →
  `EXPENSE`); y que la llave se validara por empresa, tomando la empresa de la
  cuenta ya validada y no de un dato del cliente.
- **Cómo verifiqué las invariantes:** `pytest` antes (8 fallidas) y después
  (15 correctas) sin modificar `tests/test_visible.py`; un script con 500
  períodos aleatorios comparado contra un cálculo independiente; mutaciones
  repetidas con curl; y la reproducción del TODO 4 en el navegador antes y
  después.

## Evidencias (`evidencias/`)

| Archivo | Qué muestra |
| ------- | ----------- |
| `pytest_inicial.txt` | Estado inicial: 8 fallidas, 4 correctas, 3 omitidas |
| `pytest_final.txt` | Estado final: 15 correctas |
| `todo4_bug_antes.png` | Proyecto original: la respuesta lenta regresa a 1–7 nov |
| `todo4_periodo_reciente.png` | Corregido: se mantiene 4–7 nov |
| `todo3_doble_envio_mismo_id.png` | Doble envío con el mismo identificador |
