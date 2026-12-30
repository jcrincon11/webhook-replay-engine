from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql://replay:replay@127.0.0.1:5440/replay"
    # Dirección con la que el worker llega al receptor simulado.
    self_url: str = "http://127.0.0.1:8010"
    run_worker: bool = True
    static_dir: str = "static"
    cors_origins: str = ""
    frame_ancestors: str = "'self' https://mip01.netlify.app http://localhost:5173"

    worker_concurrency: int = 40
    # Un destino lento ocupa como mucho estos cupos; el resto queda para los demás.
    max_in_flight_per_endpoint: int = 2
    max_attempts: int = 5
    backoff_base: float = 1.0
    backoff_cap: float = 30.0
    delivery_timeout: float = 2.0
    lease_seconds: float = 30.0
    default_rate: float = 10.0

    max_body_bytes: int = 32 * 1024
    max_events_per_workspace: int = 500
    max_actions_per_workspace: int = 500
    max_attempts_per_event: int = 50
    max_workspaces: int = 200
    workspaces_per_ip_hour: int = 20
    # Proxies delante de la app. Con 0 se ignora X-Forwarded-For, que cualquiera puede falsificar.
    trusted_proxies: int = 0
    # Cabecera con la IP del visitante, si la plataforma la reescribe siempre (Railway: x-real-ip).
    client_ip_header: str = ""
    workspace_ttl_hours: int = 24
    # Permite apuntar a cualquier URL. Solo para operadores de confianza (riesgo de SSRF).
    allow_custom_targets: bool = False
