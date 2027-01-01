import datetime
import json
import re
import sys
import time
import types
import unittest
from pathlib import Path
from unittest import mock


fake_mysql = types.ModuleType("mysql")
fake_connector = types.ModuleType("mysql.connector")


class _IntegrityError(Exception):
    def __init__(self, msg="", errno=1062):
        super().__init__(msg)
        self.errno = errno


fake_connector.IntegrityError = _IntegrityError
fake_mysql.connector = fake_connector
sys.modules.setdefault("mysql", fake_mysql)
sys.modules.setdefault("mysql.connector", fake_connector)

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import soulcore_world_chat as swc  # noqa: E402


class MemoryFakeCursor:
    def __init__(self, state):
        self.state = state
        self.rowcount = 0
        self._one = None
        self._all = []

    def execute(self, sql, params=()):
        compact = " ".join(sql.split())
        params = tuple(params or ())
        self.state["queries"].append((compact, params))
        self.rowcount = 0
        self._one = None
        self._all = []

        if compact.startswith("INSERT IGNORE INTO soulcore_bot_memory_events"):
            if self.state.get("fail_on_insert"):
                raise RuntimeError("db insert failed")
            if self.state.get("raise_integrity_1062"):
                raise swc.mysql.connector.IntegrityError("duplicate", 1062)
            bguid, oguid, etype, summary, imp, skind, sid = params
            uk = (int(bguid), int(oguid), str(etype), str(skind), str(sid))
            if uk in self.state["unique_keys"]:
                self.rowcount = 0
                return
            self.state["unique_keys"].add(uk)
            eid = self.state["next_id"]
            self.state["next_id"] += 1
            now_dt = datetime.datetime(2026, 12, 31, 12, 0, eid % 60)
            self.state["events"].append({
                "id": eid,
                "bot_guid": int(bguid),
                "other_guid": int(oguid),
                "event_type": str(etype),
                "summary": str(summary),
                "importance": int(imp),
                "source_kind": str(skind),
                "source_id": str(sid),
                "created_at": now_dt,
                "last_used_at": None,
            })
            self.rowcount = 1
            return

        if "FROM soulcore_bot_memory_events" in compact:
            if self.state.get("fail_on_select"):
                raise RuntimeError("table soulcore_bot_memory_events missing")
            if "WHERE bot_guid=%s AND other_guid=%s" in compact:
                bguid, oguid, lim = int(params[0]), int(params[1]), int(params[2])
                rows = [
                    e for e in self.state["events"]
                    if e["bot_guid"] == bguid and e["other_guid"] == oguid
                ]
                rows.sort(key=lambda e: (e["importance"], e["created_at"], e["id"]), reverse=True)
                self._all = [
                    (e["id"], e["bot_guid"], e["other_guid"], e["event_type"], e["summary"],
                     e["importance"], e["source_kind"], e["source_id"], e["created_at"])
                    for e in rows[:lim]
                ]
                return
            if "WHERE bot_guid=%s AND other_guid IN (" in compact:
                bguid = int(params[0])
                lim = int(params[-1])
                og_set = {int(x) for x in params[1:-1]}
                rows = [
                    e for e in self.state["events"]
                    if e["bot_guid"] == bguid and e["other_guid"] in og_set
                ]
                rows.sort(key=lambda e: (e["importance"], e["created_at"], e["id"]), reverse=True)
                self._all = [
                    (e["id"], e["bot_guid"], e["other_guid"], e["event_type"], e["summary"],
                     e["importance"], e["source_kind"], e["source_id"], e["created_at"])
                    for e in rows[:lim]
                ]
                return
            if "WHERE bot_guid IN (" in compact and "AND other_guid IN (" in compact:
                m = re.search(r"bot_guid IN \(([^)]+)\) AND other_guid IN \(([^)]+)\)", compact)
                nb = len(m.group(1).split(","))
                no = len(m.group(2).split(","))
                b_set = {int(x) for x in params[:nb]}
                o_set = {int(x) for x in params[nb:nb + no]}
                lim = int(params[-1])
                rows = [
                    e for e in self.state["events"]
                    if e["bot_guid"] in b_set and e["other_guid"] in o_set and e["bot_guid"] != e["other_guid"]
                ]
                rows.sort(key=lambda e: (e["importance"], e["created_at"], e["id"]), reverse=True)
                self._all = [(e["id"], e["bot_guid"], e["other_guid"], e["summary"]) for e in rows[:lim]]
                return

        if compact.startswith("UPDATE soulcore_bot_memory_events SET last_used_at=NOW()"):
            if self.state.get("fail_on_touch"):
                raise RuntimeError("touch failed")
            ids = {int(x) for x in params}
            self.state["touched_ids"].extend(sorted(ids))
            for e in self.state["events"]:
                if e["id"] in ids:
                    e["last_used_at"] = "NOW"
            self.rowcount = len(ids)
            return

        if "FROM soulcore_bot_commitments" in compact and "WHERE status='fulfilled'" in compact:
            if self.state.get("fail_on_sync_query"):
                raise RuntimeError("sync query failed")
            self._all = list(self.state.get("fulfilled_commitments", []))
            return

        if "FROM llm_world_outbox o" in compact and "WHERE o.status='delivered'" in compact:
            if self.state.get("fail_on_sync_query"):
                raise RuntimeError("sync query failed")
            self._all = list(self.state.get("delivered_outbox", []))
            return

        if compact.startswith("INSERT INTO llm_world_outbox"):
            self.state["outbox"].append(params)
            self.rowcount = 1
            return

        if "FROM llm_chatter_events" in compact or "FROM llm_chatter_messages" in compact:
            self._one = (0,)
            return

        if "FROM llm_guild_session_history" in compact and "SELECT MAX(id)" in compact:
            self._one = (0,)
            return

        if "FROM llm_guild_session_history" in compact:
            self._all = []
            return

        if "FROM character_queststatus" in compact:
            self._one = None
            return

        if compact.startswith("INSERT IGNORE INTO soulcore_bot_bond_events"):
            if self.state.get("fail_on_bond_audit_insert"):
                raise RuntimeError("bond audit insert failed")
            if self.state.get("raise_bond_integrity_1062"):
                raise swc.mysql.connector.IntegrityError("duplicate bond", 1062)
            (
                bguid, oguid, etype, skind, sid,
                d_aff, d_enc, d_grp, d_dg, d_grudge, d_fav,
                g_label, reason,
            ) = params
            uk = (int(bguid), int(oguid), str(etype), str(skind), str(sid))
            bond_uks = self.state.setdefault("bond_unique_keys", set())
            if uk in bond_uks:
                self.rowcount = 0
                return
            bond_uks.add(uk)
            self.state.setdefault("bond_events", []).append({
                "bot_guid": int(bguid),
                "other_guid": int(oguid),
                "event_type": str(etype),
                "source_kind": str(skind),
                "source_id": str(sid),
                "delta_affinity": int(d_aff),
                "delta_encounters": int(d_enc),
                "delta_times_grouped": int(d_grp),
                "delta_dungeons_together": int(d_dg),
                "delta_grudge_events": int(d_grudge),
                "delta_favours_owed": int(d_fav),
                "grudge_label": str(g_label),
                "reason": str(reason),
            })
            self.rowcount = 1
            return

        if compact.startswith("INSERT INTO bot_social_bond"):
            if self.state.get("fail_on_bond_upsert"):
                raise RuntimeError("bot_social_bond upsert failed")
            (
                bguid, oguid, init_aff, d_enc, d_grp, d_dg, d_grudge, init_fav, g_label,
                min_aff, max_aff, d_aff,
                u_enc, u_grp, u_dg, u_grudge,
                min_fav, max_fav, d_fav,
                g_cond, g_val,
            ) = params
            bonds = self.state.setdefault("bonds", {})
            key = (int(bguid), int(oguid))
            if key not in bonds:
                bonds[key] = {
                    "affinity": int(init_aff),
                    "encounters": int(d_enc),
                    "times_grouped": int(d_grp),
                    "dungeons_together": int(d_dg),
                    "grudge_events": int(d_grudge),
                    "favours_owed": int(init_fav),
                    "last_grudge": str(g_label),
                }
            else:
                cur_b = bonds[key]
                cur_b["affinity"] = max(int(min_aff), min(int(max_aff), cur_b["affinity"] + int(d_aff)))
                cur_b["encounters"] += int(u_enc)
                cur_b["times_grouped"] += int(u_grp)
                cur_b["dungeons_together"] += int(u_dg)
                cur_b["grudge_events"] += int(u_grudge)
                cur_b["favours_owed"] = max(int(min_fav), min(int(max_fav), cur_b["favours_owed"] + int(d_fav)))
                if str(g_cond) != "":
                    cur_b["last_grudge"] = str(g_val)
            self.rowcount = 1
            return

        if "FROM bot_social_bond" in compact:
            self._all = []
            return

        if compact.startswith("INSERT INTO llm_chatter_messages"):
            self.state["guild_messages"].append(params)
            self.rowcount = 1
            return

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)

    def close(self):
        return None


