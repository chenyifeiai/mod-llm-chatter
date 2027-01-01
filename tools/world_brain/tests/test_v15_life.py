import re
import sys
import types
import unittest
from pathlib import Path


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


def _make_integrity_error(msg, errno):
    err = swc.mysql.connector.IntegrityError(msg)
    err.errno = errno
    return err


class LifeFakeCursor:
    def __init__(self, state):
        self.state = state
        self.rowcount = 0
        self.lastrowid = 0
        self._one = None
        self._all = []

    def execute(self, sql, params=()):
        compact = " ".join(sql.split())
        params = tuple(params or ())
        self.state["queries"].append((compact, params))
        self.rowcount = 0
        self.lastrowid = 0
        self._one = None
        self._all = []

        if compact.startswith("INSERT IGNORE INTO soulcore_bot_life_events"):
            if self.state.get("fail_on_life_insert"):
                raise RuntimeError("life insert failed")
            if self.state.get("life_integrity_errno") is not None:
                raise _make_integrity_error(
                    "life integrity error",
                    self.state["life_integrity_errno"],
                )
            sid, bguid, pguid, acc_id, etype, akey, summary = params
            sid_s = str(sid)
            if sid_s in self.state["life_source_ids"]:
                self.rowcount = 0
                return
            self.state["life_source_ids"].add(sid_s)
            eid = int(self.state.get("next_life_id", 1))
            self.state["next_life_id"] = eid + 1
            self.state["life_events"].append({
                "id": eid,
                "source_id": sid_s,
                "bot_guid": int(bguid),
                "player_guid": int(pguid),
                "account_id": int(acc_id),
                "event_type": str(etype),
                "action_key": str(akey),
                "summary": str(summary),
                "confirmed": 1,
                "created_at": "2026-12-31 12:00:00",
            })
            self.lastrowid = eid
            self.rowcount = 1
            return

        if "FROM soulcore_bot_life_events WHERE bot_guid=%s" in compact:
            if self.state.get("fail_on_life_recall"):
                raise RuntimeError("life recall query failed")
            if self.state.get("recall_rows") is not None:
                self._all = list(self.state["recall_rows"])
                return
            bguid, _win_h, lim = int(params[0]), int(params[1]), int(params[2])
            matched = [
                ev for ev in reversed(self.state["life_events"])
                if ev["bot_guid"] == bguid and ev.get("confirmed", 1) == 1
            ][:lim]
            self._all = [
                (
                    ev["id"], ev["source_id"], ev["bot_guid"], ev["player_guid"],
                    ev["account_id"], ev["event_type"], ev["action_key"],
                    ev["summary"], ev["confirmed"], ev["created_at"],
                )
                for ev in matched
            ]
            return

        if "FROM soulcore_bot_life_events WHERE confirmed = 1" in compact:
            if self.state.get("fail_on_life_sync"):
                raise RuntimeError("life sync query failed")
            if self.state.get("sync_rows") is not None:
                self._all = list(self.state["sync_rows"])
                return
            _win_h, lim = int(params[0]), int(params[1])
            matched = [
                ev for ev in reversed(self.state["life_events"])
                if ev.get("confirmed", 1) == 1
            ][:lim]
            self._all = [
                (
                    ev["id"], ev["source_id"], ev["bot_guid"], ev["player_guid"],
                    ev["account_id"], ev["event_type"], ev["action_key"],
                    ev["summary"], ev["confirmed"], ev["created_at"],
                )
                for ev in matched
            ]
            return

        if "FROM soulcore_bot_life_events WHERE bot_guid IN" in compact:
            if self.state.get("fail_on_cast_recall"):
                raise RuntimeError("cast life recall failed")
            if self.state.get("cast_rows") is not None:
                self._all = list(self.state["cast_rows"])
                return
            bguids = set(int(x) for x in params[:-2])
            lim = int(params[-1])
            matched = [
                ev for ev in reversed(self.state["life_events"])
                if ev["bot_guid"] in bguids and ev.get("confirmed", 1) == 1
            ][:lim]
            self._all = [
                (
                    ev["id"], ev["source_id"], ev["bot_guid"],
                    ev["action_key"], ev["summary"], ev["confirmed"], ev["created_at"],
                )
                for ev in matched
            ]
            return

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)

    def close(self):
        pass


