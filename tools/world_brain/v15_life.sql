-- V1.5 Batch 1: Autonomous Bot Life state & idempotent life events DDL for Soulcore BotLife.
-- Rollback:
--   DROP TABLE IF EXISTS `soulcore_bot_life_events`;
--   DROP TABLE IF EXISTS `soulcore_bot_life_state`;
-- Notes:
--   - Lives in `acore_characters` alongside `soulcore_bot_regulars`, `soulcore_bot_commitments`,
--     `soulcore_bot_memory_events`, `soulcore_bot_bond_events`, and `soulcore_bot_economy_events`.
--   - Adds standalone tables only; does NOT alter or drop any existing business table.
--   - `soulcore_bot_life_events.uk_life_event_source` enforces idempotency on `source_id`
--     (utf8mb4 key length 256 bytes < 767-byte limit).
--   - Only confirmed real Lua autonomous actions may populate `soulcore_bot_life_events`;
--     AI chat replies must never write to these tables.

CREATE TABLE IF NOT EXISTS `soulcore_bot_life_state` (
  `bot_guid` int unsigned NOT NULL,
  `archetype` varchar(32) NOT NULL DEFAULT '',
  `schedule_hint` varchar(32) NOT NULL DEFAULT '',
  `life_state` varchar(32) NOT NULL DEFAULT 'social_idle',
  `energy` tinyint unsigned NOT NULL DEFAULT 80,
  `mood` tinyint unsigned NOT NULL DEFAULT 75,
  `home_account_id` int unsigned NOT NULL DEFAULT 0,
  `next_action_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `last_action` varchar(64) NOT NULL DEFAULT '',
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`bot_guid`),
  KEY `idx_life_next_action` (`next_action_at`),
  KEY `idx_life_state` (`life_state`),
  KEY `idx_life_home_acc` (`home_account_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `soulcore_bot_life_events` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `source_id` varchar(64) NOT NULL,
  `bot_guid` int unsigned NOT NULL,
  `player_guid` int unsigned NOT NULL DEFAULT 0,
  `account_id` int unsigned NOT NULL DEFAULT 0,
  `event_type` varchar(32) NOT NULL DEFAULT 'life_action',
  `action_key` varchar(32) NOT NULL,
  `summary` varchar(255) NOT NULL DEFAULT '',
  `confirmed` tinyint unsigned NOT NULL DEFAULT 1,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_life_event_source` (`source_id`),
  KEY `idx_life_ev_bot_conf_created` (`bot_guid`, `confirmed`, `created_at`),
  KEY `idx_life_ev_acc_created` (`account_id`, `created_at`),
  KEY `idx_life_ev_created` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
