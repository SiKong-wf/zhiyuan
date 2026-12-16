-- =====================================================================
-- Zhiyuan v3.4 Real Authentication (BCrypt + JWT) & Least-Privilege Sync
--
-- 1. Adds users.password_hash column for BCrypt password verification
-- 2. Repairs UTF-8 display names for seeded demo accounts
-- 3. Ensures least-privilege DB roles (zhiyuan_biz_rw / zhiyuan_ai_rw)
--    have exact grants matching the slimmed v3.3+ schema
-- =====================================================================

BEGIN;

-- 1. Password hash column for BCrypt authentication
ALTER TABLE users
    ADD COLUMN IF NOT EXISTS password_hash VARCHAR(128) NOT NULL DEFAULT '';

-- 2. Normalize seeded account display names (UTF-8 safe)
UPDATE users SET display_name = '已购学员·小明' WHERE username = 'xiaoming';
UPDATE users SET display_name = '未购试读·访客' WHERE username = 'guest';
UPDATE users SET display_name = '全课 VIP·小红' WHERE username = 'xiaohong';
UPDATE users SET display_name = '系统管理员'    WHERE username = 'admin';

-- 3. Ensure least-privilege grants stay aligned after v3.3 table changes
DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zhiyuan_biz_rw') THEN
        GRANT USAGE ON SCHEMA public TO zhiyuan_biz_rw;
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            users, courses, lessons, orders, user_course_purchases,
            user_lesson_progress, user_study_notes, rag_ingest_jobs,
            outbox_events, audit_logs
        TO zhiyuan_biz_rw;
        GRANT SELECT, UPDATE ON course_knowledge_chunk TO zhiyuan_biz_rw;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO zhiyuan_biz_rw;
    END IF;

    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'zhiyuan_ai_rw') THEN
        GRANT USAGE ON SCHEMA public TO zhiyuan_ai_rw;
        GRANT SELECT ON users, courses, orders, user_course_purchases, user_lesson_progress TO zhiyuan_ai_rw;
        GRANT SELECT, INSERT, UPDATE, DELETE ON
            lessons, user_study_notes, course_knowledge_chunk,
            user_private_chunk, rag_ingest_jobs, tutor_conversations,
            tutor_messages, rag_query_logs, rag_eval_runs,
            mq_consumed_log, audit_logs
        TO zhiyuan_ai_rw;
        GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO zhiyuan_ai_rw;
    END IF;
END $$;

COMMIT;
