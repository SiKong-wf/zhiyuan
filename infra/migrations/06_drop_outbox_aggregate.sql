-- =====================================================================
-- Zhiyuan v3.2 Migration: Drop unused aggregate_type / aggregate_id
-- columns from outbox_events (entity IDs already live in payload JSONB)
-- =====================================================================

ALTER TABLE outbox_events DROP COLUMN IF EXISTS aggregate_type;
ALTER TABLE outbox_events DROP COLUMN IF EXISTS aggregate_id;