class MemoryFakeConnection:
    def __init__(self, state):
        self.state = state
        self._tx_snapshot = None

    def is_connected(self):
        return True

    def start_transaction(self):
        self._tx_snapshot = (
            list(self.state.get("bond_events", [])),
            set(self.state.get("bond_unique_keys", set())),
            {k: dict(v) for k, v in self.state.get("bonds", {}).items()},
        )

    def commit(self):
        self._tx_snapshot = None

    def rollback(self):
        self.state["rollbacks"] = self.state.get("rollbacks", 0) + 1
        if self._tx_snapshot is not None:
            be, buks, bonds = self._tx_snapshot
            self.state["bond_events"] = be
            self.state["bond_unique_keys"] = buks
            self.state["bonds"] = bonds
            self._tx_snapshot = None

    def cursor(self):
        return MemoryFakeCursor(self.state)


def make_daemon(state):
    with mock.patch.object(swc, "load_env", return_value={}), \
         mock.patch.object(swc, "parse_llm_conf", return_value={"enabled": True}):
        d = swc.WorldChatDaemon()
    d._conn = MemoryFakeConnection(state)
    return d


class TestMemoryMigrationSql(unittest.TestCase):
    def test_v13_memory_sql_schema_and_safety(self):
        sql_path = HERE / "v13_memory.sql"
        if not sql_path.exists():
            sql_path = HERE.parent / "v13_memory.sql"
        self.assertTrue(sql_path.exists(), "v13_memory.sql must exist")
        text = sql_path.read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS `soulcore_bot_memory_events`", text)
        for col in (
            "`bot_guid`", "`other_guid`", "`event_type`", "`summary`",
            "`importance`", "`source_kind`", "`source_id`", "`created_at`", "`last_used_at`",
        ):
            self.assertIn(col, text)
        self.assertIn("KEY `idx_bot_other_created` (`bot_guid`, `other_guid`, `created_at`)", text)
        self.assertIn("UNIQUE KEY `uk_memory_source`", text)
        # Ensure rollback-safe migration does not mutate existing business tables
        body_no_comments = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("--")
        )
        for forbidden in ("DROP TABLE", "TRUNCATE", "ALTER TABLE", "DELETE FROM", "bot_social_bond"):
            self.assertNotIn(forbidden, body_no_comments)

    def test_sql_shadow_memory_uses_temporary_tables_only(self):
        import sql_shadow_memory as shadow
        temp_ddl = shadow.load_temp_memory_ddl()
        self.assertIn("CREATE TEMPORARY TABLE `soulcore_bot_memory_events`", temp_ddl)
        self.assertNotIn("CREATE TABLE ", temp_ddl.upper())
        for ddl in shadow.TEMP_SUPPORT_DDL:
            self.assertIn("CREATE TEMPORARY TABLE", ddl.upper())
            self.assertNotIn("CREATE TABLE ", ddl.upper())


