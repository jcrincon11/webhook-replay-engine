CREATE TABLE IF NOT EXISTS workspaces (
  id          uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  token_hash  bytea NOT NULL UNIQUE,
  created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS workspaces_created ON workspaces (created_at);

CREATE TABLE IF NOT EXISTS sources (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id  uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
  position      int NOT NULL,
  name          text NOT NULL,
  event_type    text NOT NULL,
  secret        text NOT NULL,
  UNIQUE (workspace_id, position)
);

CREATE TABLE IF NOT EXISTS endpoints (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id     uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
  source_id        uuid NOT NULL UNIQUE REFERENCES sources ON DELETE CASCADE,
  name             text NOT NULL,
  url              text NOT NULL,
  behavior         text NOT NULL DEFAULT 'healthy' CHECK (behavior IN ('healthy','down','slow','rate_limited')),
  paused           boolean NOT NULL DEFAULT false,
  rate_per_second  double precision NOT NULL CHECK (rate_per_second > 0),
  next_slot_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS endpoints_workspace ON endpoints (workspace_id);
CREATE INDEX IF NOT EXISTS endpoints_slot ON endpoints (next_slot_at) WHERE NOT paused;

CREATE TABLE IF NOT EXISTS replay_jobs (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  workspace_id   uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
  filter_query   jsonb NOT NULL,
  triggered_by   text NOT NULL DEFAULT 'demo-visitor',
  dry_run        boolean NOT NULL DEFAULT false,
  total_matched  int NOT NULL,
  succeeded      int NOT NULL DEFAULT 0,
  failed         int NOT NULL DEFAULT 0,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS replay_jobs_workspace ON replay_jobs (workspace_id, created_at DESC);

CREATE TABLE IF NOT EXISTS events (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  seq                bigint GENERATED ALWAYS AS IDENTITY,
  workspace_id       uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
  source_id          uuid NOT NULL REFERENCES sources ON DELETE CASCADE,
  endpoint_id        uuid NOT NULL REFERENCES endpoints ON DELETE CASCADE,
  external_event_id  text NOT NULL,
  headers            jsonb NOT NULL,
  body               text NOT NULL,          -- original recibido; nunca se modifica
  payload_hash       text NOT NULL,
  status             text NOT NULL CHECK (status IN ('queued','delivering','delivered','dlq','duplicate','discarded')),
  duplicate_of       uuid REFERENCES events ON DELETE CASCADE,
  payload_mismatch   boolean NOT NULL DEFAULT false,
  revision_no        int NOT NULL DEFAULT 0,
  attempt_count      int NOT NULL DEFAULT 0, -- total histórico
  cycle_attempts     int NOT NULL DEFAULT 0, -- desde la última vez que entró a la cola
  due_at             timestamptz NOT NULL DEFAULT now(), -- próximo intento, o fin del arriendo si está en 'delivering'
  lease_token        uuid,
  replay_job_id      uuid REFERENCES replay_jobs ON DELETE SET NULL,
  error_class        text CHECK (error_class IN ('transient','permanent')),
  error_type         text,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS events_idempotency ON events (source_id, external_event_id) WHERE duplicate_of IS NULL;
CREATE INDEX IF NOT EXISTS events_due ON events (endpoint_id, due_at) WHERE status IN ('queued','delivering');
CREATE INDEX IF NOT EXISTS events_source ON events (source_id);
CREATE INDEX IF NOT EXISTS events_endpoint ON events (endpoint_id);
CREATE INDEX IF NOT EXISTS events_list ON events (workspace_id, seq DESC);
CREATE INDEX IF NOT EXISTS events_status ON events (workspace_id, status, seq DESC);
CREATE INDEX IF NOT EXISTS events_duplicate_of ON events (duplicate_of) WHERE duplicate_of IS NOT NULL;
CREATE INDEX IF NOT EXISTS events_job ON events (replay_job_id) WHERE replay_job_id IS NOT NULL;

CREATE TABLE IF NOT EXISTS event_revisions (
  event_id     uuid NOT NULL REFERENCES events ON DELETE CASCADE,
  revision_no  int NOT NULL,
  body         text NOT NULL,
  reason       text NOT NULL,
  created_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (event_id, revision_no)
);

CREATE TABLE IF NOT EXISTS delivery_attempts (
  id                bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  workspace_id      uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
  event_id          uuid NOT NULL REFERENCES events ON DELETE CASCADE,
  attempt_no        int NOT NULL,
  revision_no       int NOT NULL,
  replay_job_id     uuid,
  target_url        text NOT NULL,
  http_status       int,
  latency_ms        double precision NOT NULL,
  outcome           text NOT NULL,
  error_type        text,
  request_headers   jsonb NOT NULL,
  response_excerpt  text NOT NULL,
  attempted_at      timestamptz NOT NULL DEFAULT now(),
  UNIQUE (event_id, attempt_no)
);
CREATE INDEX IF NOT EXISTS attempts_workspace ON delivery_attempts (workspace_id);

-- Peticiones no autenticadas o mal formadas: se anota el motivo, nunca el contenido.
CREATE TABLE IF NOT EXISTS ingest_rejections (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  workspace_id  uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
  source_id     uuid NOT NULL REFERENCES sources ON DELETE CASCADE,
  reason        text NOT NULL,
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS rejections_workspace ON ingest_rejections (workspace_id, id DESC);
CREATE INDEX IF NOT EXISTS rejections_source ON ingest_rejections (source_id);

-- Sin llave foránea al evento: la auditoría conserva el id aunque el evento desaparezca.
CREATE TABLE IF NOT EXISTS audit_log (
  id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  workspace_id  uuid NOT NULL REFERENCES workspaces ON DELETE CASCADE,
  actor         text NOT NULL DEFAULT 'demo-visitor',
  action        text NOT NULL,
  event_id      uuid,
  detail        jsonb NOT NULL DEFAULT '{}',
  created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS audit_workspace ON audit_log (workspace_id, id DESC);

CREATE OR REPLACE FUNCTION notify_change() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_notify('changes', NEW.workspace_id::text);
  RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER events_changed AFTER INSERT OR UPDATE ON events FOR EACH ROW EXECUTE FUNCTION notify_change();
CREATE OR REPLACE TRIGGER rejections_changed AFTER INSERT ON ingest_rejections FOR EACH ROW EXECUTE FUNCTION notify_change();
CREATE OR REPLACE TRIGGER audit_changed AFTER INSERT ON audit_log FOR EACH ROW EXECUTE FUNCTION notify_change();
