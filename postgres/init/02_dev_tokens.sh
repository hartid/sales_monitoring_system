#!/bin/bash
# DEV-токены для эмулятора: имя берётся из TOKEN_TEMPLATE, количество - из SHOPS_COUNT (оба из .env).
# В БД хранится только sha256. Выполняется один раз при первой инициализации тома PostgreSQL.
set -euo pipefail
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v tpl="$TOKEN_TEMPLATE" -v n="$SHOPS_COUNT" <<'SQL'
INSERT INTO api_tokens (token_hash, shop_id, scopes)
SELECT encode(sha256(convert_to(replace(:'tpl', '{shop_id}', s::text), 'UTF8')), 'hex'),
       s, ARRAY['ingest:master', 'ingest:orders']
FROM generate_series(1, :n) AS s
ON CONFLICT (token_hash) DO NOTHING;
SQL