class TestMemoryEventApi(unittest.TestCase):
    def setUp(self):
        self.state = {
            "events": [],
            "unique_keys": set(),
            "next_id": 1,
            "queries": [],
            "touched_ids": [],
            "outbox": [],
            "guild_messages": [],
        }
        self.daemon = make_daemon(self.state)

    def test_record_valid_params_normalization_and_clamping(self):
        long_summary = "一起打了\n黑石深渊\t" + ("很顺利" * 80)
        ok = self.daemon.record_memory_event(
            2001, 1001, "GROUP_JOINED", long_summary,
            importance=99, source_kind="Commitment", source_id="77", confirmed=True,
        )
        self.assertTrue(ok)
        self.assertEqual(len(self.state["events"]), 1)
        ev = self.state["events"][0]
        self.assertEqual(ev["bot_guid"], 2001)
        self.assertEqual(ev["other_guid"], 1001)
        self.assertEqual(ev["event_type"], "group_joined")
        self.assertEqual(ev["importance"], swc.MEMORY_MAX_IMPORTANCE)
        self.assertEqual(ev["source_kind"], "commitment")
        self.assertEqual(ev["source_id"], "77")
        self.assertNotIn("\n", ev["summary"])
        self.assertNotIn("\t", ev["summary"])
        self.assertLessEqual(len(ev["summary"]), swc.MEMORY_SUMMARY_MAX_CHARS)

        # Low importance clamps to MEMORY_MIN_IMPORTANCE and default source_kind falls back to event_type
        ok2 = self.daemon.record_memory_event(
            2001, 1001, "guild_interact", "在公会聊了副本攻略",
            importance=0, source_id="gh-12", confirmed=True,
        )
        self.assertTrue(ok2)
        self.assertEqual(self.state["events"][1]["importance"], swc.MEMORY_MIN_IMPORTANCE)
        self.assertEqual(self.state["events"][1]["source_kind"], "guild_interact")

    def test_record_rejects_unconfirmed_ai_reply_or_invalid_params(self):
        bad_cases = [
            dict(bot_guid=2001, other_guid=1001, event_type="group_joined", summary="未确认组队", source_kind="commitment", source_id="1", confirmed=False),
            dict(bot_guid=2001, other_guid=1001, event_type="ai_reply", summary="AI回复", source_kind="chat", source_id="2", confirmed=True),
            dict(bot_guid=2001, other_guid=1001, event_type="whisper", summary="密语回复", source_kind="outbox", source_id="3", confirmed=True),
            dict(bot_guid=2001, other_guid=1001, event_type="world_say", summary="世界喊话", source_kind="outbox", source_id="4", confirmed=True),
            dict(bot_guid=0, other_guid=1001, event_type="gift_gold", summary="赠金", source_kind="outbox", source_id="5", confirmed=True),
            dict(bot_guid=2001, other_guid=-1, event_type="gift_gold", summary="赠金", source_kind="outbox", source_id="6", confirmed=True),
            dict(bot_guid=2001, other_guid=1001, event_type="gift_gold", summary="   ", source_kind="outbox", source_id="7", confirmed=True),
            dict(bot_guid=2001, other_guid=1001, event_type="gift_gold", summary="赠金", source_kind="outbox", source_id="", confirmed=True),
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.daemon.record_memory_event(**kwargs))
        self.assertEqual(len(self.state["events"]), 0)
        self.assertEqual(len(self.state["queries"]), 0)

    def test_idempotent_duplicate_write_and_integrity_error(self):
        first = self.daemon.record_memory_event(
            2001, 1001, "trade_sell", "卖给对方[铜锭]x10（2G）",
            importance=2, source_kind="commitment", source_id="501", confirmed=True,
        )
        second = self.daemon.record_memory_event(
            2001, 1001, "trade_sell", "卖给对方[铜锭]x10（2G）",
            importance=2, source_kind="commitment", source_id="501", confirmed=True,
        )
        self.assertTrue(first)
        self.assertFalse(second)
        self.assertEqual(len(self.state["events"]), 1)

        # Even if driver raises IntegrityError 1062, treat as idempotent no-op without raising
        self.state["raise_integrity_1062"] = True
        self.assertFalse(self.daemon.record_memory_event(
            2001, 1001, "trade_sell", "卖给对方[铜锭]x10（2G）",
            importance=2, source_kind="commitment", source_id="502", confirmed=True,
        ))

    def test_recall_enforces_hard_item_and_char_caps_and_touches_last_used(self):
        for idx in range(1, 8):
            self.daemon.record_memory_event(
                2001, 1001, "group_joined",
                f"第{idx}次一起下黑石深渊非常顺利" + ("详情" * 35),
                importance=(idx % 5) + 1,
                source_kind="commitment",
                source_id=str(idx),
                confirmed=True,
            )

        recalled = self.daemon.recall_memory_events(2001, 1001, limit=50, max_chars=9999)
        self.assertLessEqual(len(recalled), swc.MEMORY_RECALL_MAX_ITEMS)
        self.assertGreaterEqual(len(recalled), 1)
        total_chars = sum(len(x["summary"]) for x in recalled)
        self.assertLessEqual(total_chars, swc.MEMORY_RECALL_MAX_CHARS)
        # Highest importance comes first
        self.assertEqual(recalled[0]["importance"], 5)
        self.assertEqual(set(self.state["touched_ids"]), {x["id"] for x in recalled})

        # Prompt hint also enforces fixed char cap
        hint = swc.format_memory_prompt_hint(recalled, "测试玩家", max_chars=9999)
        self.assertLessEqual(len(hint), swc.MEMORY_RECALL_MAX_CHARS)
        self.assertIn("测试玩家", hint)

    def test_db_failures_never_block_record_or_recall(self):
        self.state["fail_on_insert"] = True
        self.assertFalse(self.daemon.record_memory_event(
            2001, 1001, "gift_gold", "送了对方1金币帮忙",
            source_kind="outbox", source_id="88", confirmed=True,
        ))

        self.state["fail_on_insert"] = False
        self.assertTrue(self.daemon.record_memory_event(
            2001, 1001, "gift_gold", "送了对方1金币帮忙",
            source_kind="outbox", source_id="89", confirmed=True,
        ))

        # Touch failure must not break recall result
        self.state["fail_on_touch"] = True
        recalled = self.daemon.recall_memory_events(2001, 1001)
        self.assertEqual(len(recalled), 1)
        self.assertEqual(recalled[0]["summary"], "送了对方1金币帮忙")

        # Select failure must return []
        self.state["fail_on_select"] = True
        self.assertEqual(self.daemon.recall_memory_events(2001, 1001), [])

    def test_sync_confirmed_memory_events_only_writes_real_successes_idempotently(self):
        self.state["fulfilled_commitments"] = [
            (11, "lfg_real", 2001, 1001, "", 0, 0, json.dumps({"dg": "血色修道院"}, ensure_ascii=False)),
            (12, "trade_sell", 2001, 1001, "铜锭", 10, 20000, ""),
            (13, "trade_buy", 2001, 1002, "轻皮", 5, 10000, ""),
            (14, "quest_help", 2002, 1001, "", 0, 0, json.dumps({"qtitle": "通缉：霍格"}, ensure_ascii=False)),
        ]
        self.state["delivered_outbox"] = [
            (21, "gift_gold", 2001, 1001, ""),
            (22, "social", 2001, 1001, "water"),
            (23, "social", 2001, 1001, "cancel"),      # must be ignored
            (24, "social", 2001, 1001, "unknown_op"),  # must be ignored
            (25, "guild_invite", 2001, 1002, "拉你进会"),
            (26, "group_invite", 2003, 1003, "拉你了"),
            (27, "whisper", 2001, 1001, "AI回复"),     # must be ignored
        ]

        written1 = self.daemon.sync_confirmed_memory_events()
        self.assertEqual(written1, 8)
        etypes = sorted(e["event_type"] for e in self.state["events"])
        self.assertEqual(etypes, [
            "gift_gold", "group_joined", "group_joined", "group_joined",
            "guild_invite", "skill_service", "trade_buy", "trade_sell",
        ])

        # Re-running sync is idempotent (both in-memory cache and DB unique key after restart)
        self.assertEqual(self.daemon.sync_confirmed_memory_events(), 0)
        restarted = make_daemon(self.state)
        self.assertEqual(restarted.sync_confirmed_memory_events(), 0)
        self.assertEqual(len(self.state["events"]), 8)
        self.assertEqual(len(self.state.get("bond_events", [])), 8)
        self.assertEqual(
            self.state["bonds"][(2001, 1001)],
            {
                "affinity": 16,
                "encounters": 4,
                "times_grouped": 1,
                "dungeons_together": 0,
                "grudge_events": 0,
                "favours_owed": -2,
                "last_grudge": "",
            },
        )

        # DB failure during sync does not raise
        self.state["fail_on_sync_query"] = True
        self.assertEqual(restarted.sync_confirmed_memory_events(), 0)


