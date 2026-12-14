-- =====================================================================
-- Zhiyuan v3.0 Enterprise Database Architecture Upgrade Migration
-- Idempotent & backward-compatible with v1/v2/v2.1 live databases
--
-- Highlights:
--   1. Core Enterprise Tables: users, orders, outbox_events, mq_consumed_log, audit_logs
--   2. Physical Split of Private Knowledge: hash-partitioned user_private_chunk (4 shards)
--   3. Monthly Range Partitioning for rag_query_logs + operational indexes
--   4. JSONB Upgrade for tutor_messages & rag_eval_runs + GIN trace index
--   5. Optimistic Locking (version) & Soft Delete (deleted_at) on core business tables
--   6. Least-Privilege Database Roles (zhiyuan_biz_rw vs zhiyuan_ai_rw)
-- =====================================================================

-- ---------------------------------------------------------------------
-- 1. Core Enterprise Base Tables
-- ---------------------------------------------------------------------

-- 1.1 Unified Users table
CREATE TABLE IF NOT EXISTS users (
    id                BIGSERIAL PRIMARY KEY,
    username          VARCHAR(64)  NOT NULL UNIQUE,
    display_name      VARCHAR(64)  NOT NULL,
    role              VARCHAR(24)  NOT NULL DEFAULT 'LEARNER',   -- LEARNER | INSTRUCTOR | ADMIN
    vip_level         INT          NOT NULL DEFAULT 0,
    daily_token_limit BIGINT       NOT NULL DEFAULT 60000,
    status            VARCHAR(16)  NOT NULL DEFAULT 'ACTIVE',    -- ACTIVE | SUSPENDED
    version           INT          NOT NULL DEFAULT 0,
    deleted_at        TIMESTAMPTZ,
    created_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at        TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

INSERT INTO users (id, username, display_name, role, vip_level, daily_token_limit) VALUES
(1001, 'xiaoming', '已购学员·小明', 'LEARNER', 1, 60000),
(1002, 'guest',    '未购试读·访客', 'LEARNER', 0, 20000),
(1003, 'xiaohong', '全课 VIP·小红', 'ADMIN',   2, 120000)
ON CONFLICT (id) DO NOTHING;

SELECT setval('users_id_seq', (SELECT COALESCE(MAX(id), 1003) FROM users));

-- 1.2 Decoupled Orders table (payment ledger separated from entitlement)
CREATE TABLE IF NOT EXISTS orders (
    id           BIGSERIAL PRIMARY KEY,
    order_no     VARCHAR(64)  NOT NULL UNIQUE,
    user_id      BIGINT       NOT NULL REFERENCES users(id),
    course_id    BIGINT       NOT NULL REFERENCES courses(id),
    amount_cents INT          NOT NULL DEFAULT 0,
    pay_channel  VARCHAR(24)  NOT NULL DEFAULT 'ALIPAY',         -- ALIPAY | WECHAT | DEMO
    status       VARCHAR(24)  NOT NULL DEFAULT 'PENDING',        -- PENDING | PAID | REFUNDED | CLOSED
    paid_at      TIMESTAMPTZ,
    refunded_at  TIMESTAMPTZ,
    version      INT          NOT NULL DEFAULT 0,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_orders_user_created ON orders (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_orders_status_created ON orders (status, created_at DESC);

-- 1.3 Transactional Outbox table (guarantees DB + RabbitMQ eventual consistency)
CREATE TABLE IF NOT EXISTS outbox_events (
    id             BIGSERIAL PRIMARY KEY,
    event_id       VARCHAR(64)  NOT NULL UNIQUE,
    exchange_name  VARCHAR(128) NOT NULL,
    routing_key    VARCHAR(128) NOT NULL,
    aggregate_type VARCHAR(64)  NOT NULL,                        -- LESSON | STUDY_NOTE | COURSE
    aggregate_id   BIGINT       NOT NULL,
    payload        JSONB        NOT NULL,
    status         VARCHAR(24)  NOT NULL DEFAULT 'PENDING',      -- PENDING | SENT | FAILED
    retry_count    INT          NOT NULL DEFAULT 0,
    next_retry_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    last_error     TEXT         NOT NULL DEFAULT '',
    created_at     TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    sent_at        TIMESTAMPTZ
);

CREATE INDEX IF NOT EXISTS idx_outbox_pending_retry
    ON outbox_events (next_retry_at ASC)
    WHERE status = 'PENDING';
CREATE INDEX IF NOT EXISTS idx_outbox_created ON outbox_events (created_at DESC);

-- 1.4 Consumer-side strict idempotency log
CREATE TABLE IF NOT EXISTS mq_consumed_log (
    msg_id      VARCHAR(64) PRIMARY KEY,
    event_type  VARCHAR(64) NOT NULL,
    consumed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_mq_consumed_at ON mq_consumed_log (consumed_at DESC);

-- 1.5 Security & Operations Audit Log
CREATE TABLE IF NOT EXISTS audit_logs (
    id            BIGSERIAL PRIMARY KEY,
    actor_user_id BIGINT,
    action        VARCHAR(64) NOT NULL,                          -- LESSON_UPDATED | PURCHASE_TOGGLED | UNAUTHORIZED_BLOCKED
    target_type   VARCHAR(64) NOT NULL,
    target_id     BIGINT,
    detail        JSONB       NOT NULL DEFAULT '{}'::jsonb,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_actor ON audit_logs (actor_user_id, created_at DESC);

-- ---------------------------------------------------------------------
-- 2. Enterprise Hardening Columns on Existing Business Tables
-- ---------------------------------------------------------------------

ALTER TABLE courses ADD COLUMN IF NOT EXISTS version INT NOT NULL DEFAULT 0;
ALTER TABLE courses ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;

ALTER TABLE lessons ADD COLUMN IF NOT EXISTS version INT NOT NULL DEFAULT 0;
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;

ALTER TABLE user_study_notes ADD COLUMN IF NOT EXISTS version INT NOT NULL DEFAULT 0;
ALTER TABLE user_study_notes ADD COLUMN IF NOT EXISTS deleted_at TIMESTAMPTZ;

ALTER TABLE user_course_purchases ADD COLUMN IF NOT EXISTS expires_at TIMESTAMPTZ;

-- ---------------------------------------------------------------------
-- 3. Physical Split of Private Knowledge Table (Hash-Partitioned by owner_user_id)
-- ---------------------------------------------------------------------

CREATE TABLE IF NOT EXISTS user_private_chunk (
    id            BIGSERIAL,
    owner_user_id BIGINT       NOT NULL,
    note_id       BIGINT       NOT NULL,
    course_id     BIGINT       NOT NULL,
    chapter_id    INT          NOT NULL,
    lesson_id     BIGINT       NOT NULL,
    source_type   VARCHAR(24)  NOT NULL DEFAULT 'NOTE',          -- NOTE | WRONG_QUESTION
    section_title VARCHAR(256) NOT NULL,
    anchor_id     VARCHAR(128) NOT NULL DEFAULT '',
    content       TEXT         NOT NULL,
    content_hash  VARCHAR(64)  NOT NULL,
    embedding     VECTOR(512)  NOT NULL,
    tsv           TSVECTOR     NOT NULL,
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (owner_user_id, id)
) PARTITION BY HASH (owner_user_id);

CREATE TABLE IF NOT EXISTS user_private_chunk_p0 PARTITION OF user_private_chunk FOR VALUES WITH (MODULUS 4, REMAINDER 0);
CREATE TABLE IF NOT EXISTS user_private_chunk_p1 PARTITION OF user_private_chunk FOR VALUES WITH (MODULUS 4, REMAINDER 1);
CREATE TABLE IF NOT EXISTS user_private_chunk_p2 PARTITION OF user_private_chunk FOR VALUES WITH (MODULUS 4, REMAINDER 2);
CREATE TABLE IF NOT EXISTS user_private_chunk_p3 PARTITION OF user_private_chunk FOR VALUES WITH (MODULUS 4, REMAINDER 3);

CREATE INDEX IF NOT EXISTS idx_priv_chunk_owner_lesson ON user_private_chunk (owner_user_id, lesson_id);
CREATE INDEX IF NOT EXISTS idx_priv_chunk_note ON user_private_chunk (note_id);
CREATE INDEX IF NOT EXISTS idx_priv_chunk_tsv_gin ON user_private_chunk USING GIN (tsv);

-- HNSW per hash partition for isolated multi-tenant vector graph
CREATE INDEX IF NOT EXISTS idx_priv_chunk_p0_hnsw ON user_private_chunk_p0 USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX IF NOT EXISTS idx_priv_chunk_p1_hnsw ON user_private_chunk_p1 USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX IF NOT EXISTS idx_priv_chunk_p2_hnsw ON user_private_chunk_p2 USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);
CREATE INDEX IF NOT EXISTS idx_priv_chunk_p3_hnsw ON user_private_chunk_p3 USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64);

-- Migrate any existing private note chunks out of public course_knowledge_chunk
INSERT INTO user_private_chunk
    (owner_user_id, note_id, course_id, chapter_id, lesson_id, source_type,
     section_title, anchor_id, content, content_hash, embedding, tsv, updated_at)
SELECT
    k.owner_user_id, COALESCE(k.note_id, 0), k.course_id, k.chapter_id, k.lesson_id,
    k.source_type, k.section_title, k.anchor_id, k.content, k.content_hash,
    k.embedding, k.tsv, k.updated_at
FROM course_knowledge_chunk k
WHERE k.owner_user_id IS NOT NULL
  AND NOT EXISTS (
      SELECT 1 FROM user_private_chunk p
      WHERE p.owner_user_id = k.owner_user_id AND p.note_id = COALESCE(k.note_id, 0)
  );

DELETE FROM course_knowledge_chunk WHERE owner_user_id IS NOT NULL;

-- Tune public course_knowledge_chunk HNSW index (recreate only if old default index exists)
DROP INDEX IF EXISTS idx_chunk_embedding_hnsw;
CREATE INDEX IF NOT EXISTS idx_chunk_embedding_hnsw
    ON course_knowledge_chunk USING hnsw (embedding vector_cosine_ops)
    WITH (m = 16, ef_construction = 128);

-- ---------------------------------------------------------------------
-- 4. Monthly Range Partitioning for rag_query_logs + Operational Indexes
-- ---------------------------------------------------------------------

DO $$
DECLARE
    is_part BOOLEAN;
BEGIN
    SELECT EXISTS (
        SELECT 1 FROM pg_partitioned_table pt
        JOIN pg_class c ON c.oid = pt.partrelid
        WHERE c.relname = 'rag_query_logs'
    ) INTO is_part;

    IF NOT is_part THEN
        ALTER TABLE rag_query_logs RENAME TO rag_query_logs_legacy;

        CREATE TABLE rag_query_logs (
            id                BIGSERIAL,
            trace_id          VARCHAR(64) NOT NULL,
            user_id           BIGINT      NOT NULL,
            query             TEXT        NOT NULL,
            rewritten_query   TEXT        NOT NULL DEFAULT '',
            intent            VARCHAR(32) NOT NULL DEFAULT 'CONCEPT_QA',
            current_lesson_id BIGINT,
            hit_lesson_ids    TEXT        NOT NULL DEFAULT '',
            retrieval_ms      INT         NOT NULL DEFAULT 0,
            ttft_ms           INT         NOT NULL DEFAULT 0,
            prompt_tokens     INT         NOT NULL DEFAULT 0,
            completion_tokens INT         NOT NULL DEFAULT 0,
            is_refused        BOOLEAN     NOT NULL DEFAULT FALSE,
            created_at        TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY (created_at, id)
        ) PARTITION BY RANGE (created_at);

        CREATE TABLE rag_query_logs_2026_11 PARTITION OF rag_query_logs
            FOR VALUES FROM ('2026-11-01 00:00:00+00') TO ('2026-12-01 00:00:00+00');
        CREATE TABLE rag_query_logs_2026_12 PARTITION OF rag_query_logs
            FOR VALUES FROM ('2026-12-01 00:00:00+00') TO ('2027-01-01 00:00:00+00');
        CREATE TABLE rag_query_logs_2027_01 PARTITION OF rag_query_logs
            FOR VALUES FROM ('2027-01-01 00:00:00+00') TO ('2027-02-01 00:00:00+00');
        CREATE TABLE rag_query_logs_2027_02 PARTITION OF rag_query_logs
            FOR VALUES FROM ('2027-02-01 00:00:00+00') TO ('2027-03-01 00:00:00+00');
        CREATE TABLE rag_query_logs_2027_03 PARTITION OF rag_query_logs
            FOR VALUES FROM ('2027-03-01 00:00:00+00') TO ('2027-04-01 00:00:00+00');
        CREATE TABLE rag_query_logs_default PARTITION OF rag_query_logs DEFAULT;

        INSERT INTO rag_query_logs
            (id, trace_id, user_id, query, rewritten_query, intent, current_lesson_id,
             hit_lesson_ids, retrieval_ms, ttft_ms, prompt_tokens, completion_tokens,
             is_refused, created_at)
        SELECT
            id, trace_id, user_id, query,
            COALESCE(rewritten_query, ''), COALESCE(intent, 'CONCEPT_QA'),
            current_lesson_id, hit_lesson_ids, retrieval_ms, ttft_ms,
            prompt_tokens, completion_tokens, is_refused, created_at
        FROM rag_query_logs_legacy;

        PERFORM setval(
            pg_get_serial_sequence('rag_query_logs', 'id'),
            (SELECT COALESCE(MAX(id), 1) FROM rag_query_logs)
        );

        DROP TABLE rag_query_logs_legacy;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_query_logs_created ON rag_query_logs (created_at DESC);
CREATE INDEX IF NOT EXISTS idx_query_logs_trace ON rag_query_logs (trace_id);
CREATE INDEX IF NOT EXISTS idx_query_logs_user_created ON rag_query_logs (user_id, created_at DESC);

-- ---------------------------------------------------------------------
-- 5. JSONB Upgrade for Semi-Structured Snapshot Columns
-- ---------------------------------------------------------------------

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'tutor_messages' AND column_name = 'sources_json' AND data_type = 'text'
    ) THEN
        ALTER TABLE tutor_messages ALTER COLUMN sources_json DROP DEFAULT;
        ALTER TABLE tutor_messages ALTER COLUMN sources_json TYPE JSONB USING COALESCE(NULLIF(sources_json, ''), '[]')::jsonb;
        ALTER TABLE tutor_messages ALTER COLUMN sources_json SET DEFAULT '[]'::jsonb;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'tutor_messages' AND column_name = 'trace_json' AND data_type = 'text'
    ) THEN
        ALTER TABLE tutor_messages ALTER COLUMN trace_json DROP DEFAULT;
        ALTER TABLE tutor_messages ALTER COLUMN trace_json TYPE JSONB USING COALESCE(NULLIF(trace_json, ''), '{}')::jsonb;
        ALTER TABLE tutor_messages ALTER COLUMN trace_json SET DEFAULT '{}'::jsonb;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'rag_eval_runs' AND column_name = 'summary_json' AND data_type = 'text'
    ) THEN
        ALTER TABLE rag_eval_runs ALTER COLUMN summary_json TYPE JSONB USING summary_json::jsonb;
    END IF;

    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'rag_eval_runs' AND column_name = 'details_json' AND data_type = 'text'
    ) THEN
        ALTER TABLE rag_eval_runs ALTER COLUMN details_json TYPE JSONB USING details_json::jsonb;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_msg_trace_gin ON tutor_messages USING GIN (trace_json jsonb_path_ops);