class LifeFakeConn:
    def __init__(self, state):
        self.state = state
        self.autocommit = True

    def is_connected(self):
        return True

    def cursor(self):
        return LifeFakeCursor(self.state)

    def commit(self):
        pass

    def rollback(self):
        self.state["rollbacks"] = self.state.get("rollbacks", 0) + 1


def make_daemon(state):
    d = swc.WorldChatDaemon.__new__(swc.WorldChatDaemon)
    d._conn = LifeFakeConn(state)
    d.conn = lambda: d._conn
    d.cfg = {}
    return d


def make_state(**overrides):
    state = {
        "queries": [],
        "life_events": [],
        "life_source_ids": set(),
        "next_life_id": 1,
        "recall_rows": None,
        "sync_rows": None,
        "cast_rows": None,
        "rollbacks": 0,
    }
    state.update(overrides)
    return state


class TestLifeMetricsAndSchedule(unittest.TestCase):
    def test_clamp_life_metric_bounds_and_invalid_inputs(self):
        self.assertEqual(swc.clamp_life_metric(50), 50)
        self.assertEqual(swc.clamp_life_metric(0), 0)
        self.assertEqual(swc.clamp_life_metric(100), 100)
        self.assertEqual(swc.clamp_life_metric(-15), 0)
        self.assertEqual(swc.clamp_life_metric(150), 100)
        self.assertEqual(swc.clamp_life_metric(42.6), 43)
        self.assertEqual(swc.clamp_life_metric("78"), 78)
        self.assertEqual(swc.clamp_life_metric(25, 0, 23), 23)
        self.assertEqual(swc.clamp_life_metric(-3, 5, 20), 5)

        for bad in (True, False, None, "abc", float("nan"), float("inf"), float("-inf")):
            self.assertEqual(swc.clamp_life_metric(bad, 10, 90), 10, f"failed for {bad!r}")

    def test_get_life_schedule_state_windows(self):
        # Night owl active 20..23 and 0..3
        self.assertEqual(swc.get_life_schedule_state("夜晚开荒", 20), ("active", 1.0))
        self.assertEqual(swc.get_life_schedule_state("深夜巡游", 2), ("active", 1.0))
        self.assertEqual(swc.get_life_schedule_state("凌晨刷本", 3), ("active", 1.0))
        self.assertEqual(swc.get_life_schedule_state("夜晚开荒", 4), ("normal", 0.75))

        # Early bird active 6..13
        self.assertEqual(swc.get_life_schedule_state("早起干活", 6), ("active", 1.0))
        self.assertEqual(swc.get_life_schedule_state("白天常驻", 13), ("active", 1.0))
        self.assertEqual(swc.get_life_schedule_state("早起干活", 14), ("normal", 0.75))

        # Non-night-owl sleepy 1..5
        self.assertEqual(swc.get_life_schedule_state("早起干活", 1), ("sleepy", 0.35))
        self.assertEqual(swc.get_life_schedule_state("白天常驻", 5), ("sleepy", 0.35))
        self.assertEqual(swc.get_life_schedule_state("", 3), ("sleepy", 0.35))

        # Normal fallback and hour clamping
        self.assertEqual(swc.get_life_schedule_state("", 15), ("normal", 0.75))
        self.assertEqual(swc.get_life_schedule_state("夜晚开荒", 99), ("active", 1.0))


