import json
import sys
import time
import types
from pathlib import Path
import unittest
from unittest import mock

# Offline mock for mysql.connector before importing soulcore_world_chat
_fake_mysql = types.ModuleType("mysql")
_fake_connector = types.ModuleType("mysql.connector")


class _FakeIntegrityError(Exception):
    def __init__(self, msg="", errno=1062):
        super().__init__(msg)
        self.errno = errno


def _blocked_connect(*args, **kwargs):
    raise AssertionError("Offline test must not open real MySQL connections")


_fake_connector.connect = _blocked_connect
_fake_connector.IntegrityError = _FakeIntegrityError
_fake_mysql.connector = _fake_connector
sys.modules["mysql"] = _fake_mysql
sys.modules["mysql.connector"] = _fake_connector

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE / "tools"))
import soulcore_world_chat as swc  # noqa: E402


class FakeCursor:
    def __init__(self, state):
        self.state = state
        self.rowcount = 0
        self._one = None
        self._all = []

    def execute(self, sql, params=None):
        sql_s = " ".join(sql.split())
        params = params or ()
        self.rowcount = 0
        self._one = None
        self._all = []

        if sql_s.startswith("SELECT COALESCE(b.guid,0)"):
            self._one = self.state.get("party", (0, 0, 0, 1, 0, 1, 1))
            return

        if sql_s.startswith("UPDATE soulcore_bot_commitments SET status='cancelled'"):
            for c in self.state["commitments"]:
                if c["id"] == params[0] and c["status"] == "open":
                    c["status"] = "cancelled"
                    self.rowcount = 1
            return

        if sql_s.startswith("INSERT INTO llm_world_outbox"):
            if len(params) == 10:
                priority, action_type, reply_ch, bot_guid, target_guid, message, emote_text, action_args, followup_policy, delay_s = params
                self.state["outbox"].append({
                    "priority": priority,
                    "action_type": action_type,
                    "reply_channel": reply_ch,
                    "bot_guid": bot_guid,
                    "target_guid": target_guid,
                    "message": message,
                    "emote_text": emote_text,
                    "action_args": action_args,
                    "followup_policy": followup_policy,
                    "delay_s": delay_s,
                })
            else:
                priority, action_type, bot_guid, target_guid, message, delay_s = params
                self.state["outbox"].append({
                    "priority": priority,
                    "action_type": action_type,
                    "bot_guid": bot_guid,
                    "target_guid": target_guid,
                    "message": message,
                    "delay_s": delay_s,
                })
            self.rowcount = 1
            return

        if "FROM soulcore_bot_commitments" in sql_s and "WHERE bot_guid=%s" in sql_s:
            bguid, team = int(params[0]), int(params[1])
            matches = [
                c for c in self.state["commitments"]
                if c["bot_guid"] == bguid
                and c["team"] == team
                and c["status"] in ("open", "executing")
            ]
            if matches:
                c = max(matches, key=lambda x: x["id"])
                if "SELECT kind, item_name" in sql_s:
                    self._one = (
                        c["kind"],
                        c.get("item_name", ""),
                        c.get("item_count", 0),
                        c.get("total_price_copper", 0),
                        c.get("ad_text", ""),
                    )
                else:
                    self._one = (
                        c["id"],
                        c["kind"],
                        c["status"],
                        c.get("target_player_guid", 0),
                        c.get("item_entry", 0),
                        c.get("item_name", ""),
                        c.get("item_count", 0),
                        c.get("unit_price_copper", 0),
                        c.get("total_price_copper", 0),
                        c.get("quest_id", 0),
                        c.get("zone_id", 0),
                        c.get("guild_id", 0),
                        c.get("meta_json", ""),
                    )
            return

        if sql_s.startswith("UPDATE soulcore_bot_commitments SET status='executing'"):
            if len(params) == 4:
                pguid, pname, bguid, team = int(params[0]), str(params[1]), int(params[2]), int(params[3])
                for c in reversed(self.state["commitments"]):
                    if c["bot_guid"] == bguid and c["team"] == team and c["status"] == "open":
                        c["status"] = "executing"
                        c["target_player_guid"] = pguid
                        c["target_player_name"] = pname
                        self.rowcount = 1
                        break
            else:
                pguid, pname, cid = int(params[0]), str(params[1]), int(params[2])
                for c in self.state["commitments"]:
                    if c["id"] == cid and c["status"] == "open":
                        c["status"] = "executing"
                        c["target_player_guid"] = pguid
                        c["target_player_name"] = pname
                        self.rowcount = 1
                        break
            return

        if sql_s.startswith("UPDATE soulcore_bot_commitments SET status='expired'"):
            return

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)

    def close(self):
        return None


