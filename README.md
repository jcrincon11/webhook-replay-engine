# Webhook Replay Engine

**Demo en vivo:** <https://webhook-replay-engine.up.railway.app/>

Recibe webhooks, verifica su firma, frena duplicados, reintenta los fallos y guarda en una Dead Letter Queue lo que no se pudo entregar. Desde la consola se inspecciona, corrige y reinyecta cada evento, con auditoría.

```
proveedor ──POST firmado──▶ /ingest/{source_id} ──202──▶ PostgreSQL (cola)
                              │ firma falsa: 401             │ SKIP LOCKED + arriendo
                              │ repetido: 200, sin entregar  ▼
                                                          worker ──▶ destino
                              replay (original o editado)    │ 5xx, 429, timeout: espera y reintenta
                                      ▲                      │ 4xx o intentos agotados
                                      └──────── DLQ ◀────────┘
```

## Correrlo

```bash
docker compose up --build
```

Abre <http://localhost:8010>. La API está documentada en <http://localhost:8010/docs>.

**La prueba que importa:** tumba el worker y comprueba que nada se pierde.

```bash
docker compose kill worker    # envía tráfico desde la consola: se sigue aceptando
docker compose start worker   # todo lo pendiente se entrega
```

## Desarrollo

```bash
docker compose up -d db
cd api && uv run uvicorn app.main:create_app --factory --port 8010 --reload
cd web && npm install && npm run dev
```

Pruebas: `api/run_tests.sh` (necesita el contenedor indicado en el archivo) y `npm test` en `web`.

## Decisiones para defender

- **202 después de guardar.** Si algo cae, el evento ya está en disco.
- **Al menos una vez, no exactamente una.** Si el worker muere tras entregar y antes de anotarlo, repite. El receptor debe deduplicar por `webhook-id`, que no cambia en los replays.
- **PostgreSQL como cola.** Evento y trabajo se guardan en la misma transacción y hay una pieza menos que operar. El límite llega con miles de eventos por segundo; ahí conviene un broker.
- **La firma cubre el id.** Si solo cubriera el cuerpo, bastaría cambiar el id para saltar la deduplicación.
- **La base decide los duplicados** con un índice único, no con una consulta previa que dos peticiones simultáneas burlarían.
- **Editar no sobrescribe.** Cada corrección es una versión con motivo.

Más detalle en [docs/diseno.md](docs/diseno.md).

## Límites conocidos

- Los payloads se guardan tal cual, porque el replay los necesita. Solo se enmascaran las cabeceras sensibles.
- Los secretos HMAC están en claro en la base: firmar exige el valor original. En producción irían cifrados con un KMS.
- La "simulación" comprueba pausa y conexión TCP. No envía el evento, porque el destino podría procesarlo.
- El límite de creación de demos por IP vive en memoria: se reinicia con el proceso.

## Publicarlo

Un solo contenedor (`Dockerfile`) sirve API, worker y consola. Necesita PostgreSQL y un servidor que no se duerma.

| Variable | Valor |
|---|---|
| `DATABASE_URL` | la de tu PostgreSQL |
| `SELF_URL` | `http://127.0.0.1:<puerto>` |
| `FRAME_ANCESTORS` | `'self' https://mip01.netlify.app` para abrirlo dentro del portafolio |
| `TRUSTED_PROXIES` | número de proxies delante de la app, normalmente `1`. Con `0`, todos los visitantes comparten el límite por IP |
| `CLIENT_IP_HEADER` | alternativa a la anterior si la plataforma reescribe una cabecera propia. En Railway, `x-real-ip` |
| `ALLOW_CUSTOM_TARGETS` | déjalo en `false` en público (riesgo de SSRF) |

Para servir la consola aparte, compílala con `VITE_API_URL` y define `CORS_ORIGINS` en la API.
