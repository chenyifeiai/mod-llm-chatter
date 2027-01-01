"""Temporary-table-only SQL shadow test for V1.3 structured memory events.

Safety guarantees:
  - Uses ONLY session-scoped CREATE TEMPORARY TABLE statements.
  - Never modifies or writes to any real production/business table.
  - Executes the real DDL from v13_memory.sql (rewritten to TEMPORARY) to verify
    MySQL syntax, column lengths, and index compatibility.
"""

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _p in (HERE.parent / "tools", HERE):
    if _p.is_dir() and str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import soulcore_world_chat as swc  # noqa: E402


TEMP_SUPPORT_DDL = [
    """
    CREATE TEMPORARY TABLE `soulcore_bot_commitments` (
      `id` int unsigned NOT NULL AUTO_INCREMENT,
      `kind` enum('trade_sell','trade_buy','lfg_real','quest_help','guild_recruit') NOT NULL,
      `status` enum('open','reserved','executing','fulfilled','expired','cancelled') NOT NULL DEFAULT 'open',
      `team` tinyint unsigned NOT NULL DEFAULT 0,
      `bot_guid` int unsigned NOT NULL,
      `bot_name` varchar(64) NOT NULL DEFAULT '',
      `target_player_guid` int unsigned NOT NULL DEFAULT 0,
      `target_player_name` varchar(64) NOT NULL DEFAULT '',
      `item_entry` int unsigned NOT NULL DEFAULT 0,
      `item_name` varchar(128) NOT NULL DEFAULT '',
      `item_count` int unsigned NOT NULL DEFAULT 0,
      `unit_price_copper` int unsigned NOT NULL DEFAULT 0,
      `total_price_copper` int unsigned NOT NULL DEFAULT 0,
      `quest_id` int unsigned NOT NULL DEFAULT 0,
      `zone_id` int unsigned NOT NULL DEFAULT 0,
      `guild_id` int unsigned NOT NULL DEFAULT 0,
      `ad_text` varchar(512) NOT NULL DEFAULT '',
      `meta_json` varchar(512) NOT NULL DEFAULT '',
      `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      `expires_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
      PRIMARY KEY (`id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TEMPORARY TABLE `llm_world_outbox` (
      `id` int unsigned NOT NULL AUTO_INCREMENT,
      `priority` tinyint unsigned NOT NULL DEFAULT 5,
      `action_type` enum('world_say','general_say','whisper','group_invite','guild_invite','gift_gold','social') NOT NULL,
      `bot_guid` int unsigned NOT NULL,
      `target_guid` int unsigned NOT NULL DEFAULT 0,
      `message` varchar(512) NOT NULL DEFAULT '',
      `status` enum('pending','delivered','skipped','expired') NOT NULL DEFAULT 'pending',
      `deliver_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      `processed_at` timestamp NULL DEFAULT NULL,
      PRIMARY KEY (`id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TEMPORARY TABLE `group_member` (
      `guid` int unsigned NOT NULL,
      `memberGuid` int unsigned NOT NULL,
      PRIMARY KEY (`memberGuid`),
      KEY `idx_guid` (`guid`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TEMPORARY TABLE `group_member_shadow_a` LIKE `group_member`;
    """,
    """
    CREATE TEMPORARY TABLE `group_member_shadow_b` LIKE `group_member`;
    """,
]


def load_temp_memory_ddl() -> str:
    sql_path = HERE / "v13_memory.sql"
    if not sql_path.exists():
        sql_path = HERE.parent / "v13_memory.sql"
    raw = sql_path.read_text(encoding="utf-8")
    temp_sql, count = re.subn(
        r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`soulcore_bot_memory_events`",
        "CREATE TEMPORARY TABLE `soulcore_bot_memory_events`",
        raw,
        count=1,
        flags=re.IGNORECASE,
    )
    if count != 1:
        raise RuntimeError("v13_memory.sql did not match expected CREATE TABLE header")
    return temp_sql


def make_daemon(conn):
    daemon = swc.WorldChatDaemon.__new__(swc.WorldChatDaemon)
    daemon._conn = conn
    return daemon


class ShadowCursor:
    """Rewrite the production self-join to two temp-table copies.

    MySQL rejects reopening the same temporary table in one statement. The
    production table is permanent and supports the self-join, so this adapter
    only exists for the isolated shadow test.
    """
    def __init__(self, cursor):
        self._cursor = cursor

    def execute(self, sql, params=None):
        if "JOIN group_member gm2" in sql and "FROM group_member gm1" in sql:
            sql = sql.replace("FROM group_member gm1", "FROM group_member_shadow_a gm1", 1)
            sql = sql.replace("JOIN group_member gm2", "JOIN group_member_shadow_b gm2", 1)
        return self._cursor.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._cursor, name)