class TestSelectLifeAction(unittest.TestCase):
    def test_energy_and_mood_hard_boundaries(self):
        # Low energy <= 25 forces rest_home (if has_home) else camp regardless of daytime window
        self.assertEqual(
            swc.select_life_action(12, archetype="pvper", energy=25, mood=90, has_home=True),
            "rest_home",
        )
        self.assertEqual(
            swc.select_life_action(12, archetype="pvper", energy=10, mood=90, has_home=False),
            "camp",
        )
        # Sleepy + energy <= 45 forces rest_home / camp
        self.assertEqual(
            swc.select_life_action(3, schedule_hint="早起干活", energy=45, mood=80, has_home=True),
            "rest_home",
        )
        self.assertEqual(
            swc.select_life_action(3, schedule_hint="早起干活", energy=45, mood=80, has_home=False),
            "camp",
        )
        # Low mood <= 30 with sufficient energy -> camp at night (if has_camp or no home), else social_idle
        self.assertEqual(
            swc.select_life_action(20, energy=70, mood=30, has_home=False, has_camp=False),
            "camp",
        )
        self.assertEqual(
            swc.select_life_action(20, energy=70, mood=30, has_home=True, has_camp=True),
            "camp",
        )
        self.assertEqual(
            swc.select_life_action(20, energy=70, mood=30, has_home=True, has_camp=False),
            "social_idle",
        )
        self.assertEqual(
            swc.select_life_action(14, energy=70, mood=20, has_home=False, has_camp=True),
            "social_idle",
        )

    def test_time_windows_and_archetype_routing(self):
        # Late night 23/0: non-night-owl rests; night-owl stays active
        self.assertEqual(
            swc.select_life_action(23, schedule_hint="白天常驻", energy=80, mood=80, has_home=True),
            "rest_home",
        )
        self.assertEqual(
            swc.select_life_action(0, schedule_hint="早起干活", energy=80, mood=80, has_home=False),
            "camp",
        )
        self.assertEqual(
            swc.select_life_action(23, schedule_hint="夜晚开荒", archetype="pvper", energy=80, mood=80),
            "patrol",
        )

        # Morning 06..10
        self.assertEqual(
            swc.select_life_action(8, archetype="crafter_gatherer", energy=80, mood=80),
            "workshop",
        )
        self.assertEqual(
            swc.select_life_action(8, archetype="casual_collector", energy=80, mood=80, has_home=True),
            "farm",
        )
        self.assertEqual(
            swc.select_life_action(8, class_id=1, energy=80, mood=80, has_home=False),
            "patrol",
        )
        self.assertEqual(
            swc.select_life_action(8, class_id=8, energy=80, mood=80, has_home=False),
            "camp",
        )

        # Daytime 11..17
        self.assertEqual(
            swc.select_life_action(14, island_job_key="forging", energy=80, mood=80),
            "workshop",
        )
        self.assertEqual(
            swc.select_life_action(14, archetype="casual_collector", has_home=True, energy=80, mood=80),
            "farm",
        )
        self.assertEqual(
            swc.select_life_action(14, archetype="casual_collector", has_home=False, energy=80, mood=80),
            "social_idle",
        )
        self.assertEqual(
            swc.select_life_action(14, archetype="guild_elder", energy=80, mood=80),
            "social_idle",
        )
        self.assertEqual(
            swc.select_life_action(14, archetype="raider", energy=80, mood=80),
            "patrol",
        )
        self.assertEqual(
            swc.select_life_action(14, class_id=11, energy=80, mood=80),
            "farm",
        )

        # Evening 18..22
        self.assertEqual(
            swc.select_life_action(20, archetype="crafter_gatherer", energy=80, mood=80),
            "workshop",
        )
        self.assertEqual(
            swc.select_life_action(20, archetype="guild_elder", energy=80, mood=80),
            "social_idle",
        )
        self.assertEqual(
            swc.select_life_action(20, archetype="raider", energy=80, mood=80),
            "camp",
        )
        self.assertEqual(
            swc.select_life_action(20, archetype="pvper", energy=80, mood=80, has_camp=False),
            "patrol",
        )

        # Night owl active early hours 01..03
        self.assertEqual(
            swc.select_life_action(2, schedule_hint="深夜巡游", archetype="crafter_gatherer", energy=80, mood=80),
            "workshop",
        )
        self.assertEqual(
            swc.select_life_action(2, schedule_hint="深夜巡游", archetype="world_ganker", energy=80, mood=80),
            "patrol",
        )
        self.assertEqual(
            swc.select_life_action(2, schedule_hint="深夜巡游", has_camp=True, energy=80, mood=80),
            "camp",
        )
        self.assertEqual(
            swc.select_life_action(2, schedule_hint="深夜巡游", has_camp=False, energy=80, mood=80),
            "social_idle",
        )


