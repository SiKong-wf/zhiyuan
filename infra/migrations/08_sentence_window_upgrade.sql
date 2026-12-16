-- =====================================================================
-- Zhiyuan v3.3 Sentence Window Retrieval Upgrade & Parent Table Removal
--
-- Replaces static parent-chunk expansion (which suffered from 2000-char
-- truncation) with dynamic neighbor window expansion on
-- course_knowledge_chunk (lesson_id, chunk_index).
-- =====================================================================

BEGIN;

-- 1. Drop legacy parent_id column and index on course_knowledge_chunk
DROP INDEX IF EXISTS idx_chunk_parent;
ALTER TABLE course_knowledge_chunk DROP COLUMN IF EXISTS parent_id;

-- 2. Replace single-column idx_chunk_lesson with composite (lesson_id, chunk_index)
--    for fast O(log N) Sentence Window neighbor lookups
DROP INDEX IF EXISTS idx_chunk_lesson;
CREATE INDEX IF NOT EXISTS idx_chunk_lesson_idx
    ON course_knowledge_chunk (lesson_id, chunk_index);

-- 3. Drop obsolete course_knowledge_parent table
DROP TABLE IF EXISTS course_knowledge_parent;

-- 4. Drop obsolete parent_count column from rag_ingest_jobs
ALTER TABLE rag_ingest_jobs DROP COLUMN IF EXISTS parent_count;

COMMIT;
