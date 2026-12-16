BEGIN;
CREATE TABLE IF NOT EXISTS progress_receipts (
    token UUID PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
GRANT INSERT, SELECT ON progress_receipts TO zhiyuan_biz_rw;
GRANT INSERT ON outbox_events TO zhiyuan_ai_rw;
ALTER TABLE user_lesson_progress ALTER COLUMN active_heading TYPE varchar(180);
CREATE TABLE IF NOT EXISTS zhiyuan_schema_history(version int PRIMARY KEY, applied_at timestamptz DEFAULT now());
INSERT INTO zhiyuan_schema_history(version) VALUES (10) ON CONFLICT DO NOTHING;
COMMIT;