class ShadowConnection:
    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return ShadowCursor(self._conn.cursor())

    def __getattr__(self, name):
        return getattr(self._conn, name)


def main():
    conn = swc.db_connect(swc.load_env(swc.MYSQL_ENV_PATH))
    conn.autocommit = True
    cur = conn.cursor()
    try:
        cur.execute(load_temp_memory_ddl())
        for ddl in TEMP_SUPPORT_DDL:
            cur.execute(ddl)

        shadow_conn = ShadowConnection(conn)
        daemon = make_daemon(shadow_conn)

        # 1. Record and verify idempotency on duplicate source key
        assert daemon.record_memory_event(
            2001, 1001, "group_joined", "一起组队打血色修道院",
            importance=4, source_kind="commitment", source_id="shadow-1", confirmed=True,
        ) is True
        assert daemon.record_memory_event(
            2001, 1001, "group_joined", "一起组队打血色修道院",
            importance=4, source_kind="commitment", source_id="shadow-1", confirmed=True,
        ) is False
        cur.execute("SELECT COUNT(*) FROM soulcore_bot_memory_events")
        assert cur.fetchone()[0] == 1

        # 2. Insert > max items and verify recall cap + last_used_at update + restart persistence
        for i in range(2, 7):
            assert daemon.record_memory_event(
                2001, 1001, "skill_service", f"帮对方加了第{i}次增益效果",
                importance=(i % 5) + 1, source_kind="outbox", source_id=f"shadow-{i}", confirmed=True,
            ) is True

        restarted = make_daemon(conn)
        recalled = restarted.recall_memory_events(2001, 1001, limit=20, max_chars=9999)
        assert len(recalled) == swc.MEMORY_RECALL_MAX_ITEMS
        assert sum(len(x["summary"]) for x in recalled) <= swc.MEMORY_RECALL_MAX_CHARS
        cur.execute("SELECT COUNT(*) FROM soulcore_bot_memory_events WHERE last_used_at IS NOT NULL")
        assert cur.fetchone()[0] == swc.MEMORY_RECALL_MAX_ITEMS

        # 3. Verify sync_confirmed_memory_events writes only confirmed successes into temp table
        cur.execute("DELETE FROM soulcore_bot_memory_events")
        meta = json.dumps({"dg": "黑石深渊"}, ensure_ascii=False)
        cur.execute(
            "INSERT INTO soulcore_bot_commitments "
            "(kind, status, team, bot_guid, target_player_guid, item_name, item_count, total_price_copper, meta_json, updated_at) "
            "VALUES "
            "('lfg_real', 'fulfilled', 0, 3001, 4001, '', 0, 0, %s, NOW()), "
            "('trade_sell', 'cancelled', 0, 3001, 4001, '铜锭', 10, 20000, '', NOW()), "
            "('trade_buy', 'fulfilled', 0, 3001, 4002, '轻皮', 8, 16000, '', NOW())",
            (meta,),
        )
        cur.execute(
            "INSERT INTO group_member (guid, memberGuid) VALUES (900, 3002), (900, 4003)"
        )
        cur.execute(
            "INSERT INTO group_member_shadow_a (guid, memberGuid) VALUES (900, 3002), (900, 4003)"
        )
        cur.execute(
            "INSERT INTO group_member_shadow_b (guid, memberGuid) VALUES (900, 3002), (900, 4003)"
        )
        cur.execute(
            "INSERT INTO llm_world_outbox "
            "(action_type, bot_guid, target_guid, message, status, processed_at) "
            "VALUES "
            "('gift_gold', 3001, 4001, '', 'delivered', NOW()), "
            "('social', 3001, 4001, 'water', 'delivered', NOW()), "
            "('social', 3001, 4001, 'cancel', 'delivered', NOW()), "
            "('whisper', 3001, 4001, 'AI普通回复', 'delivered', NOW()), "
            "('guild_invite', 3001, 4001, '拉你进会', 'skipped', NOW()), "
            "('group_invite', 3002, 4003, '拉你了', 'delivered', NOW()), "
            "('group_invite', 3003, 4004, '未进队', 'delivered', NOW())"
        )

        sync_daemon = make_daemon(shadow_conn)
        written = sync_daemon.sync_confirmed_memory_events()
        assert written == 5, f"expected 5 confirmed events, got {written}"
        assert sync_daemon.sync_confirmed_memory_events() == 0

        cur.execute("SELECT event_type FROM soulcore_bot_memory_events ORDER BY event_type")
        types_found = [r[0] for r in cur.fetchall()]
        assert types_found == ["gift_gold", "group_joined", "group_joined", "skill_service", "trade_buy"], types_found
        print("SQL shadow memory PASS: DDL, idempotency, bounded recall, restart, confirmed-only sync")
    finally:
        cur.close()
        conn.close()


if __name__ == "__main__":
    main()
