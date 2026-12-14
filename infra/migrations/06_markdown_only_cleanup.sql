-- =====================================================================
-- Zhiyuan v3.2 Markdown-Only Upload & Redundancy Cleanup (idempotent)
--
-- Uploads are now strictly limited to Markdown (.md / .markdown).
-- Drop the redundant source_format column from rag_ingest_jobs.
-- =====================================================================

BEGIN;

ALTER TABLE rag_ingest_jobs DROP COLUMN IF EXISTS source_format;

COMMIT;
