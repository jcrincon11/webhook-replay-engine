#!/usr/bin/env bash
# Corre la suite en cuatro procesos, cada uno con su propia base.
# Base de pruebas: docker run -d --name wre-test-db -e POSTGRES_PASSWORD=test -p 127.0.0.1:5441:5432 postgres:17-alpine
cd "$(dirname "$0")" || exit 1
pids=()
for f in ingest worker control abuse; do
  docker exec wre-test-db psql -qU postgres -c "CREATE DATABASE wre_$f" 2>/dev/null
  extra=""; [ "$f" = ingest ] && extra="tests/test_core.py"
  TEST_DATABASE_URL="postgresql://postgres:test@127.0.0.1:5441/wre_$f" uv run pytest -q "tests/test_$f.py" $extra & pids+=($!)
done
rc=0; for p in "${pids[@]}"; do wait "$p" || rc=1; done; exit $rc
