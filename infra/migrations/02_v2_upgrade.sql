-- =====================================================================
-- Zhiyuan v2.0 Upgrade Migration:
-- 1. Parent-Child Chunking & Dual-Layer Private Knowledge Isolation
-- 2. Async Document Ingest Job State Machine
-- 3. User Study Notes & Wrong-Question Book
-- 4. Multi-turn Conversations & RAG Trace Persistence
-- 5. RAG Offline Evaluation Runs
-- =====================================================================

-- 1. Parent sections table for Parent-Child RAG
CREATE TABLE IF NOT EXISTS course_knowledge_parent (
    id            BIGSERIAL PRIMARY KEY,
    course_id     BIGINT       NOT NULL,
    chapter_id    INT          NOT NULL,
    lesson_id     BIGINT       NOT NULL,
    is_free       BOOLEAN      NOT NULL DEFAULT FALSE,
    section_title VARCHAR(256) NOT NULL,
    anchor_id     VARCHAR(128) NOT NULL DEFAULT '',
    content       TEXT         NOT NULL,
    content_hash  VARCHAR(64)  NOT NULL,
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_parent_lesson ON course_knowledge_parent (lesson_id);

-- Upgrade child chunk table with parent_id, owner_user_id (private isolation), source_type, note_id
ALTER TABLE course_knowledge_chunk ADD COLUMN IF NOT EXISTS parent_id BIGINT;
ALTER TABLE course_knowledge_chunk ADD COLUMN IF NOT EXISTS owner_user_id BIGINT;
ALTER TABLE course_knowledge_chunk ADD COLUMN IF NOT EXISTS source_type VARCHAR(24) NOT NULL DEFAULT 'COURSE';
ALTER TABLE course_knowledge_chunk ADD COLUMN IF NOT EXISTS note_id BIGINT;

CREATE INDEX IF NOT EXISTS idx_chunk_owner ON course_knowledge_chunk (owner_user_id);
CREATE INDEX IF NOT EXISTS idx_chunk_parent ON course_knowledge_chunk (parent_id);
CREATE INDEX IF NOT EXISTS idx_chunk_note ON course_knowledge_chunk (note_id);

-- 2. Ingest Job State Machine table
CREATE TABLE IF NOT EXISTS rag_ingest_jobs (
    id            BIGSERIAL PRIMARY KEY,
    course_id     BIGINT       NOT NULL,
    lesson_id     BIGINT       NOT NULL,
    file_name     VARCHAR(256) NOT NULL DEFAULT '',
    source_format VARCHAR(24)  NOT NULL DEFAULT 'MARKDOWN',
    status        VARCHAR(24)  NOT NULL DEFAULT 'PENDING',
    parent_count  INT          NOT NULL DEFAULT 0,
    child_count   INT          NOT NULL DEFAULT 0,
    elapsed_ms    INT          NOT NULL DEFAULT 0,
    error_message TEXT         NOT NULL DEFAULT '',
    created_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ingest_jobs_created ON rag_ingest_jobs (created_at DESC);

-- 3. Personal Notes & Wrong-Question Book (Private Isolation)
CREATE TABLE IF NOT EXISTS user_study_notes (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT       NOT NULL,
    course_id   BIGINT       NOT NULL,
    lesson_id   BIGINT       NOT NULL,
    note_type   VARCHAR(24)  NOT NULL DEFAULT 'NOTE',
    title       VARCHAR(180) NOT NULL,
    content     TEXT         NOT NULL,
    synced      BOOLEAN      NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_notes_user_lesson ON user_study_notes (user_id, lesson_id);

-- 4. Multi-turn Conversations & Messages
CREATE TABLE IF NOT EXISTS tutor_conversations (
    id          BIGSERIAL PRIMARY KEY,
    user_id     BIGINT       NOT NULL,
    course_id   BIGINT,
    lesson_id   BIGINT,
    title       VARCHAR(160) NOT NULL DEFAULT '新对话',
    created_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    updated_at  TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_conv_user ON tutor_conversations (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS tutor_messages (
    id              BIGSERIAL PRIMARY KEY,
    conversation_id BIGINT      NOT NULL REFERENCES tutor_conversations(id) ON DELETE CASCADE,
    role            VARCHAR(16) NOT NULL,
    content         TEXT        NOT NULL,
    rewritten_query TEXT        NOT NULL DEFAULT '',
    selected_text   TEXT        NOT NULL DEFAULT '',
    sources_json    TEXT        NOT NULL DEFAULT '[]',
    trace_json      TEXT        NOT NULL DEFAULT '{}',
    is_refused      BOOLEAN     NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_msg_conv ON tutor_messages (conversation_id, id ASC);

-- 5. RAG Offline Evaluation Runs
CREATE TABLE IF NOT EXISTS rag_eval_runs (
    id           BIGSERIAL PRIMARY KEY,
    run_name     VARCHAR(128) NOT NULL,
    embedder     VARCHAR(64)  NOT NULL,
    case_count   INT          NOT NULL,
    summary_json TEXT         NOT NULL,
    details_json TEXT         NOT NULL,
    created_at   TIMESTAMPTZ  NOT NULL DEFAULT NOW()
);

-- 6. Extend query telemetry
ALTER TABLE rag_query_logs ADD COLUMN IF NOT EXISTS rewritten_query TEXT NOT NULL DEFAULT '';
ALTER TABLE rag_query_logs ADD COLUMN IF NOT EXISTS intent VARCHAR(32) NOT NULL DEFAULT 'CONCEPT_QA';

-- Pre-seed 1 sample private wrong-question note for demo user 1001 so user can see private isolation immediately
INSERT INTO user_study_notes (id, user_id, course_id, lesson_id, note_type, title, content, synced) VALUES
(1, 1001, 1, 104, 'WRONG_QUESTION', '易错点：Redisson 显式传入 leaseTime 后看门狗不续期',
'【错题复盘】我之前误以为只要用 Redisson 的 tryLock 就会自动续期。实际上只有不传 leaseTime（或 leaseTime=-1）时 Watchdog 才会每隔 10 秒自动续期；一旦显式指定了 leaseTime=10s，到期会硬释放锁，业务超时会导致并发安全问题。', FALSE)
ON CONFLICT (id) DO NOTHING;

SELECT setval('user_study_notes_id_seq', (SELECT COALESCE(MAX(id), 1) FROM user_study_notes));
