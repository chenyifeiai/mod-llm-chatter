-- V1.3 Batch 1: Structured long-term memory events for Soulcore BotLife.
-- Rollback: DROP TABLE IF EXISTS `soulcore_bot_memory_events`;
-- Notes:
--   - Lives in `acore_characters` alongside `bot_social_bond` and `soulcore_bot_commitments`.
--   - Does not modify `bot_social_bond` or any existing V1.2 table.
--   - Composite unique index total key length under utf8mb4 is 520 bytes (< 767-byte limit).

CREATE TABLE IF NOT EXISTS `soulcore_bot_memory_events` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `bot_guid` int unsigned NOT NULL,
  `other_guid` int unsigned NOT NULL DEFAULT 0,
  `event_type` varchar(32) NOT NULL,
  `summary` varchar(255) NOT NULL,
  `importance` tinyint unsigned NOT NULL DEFAULT 2,
  `source_kind` varchar(32) NOT NULL DEFAULT '',
  `source_id` varchar(64) NOT NULL DEFAULT '',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `last_used_at` timestamp NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_memory_source` (`bot_guid`, `other_guid`, `event_type`, `source_kind`, `source_id`),
  KEY `idx_bot_other_created` (`bot_guid`, `other_guid`, `created_at`),
  KEY `idx_bot_created` (`bot_guid`, `created_at`),
  KEY `idx_bot_other_imp_created` (`bot_guid`, `other_guid`, `importance`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