class FakeConnection:
    def __init__(self, state):
        self.state = state

    def is_connected(self):
        return True

    def start_transaction(self):
        return None

    def commit(self):
        return None

    def rollback(self):
        return None

    def cursor(self):
        return FakeCursor(self.state)


def make_whisper_row(
    msg,
    *,
    pguid=1001,
    pname="测试玩家",
    team=0,
    plv=60,
    bguid=2001,
    bname="测试机器人",
    blv=60,
    b_combat=0,
    b_inst=0,
    b_grp=0,
    bzone=1519,
):
    return (
        1, "whisper", pguid, pname, team, plv, bzone, 0,
        bguid, bname, b_combat, b_inst, b_grp, blv, bzone, msg, "{}",
    )


class TestClassifyLfgWhisper(unittest.TestCase):
    def test_apply_short_confirm_tokens(self):
        for msg in ("1", "+++", "++", "+1", "+++1", "＋＋＋", "  1  ", "+++!", "去", "进组"):
            with self.subTest(msg=msg):
                self.assertEqual(swc.classify_lfg_whisper(msg), "apply")

    def test_apply_explicit_and_polite_requests(self):
        cases = (
            "组我一个？",
            "组我一个?",
            "组我",
            "拉我一下",
            "求组",
            "60牧师能去不",
            "60牧师能去不？",
            "60级奶骑能进吗",
            "60牧师要吗",
            "60牧师",
            "防战可以去吗",
            "|cffa335ee|Hitem:12345::::::::60:::::|h[测试装备]|h|r 组我一个？",
        )
        for msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(swc.classify_lfg_whisper(msg), "apply")

    def test_inquiry_without_applying(self):
        cases = (
            "奶还缺吗",
            "奶还缺吗？",
            "还缺人吗",
            "还有坑吗",
            "满了吗",
            "几级能去",
            "什么本",
            "缺T吗",
        )
        for msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(swc.classify_lfg_whisper(msg), "inquiry")

    def test_decline_and_negation(self):
        cases = (
            "不去了",
            "不用组",
            "别拉我",
            "算了",
            "有队了",
            "密错了",
            "发错了",
            "没空",
            "不要组我",
            "不去 1",
            "要下线了",
        )
        for msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(swc.classify_lfg_whisper(msg), "decline")

    def test_bare_level_numbers_are_other(self):
        for msg in ("18", "25", "60", "61", "70", "80", "10", "55级"):
            with self.subTest(msg=msg):
                self.assertEqual(swc.classify_lfg_whisper(msg), "other")

    def test_unrelated_trade_and_utility_are_other(self):
        cases = (
            "收一组矿 多少钱",
            "买矿 1组",
            "卖布 交易我",
            "交易一组矿，多少钱",
            "附魔铜锭什么价",
            "开个门去达拉然",
            "传送门多少钱",
            "入会拉我",
            "加好友",
        )
        for msg in cases:
            with self.subTest(msg=msg):
                self.assertEqual(swc.classify_lfg_whisper(msg), "other")