class TestLifePromptFormatting(unittest.TestCase):
    def test_format_life_prompt_hint_bounds_items_and_chars(self):
        self.assertEqual(swc.format_life_prompt_hint([]), "")
        self.assertEqual(swc.format_life_prompt_hint(None), "")

        events = [
            {"summary": "去家园菜园浇水打理草药和作物"},
            {"summary": "在工坊铁砧边敲打整备装备和材料"},
            {"summary": "第三条不应该出现"},
        ]
        hint = swc.format_life_prompt_hint(events, max_items=10, max_chars=500)
        self.assertTrue(hint.startswith("你最近的生活动态"))
        self.assertLessEqual(len(hint), swc.LIFE_RECALL_MAX_CHARS)
        self.assertIn("浇水打理草药", hint)
        self.assertIn("工坊铁砧", hint)
        self.assertNotIn("第三条不应该出现", hint)

        # Long summaries must be truncated within LIFE_RECALL_MAX_CHARS
        long_events = [
            {"summary": "A" * 120},
            {"summary": "B" * 120},
        ]
        long_hint = swc.format_life_prompt_hint(long_events)
        self.assertLessEqual(len(long_hint), swc.LIFE_RECALL_MAX_CHARS)
        self.assertTrue(long_hint.endswith("。"))

        # Tight custom cap respected
        tight = swc.format_life_prompt_hint(events, max_chars=48)
        self.assertLessEqual(len(tight), 48)

    def test_format_multi_bot_life_notes_bounds(self):
        events = [
            {"bot_guid": 101, "summary": "在暗月家园歇了会儿"},
            {"bot_guid": 102, "summary": "在工坊敲打装备"},
            {"bot_guid": 103, "summary": "在野外巡逻"},
        ]
        names = {101: "老铁", 102: "小花", 103: "阿强"}
        notes = swc.format_multi_bot_life_notes(events, names, max_items=5, max_chars=500)
        self.assertEqual(len(notes), swc.LIFE_RECALL_MAX_ITEMS)
        self.assertLessEqual(len("；".join(notes)), swc.LIFE_RECALL_MAX_CHARS)


