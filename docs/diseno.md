# Webhook Replay Engine: diseño y plan

**Para qué:** pieza de portafolio que un evaluador puede romper en vivo, con decisiones defendibles en entrevista.

## Decisiones

| Tema | Elección | Alternativa descartada y por qué |
|---|---|---|
| Cola | PostgreSQL con `FOR UPDATE SKIP LOCKED` | Redis/RabbitMQ: otra pieza que operar, y evento y mensaje dejarían de guardarse en la misma transacción |
| Firma | Formato Standard Webhooks: HMAC-SHA256 de `id.timestamp.cuerpo` | Firmar solo el cuerpo: se podría cambiar el id y saltar la deduplicación |
| Estado DLQ | Columnas en `events` | Tabla `dlq_items`: dos fuentes de verdad para el mismo estado |
| Demo | Un espacio aislado por visitante, caduca a las 24 h | Datos compartidos: un Reset borraría lo de otra persona |
| Destinos | Receptor simulado incluido, llamado por HTTP real | URLs libres: abriría SSRF. Solo con `ALLOW_CUSTOM_TARGETS=true` |
| Edición | Cada cambio crea una revisión; el original no se toca | Sobrescribir: se pierde la auditoría |
| Despliegue | Un contenedor siempre encendido (API + worker + UI) | Plan gratuito que se duerme: los reintentos se detienen |

## Garantías

- `202` solo después de guardar el evento. Si el worker cae, el evento sigue en la cola.
- Entrega **al menos una vez**. Si el worker muere tras entregar y antes de anotarlo, se repite. El receptor debe deduplicar por `webhook-id`, que no cambia en los replays.
- Un arriendo (`lease_token`, `locked_until`) impide que un worker atrasado pise el resultado de otro.
- Unicidad de `(source_id, external_event_id)` en la base, no en el código: resiste peticiones simultáneas.

## Estados

`queued → delivering → delivered`
`delivering → queued` (error transitorio, con espera) `→ dlq` (permanente o intentos agotados)
`dlq → queued` (replay) · `dlq → discarded` (con motivo) · `duplicate` (final)

Transitorio: 408, 425, 429, 5xx, timeout, conexión. Permanente: el resto de 3xx y 4xx.

## Plan (pruebas primero en cada bloque)

1. Reglas puras: firma, enmascarado, clasificación, espera.
2. Ingesta y worker sobre PostgreSQL real.
3. Replay, revisiones, descarte, pausa, auditoría y aislamiento entre visitantes.
4. Simulador, panel React, Docker Compose.
5. Revisión de seguridad y base de datos; prueba completa en navegador.

## Cambios tras la revisión

Dos revisiones (seguridad y base de datos) antes de cerrar. Cada hallazgo corregido tiene su prueba, salvo los índices, la consulta de sondeo y la migración.

- Un destino lento podía ocupar todos los workers y frenar a los demás visitantes: máximo 2 entregas simultáneas por destino.
- Con ingesta constante, el bloqueo del destino chocaba con las inserciones y la cola no avanzaba: `FOR NO KEY UPDATE`.
- El cuerpo se leía entero antes de comprobar el token: ahora se corta mientras llega.
- Topes por visitante: 500 eventos, 500 acciones, 32 KB por payload y 50 intentos por evento.
- `X-Forwarded-For` solo se cree según `TRUSTED_PROXIES`.
