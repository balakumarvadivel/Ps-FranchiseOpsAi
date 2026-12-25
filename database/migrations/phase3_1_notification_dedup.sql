-- Phase 3.1 Safe Additive Migration: Atomic Notification Deduplication
-- Preserves all existing notification rows (never deletes data).
-- Older duplicates sharing (user_id, dedup_key) have their dedup_key
-- suffixed with ':dup:<id>' so traceability is retained before adding
-- UNIQUE (user_id, dedup_key).
--
-- Rollback:
--   ALTER TABLE notifications DROP CONSTRAINT IF EXISTS uq_notifications_user_dedup_key;

BEGIN;

WITH ranked AS (
    SELECT
        id,
        dedup_key,
        ROW_NUMBER() OVER (
            PARTITION BY user_id, dedup_key
            ORDER BY created_at DESC, id DESC
        ) AS rn
    FROM notifications
    WHERE dedup_key IS NOT NULL
)
UPDATE notifications n
SET dedup_key = LEFT(n.dedup_key, 140) || ':dup:' || n.id::text
FROM ranked r
WHERE n.id = r.id
  AND r.rn > 1;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1
        FROM pg_constraint
        WHERE conname = 'uq_notifications_user_dedup_key'
          AND conrelid = 'notifications'::regclass
    ) THEN
        ALTER TABLE notifications
            ADD CONSTRAINT uq_notifications_user_dedup_key
            UNIQUE (user_id, dedup_key);
    END IF;
END $$;

COMMIT;