class TestLifeEventPersistenceAndRecall(unittest.TestCase):
    def test_record_life_event_confirmed_only_and_validation(self):
        state = make_state()
        d = make_daemon(state)

        # Unconfirmed rejected without DB hit
        self.assertFalse(d.record_life_event(
            "life:2001:10:rest_home", 2001, "homestead_rest", "rest_home",
            "回暗月家园歇了会儿", confirmed=False,
        ))
        self.assertEqual(len(state["queries"]), 0)

        # AI / non-Lua source_origin rejected without DB hit
        for bad_origin in ("ai_reply", "chat", "llm", ""):
            self.assertFalse(d.record_life_event(
                "life:2001:11:rest_home", 2001, "homestead_rest", "rest_home",
                "AI编造的生活动态", source_origin=bad_origin, confirmed=True,
            ))
        self.assertEqual(len(state["queries"]), 0)

        # Invalid event_type, action_key, source_id, bot_guid, summary rejected
        self.assertFalse(d.record_life_event(
            "life:2001:12:bad", 2001, "ai_chat", "rest_home", "有效摘要", confirmed=True,
        ))
        self.assertFalse(d.record_life_event(
            "life:2001:13:bad", 2001, "homestead_rest", "invalid_action", "有效摘要", confirmed=True,
        ))
        self.assertFalse(d.record_life_event(
            "", 2001, "homestead_rest", "rest_home", "有效摘要", confirmed=True,
        ))
        self.assertFalse(d.record_life_event(
            "life:0:14:rest_home", 0, "homestead_rest", "rest_home", "有效摘要", confirmed=True,
        ))
        self.assertFalse(d.record_life_event(
            "life:true:15:rest_home", True, "homestead_rest", "rest_home", "有效摘要", confirmed=True,
        ))
        self.assertFalse(d.record_life_event(
            "life:2001:16:rest_home", 2001, "homestead_rest", "rest_home", "   ", confirmed=True,
        ))
        self.assertEqual(len(state["life_events"]), 0)

        # Valid Lua-confirmed event persists
        self.assertTrue(d.record_life_event(
            "life:2001:20:rest_home", 2001, "homestead_rest", "rest_home",
            "回暗月家园自己的床上歇了会儿", account_id=88, source_origin="lua_homestead", confirmed=True,
        ))
        self.assertEqual(len(state["life_events"]), 1)
        self.assertEqual(state["life_events"][0]["account_id"], 88)

    def test_record_life_event_idempotency_and_fail_open(self):
        state = make_state()
        d = make_daemon(state)

        self.assertEqual(
            d._insert_life_event(
                "life:2001:30:farm", 2001, "homestead_farm", "farm",
                "去家园菜园浇水打理草药和作物", confirmed=True,
            ),
            "inserted",
        )
        self.assertEqual(
            d._insert_life_event(
                "life:2001:30:farm", 2001, "homestead_farm", "farm",
                "去家园菜园浇水打理草药和作物", confirmed=True,
            ),
            "duplicate",
        )
        self.assertFalse(d.record_life_event(
            "life:2001:30:farm", 2001, "homestead_farm", "farm",
            "去家园菜园浇水打理草药和作物", confirmed=True,
        ))
        self.assertEqual(len(state["life_events"]), 1)

        # Duplicate via MySQL 1062 IntegrityError
        state["life_integrity_errno"] = 1062
        self.assertEqual(
            d._insert_life_event(
                "life:2001:31:farm", 2001, "homestead_farm", "farm",
                "去家园菜园浇水", confirmed=True,
            ),
            "duplicate",
        )

        # Non-1062 IntegrityError fail-open
        state["life_integrity_errno"] = 1452
        self.assertEqual(
            d._insert_life_event(
                "life:2001:32:farm", 2001, "homestead_farm", "farm",
                "去家园菜园浇水", confirmed=True,
            ),
            "error",
        )

        # Generic DB error fail-open (never raises)
        state["life_integrity_errno"] = None
        state["fail_on_life_insert"] = True
        self.assertEqual(
            d._insert_life_event(
                "life:2001:33:farm", 2001, "homestead_farm", "farm",
                "去家园菜园浇水", confirmed=True,
            ),
            "error",
        )
        self.assertFalse(d.record_life_event(
            "life:2001:34:farm", 2001, "homestead_farm", "farm",
            "去家园菜园浇水", confirmed=True,
        ))

    def test_recall_bot_life_events_bounds_filtering_and_fail_open(self):
        state = make_state()
        d = make_daemon(state)

        for idx, (akey, text) in enumerate([
            ("farm", "去家园菜园浇水打理草药"),
            ("workshop", "在工坊铁砧边敲打整备装备"),
            ("patrol", "在附近路口巡逻转了一圈"),
        ], start=1):
            self.assertTrue(d.record_life_event(
                f"life:2001:{idx}:{akey}", 2001, "life_action", akey, text, confirmed=True,
            ))

        recalled = d.recall_bot_life_events(2001, limit=5)
        self.assertEqual(len(recalled), swc.LIFE_RECALL_MAX_ITEMS)
        self.assertEqual([r["action_key"] for r in recalled], ["patrol", "workshop"])

        # Filters unconfirmed, mismatched bot_guid, duplicate source_id, disallowed action_key
        state["recall_rows"] = [
            (1, "life:2001:u1:farm", 2001, 0, 0, "homestead_farm", "farm", "未确认事件", 0, None),
            (2, "life:9999:m1:farm", 9999, 0, 0, "homestead_farm", "farm", "别的机器人", 1, None),
            (3, "life:2001:b1:bad", 2001, 0, 0, "life_action", "bad_act", "非法动作", 1, None),
            (4, "life:2001:ok1:camp", 2001, 0, 0, "camp_rest", "camp", "在营地烤火整备补给", 1, None),
            (5, "life:2001:ok1:camp", 2001, 0, 0, "camp_rest", "camp", "重复source_id", 1, None),
        ]
        filtered = d.recall_bot_life_events(2001)
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["source_id"], "life:2001:ok1:camp")

        # Invalid bot_guid returns [] without raising
        for bad_guid in (0, -5, True, "abc"):
            self.assertEqual(d.recall_bot_life_events(bad_guid), [])

        # Query failure fail-open returns []
        state["fail_on_life_recall"] = True
        self.assertEqual(d.recall_bot_life_events(2001), [])

    def test_sync_confirmed_life_events_idempotent_and_fail_open(self):
        state = make_state()
        d = make_daemon(state)
        d.record_life_event(
            "life:3001:1:rest_home", 3001, "homestead_rest", "rest_home",
            "回暗月家园歇了会儿", confirmed=True,
        )
        self.assertEqual(d.sync_confirmed_life_events(), 1)
        self.assertEqual(d.sync_confirmed_life_events(), 0)
        self.assertIn(3001, d._recent_life_cache)

        state["fail_on_life_sync"] = True
        self.assertEqual(d.sync_confirmed_life_events(), 0)


