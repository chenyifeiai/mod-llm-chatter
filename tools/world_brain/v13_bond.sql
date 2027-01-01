-- V1.3 Batch 2: Auditable, idempotent social bond audit log for Soulcore BotLife.
-- Rollback:
--   1. (Optional) Reverse applied deltas on bot_social_bond by aggregating
--      soulcore_bot_bond_events per (bot_guid, other_guid).
--   2. DROP TABLE IF EXISTS `soulcore_bot_bond_events`;
-- Notes:
--   - Lives in `acore_characters` alongside `bot_social_bond` and `soulcore_bot_memory_events`.
--   - Does NOT alter `bot_social_bond` or any existing production table.
--   - Composite unique index key length under utf8mb4 is 520 bytes (< 767-byte limit).

CREATE TABLE IF NOT EXISTS `soulcore_bot_bond_events` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `bot_guid` int unsigned NOT NULL,
  `other_guid` int unsigned NOT NULL,
  `event_type` varchar(32) NOT NULL,
  `source_kind` varchar(32) NOT NULL DEFAULT '',
  `source_id` varchar(64) NOT NULL DEFAULT '',
  `delta_affinity` smallint NOT NULL DEFAULT 0,
  `delta_encounters` tinyint unsigned NOT NULL DEFAULT 0,
  `delta_times_grouped` tinyint unsigned NOT NULL DEFAULT 0,
  `delta_dungeons_together` tinyint unsigned NOT NULL DEFAULT 0,
  `delta_grudge_events` tinyint unsigned NOT NULL DEFAULT 0,
  `delta_favours_owed` smallint NOT NULL DEFAULT 0,
  `grudge_label` varchar(24) NOT NULL DEFAULT '',
  `reason` varchar(160) NOT NULL DEFAULT '',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_bond_source` (`bot_guid`, `other_guid`, `event_type`, `source_kind`, `source_id`),
  KEY `idx_bond_bot_other_created` (`bot_guid`, `other_guid`, `created_at`),
  KEY `idx_bond_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
