-- ============================================================================
-- Soulcore Bot Life v2.0 (Phase 1): Autonomous Language & Behavior Schema
-- Target DB: acore_characters (MySQL 8.0+ via mysql CLI / AzerothCore DBUpdater)
-- Guarantees:
--   1. Only additive/widening schema updates on llm_world_inbox & llm_world_outbox.
--   2. Adds independent tables llm_world_action_results & soulcore_social_budget.
--   3. Never modifies, truncates, or drops existing game/player tables.
-- ============================================================================

CREATE TABLE IF NOT EXISTS `llm_world_inbox` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `kind` varchar(24) NOT NULL DEFAULT 'whisper',
  `player_guid` int unsigned NOT NULL,
  `player_name` varchar(64) NOT NULL,
  `team` tinyint unsigned NOT NULL DEFAULT 0,
  `player_level` tinyint unsigned NOT NULL DEFAULT 1,
  `zone_id` int unsigned NOT NULL DEFAULT 0,
  `map_id` int unsigned NOT NULL DEFAULT 0,
  `target_bot_guid` int unsigned NOT NULL DEFAULT 0,
  `target_bot_name` varchar(64) NOT NULL DEFAULT '',
  `bot_in_combat` tinyint(1) NOT NULL DEFAULT 0,
  `bot_in_instance` tinyint(1) NOT NULL DEFAULT 0,
  `bot_in_group` tinyint(1) NOT NULL DEFAULT 0,
  `bot_level` tinyint unsigned NOT NULL DEFAULT 0,
  `bot_zone_id` int unsigned NOT NULL DEFAULT 0,
  `message` varchar(512) NOT NULL,
  `context_json` text NULL,
  `status` enum('pending','done','skipped') NOT NULL DEFAULT 'pending',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `processed_at` timestamp NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_status_id` (`status`, `id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `llm_world_outbox` (
  `id` int unsigned NOT NULL AUTO_INCREMENT,
  `priority` tinyint unsigned NOT NULL DEFAULT 5,
  `action_type` varchar(32) NOT NULL DEFAULT 'whisper',
  `reply_channel` varchar(16) NOT NULL DEFAULT 'whisper',
  `bot_guid` int unsigned NOT NULL,
  `target_guid` int unsigned NOT NULL DEFAULT 0,
  `message` varchar(512) NOT NULL DEFAULT '',
  `emote_text` varchar(160) NOT NULL DEFAULT '',
  `action_args` text NULL,
  `followup_policy` varchar(24) NOT NULL DEFAULT 'failure_or_major',
  `status` enum('pending','delivered','skipped','expired') NOT NULL DEFAULT 'pending',
  `deliver_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `processed_at` timestamp NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  KEY `idx_due` (`status`, `deliver_at`, `priority`, `id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `llm_world_action_results` (
  `id` bigint unsigned NOT NULL AUTO_INCREMENT,
  `outbox_id` int unsigned NOT NULL DEFAULT 0,
  `bot_guid` int unsigned NOT NULL,
  `player_guid` int unsigned NOT NULL DEFAULT 0,
  `action_type` varchar(32) NOT NULL,
  `status` varchar(16) NOT NULL,
  `reason_code` varchar(48) NOT NULL DEFAULT '',
  `detail_json` text NULL,
  `followup_policy` varchar(24) NOT NULL DEFAULT 'failure_or_major',
  `consumed` tinyint(1) NOT NULL DEFAULT 0,
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `consumed_at` timestamp NULL DEFAULT NULL,
  PRIMARY KEY (`id`),
  UNIQUE KEY `uk_action_result_outbox` (`outbox_id`, `bot_guid`, `action_type`),
  KEY `idx_action_res_unconsumed` (`consumed`, `id`),
  KEY `idx_action_res_bot_player` (`bot_guid`, `player_guid`, `created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `soulcore_social_budget` (
  `day_key` char(10) NOT NULL,
  `player_guid` int unsigned NOT NULL,
  `gold_received_copper` bigint unsigned NOT NULL DEFAULT 0,
  `item_gifts_count` int unsigned NOT NULL DEFAULT 0,
  `item_gifts_qty` int unsigned NOT NULL DEFAULT 0,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`day_key`, `player_guid`),
  KEY `idx_budget_day` (`day_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS `soulcore_social_pair_cooldown` (
  `day_key` char(10) NOT NULL,
  `bot_guid` int unsigned NOT NULL,
  `player_guid` int unsigned NOT NULL,
  `gold_gifts_count` int unsigned NOT NULL DEFAULT 0,
  `item_gifts_count` int unsigned NOT NULL DEFAULT 0,
  `last_gift_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (`day_key`, `bot_guid`, `player_guid`),
  KEY `idx_pair_day` (`day_key`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Idempotent column widening & additions for pre-existing tables (MySQL 8.0 safe)
DROP PROCEDURE IF EXISTS `sp_soulcore_bot_life_v2_migrate`;
DELIMITER $$
CREATE PROCEDURE `sp_soulcore_bot_life_v2_migrate`()
BEGIN
  -- 1. llm_world_inbox.kind -> varchar(24)
  IF EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'llm_world_inbox'
      AND COLUMN_NAME = 'kind' AND DATA_TYPE = 'enum'
  ) THEN
    ALTER TABLE `llm_world_inbox`
      MODIFY COLUMN `kind` varchar(24) NOT NULL DEFAULT 'whisper';
  END IF;

  -- 2. llm_world_inbox.context_json
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'llm_world_inbox'
      AND COLUMN_NAME = 'context_json'
  ) THEN
    ALTER TABLE `llm_world_inbox`
      ADD COLUMN `context_json` text NULL AFTER `message`;
  END IF;

  -- 3. llm_world_outbox.action_type -> varchar(32)
  IF EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'llm_world_outbox'
      AND COLUMN_NAME = 'action_type' AND DATA_TYPE = 'enum'
  ) THEN
    ALTER TABLE `llm_world_outbox`
      MODIFY COLUMN `action_type` varchar(32) NOT NULL DEFAULT 'whisper';
  END IF;

  -- 4. llm_world_outbox.reply_channel
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'llm_world_outbox'
      AND COLUMN_NAME = 'reply_channel'
  ) THEN
    ALTER TABLE `llm_world_outbox`
      ADD COLUMN `reply_channel` varchar(16) NOT NULL DEFAULT 'whisper' AFTER `action_type`;
  END IF;

  -- 5. llm_world_outbox.emote_text
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'llm_world_outbox'
      AND COLUMN_NAME = 'emote_text'
  ) THEN
    ALTER TABLE `llm_world_outbox`
      ADD COLUMN `emote_text` varchar(160) NOT NULL DEFAULT '' AFTER `message`;
  END IF;

  -- 6. llm_world_outbox.action_args
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'llm_world_outbox'
      AND COLUMN_NAME = 'action_args'
  ) THEN
    ALTER TABLE `llm_world_outbox`
      ADD COLUMN `action_args` text NULL AFTER `emote_text`;
  END IF;

  -- 7. llm_world_outbox.followup_policy
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'llm_world_outbox'
      AND COLUMN_NAME = 'followup_policy'
  ) THEN
    ALTER TABLE `llm_world_outbox`
      ADD COLUMN `followup_policy` varchar(24) NOT NULL DEFAULT 'failure_or_major' AFTER `action_args`;
  END IF;

  -- 8. soulcore_social_budget.item_gifts_qty
  IF NOT EXISTS (
    SELECT 1 FROM information_schema.COLUMNS
    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'soulcore_social_budget'
      AND COLUMN_NAME = 'item_gifts_qty'
  ) THEN
    ALTER TABLE `soulcore_social_budget`
      ADD COLUMN `item_gifts_qty` int unsigned NOT NULL DEFAULT 0 AFTER `item_gifts_count`;
  END IF;
END$$
DELIMITER ;

CALL `sp_soulcore_bot_life_v2_migrate`();
DROP PROCEDURE IF EXISTS `sp_soulcore_bot_life_v2_migrate`;