class TestSocialBondUpdateApi(unittest.TestCase):
    def setUp(self):
        self.state = {
            "events": [],
            "unique_keys": set(),
            "next_id": 1,
            "queries": [],
            "touched_ids": [],
            "outbox": [],
            "guild_messages": [],
            "bond_events": [],
            "bond_unique_keys": set(),
            "bonds": {},
            "rollbacks": 0,
        }
        self.daemon = make_daemon(self.state)

    def test_v13_bond_sql_schema_and_safety(self):
        sql_path = HERE / "v13_bond.sql"
        if not sql_path.exists():
            sql_path = HERE.parent / "v13_bond.sql"
        self.assertTrue(sql_path.exists(), "v13_bond.sql must exist")
        text = sql_path.read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS `soulcore_bot_bond_events`", text)
        self.assertIn("UNIQUE KEY `uk_bond_source`", text)
        body_no_comments = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("--")
        )
        for forbidden in ("DROP TABLE", "TRUNCATE", "ALTER TABLE", "DELETE FROM", "bot_social_bond"):
            self.assertNotIn(forbidden, body_no_comments)

    def test_positive_events_update_bond_deterministically_and_clamp(self):
        self.assertTrue(self.daemon.apply_bond_event(
            2001, 1001, "group_joined",
            source_kind="commitment", source_id="c-1", reason="一起打血色修道院", confirmed=True,
        ))
        self.assertTrue(self.daemon.apply_bond_event(
            2001, 1001, "gift_gold",
            source_kind="outbox", source_id="o-1", reason="送了1金币", confirmed=True,
        ))
        self.assertTrue(self.daemon.apply_bond_event(
            2001, 1001, "trade_buy",
            source_kind="commitment", source_id="c-2", reason="收了轻皮", confirmed=True,
        ))
        bond = self.state["bonds"][(2001, 1001)]
        self.assertEqual(bond["affinity"], 15)
        self.assertEqual(bond["encounters"], 3)
        self.assertEqual(bond["times_grouped"], 1)
        self.assertEqual(bond["grudge_events"], 0)
        self.assertEqual(bond["favours_owed"], -1)
        self.assertEqual(bond["last_grudge"], "")
        self.assertEqual(len(self.state["bond_events"]), 3)

        # Clamping upper bound
        self.state["bonds"][(2001, 1001)]["affinity"] = swc.BOND_MAX_AFFINITY - 2
        self.assertTrue(self.daemon.apply_bond_event(
            2001, 1001, "guild_invite",
            source_kind="outbox", source_id="o-2", confirmed=True,
        ))
        self.assertEqual(self.state["bonds"][(2001, 1001)]["affinity"], swc.BOND_MAX_AFFINITY)

    def test_conflict_event_reduces_affinity_and_records_grudge(self):
        self.assertTrue(self.daemon.apply_bond_event(
            2001, 1002, "conflict",
            source_kind="moderation", source_id="cf-1",
            grudge_label="抢怪翻脸", reason="野外抢怪起争执", confirmed=True,
        ))
        bond = self.state["bonds"][(2001, 1002)]
        self.assertEqual(bond["affinity"], -15)
        self.assertEqual(bond["encounters"], 1)
        self.assertEqual(bond["grudge_events"], 1)
        self.assertEqual(bond["last_grudge"], "抢怪翻脸")

        # Default grudge label when omitted, and lower-bound clamping
        self.state["bonds"][(2001, 1002)]["affinity"] = swc.BOND_MIN_AFFINITY + 5
        self.assertTrue(self.daemon.apply_bond_event(
            2001, 1002, "conflict",
            source_kind="moderation", source_id="cf-2", confirmed=True,
        ))
        self.assertEqual(self.state["bonds"][(2001, 1002)]["affinity"], swc.BOND_MIN_AFFINITY)
        self.assertEqual(self.state["bonds"][(2001, 1002)]["grudge_events"], 2)
        self.assertEqual(self.state["bonds"][(2001, 1002)]["last_grudge"], "conflict")

    def test_duplicate_source_id_is_idempotent(self):
        self.assertTrue(self.daemon.apply_bond_event(
            2001, 1001, "trade_sell",
            source_kind="commitment", source_id="dup-1", confirmed=True,
        ))
        self.assertFalse(self.daemon.apply_bond_event(
            2001, 1001, "trade_sell",
            source_kind="commitment", source_id="dup-1", confirmed=True,
        ))
        self.assertEqual(self.state["bonds"][(2001, 1001)]["affinity"], 3)
        self.assertEqual(self.state["bonds"][(2001, 1001)]["encounters"], 1)
        self.assertEqual(len(self.state["bond_events"]), 1)

        # Driver IntegrityError(1062) is also treated as idempotent no-op
        self.state["raise_bond_integrity_1062"] = True
        self.assertFalse(self.daemon.apply_bond_event(
            2001, 1001, "trade_sell",
            source_kind="commitment", source_id="dup-2", confirmed=True,
        ))
        self.assertEqual(self.state["bonds"][(2001, 1001)]["affinity"], 3)

    def test_db_failures_fail_open_and_rollback(self):
        # 1. Audit insert fails -> fail-open, no bond mutation
        self.state["fail_on_bond_audit_insert"] = True
        self.assertFalse(self.daemon.apply_bond_event(
            2001, 1001, "group_joined",
            source_kind="commitment", source_id="err-1", confirmed=True,
        ))
        self.assertEqual(self.state["bonds"], {})
        self.assertEqual(self.state["bond_events"], [])

        # 2. bot_social_bond upsert fails -> rollback leaves no stray audit row
        self.state["fail_on_bond_audit_insert"] = False
        self.state["fail_on_bond_upsert"] = True
        self.assertFalse(self.daemon.apply_bond_event(
            2001, 1001, "group_joined",
            source_kind="commitment", source_id="err-2", confirmed=True,
        ))
        self.assertEqual(self.state["bonds"], {})
        self.assertEqual(self.state["bond_events"], [])
        self.assertGreaterEqual(self.state["rollbacks"], 2)

        # 3. Sync remains fail-open when bond table fails while memory still succeeds
        self.state["fulfilled_commitments"] = [
            (99, "trade_sell", 2001, 1001, "铜锭", 5, 10000, ""),
        ]
        self.state["delivered_outbox"] = []
        self.assertEqual(self.daemon.sync_confirmed_memory_events(), 1)
        self.assertEqual(len(self.state["events"]), 1)
        self.assertEqual(self.state["bonds"], {})

    def test_unconfirmed_and_ai_reply_events_are_rejected(self):
        bad_cases = [
            dict(bot_guid=2001, other_guid=1001, event_type="group_joined", source_kind="commitment", source_id="u-1", confirmed=False),
            dict(bot_guid=2001, other_guid=1001, event_type="ai_reply", source_kind="chat", source_id="u-2", confirmed=True),
            dict(bot_guid=2001, other_guid=1001, event_type="whisper", source_kind="outbox", source_id="u-3", confirmed=True),
            dict(bot_guid=2001, other_guid=1001, event_type="world_say", source_kind="outbox", source_id="u-4", confirmed=True),
            dict(bot_guid=2001, other_guid=2001, event_type="group_joined", source_kind="commitment", source_id="u-5", confirmed=True),
            dict(bot_guid=0, other_guid=1001, event_type="gift_gold", source_kind="outbox", source_id="u-6", confirmed=True),
            dict(bot_guid=2001, other_guid=1001, event_type="gift_gold", source_kind="outbox", source_id="", confirmed=True),
        ]
        for kwargs in bad_cases:
            with self.subTest(kwargs=kwargs):
                self.assertFalse(self.daemon.apply_bond_event(**kwargs))
        self.assertEqual(self.state["bonds"], {})
        self.assertEqual(self.state["bond_events"], [])
        self.assertEqual(self.state["queries"], [])