class TestV15SqlAndLuaGuardrails(unittest.TestCase):
    def _find_file(self, filename: str) -> Path:
        for candidate in (
            HERE / filename,
            HERE.parent / filename,
            HERE.parents[3] / "_life_v11_Soulcore" / "lua_scripts" / "BotHumanize" / filename,
        ):
            if candidate.exists():
                return candidate
        return HERE / filename

    def test_v15_life_sql_only_adds_standalone_tables(self):
        sql_path = self._find_file("v15_life.sql")
        self.assertTrue(sql_path.exists(), "v15_life.sql must exist")
        text = sql_path.read_text(encoding="utf-8")

        self.assertIn("CREATE TABLE IF NOT EXISTS `soulcore_bot_life_state`", text)
        self.assertIn("CREATE TABLE IF NOT EXISTS `soulcore_bot_life_events`", text)
        self.assertIn("UNIQUE KEY `uk_life_event_source` (`source_id`)", text)

        body_no_comments = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("--")
        )
        upper_body = body_no_comments.upper()
        for forbidden in ("ALTER TABLE", "DROP TABLE", "TRUNCATE", "DELETE FROM", "INSERT INTO"):
            self.assertNotIn(forbidden, upper_body, f"forbidden DDL/DML found: {forbidden}")

        statements = [s.strip() for s in body_no_comments.split(";") if s.strip()]
        self.assertEqual(len(statements), 2)
        for stmt in statements:
            self.assertRegex(stmt, r"^CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`", "SQL must only contain CREATE TABLE IF NOT EXISTS")

        created_tables = re.findall(
            r"CREATE\s+TABLE\s+IF\s+NOT\s+EXISTS\s+`([^`]+)`", body_no_comments, flags=re.IGNORECASE
        )
        self.assertEqual(created_tables, ["soulcore_bot_life_state", "soulcore_bot_life_events"])

    def test_05_bot_autonomous_life_lua_static_guardrails(self):
        lua_path = self._find_file("05_BotAutonomousLife.lua")
        self.assertTrue(lua_path.exists(), "05_BotAutonomousLife.lua must exist")
        text = lua_path.read_text(encoding="utf-8")

        # 1) 30-second bounded tick
        self.assertRegex(text, r"local\s+TICK_INTERVAL_MS\s*=\s*30000\b")
        self.assertIn("CreateLuaEvent(", text)
        self.assertIn("TICK_INTERVAL_MS, 0)", text)

        # 2) Hard per-tick cap of at most 8 bots
        self.assertRegex(text, r"local\s+MAX_BOTS_PER_TICK\s*=\s*8\b")
        self.assertIn("math.min(#rows, MAX_BOTS_PER_TICK)", text)
        self.assertIn("LIMIT %u", text)

        # 3) Never calls AI / LLM or scans all online players or spams world chat
        body_no_comments = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("--")
        )
        for forbidden in (
            "GetPlayersInWorld",
            "llm_world_outbox",
            "http://",
            "https://",
            "curl",
            "deepseek",
            "minimax",
            "openai",
            "SendWorldMessage",
            "SendBroadcastMessage",
        ):
            self.assertNotIn(forbidden.lower(), body_no_comments.lower(), f"forbidden call/token: {forbidden}")

        # 4) Integrates with existing WarbandHomesteadSim / IslandLife public APIs safely via pcall
        for expected_api in (
            "_G.SoulcoreIslandLife",
            "il.GetScheduleState",
            "il.TickAltBehavior",
            "il.MatchJobBehavior",
            "_G.SoulcoreGetHomesteadRestInfo",
            "_G.SoulcoreHomesteadBridge",
            "br.getAccountCampInfo",
            "br.isPlayerInCampOrHome",
        ):
            self.assertIn(expected_api, body_no_comments)

        # 5) Only writes confirmed=1 life events via INSERT IGNORE
        self.assertIn("INSERT IGNORE INTO soulcore_bot_life_events", body_no_comments)


if __name__ == "__main__":
    unittest.main()
