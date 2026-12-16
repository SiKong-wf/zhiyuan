#!/bin/sh
set -eu

# Idempotent PostgreSQL migration runner for Zhiyuan.
# Safe for both fresh empty databases and upgrading existing pre-tracking databases.
# Never blindly replays already-applied migrations on an existing DB.

PGHOST="${PGHOST:-zhiyuan-postgres}"
PGPORT="${PGPORT:-5432}"
PGDATABASE="${PGDATABASE:-zhiyuan_rag}"
PGUSER="${PGUSER:-zhiyuan}"
export PGPASSWORD="${PGPASSWORD:-zhiyuan_password}"
SCHEMA_DIR="${SCHEMA_DIR:-/schema}"

psql_cmd() {
    psql -v ON_ERROR_STOP=1 -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" "$@"
}

echo "[migrate] Connecting to ${PGUSER}@${PGHOST}:${PGPORT}/${PGDATABASE}..."

psql_cmd -c "
CREATE TABLE IF NOT EXISTS zhiyuan_schema_history (
    version    INT PRIMARY KEY,
    file_name  VARCHAR(128) NOT NULL DEFAULT '',
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
ALTER TABLE zhiyuan_schema_history
    ADD COLUMN IF NOT EXISTS file_name VARCHAR(128) NOT NULL DEFAULT '';
"

HAS_COURSES="$(psql_cmd -tAc "SELECT CASE WHEN to_regclass('public.courses') IS NOT NULL THEN 1 ELSE 0 END;")"
HISTORY_COUNT="$(psql_cmd -tAc "SELECT COUNT(*) FROM zhiyuan_schema_history;")"

if [ "$HAS_COURSES" = "0" ]; then
    echo "[migrate] Fresh empty database detected. Applying init.sql (v1)..."
    psql_cmd -f "${SCHEMA_DIR}/init.sql"
    psql_cmd -c "INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (1, 'init.sql') ON CONFLICT (version) DO NOTHING;"
elif [ "$HISTORY_COUNT" = "0" ]; then
    echo "[migrate] Existing database without history detected. Baselining applied versions..."
    psql_cmd <<'SQL'
DO $$
BEGIN
    IF to_regclass('public.courses') IS NOT NULL THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (1, 'init.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF to_regclass('public.user_study_notes') IS NOT NULL THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (2, '02_v2_upgrade.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='rag_ingest_jobs' AND column_name='parent_job_id') THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (3, '03_book_import.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF to_regclass('public.outbox_events') IS NOT NULL THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (4, '04_enterprise_upgrade.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF to_regclass('public.courses') IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='courses' AND column_name='cover_theme') THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (5, '05_schema_slimdown.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF to_regclass('public.outbox_events') IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='outbox_events' AND column_name='aggregate_type') THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (6, '06_drop_outbox_aggregate.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF to_regclass('public.rag_ingest_jobs') IS NOT NULL
       AND NOT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='rag_ingest_jobs' AND column_name='source_format') THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (7, '07_markdown_only_cleanup.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF to_regclass('public.course_knowledge_parent') IS NULL
       AND EXISTS (SELECT 1 FROM pg_indexes WHERE tablename='course_knowledge_chunk' AND indexname='idx_chunk_lesson_idx') THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (8, '08_sentence_window_upgrade.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='users' AND column_name='password_hash') THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (9, '09_auth_password_and_roles.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF to_regclass('public.progress_receipts') IS NOT NULL THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (10, '10_delivery_and_progress.sql') ON CONFLICT DO NOTHING;
    END IF;
    IF EXISTS (SELECT 1 FROM information_schema.columns WHERE table_name='user_lesson_progress' AND column_name='latest_read_percent') THEN
        INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (11, '11_review_hardening.sql') ON CONFLICT DO NOTHING;
    END IF;
END $$;
SQL
fi

for sql_file in $(ls "${SCHEMA_DIR}"/migrations/[0-9][0-9]_*.sql 2>/dev/null | sort); do
    base="$(basename "$sql_file")"
    ver="$(echo "$base" | sed -E 's/^0*([0-9]+)_.*$/\1/')"
    applied="$(psql_cmd -tAc "SELECT COUNT(*) FROM zhiyuan_schema_history WHERE version = ${ver};")"
    if [ "$applied" = "0" ]; then
        echo "[migrate] Applying migration v${ver}: ${base}..."
        psql_cmd -f "$sql_file"
        psql_cmd -c "INSERT INTO zhiyuan_schema_history(version, file_name) VALUES (${ver}, '${base}') ON CONFLICT (version) DO UPDATE SET file_name = EXCLUDED.file_name;"
    else
        echo "[migrate] Skipping v${ver} (${base}): already applied."
    fi
done

echo "[migrate] Schema is up to date."
psql_cmd -c "SELECT version, file_name, applied_at FROM zhiyuan_schema_history ORDER BY version;"
