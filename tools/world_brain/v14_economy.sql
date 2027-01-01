-- V1.4 Economy & Skill Service DDL for Soulcore BotLife.
-- Rollback:
--   DROP TABLE IF EXISTS `soulcore_bot_service_holds`;
--   DROP TABLE IF EXISTS `soulcore_bot_economy_events`;
-- Notes:
--   - Lives in `acore_characters` alongside `soulcore_bot_commitments`,
--     `soulcore_bot_memory_events`, and `soulcore_bot_bond_events`.
--   - Adds standalone tables only; does NOT alter or drop any existing business table.
--   - Composite unique index total key length under utf8mb4 is <= 512 bytes (< 767-byte limit).
--   - `soulcore_bot_service_holds` enforces at most one active short-lived hold per bot via
--     UNIQUE KEY on nullable `active_bot_guid` (cleared to NULL on release/fail/expire), so
--     restarts or failures never leave permanent locks.

CREATE TABLE IF NOT EXISTS `soulcore_bot_economy_events` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `event_type` varchar(32) NOT NULL,
  `bot_guid` int unsigned NOT NULL,
  `player_guid` int unsigned NOT NULL,
  `source_kind` varchar(32) NOT NULL DEFAULT '',
  `source_id` varchar(64) NOT NULL DEFAULT '',
  `item_entry` int unsigned NOT NULL DEFAULT 0,
  `item_name` varchar(128) NOT NULL DEFAULT '',
  `item_count` int unsigned NOT NULL DEFAULT 0,
  `unit_price_copper` int unsigned NOT NULL DEFAULT 0,
  `total_price_copper` bigint unsigned NOT NULL DEFAULT 0,
  `service_key` varchar(32) NOT NULL DEFAULT '',
  `skill_id` int unsigned NOT NULL DEFAULT 0,
  `summary` varchar(255) NOT NULL DEFAULT '',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_economy_source` (`event_type`, `source_kind`, `source_id`),
  KEY `idx_econ_bot_created` (`bot_guid`, `created_at`),
  KEY `idx_econ_player_created` (`player_guid`, `created_at`),
  KEY `idx_econ_type_created` (`event_type`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `soulcore_bot_service_holds` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `bot_guid` int unsigned NOT NULL,
  `active_bot_guid` int unsigned DEFAULT NULL,
  `player_guid` int unsigned NOT NULL,
  `service_key` varchar(32) NOT NULL,
  `status` enum('active','released','expired','failed') NOT NULL DEFAULT 'active',
  `outbox_id` int unsigned NOT NULL DEFAULT 0,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `expires_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `released_at` timestamp NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_service_hold_active_bot` (`active_bot_guid`),
  KEY `idx_shold_bot_status_exp` (`bot_guid`, `status`, `expires_at`),
  KEY `idx_shold_player_status` (`player_guid`, `status`, `expires_at`),
  KEY `idx_shold_outbox` (`outbox_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