class TestPromptIntegrationAndFailOpen(unittest.TestCase):
    def setUp(self):
        self.state = {
            "events": [],
            "unique_keys": set(),
            "next_id": 1,
            "queries": [],
            "touched_ids": [],
            "outbox": [],
            "guild_messages": [],
        }
        self.daemon = make_daemon(self.state)
        self.daemon._try_handle_commitment_whisper = mock.Mock(return_value=False)
        self.daemon._get_bot_rich_profile = mock.Mock(return_value={
            "level": 60, "race_zh": "人类", "class_zh": "法师", "zone_zh": "暴风城",
            "archetype": "dungeoneer", "archetype_label": "副本党", "skill_label": "熟练",
            "sub_tags": "稳健", "speaking_style": "简短", "persona_tag": "", "signature_quirk": "",
        })
        self.daemon._get_player_bot_bond = mock.Mock(return_value={
            "befriended": True, "affinity": 25, "dungeons_together": 1,
            "times_grouped": 1, "grudge_events": 0, "last_grudge": "",
        })
        self.daemon._get_player_race_zh = mock.Mock(return_value="人类")
        self.daemon._recent_bot_utterances = mock.Mock(return_value=[])
        self.daemon._understand = mock.Mock(return_value="other")

    def _whisper_row(self, msg="在干嘛呢"):
        return (1, "whisper", 1001, "老王", 0, 60, 1519, 0, 2001, "阿明", 0, 0, 0, 60, 1519, msg)

    def test_whisper_prompt_includes_recalled_memory_and_never_records_ai_reply(self):
        self.daemon.record_memory_event(
            2001, 1001, "group_joined", "一起组队打血色修道院",
            importance=3, source_kind="commitment", source_id="901", confirmed=True,
        )
        with mock.patch.object(swc, "call_llm", return_value="在城里发呆呢") as mock_llm:
            self.daemon._handle_whisper(self._whisper_row())

        mock_llm.assert_called_once()
        sys_prompt = mock_llm.call_args.args[1]
        self.assertIn("一起组队打血色修道院", sys_prompt)
        self.assertEqual(len(self.state["outbox"]), 1)
        # AI reply itself must NOT create a new memory event or bond update
        self.assertEqual(len(self.state["events"]), 1)
        self.assertEqual(len(self.state.get("bond_events", [])), 0)
        self.assertEqual(self.state.get("bonds", {}), {})

    def test_whisper_prompt_fail_open_keeps_v12_behavior_on_db_error(self):
        self.state["fail_on_select"] = True
        with mock.patch.object(swc, "call_llm", return_value="清任务呢") as mock_llm:
            self.daemon._handle_whisper(self._whisper_row())

        mock_llm.assert_called_once()
        sys_prompt = mock_llm.call_args.args[1]
        self.assertNotIn("近期真实交集", sys_prompt)
        self.assertEqual(len(self.state["outbox"]), 1)

    def test_guild_prompt_includes_memory_and_fail_open_on_db_error(self):
        cast = [
            {"guid": 2001, "name": "阿明", "race": 1, "class_zh": "法师", "level": 60,
             "zone_zh": "暴风城", "archetype": "副本党", "tags": "稳健", "style": "简短"},
            {"guid": 2002, "name": "铁柱", "race": 3, "class_zh": "战士", "level": 60,
             "zone_zh": "铁炉堡", "archetype": "老大哥", "tags": "稳健", "style": "简短"},
        ]
        self.daemon._fetch_online_guild_bots = mock.Mock(return_value=cast)
        self.daemon.record_memory_event(
            2001, 1001, "skill_service", "帮对方搓了点水",
            importance=3, source_kind="outbox", source_id="701", confirmed=True,
        )

        llm_reply = '[{"speaker":1,"text":"刚才搓水搓半天"},{"speaker":2,"text":"哈哈"}]'
        with mock.patch.object(swc.CHAT_BUDGET, "background", return_value=llm_reply) as mock_bg:
            ok = self.daemon._run_guild_chat_for_guild(10, "艾泽拉斯茶馆", [1001], ["老王"])
        self.assertTrue(ok)
        user_prompt = mock_bg.call_args.args[2]
        self.assertIn("近期真实互动记忆", user_prompt)
        self.assertIn("阿明记得和老王：帮对方搓了点水", user_prompt)
        self.assertEqual(len(self.state["guild_messages"]), 2)
        # Guild AI chatter itself must NOT create memory events or bond updates
        self.assertEqual(len(self.state["events"]), 1)
        self.assertEqual(len(self.state.get("bond_events", [])), 0)
        self.assertEqual(self.state.get("bonds", {}), {})

        # Now fail memory query -> guild chat continues cleanly with V1.2 prompt
        self.daemon.guild_threads.clear()
        self.daemon.recent_guild_lines.clear()
        self.state["fail_on_select"] = True
        with mock.patch.object(swc.CHAT_BUDGET, "background", return_value=llm_reply) as mock_bg2:
            ok2 = self.daemon._run_guild_chat_for_guild(10, "艾泽拉斯茶馆", [1001], ["老王"])
        self.assertTrue(ok2)
        user_prompt2 = mock_bg2.call_args.args[2]
        self.assertNotIn("近期真实互动记忆", user_prompt2)


if __name__ == "__main__":
    unittest.main()