class TestHandleWhisperAutonomousLfgOffline(unittest.TestCase):
    def setUp(self):
        self.db_state = {"outbox": [], "commitments": []}
        with mock.patch.object(swc, "load_env", return_value={}), \
             mock.patch.object(swc, "parse_llm_conf", return_value={}):
            self.daemon = swc.WorldChatDaemon()
        self.daemon._conn = FakeConnection(self.db_state)
        self.daemon.last_expire_sweep = time.monotonic()
        self.daemon._get_bot_rich_profile = mock.Mock(return_value={
            "level": 60, "race_zh": "人类", "class_zh": "战士", "zone_zh": "暴风城",
            "archetype": "dungeoneer", "archetype_label": "副本党", "skill_label": "熟练",
            "sub_tags": "稳健", "speaking_style": "简短", "persona_tag": "", "signature_quirk": "",
        })
        self.daemon._get_player_bot_bond = mock.Mock(return_value={"befriended": True, "affinity": 20, "dungeons_together": 1})
        self.daemon._get_player_race_zh = mock.Mock(return_value="人类")
        self.daemon._recent_bot_utterances = mock.Mock(return_value=[])
        self.daemon._bond_prompt_hint = mock.Mock(return_value="")
        self.daemon.recall_memory_events = mock.Mock(return_value=[])
        self.daemon.recall_bot_life_events = mock.Mock(return_value=[])

    def _add_lfg_hold(self, bguid=2001, dg="黑石深渊", min_lv=52, max_lv=60):
        self.daemon.lfg_holds[bguid] = (time.monotonic() + 90.0, dg, min_lv, max_lv)

    def _add_lfg_commitment(self, cid=101, bguid=2001, team=0, dg="黑石深渊", min_lv=52):
        self.db_state["commitments"].append({
            "id": cid, "kind": "lfg_real", "status": "open", "team": team,
            "bot_guid": bguid, "target_player_guid": 0,
            "ad_text": f"[{dg}] 4=1来个奶，密我1",
            "meta_json": json.dumps({"dg": dg, "min_lv": min_lv}, ensure_ascii=False),
        })

    def test_lfg_context_fed_to_autonomous_brain_and_transitions_commitment_on_invite(self):
        self._add_lfg_commitment(cid=101, bguid=2001, dg="黑石深渊", min_lv=52)
        self._add_lfg_hold(bguid=2001, dg="黑石深渊", min_lv=52)

        with mock.patch.object(
            swc, "call_llm",
            return_value='{"reply_channel":"whisper","speech":"60牧师正好缺你，这就拉","action":"group_invite","args":{}}',
        ) as mock_llm:
            self.daemon._handle_whisper(make_whisper_row("60牧师能去不", plv=60))

        self.assertIn("黑石深渊", mock_llm.call_args.args[1])
        self.assertEqual(len(self.db_state["outbox"]), 1)
        self.assertEqual(self.db_state["outbox"][0]["action_type"], "group_invite")
        self.assertEqual(self.db_state["outbox"][0]["message"], "60牧师正好缺你，这就拉")
        self.assertEqual(self.db_state["commitments"][0]["status"], "executing")
        self.assertEqual(self.db_state["commitments"][0]["target_player_guid"], 1001)
        self.assertNotIn(2001, self.daemon.lfg_holds)

    def test_lfg_inquiry_keeps_hold_and_commitment_open_when_ai_only_chats(self):
        self._add_lfg_commitment(cid=101, bguid=2001, dg="黑石深渊", min_lv=52)
        self._add_lfg_hold(bguid=2001, dg="黑石深渊")

        with mock.patch.object(
            swc, "call_llm",
            return_value='{"reply_channel":"whisper","speech":"还缺个奶呢，要来吱一声","action":"none","args":{}}',
        ):
            self.daemon._handle_whisper(make_whisper_row("奶还缺吗", plv=60))

        self.assertEqual(len(self.db_state["outbox"]), 1)
        self.assertEqual(self.db_state["outbox"][0]["action_type"], "whisper")
        self.assertEqual(self.db_state["commitments"][0]["status"], "open")
        self.assertIn(2001, self.daemon.lfg_holds)

    def test_low_level_or_unrelated_message_follows_ai_decision_without_forced_invite(self):
        self._add_lfg_hold(dg="黑石深渊", min_lv=52, max_lv=60)
        with mock.patch.object(
            swc, "call_llm",
            return_value='{"reply_channel":"whisper","speech":"黑石深渊得52级起步，你先练练级","action":"none","args":{}}',
        ) as mock_llm:
            self.daemon._handle_whisper(make_whisper_row("1", plv=30))

        self.assertEqual(self.db_state["outbox"][0]["action_type"], "whisper")
        self.assertNotEqual(self.db_state["outbox"][0]["action_type"], "group_invite")
        self.assertIn(2001, self.daemon.lfg_holds)
        mock_llm.assert_called_once()


if __name__ == "__main__":
    unittest.main()