-- ---------------------------------------------------------------------
-- 6. Least-Privilege Service Roles (RBAC Isolation between Java & Python)
-- ---------------------------------------------------------------------

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zhiyuan_biz_rw') THEN
        CREATE ROLE zhiyuan_biz_rw LOGIN PASSWORD 'zhiyuan_biz_pass';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zhiyuan_ai_rw') THEN
        CREATE ROLE zhiyuan_ai_rw LOGIN PASSWORD 'zhiyuan_ai_pass';
    END IF;
END $$;

GRANT USAGE ON SCHEMA public TO zhiyuan_biz_rw, zhiyuan_ai_rw;

-- Java Business Service: Read/Write business & outbox tables; Read-Only on eval/logs
GRANT SELECT, INSERT, UPDATE, DELETE ON
    users, courses, lessons, orders, user_course_purchases,
    user_lesson_progress, user_study_notes, rag_ingest_jobs,
    outbox_events, audit_logs
TO zhiyuan_biz_rw;
GRANT SELECT, UPDATE ON course_knowledge_chunk TO zhiyuan_biz_rw;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO zhiyuan_biz_rw;

-- Python AI Service: Read-Only on core business tables; Read/Write on RAG, private chunks, conversations, logs, eval
GRANT SELECT ON users, courses, orders, user_course_purchases, user_lesson_progress TO zhiyuan_ai_rw;
GRANT SELECT, INSERT, UPDATE, DELETE ON
    lessons, user_study_notes, course_knowledge_parent, course_knowledge_chunk,
    user_private_chunk, rag_ingest_jobs, tutor_conversations, tutor_messages,
    rag_query_logs, rag_eval_runs, mq_consumed_log, audit_logs
TO zhiyuan_ai_rw;
GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO zhiyuan_ai_rw;
