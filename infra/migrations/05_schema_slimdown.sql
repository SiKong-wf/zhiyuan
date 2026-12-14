-- =====================================================================
-- Zhiyuan v3.1 Schema Slim-down Migration (idempotent)
--
-- 1. users.role      : only USER | ADMIN (CHECK constraint) + seed an admin account
-- 2. version         : drop optimistic-lock column on users/orders/courses/lessons/user_study_notes
--                      (concurrency is handled by business means: order status CAS,
--                       unique indexes, Redis Lua atomic scripts)
-- 3. deleted_at      : keep on users/courses/lessons, drop on user_study_notes (hard delete)
-- 4. orders.pay_channel / courses.cover_theme : dropped
-- 5. lessons         : drop redundant idx_lessons_course_order
--                      (uq_lessons_course_chapter_order is the identical unique B-Tree)
-- 6. anchor_id       : dropped on parent / chunk / user_private_chunk
--                      (front-end derives the DOM anchor from section_title)
-- 7. course_knowledge_chunk : drop legacy columns owner_user_id / note_id / source_type
--                      and their indexes (private notes live in user_private_chunk since v3.0)
-- =====================================================================

BEGIN;

-- ---------------------------------------------------------------------
-- 1. users.role -> USER | ADMIN
-- ---------------------------------------------------------------------
ALTER TABLE users DROP CONSTRAINT IF EXISTS chk_users_role;

UPDATE users SET role = 'USER' WHERE role NOT IN ('USER', 'ADMIN');
-- demo user xiaohong (VIP learner) was seeded as ADMIN by 04; she is a normal user
UPDATE users SET role = 'USER' WHERE username = 'xiaohong' AND role = 'ADMIN';

ALTER TABLE users ALTER COLUMN role SET DEFAULT 'USER';
ALTER TABLE users ADD CONSTRAINT chk_users_role CHECK (role IN ('USER', 'ADMIN'));

INSERT INTO users (id, username, display_name, role, vip_level, daily_token_limit) VALUES
(1004, 'admin', '系统管理员', 'ADMIN', 2, 120000)
ON CONFLICT DO NOTHING;

SELECT setval('users_id_seq', (SELECT COALESCE(MAX(id), 1004) FROM users));

-- ---------------------------------------------------------------------
-- 2. Drop optimistic-lock version columns
-- ---------------------------------------------------------------------
ALTER TABLE users            DROP COLUMN IF EXISTS version;
ALTER TABLE orders           DROP COLUMN IF EXISTS version;
ALTER TABLE courses          DROP COLUMN IF EXISTS version;
ALTER TABLE lessons          DROP COLUMN IF EXISTS version;
ALTER TABLE user_study_notes DROP COLUMN IF EXISTS version;

-- ---------------------------------------------------------------------
-- 3. Soft delete only on core tables
-- ---------------------------------------------------------------------
ALTER TABLE user_study_notes DROP COLUMN IF EXISTS deleted_at;

-- ---------------------------------------------------------------------
-- 4. Unused / presentation-only columns
-- ---------------------------------------------------------------------
ALTER TABLE orders  DROP COLUMN IF EXISTS pay_channel;
ALTER TABLE courses DROP COLUMN IF EXISTS cover_theme;

-- ---------------------------------------------------------------------
-- 5. Redundant index on lessons
-- ---------------------------------------------------------------------
DROP INDEX IF EXISTS idx_lessons_course_order;

-- ---------------------------------------------------------------------
-- 6. anchor_id (presentation concern, derived from section_title)
-- ---------------------------------------------------------------------
ALTER TABLE course_knowledge_parent DROP COLUMN IF EXISTS anchor_id;
ALTER TABLE course_knowledge_chunk  DROP COLUMN IF EXISTS anchor_id;
ALTER TABLE user_private_chunk      DROP COLUMN IF EXISTS anchor_id;

-- ---------------------------------------------------------------------
-- 7. Legacy columns of course_knowledge_chunk (public course chunks only)
-- ---------------------------------------------------------------------
DROP INDEX IF EXISTS idx_chunk_owner;
DROP INDEX IF EXISTS idx_chunk_note;

-- Safety net: private rows must already live in user_private_chunk (04 migrated them)
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'course_knowledge_chunk' AND column_name = 'owner_user_id'
    ) THEN
        DELETE FROM course_knowledge_chunk WHERE owner_user_id IS NOT NULL;
    END IF;
END $$;

ALTER TABLE course_knowledge_chunk DROP COLUMN IF EXISTS owner_user_id;
ALTER TABLE course_knowledge_chunk DROP COLUMN IF EXISTS note_id;
ALTER TABLE course_knowledge_chunk DROP COLUMN IF EXISTS source_type;

COMMIT;
