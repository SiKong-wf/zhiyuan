-- =====================================================================
-- Zhiyuan v3.5 Review Hardening Migration (idempotent)
--
-- 1. user_lesson_progress: separate latest_read_percent (event-time ordered)
--    from historical max read_percent; grant DELETE on progress_receipts
-- 2. course_knowledge_chunk / user_private_chunk / lessons:
--    track embedding_model, chunk_version, and index_version for safe
--    version-scoped window expansion & rebuild detection
-- 3. rag_query_logs: track usage_reconcile_status & generation_status
-- 4. outbox_events: index for lease-based PUBLISHING + PENDING relay
-- 5. Record version 11 in zhiyuan_schema_history
-- =====================================================================

BEGIN;

-- 1. Separate latest reading position from historical highest progress
ALTER TABLE user_lesson_progress
    ADD COLUMN IF NOT EXISTS latest_read_percent INT NOT NULL DEFAULT 0;

UPDATE user_lesson_progress
SET latest_read_percent = read_percent
WHERE latest_read_percent = 0 AND read_percent > 0;

ALTER TABLE user_lesson_progress
    ALTER COLUMN active_heading TYPE VARCHAR(180);

-- 2. Embedding / chunk / index version tracking (prevents cross-model vector mixing)
ALTER TABLE course_knowledge_chunk
    ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(120) NOT NULL DEFAULT 'BAAI/bge-small-zh-v1.5',
    ADD COLUMN IF NOT EXISTS chunk_version   VARCHAR(32)  NOT NULL DEFAULT 'v2',
    ADD COLUMN IF NOT EXISTS index_version   VARCHAR(160) NOT NULL DEFAULT 'BAAI/bge-small-zh-v1.5:v2';

CREATE INDEX IF NOT EXISTS idx_chunk_lesson_ver_idx
    ON course_knowledge_chunk (lesson_id, index_version, chunk_index);

ALTER TABLE user_private_chunk
    ADD COLUMN IF NOT EXISTS embedding_model VARCHAR(120) NOT NULL DEFAULT 'BAAI/bge-small-zh-v1.5',
    ADD COLUMN IF NOT EXISTS chunk_version   VARCHAR(32)  NOT NULL DEFAULT 'v2',
    ADD COLUMN IF NOT EXISTS index_version   VARCHAR(160) NOT NULL DEFAULT 'BAAI/bge-small-zh-v1.5:v2';

ALTER TABLE lessons
    ADD COLUMN IF NOT EXISTS index_version VARCHAR(160) NOT NULL DEFAULT '';

-- 3. Observability columns for reconciliation and explicit stream failure states
ALTER TABLE rag_query_logs
    ADD COLUMN IF NOT EXISTS usage_reconcile_status VARCHAR(32) NOT NULL DEFAULT 'SETTLED',
    ADD COLUMN IF NOT EXISTS generation_status      VARCHAR(24) NOT NULL DEFAULT 'COMPLETED';

-- 4. Outbox lease index (supports PENDING & expired PUBLISHING lease recovery)
CREATE INDEX IF NOT EXISTS idx_outbox_pending_or_publishing
    ON outbox_events (next_retry_at ASC)
    WHERE status IN ('PENDING', 'PUBLISHING');

-- 5. Ensure progress_receipts & least-privilege grants are complete
CREATE TABLE IF NOT EXISTS progress_receipts (
    token UUID PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zhiyuan_biz_rw') THEN
        GRANT SELECT, INSERT, DELETE ON progress_receipts TO zhiyuan_biz_rw;
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zhiyuan_ai_rw') THEN
        GRANT INSERT, SELECT ON outbox_events TO zhiyuan_ai_rw;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO zhiyuan_ai_rw;
    END IF;
END $$;

-- 6. Schema history tracking
CREATE TABLE IF NOT EXISTS zhiyuan_schema_history (
    version    INT PRIMARY KEY,
    file_name  VARCHAR(128) NOT NULL DEFAULT '',
    applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

ALTER TABLE zhiyuan_schema_history
    ADD COLUMN IF NOT EXISTS file_name VARCHAR(128) NOT NULL DEFAULT '';

INSERT INTO zhiyuan_schema_history (version, file_name)
VALUES (11, '11_review_hardening.sql')
ON CONFLICT (version) DO UPDATE SET file_name = EXCLUDED.file_name;

COMMIT;
