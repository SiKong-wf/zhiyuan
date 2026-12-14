-- =====================================================================
-- Zhiyuan v2.1 Upgrade Migration:
-- Whole-Book Import (BOOK_IMPORT parent job + LESSON_SYNC fan-out child jobs)
-- =====================================================================

-- 1. Extend rag_ingest_jobs to support parent/child job hierarchy & progress tracking
ALTER TABLE rag_ingest_jobs ALTER COLUMN lesson_id DROP NOT NULL;
ALTER TABLE rag_ingest_jobs ADD COLUMN IF NOT EXISTS job_type VARCHAR(24) NOT NULL DEFAULT 'LESSON_SYNC';
ALTER TABLE rag_ingest_jobs ADD COLUMN IF NOT EXISTS parent_job_id BIGINT;
ALTER TABLE rag_ingest_jobs ADD COLUMN IF NOT EXISTS total_lessons INT NOT NULL DEFAULT 0;
ALTER TABLE rag_ingest_jobs ADD COLUMN IF NOT EXISTS processed_lessons INT NOT NULL DEFAULT 0;

CREATE INDEX IF NOT EXISTS idx_ingest_jobs_parent ON rag_ingest_jobs (parent_job_id);

-- 2. Enforce idempotent (course_id, chapter_id, lesson_order) uniqueness on lessons
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'uq_lessons_course_chapter_order'
    ) THEN
        ALTER TABLE lessons
            ADD CONSTRAINT uq_lessons_course_chapter_order
            UNIQUE (course_id, chapter_id, lesson_order);
    END IF;
END $$;
