import json
import sys
import types
import unittest
from pathlib import Path
from unittest import mock


fake_mysql = types.ModuleType("mysql")
fake_connector = types.ModuleType("mysql.connector")
fake_connector.IntegrityError = type("IntegrityError", (Exception,), {"errno": 1062})
fake_mysql.connector = fake_connector
sys.modules.setdefault("mysql", fake_mysql)
sys.modules.setdefault("mysql.connector", fake_connector)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import soulcore_world_chat as swc


class Cursor:
    def __init__(self, state):
        self.state = state
        self.rowcount = 0
        self.one = None

    def execute(self, sql, params=()):
        compact = " ".join(sql.split())
        self.rowcount = 0
        self.one = None
        if compact.startswith("SELECT COALESCE(b.guid,0)"):
            self.one = self.state.get("snapshot", (0, 1, 0, 3, 0, 1, 1))
        elif "status IN ('open','executing')" in compact:
            self.one = self.state.get("active")
        elif "status='expired'" in compact:
            self.one = self.state.get("expired")
        elif compact.startswith("UPDATE soulcore_bot_commitments SET status='cancelled'"):
            self.state["cancelled"] = True
            self.rowcount = 1
        elif compact.startswith("INSERT INTO llm_world_outbox"):
            self.state["outbox"].append(params)
            self.rowcount = 1

    def fetchone(self):
        return self.one

    def close(self):
        pass


class Connection:
    def __init__(self, state):
        self.state = state

    def cursor(self):
        return Cursor(self.state)

    def is_connected(self):
        return True

    def start_transaction(self):
        pass

    def commit(self):
        pass

    def rollback(self):
        pass


def active_row(cid=7, kind="lfg_real", meta=None):
    return (cid, kind, "open", 0, 0, "", 0, 0, 0, 0, 0, 0,
            json.dumps(meta or {"dg": "黑石深渊", "min_lv": 52}, ensure_ascii=False))


class TestRecruitmentBlocker(unittest.TestCase):
    def test_three_to_five_stays_open_then_closes(self):
        self.assertEqual(swc.recruitment_blocker((11, 1, 0, 3, 0, 1, 1)), ("", False))
        self.assertEqual(swc.recruitment_blocker((11, 1, 0, 5, 0, 1, 1)), ("刚满了", True))

    def test_leader_change_closes(self):
        self.assertEqual(swc.recruitment_blocker((11, 0, 0, 3, 0, 1, 1)), ("我现在不是队长了", True))

    def test_offline_closes(self):
        self.assertEqual(swc.recruitment_blocker((11, 1, 0, 3, 0, 1, 0)), ("人不在线了", True))

    def test_completed_quest_closes(self):
        self.assertEqual(swc.recruitment_blocker((11, 1, 0, 3, 0, 0, 1)), ("这个任务我已经不做了", True))

    def test_same_party_keeps_ad(self):
        self.assertEqual(swc.recruitment_blocker((11, 1, 0, 3, 11, 1, 1)), ("咱俩已经在一队了", False))

    def test_group_type_and_expected_group(self):
        self.assertEqual(swc.recruitment_blocker((11, 1, 2, 3, 0, 1, 1)), ("现在这个队不能直接拉人了", True))
        self.assertEqual(swc.recruitment_blocker((12, 1, 0, 3, 0, 1, 1), expected_group=11), ("刚才那队散了", True))


class TestExpiredRecruitment(unittest.TestCase):
    def setUp(self):
        self.state = {"snapshot": (11, 1, 0, 3, 0, 1, 1), "active": None,
                      "expired": active_row(), "outbox": [], "cancelled": False}
        with mock.patch.object(swc, "load_env", return_value={}), \
             mock.patch.object(swc, "parse_llm_conf", return_value={}):
            self.daemon = swc.WorldChatDaemon()
        self.daemon._conn = Connection(self.state)
        self.daemon.lfg_holds = {}
        self.daemon.lfg_hold_cids = {}

    def test_expired_explicit_apply_is_explained_and_not_invited(self):
        handled = self.daemon._try_handle_commitment_whisper(
            2001, "机器人", 60, 1001, "玩家", 60, 0, "组我一个", False, lfg_intent="apply"
        )
        self.assertTrue(handled)
        self.assertEqual(len(self.state["outbox"]), 1)
        self.assertNotEqual(self.state["outbox"][0][1], "group_invite")

    def test_active_ad_remains_available(self):
        self.state["active"] = active_row()
        self.state["expired"] = None
        handled = self.daemon._try_handle_commitment_whisper(
            2001, "机器人", 60, 1001, "玩家", 60, 0, "还缺吗", True, lfg_intent="inquiry"
        )
        self.assertTrue(handled)
        self.assertEqual(self.state["outbox"][0][1], "whisper")


if __name__ == "__main__":
    unittest.main()
