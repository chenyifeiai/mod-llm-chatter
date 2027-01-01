import datetime
import json
import math
import sys
import time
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


class EconomyFakeCursor:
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

        if compact.startswith("INSERT IGNORE INTO soulcore_bot_economy_events"):
            if self.state.get("fail_on_economy_insert"):
                raise RuntimeError("economy insert failed")
            if self.state.get("economy_integrity_errno") is not None:
                raise _make_integrity_error(
                    "economy integrity error",
                    self.state["economy_integrity_errno"],
                )
            (
                etype, bguid, pguid, skind, sid,
                i_entry, i_name, i_cnt, u_price, t_price,
                svc_key, s_id, summary,
            ) = params
            uk = (str(etype), str(skind), str(sid))
            if uk in self.state["economy_unique_keys"]:
                self.rowcount = 0
                return
            self.state["economy_unique_keys"].add(uk)
            self.state["economy_events"].append({
                "event_type": str(etype),
                "bot_guid": int(bguid),
                "player_guid": int(pguid),
                "source_kind": str(skind),
                "source_id": str(sid),
                "item_entry": int(i_entry),
                "item_name": str(i_name),
                "item_count": int(i_cnt),
                "unit_price_copper": int(u_price),
                "total_price_copper": int(t_price),
                "service_key": str(svc_key),
                "skill_id": int(s_id),
                "summary": str(summary),
            })
            self.rowcount = 1
            return

        if compact.startswith("INSERT IGNORE INTO soulcore_bot_memory_events"):
            bguid, oguid, etype, summary, imp, skind, sid = params
            uk = (int(bguid), int(oguid), str(etype), str(skind), str(sid))
            if uk in self.state["memory_unique_keys"]:
                self.rowcount = 0
                return
            self.state["memory_unique_keys"].add(uk)
            self.state["memory_events"].append({
                "bot_guid": int(bguid),
                "other_guid": int(oguid),
                "event_type": str(etype),
                "summary": str(summary),
                "source_kind": str(skind),
                "source_id": str(sid),
            })
            self.rowcount = 1
            return

        if compact.startswith("INSERT IGNORE INTO soulcore_bot_bond_events"):
            bguid, oguid, etype, skind, sid = params[:5]
            uk = (int(bguid), int(oguid), str(etype), str(skind), str(sid))
            if uk in self.state["bond_unique_keys"]:
                self.rowcount = 0
                return
            self.state["bond_unique_keys"].add(uk)
            self.state["bond_events"].append(uk)
            self.rowcount = 1
            return

        if compact.startswith("INSERT INTO bot_social_bond"):
            self.rowcount = 1
            return

        if "FROM character_inventory ci" in compact:
            if self.state.get("fail_on_inventory"):
                raise RuntimeError("inventory query failed")
            bguid, ientry = int(params[0]), int(params[1])
            cnt = self.state.get("inventory", {}).get((bguid, ientry), 0)
            self._one = (cnt,)
            return

        if "FROM llm_world_outbox WHERE action_type=%s" in compact:
            if self.state.get("fail_on_outbox_check"):
                raise RuntimeError("outbox check failed")
            pending = self.state.get("pending_outbox", [])
            if len(params) == 3:
                atype, bguid, tguid = str(params[0]), int(params[1]), int(params[2])
                matched = [
                    r for r in pending
                    if r[0] == atype and r[1] == bguid and r[2] == tguid
                ]
            else:
                atype, bguid, tguid, msg = str(params[0]), int(params[1]), int(params[2]), str(params[3])
                matched = [
                    r for r in pending
                    if r[0] == atype and r[1] == bguid and r[2] == tguid and r[3] == msg
                ]
            self._one = (len(matched),)
            return

        if "FROM soulcore_bot_commitments WHERE status='fulfilled'" in compact:
            self._all = list(self.state.get("fulfilled_commitments", []))
            return

        if "FROM llm_world_outbox o WHERE o.status='delivered'" in compact:
            self._all = list(self.state.get("delivered_outbox", []))
            return

        if "FROM llm_world_outbox o WHERE o.status IN ('skipped', 'expired')" in compact:
            self._all = list(self.state.get("failed_social_outbox", []))
            return

        if "FROM soulcore_bot_trade_daily" in compact:
            if self.state.get("fail_on_daily_trade"):
                raise RuntimeError("daily trade query failed")
            pguid = int(params[0])
            self._one = self.state.get("daily_trade", {}).get(pguid)
            return

        if compact.startswith("INSERT INTO llm_world_outbox"):
            if self.state.get("fail_on_outbox_insert"):
                raise RuntimeError("outbox insert failed")
            priority, atype, bguid, tguid, msg, delay_s = params
            oid = int(self.state.get("next_outbox_id", 1000))
            self.state["next_outbox_id"] = oid + 1
            rec = {
                "id": oid,
                "priority": int(priority),
                "action_type": str(atype),
                "bot_guid": int(bguid),
                "target_guid": int(tguid),
                "message": str(msg),
                "delay_s": int(delay_s),
                "status": "pending",
            }
            self.state["enqueued_outbox"].append(rec)
            self.state["outbox_rows_by_id"][oid] = rec
            if str(atype) in ("social", "gift_gold", "whisper"):
                self.state["pending_outbox"].append((str(atype), int(bguid), int(tguid), str(msg)))
            self.lastrowid = oid
            self.rowcount = 1
            return

        if compact.startswith("UPDATE llm_world_outbox SET status='skipped'"):
            bguid, pguid = int(params[0]), int(params[1])
            cnt = 0
            for rec in self.state["outbox_rows_by_id"].values():
                if (
                    rec["bot_guid"] == bguid
                    and rec["target_guid"] == pguid
                    and rec["status"] == "pending"
                    and rec["action_type"] in ("social", "gift_gold")
                ):
                    rec["status"] = "skipped"
                    cnt += 1
            self.state["pending_outbox"] = [
                r for r in self.state["pending_outbox"]
                if not (r[0] in ("social", "gift_gold") and r[1] == bguid and r[2] == pguid)
            ]
            self.rowcount = cnt
            return

        if compact.startswith("INSERT INTO soulcore_bot_service_holds"):
            if self.state.get("fail_on_service_hold_insert"):
                raise RuntimeError("service hold insert failed")
            if self.state.get("service_hold_integrity_errno") is not None:
                raise _make_integrity_error(
                    "service hold integrity error",
                    self.state["service_hold_integrity_errno"],
                )
            bguid, active_bguid, pguid, skey, ttl = (
                int(params[0]), int(params[1]), int(params[2]), str(params[3]), int(params[4])
            )
            for h in self.state["service_holds_db"].values():
                if h["active_bot_guid"] == active_bguid and h["status"] == "active":
                    raise _make_integrity_error("duplicate active_bot_guid", 1062)
            hid = int(self.state.get("next_hold_id", 1))
            self.state["next_hold_id"] = hid + 1
            self.state["service_holds_db"][hid] = {
                "id": hid,
                "bot_guid": bguid,
                "active_bot_guid": active_bguid,
                "player_guid": pguid,
                "service_key": skey,
                "status": "active",
                "outbox_id": 0,
                "expires_at_mono": time.monotonic() + ttl,
                "expired": False,
            }
            self.lastrowid = hid
            self.rowcount = 1
            return

        if "SELECT player_guid, service_key FROM soulcore_bot_service_holds" in compact:
            bguid = int(params[0])
            for h in self.state["service_holds_db"].values():
                if h["active_bot_guid"] == bguid and h["status"] == "active":
                    self._one = (h["player_guid"], h["service_key"])
                    break
            return

        if compact.startswith("UPDATE soulcore_bot_service_holds SET outbox_id=%s WHERE id=%s AND status='active'"):
            if self.state.get("fail_on_service_hold_bind"):
                raise RuntimeError("service hold bind failed")
            oid, hid = int(params[0]), int(params[1])
            h = self.state["service_holds_db"].get(hid)
            if h and h["status"] == "active":
                h["outbox_id"] = oid
                self.rowcount = 1
            return

        if compact.startswith("UPDATE soulcore_bot_service_holds SET status='expired', active_bot_guid=NULL"):
            if self.state.get("fail_on_service_hold_expire"):
                raise RuntimeError("service hold expire failed")
            now = time.monotonic()
            bguid = int(params[0]) if len(params) == 1 else 0
            cnt = 0
            for h in self.state["service_holds_db"].values():
                if h["status"] != "active":
                    continue
                if bguid > 0 and h["bot_guid"] != bguid:
                    continue
                if h.get("expired") or float(h.get("expires_at_mono", now + 60)) <= now:
                    h["status"] = "expired"
                    h["active_bot_guid"] = None
                    cnt += 1
            self.rowcount = cnt
            return

        if compact.startswith("UPDATE soulcore_bot_service_holds SET status=%s, active_bot_guid=NULL"):
            if self.state.get("fail_on_service_hold_release"):
                raise RuntimeError("service hold release failed")
            eff_status = str(params[0])
            cnt = 0
            for h in self.state["service_holds_db"].values():
                if h["status"] != "active":
                    continue
                matched = False
                if "WHERE id=%s AND status='active'" in compact:
                    matched = h["id"] == int(params[1])
                elif "WHERE outbox_id=%s AND status='active'" in compact:
                    matched = h["outbox_id"] == int(params[1])
                elif "WHERE bot_guid=%s AND player_guid=%s AND service_key=%s AND status='active'" in compact:
                    matched = (
                        h["bot_guid"] == int(params[1])
                        and h["player_guid"] == int(params[2])
                        and h["service_key"] == str(params[3])
                    )
                elif "WHERE bot_guid=%s AND player_guid=%s AND status='active'" in compact:
                    matched = h["bot_guid"] == int(params[1]) and h["player_guid"] == int(params[2])
                elif "WHERE bot_guid=%s AND status='active'" in compact:
                    matched = h["bot_guid"] == int(params[1])
                if matched:
                    h["status"] = eff_status
                    h["active_bot_guid"] = None
                    cnt += 1
            self.rowcount = cnt
            return

        if "FROM soulcore_bot_service_holds h LEFT JOIN llm_world_outbox o" in compact:
            if self.state.get("fail_on_service_hold_recover"):
                raise RuntimeError("service hold recover failed")
            if self.state.get("recover_rows") is not None:
                self._all = list(self.state["recover_rows"])
                return
            now = time.monotonic()
            rows = []
            for h in self.state["service_holds_db"].values():
                if h["status"] != "active" or h.get("expired"):
                    continue
                remain_s = int(round(float(h.get("expires_at_mono", now)) - now))
                if remain_s <= 0:
                    continue
                o = self.state["outbox_rows_by_id"].get(h["outbox_id"])
                ostatus = o["status"] if o else None
                rows.append((
                    h["id"], h["bot_guid"], h["player_guid"], h["service_key"],
                    h["outbox_id"], remain_s, ostatus,
                ))
            self._all = rows
            return

    def fetchone(self):
        return self._one

    def fetchall(self):
        return list(self._all)

    def close(self):
        pass


class EconomyFakeConn:
    def __init__(self, state):
        self.state = state
        self.autocommit = True

    def is_connected(self):
        return True

    def cursor(self):
        return EconomyFakeCursor(self.state)

    def commit(self):
        pass

    def rollback(self):
        self.state["rollbacks"] = self.state.get("rollbacks", 0) + 1


def make_daemon(state):
    d = swc.WorldChatDaemon.__new__(swc.WorldChatDaemon)
    d._conn = EconomyFakeConn(state)
    d.conn = lambda: d._conn
    d.cfg = {}
    d.service_cd = {}
    d.active_service_holds = {}
    d.service_holds = {}
    return d


def make_state(**overrides):
    state = {
        "queries": [],
        "economy_events": [],
        "economy_unique_keys": set(),
        "memory_events": [],
        "memory_unique_keys": set(),
        "bond_events": [],
        "bond_unique_keys": set(),
        "inventory": {},
        "pending_outbox": [],
        "enqueued_outbox": [],
        "outbox_rows_by_id": {},
        "next_outbox_id": 1000,
        "fulfilled_commitments": [],
        "delivered_outbox": [],
        "failed_social_outbox": [],
        "daily_trade": {},
        "service_holds_db": {},
        "next_hold_id": 1,
        "recover_rows": None,
        "rollbacks": 0,
    }
    state.update(overrides)
    return state


class TestTradePriceAndBounds(unittest.TestCase):
    def test_validate_trade_price_valid_boundaries(self):
        self.assertEqual(swc.validate_trade_price(100, 1, 100), (True, ""))
        self.assertEqual(
            swc.validate_trade_price(
                swc.ECONOMY_MAX_UNIT_COPPER, 1, swc.ECONOMY_MAX_UNIT_COPPER
            ),
            (True, ""),
        )
        self.assertEqual(
            swc.validate_trade_price(25000, 200, swc.ECONOMY_MAX_TOTAL_COPPER),
            (True, ""),
        )
        self.assertEqual(swc.validate_trade_price(5000, 10), (True, ""))

    def test_validate_trade_price_rejects_bad_types_and_non_finite(self):
        for bad_unit in (True, False, None, "abc", float("nan"), float("inf"), float("-inf")):
            ok, reason = swc.validate_trade_price(bad_unit, 1)
            self.assertFalse(ok, f"expected reject for unit={bad_unit!r}")
            self.assertTrue(reason)

        for bad_cnt in (True, False, None, "x", float("nan"), float("inf")):
            ok, reason = swc.validate_trade_price(1000, bad_cnt)
            self.assertFalse(ok, f"expected reject for count={bad_cnt!r}")
            self.assertTrue(reason)

        for bad_tot in (True, False, "bad", float("nan"), float("inf")):
            ok, reason = swc.validate_trade_price(1000, 2, bad_tot)
            self.assertFalse(ok, f"expected reject for total={bad_tot!r}")
            self.assertTrue(reason)

    def test_validate_trade_price_rejects_out_of_bounds_and_mismatch(self):
        self.assertEqual(swc.validate_trade_price(1000, 0, 0), (False, "invalid_count"))
        self.assertEqual(swc.validate_trade_price(1000, -1, -1000), (False, "invalid_count"))
        self.assertEqual(swc.validate_trade_price(1000, 201, 201000), (False, "invalid_count"))

        self.assertEqual(swc.validate_trade_price(99, 1, 99), (False, "unit_out_of_bounds"))
        self.assertEqual(
            swc.validate_trade_price(swc.ECONOMY_MAX_UNIT_COPPER + 1, 1),
            (False, "unit_out_of_bounds"),
        )

        # Total exceeds max_total (both explicit and implicit)
        self.assertEqual(
            swc.validate_trade_price(1000000, 6, 6000000),
            (False, "total_out_of_bounds"),
        )
        self.assertEqual(
            swc.validate_trade_price(1000000, 6),
            (False, "total_out_of_bounds"),
        )
        self.assertEqual(
            swc.validate_trade_price(1000, 2, 0),
            (False, "total_out_of_bounds"),
        )
        self.assertEqual(
            swc.validate_trade_price(1000, 2, 2500),
            (False, "total_mismatch"),
        )

    def test_estimate_item_and_buy_unit_price_clamping(self):
        d = make_daemon(make_state())

        # Sell price estimation with AH median, extremes, and invalid AH values
        p_mid = d._estimate_item_unit_price(1001, sell_price=500, quality=2, ah_prices={1001: 4500})
        self.assertGreaterEqual(p_mid, 1000)
        self.assertLessEqual(p_mid, 25000)

        p_huge = d._estimate_item_unit_price(1001, sell_price=100000, quality=4, ah_prices={1001: 999999999})
        self.assertLessEqual(p_huge, swc.ECONOMY_MAX_UNIT_COPPER)

        p_low = d._estimate_item_unit_price(1001, sell_price=10, quality=1, ah_prices={1001: 1})
        self.assertGreaterEqual(p_low, swc.ECONOMY_MIN_UNIT_COPPER)

        p_nan = d._estimate_item_unit_price(1001, sell_price=500, quality=3, ah_prices={1001: float("nan")})
        p_bool = d._estimate_item_unit_price(1001, sell_price=500, quality=3, ah_prices={1001: True})
        self.assertEqual(p_nan, p_bool)
        self.assertGreaterEqual(p_nan, 1000)

        # Buy price estimation: 90% AH median clamped between floor (fb//2) and hard_cap/global cap
        b_ah = d._estimate_buy_unit_price(2001, fallback_u=2000, hard_cap=10000, ah_prices={2001: 5000})
        self.assertEqual(b_ah, swc.round_clean_copper(4500))

        b_floor = d._estimate_buy_unit_price(2001, fallback_u=2000, hard_cap=10000, ah_prices={2001: 100})
        self.assertGreaterEqual(b_floor, 1000)

        b_cap = d._estimate_buy_unit_price(
            2001, fallback_u=2000, hard_cap=99999999, ah_prices={2001: 99999999}
        )
        self.assertLessEqual(b_cap, swc.ECONOMY_MAX_UNIT_COPPER)

        b_invalid = d._estimate_buy_unit_price(2001, fallback_u=2000, hard_cap=10000, ah_prices={2001: float("inf")})
        self.assertEqual(b_invalid, swc.round_clean_copper(2000))


class TestInventoryAndSkillGuards(unittest.TestCase):
    def test_verify_bot_sell_inventory_bounds_and_fail_open(self):
        state = make_state(inventory={(2001, 2589): 10})
        d = make_daemon(state)

        self.assertEqual(d._verify_bot_sell_inventory(2001, 2589, 5), (True, 10))
        self.assertEqual(d._verify_bot_sell_inventory(2001, 2589, 10), (True, 10))
        self.assertEqual(d._verify_bot_sell_inventory(2001, 2589, 11), (False, 10))
        self.assertEqual(d._verify_bot_sell_inventory(2001, 9999, 1), (False, 0))

        # Invalid arguments fail closed
        self.assertEqual(d._verify_bot_sell_inventory(0, 2589, 1), (False, 0))
        self.assertEqual(d._verify_bot_sell_inventory(2001, 0, 1), (False, 0))
        self.assertEqual(d._verify_bot_sell_inventory(2001, 2589, 0), (False, 0))
        self.assertEqual(d._verify_bot_sell_inventory("bad", 2589, 1), (False, 0))

        # DB failure must fail-open so Lua performs authoritative in-world check
        state["fail_on_inventory"] = True
        self.assertEqual(d._verify_bot_sell_inventory(2001, 2589, 5), (True, None))

    def test_can_bot_perform_skill_service_matrix(self):
        self.assertEqual(swc.can_bot_perform_skill_service("water", 8, 10, 0), (True, ""))
        self.assertEqual(swc.can_bot_perform_skill_service("portal_sw", 8, 40, 0), (True, ""))
        self.assertEqual(swc.can_bot_perform_skill_service("portal_org", 8, 60, 1), (True, ""))
        self.assertEqual(swc.can_bot_perform_skill_service("stamina", 5, 1, 1), (True, ""))
        self.assertEqual(swc.can_bot_perform_skill_service("mark", 11, 1, 0), (True, ""))

        # Wrong class, low level, wrong faction, unknown service
        self.assertFalse(swc.can_bot_perform_skill_service("water", 1, 60, 0)[0])
        self.assertFalse(swc.can_bot_perform_skill_service("water", 8, 3, 0)[0])
        self.assertFalse(swc.can_bot_perform_skill_service("portal_sw", 8, 39, 0)[0])
        self.assertFalse(swc.can_bot_perform_skill_service("portal_sw", 8, 60, 1)[0])
        self.assertFalse(swc.can_bot_perform_skill_service("portal_org", 8, 60, 0)[0])
        self.assertFalse(swc.can_bot_perform_skill_service("unknown_svc", 8, 60, 0)[0])

    def test_has_pending_outbox_and_fail_open(self):
        state = make_state(pending_outbox=[("social", 2001, 1001, "water")])
        d = make_daemon(state)

        self.assertTrue(d._has_pending_outbox("social", 2001, 1001))
        self.assertTrue(d._has_pending_outbox("social", 2001, 1001, "water"))
        self.assertFalse(d._has_pending_outbox("social", 2001, 1001, "food"))
        self.assertFalse(d._has_pending_outbox("gift_gold", 2001, 1001))

        state["fail_on_outbox_check"] = True
        self.assertFalse(d._has_pending_outbox("social", 2001, 1001, "water"))


class TestEconomyEventsAndSync(unittest.TestCase):
    def test_record_economy_event_confirmed_only_and_validation(self):
        state = make_state()
        d = make_daemon(state)

        # Unconfirmed event must be rejected without touching DB
        self.assertFalse(d.record_economy_event(
            "trade_sell", 2001, 1001,
            source_kind="commitment", source_id="c-1",
            item_entry=2589, item_name="亚麻布", item_count=5,
            unit_price_copper=500, total_price_copper=2500,
            confirmed=False,
        ))
        self.assertEqual(len(state["economy_events"]), 0)
        self.assertEqual(len(state["queries"]), 0)

        # Disallowed event type (e.g. AI reply), missing source_id, bad GUIDs rejected
        self.assertFalse(d.record_economy_event(
            "ai_reply", 2001, 1001, source_kind="chat", source_id="m-1", confirmed=True,
        ))
        self.assertFalse(d.record_economy_event(
            "gift_gold", 2001, 1001, source_kind="outbox", source_id="", confirmed=True,
        ))
        self.assertFalse(d.record_economy_event(
            "gift_gold", 2001, 2001, source_kind="outbox", source_id="o-self", confirmed=True,
        ))
        self.assertFalse(d.record_economy_event(
            "trade_sell", 2001, 1001, source_kind="commitment", source_id="c-zero",
            item_count=0, total_price_copper=1000, confirmed=True,
        ))
        self.assertFalse(d.record_economy_event(
            "skill_service", 2001, 1001, source_kind="outbox", source_id="o-badsvc",
            service_key="fake_spell", confirmed=True,
        ))
        self.assertEqual(len(state["economy_events"]), 0)

        # Valid confirmed events: trade_sell derives unit price if omitted; gift_gold defaults 10000
        self.assertTrue(d.record_economy_event(
            "trade_sell", 2001, 1001,
            source_kind="commitment", source_id="c-10",
            item_entry=2589, item_name="亚麻布", item_count=5,
            unit_price_copper=0, total_price_copper=2500,
            summary="卖给对方[亚麻布]x5", confirmed=True,
        ))
        self.assertTrue(d.record_economy_event(
            "gift_gold", 2001, 1001,
            source_kind="outbox", source_id="o-10",
            total_price_copper=0, summary="送了对方1金币", confirmed=True,
        ))
        self.assertTrue(d.record_economy_event(
            "skill_service", 2001, 1001,
            source_kind="outbox", source_id="o-11",
            service_key="water", summary="帮对方搓水", confirmed=True,
        ))
        self.assertEqual(len(state["economy_events"]), 3)
        self.assertEqual(state["economy_events"][0]["unit_price_copper"], 500)
        self.assertEqual(state["economy_events"][1]["total_price_copper"], 10000)
        self.assertEqual(state["economy_events"][2]["service_key"], "water")

    def test_record_economy_event_duplicate_source_id_idempotent(self):
        state = make_state()
        d = make_daemon(state)

        status1 = d._insert_economy_event(
            "trade_buy", 2001, 1002,
            source_kind="commitment", source_id="c-dup",
            item_entry=2318, item_name="轻皮", item_count=4,
            unit_price_copper=2000, total_price_copper=8000,
            confirmed=True,
        )
        status2 = d._insert_economy_event(
            "trade_buy", 2001, 1002,
            source_kind="commitment", source_id="c-dup",
            item_entry=2318, item_name="轻皮", item_count=4,
            unit_price_copper=2000, total_price_copper=8000,
            confirmed=True,
        )
        self.assertEqual(status1, "inserted")
        self.assertEqual(status2, "duplicate")
        self.assertEqual(len(state["economy_events"]), 1)

        # Duplicate surfaced via MySQL 1062 IntegrityError is also treated as duplicate
        state["economy_integrity_errno"] = 1062
        status3 = d._insert_economy_event(
            "trade_buy", 2001, 1002,
            source_kind="commitment", source_id="c-dup-1062",
            item_entry=2318, item_name="轻皮", item_count=4,
            unit_price_copper=2000, total_price_copper=8000,
            confirmed=True,
        )
        self.assertEqual(status3, "duplicate")

    def test_record_economy_event_db_failure_fail_open(self):
        state = make_state(fail_on_economy_insert=True)
        d = make_daemon(state)

        self.assertEqual(
            d._insert_economy_event(
                "gift_gold", 2001, 1001,
                source_kind="outbox", source_id="o-err",
                total_price_copper=10000, confirmed=True,
            ),
            "error",
        )
        self.assertFalse(d.record_economy_event(
            "gift_gold", 2001, 1001,
            source_kind="outbox", source_id="o-err2",
            total_price_copper=10000, confirmed=True,
        ))

        state["fail_on_economy_insert"] = True
        self.assertEqual(
            d._insert_economy_event(
                "gift_gold", 2001, 1001,
                source_kind="outbox", source_id="o-fk",
                total_price_copper=10000, confirmed=True,
            ),
            "error",
        )

    def test_sync_confirmed_memory_events_writes_economy_idempotently_and_fail_open(self):
        state = make_state(
            fulfilled_commitments=[
                (101, "trade_sell", 2001, 1001, "亚麻布", 5, 2500, "", 2589, 500),
                (102, "trade_buy", 2001, 1002, "轻皮", 4, 8000, json.dumps({"skill": 165}), 2318, 2000),
                (103, "lfg_real", 2002, 1001, "", 0, 0, json.dumps({"dg": "死亡矿井"}), 0, 0),
            ],
            delivered_outbox=[
                (201, "gift_gold", 2001, 1001, ""),
                (202, "social", 2001, 1001, "water"),
                (203, "social", 2001, 1001, "cancel"),
                (204, "guild_invite", 2001, 1002, "拉你进会"),
                (205, "whisper", 2001, 1001, "AI聊天回复"),
            ],
        )
        d = make_daemon(state)

        written = d.sync_confirmed_memory_events()
        self.assertEqual(written, 6)
        econ_types = sorted(e["event_type"] for e in state["economy_events"])
        self.assertEqual(econ_types, ["gift_gold", "skill_service", "trade_buy", "trade_sell"])

        buy_ev = next(e for e in state["economy_events"] if e["event_type"] == "trade_buy")
        self.assertEqual(buy_ev["item_entry"], 2318)
        self.assertEqual(buy_ev["unit_price_copper"], 2000)
        self.assertEqual(buy_ev["total_price_copper"], 8000)
        self.assertEqual(buy_ev["skill_id"], 165)

        # Idempotent on repeat and after restart
        self.assertEqual(d.sync_confirmed_memory_events(), 0)
        restarted = make_daemon(state)
        self.assertEqual(restarted.sync_confirmed_memory_events(), 0)
        self.assertEqual(len(state["economy_events"]), 4)

        # Economy DB failure must fail-open and not block memory/bond sync
        state2 = make_state(
            fail_on_economy_insert=True,
            fulfilled_commitments=[
                (301, "trade_sell", 2001, 1001, "铜矿石", 10, 5000, "", 2770, 500),
            ],
        )
        d2 = make_daemon(state2)
        self.assertEqual(d2.sync_confirmed_memory_events(), 1)
        self.assertEqual(len(state2["memory_events"]), 1)
        self.assertEqual(len(state2["bond_events"]), 1)
        self.assertEqual(len(state2["economy_events"]), 0)


class TestV14MigrationSqlAndLuaGuards(unittest.TestCase):
    def test_v14_economy_sql_schema_and_safety(self):
        sql_path = HERE / "v14_economy.sql"
        if not sql_path.exists():
            sql_path = HERE.parent / "v14_economy.sql"
        self.assertTrue(sql_path.exists(), "v14_economy.sql must exist")
        text = sql_path.read_text(encoding="utf-8")
        self.assertIn("CREATE TABLE IF NOT EXISTS `soulcore_bot_economy_events`", text)
        self.assertIn("UNIQUE KEY `uk_economy_source` (`event_type`, `source_kind`, `source_id`)", text)
        self.assertIn("CREATE TABLE IF NOT EXISTS `soulcore_bot_service_holds`", text)
        self.assertIn("UNIQUE KEY `uk_service_hold_active_bot` (`active_bot_guid`)", text)
        for col in (
            "`item_entry`", "`item_count`", "`unit_price_copper`",
            "`total_price_copper`", "`service_key`", "`skill_id`",
        ):
            self.assertIn(col, text)
        body_no_comments = "\n".join(
            line for line in text.splitlines() if not line.strip().startswith("--")
        )
        for forbidden in ("DROP TABLE", "TRUNCATE", "ALTER TABLE", "DELETE FROM"):
            self.assertNotIn(forbidden, body_no_comments)

    def test_lua_trade_price_hard_caps_present(self):
        candidates = (
            HERE / "04_BotLivingCommitments.lua",
            HERE.parent / "04_BotLivingCommitments.lua",
            HERE.parents[3] / "_life_v11_Soulcore" / "lua_scripts" / "BotHumanize" / "04_BotLivingCommitments.lua",
        )
        lua_path = next((p for p in candidates if p.exists()), candidates[0])
        self.assertTrue(lua_path.exists(), "04_BotLivingCommitments.lua must exist")
        text = lua_path.read_text(encoding="utf-8")
        self.assertIn("MAX_SINGLE_TRADE_COPPER", text)
        self.assertIn("MAX_UNIT_PRICE_COPPER", text)
        self.assertIn("totalCopper > MAX_SINGLE_TRADE_COPPER", text)
        self.assertIn("unitCopper > MAX_UNIT_PRICE_COPPER", text)


class TestTradeDailyQuota(unittest.TestCase):
    def test_check_trade_daily_quota_allows_under_cap(self):
        state = make_state(daily_trade={1001: (100000, 50000, swc.ECONOMY_DAILY_TX_CAP - 1)})
        d = make_daemon(state)

        self.assertEqual(d._check_trade_daily_quota("trade_sell", 1001, 5000, 10000), (True, ""))
        self.assertEqual(d._check_trade_daily_quota("trade_buy", 1001, 5000, 10000), (True, ""))
        # Player with no record today defaults to (0, 0, 0)
        self.assertEqual(d._check_trade_daily_quota("trade_buy", 1002, 5000, 10000), (True, ""))

    def test_check_trade_daily_quota_rejects_tx_cap_and_buy_gold_cap(self):
        state = make_state(
            daily_trade={
                1001: (0, 0, swc.ECONOMY_DAILY_TX_CAP),
                1002: (swc.ECONOMY_DAILY_BUY_CAP_COPPER - 400, 0, 1),
            }
        )
        d = make_daemon(state)

        ok_sell, msg_sell = d._check_trade_daily_quota("trade_sell", 1001, 500, 1000)
        self.assertFalse(ok_sell)
        self.assertTrue(msg_sell)

        ok_buy, msg_buy = d._check_trade_daily_quota("trade_buy", 1001, 500, 1000)
        self.assertFalse(ok_buy)
        self.assertTrue(msg_buy)

        # Remaining buy cap (400) < unit_p (500): trade_buy rejected, trade_sell still allowed
        ok_buy_cap, msg_buy_cap = d._check_trade_daily_quota("trade_buy", 1002, 500, 1000)
        self.assertFalse(ok_buy_cap)
        self.assertTrue(msg_buy_cap)
        self.assertEqual(d._check_trade_daily_quota("trade_sell", 1002, 500, 1000), (True, ""))

    def test_check_trade_daily_quota_fail_open_on_db_error_and_bad_guid(self):
        state = make_state(fail_on_daily_trade=True)
        d = make_daemon(state)

        self.assertEqual(d._check_trade_daily_quota("trade_buy", 1001, 5000, 10000), (True, ""))
        self.assertEqual(d._check_trade_daily_quota("trade_sell", 1001, 5000, 10000), (True, ""))
        self.assertEqual(d._check_trade_daily_quota("trade_buy", 0, 5000, 10000), (True, ""))
        self.assertEqual(d._check_trade_daily_quota("trade_buy", "bad", 5000, 10000), (True, ""))


class TestServiceHoldsLifecycle(unittest.TestCase):
    def test_acquire_bind_and_release_service_hold_success(self):
        state = make_state()
        d = make_daemon(state)

        # Validation rejects invalid service and GUIDs
        self.assertEqual(d._acquire_service_hold(2001, 1001, "unknown_svc"), (False, 0, "invalid_service"))
        self.assertEqual(d._acquire_service_hold(0, 1001, "water"), (False, 0, "invalid_guid"))
        self.assertEqual(d._acquire_service_hold(2001, 2001, "water"), (False, 0, "invalid_guid"))

        ok, hid, reason = d._acquire_service_hold(2001, 1001, "water", ttl_sec=45)
        self.assertTrue(ok)
        self.assertGreater(hid, 0)
        self.assertEqual(reason, "")
        self.assertIn(2001, d.active_service_holds)
        self.assertEqual(state["service_holds_db"][hid]["status"], "active")
        self.assertEqual(state["service_holds_db"][hid]["active_bot_guid"], 2001)

        d._bind_service_hold_outbox(hid, 2001, 501)
        self.assertEqual(d.active_service_holds[2001]["outbox_id"], 501)
        self.assertEqual(state["service_holds_db"][hid]["outbox_id"], 501)

        released = d._release_service_hold(
            outbox_id=501, bot_guid=2001, player_guid=1001, service_key="water", status="released"
        )
        self.assertTrue(released)
        self.assertNotIn(2001, d.active_service_holds)
        self.assertEqual(state["service_holds_db"][hid]["status"], "released")
        self.assertIsNone(state["service_holds_db"][hid]["active_bot_guid"])

        # Can re-acquire cleanly after release
        ok2, hid2, reason2 = d._acquire_service_hold(2001, 1002, "food")
        self.assertTrue(ok2)
        self.assertNotEqual(hid2, hid)
        self.assertEqual(reason2, "")

    def test_acquire_service_hold_duplicate_memory_and_db_1062(self):
        state = make_state()
        d = make_daemon(state)

        ok, hid, _ = d._acquire_service_hold(2001, 1001, "water")
        self.assertTrue(ok)
        self.assertGreater(hid, 0)

        # In-memory duplicate: same player vs another player
        self.assertEqual(d._acquire_service_hold(2001, 1001, "water"), (False, 0, "duplicate_player"))
        self.assertEqual(d._acquire_service_hold(2001, 1002, "water"), (False, 0, "bot_busy"))

        # Clear in-memory cache to exercise DB UNIQUE(active_bot_guid) 1062 path
        d.active_service_holds.clear()
        self.assertEqual(d._acquire_service_hold(2001, 1001, "water"), (False, 0, "duplicate_player"))
        self.assertIn(2001, d.active_service_holds)

        d.active_service_holds.clear()
        self.assertEqual(d._acquire_service_hold(2001, 1003, "water"), (False, 0, "bot_busy"))
        self.assertEqual(d.active_service_holds[2001]["player_guid"], 1001)

    def test_acquire_service_hold_expired_is_reclaimed(self):
        state = make_state()
        d = make_daemon(state)

        ok, hid1, _ = d._acquire_service_hold(2001, 1001, "water", ttl_sec=30)
        self.assertTrue(ok)

        # Force both memory and DB hold to be expired
        d.active_service_holds[2001]["expires_at"] = time.monotonic() - 5.0
        state["service_holds_db"][hid1]["expired"] = True
        state["service_holds_db"][hid1]["expires_at_mono"] = time.monotonic() - 5.0

        ok2, hid2, reason2 = d._acquire_service_hold(2001, 1002, "food", ttl_sec=30)
        self.assertTrue(ok2)
        self.assertGreater(hid2, hid1)
        self.assertEqual(reason2, "")
        self.assertEqual(state["service_holds_db"][hid1]["status"], "expired")
        self.assertIsNone(state["service_holds_db"][hid1]["active_bot_guid"])
        self.assertEqual(state["service_holds_db"][hid2]["status"], "active")
        self.assertEqual(d.active_service_holds[2001]["player_guid"], 1002)

    def test_acquire_and_release_service_hold_db_failure_fail_open(self):
        state = make_state(fail_on_service_hold_insert=True)
        d = make_daemon(state)

        # DB insert failure falls back to in-memory short hold
        ok, hid, reason = d._acquire_service_hold(2001, 1001, "water")
        self.assertTrue(ok)
        self.assertEqual(hid, 0)
        self.assertEqual(reason, "")
        self.assertIn(2001, d.active_service_holds)

        # In-memory guard still blocks concurrent caller
        self.assertEqual(d._acquire_service_hold(2001, 1002, "water"), (False, 0, "bot_busy"))

        # DB release failure still releases memory hold and returns True (fail-open)
        state["fail_on_service_hold_release"] = True
        self.assertTrue(d._release_service_hold(bot_guid=2001, player_guid=1001, status="released"))
        self.assertNotIn(2001, d.active_service_holds)

        # Non-1062 IntegrityError also fails open to memory hold
        state["fail_on_service_hold_insert"] = False
        state["service_hold_integrity_errno"] = 1452
        ok2, hid2, reason2 = d._acquire_service_hold(2002, 1001, "food")
        self.assertTrue(ok2)
        self.assertEqual(hid2, 0)
        self.assertEqual(reason2, "")
        self.assertIn(2002, d.active_service_holds)


class TestServiceHoldStartupRecovery(unittest.TestCase):
    def test_recover_service_holds_on_startup_reconciles_all_states(self):
        now = time.monotonic()
        state = make_state(
            service_holds_db={
                1: {
                    "id": 1, "bot_guid": 2001, "active_bot_guid": 2001, "player_guid": 1001,
                    "service_key": "water", "status": "active", "outbox_id": 101,
                    "expires_at_mono": now + 30, "expired": False,
                },
                2: {
                    "id": 2, "bot_guid": 2002, "active_bot_guid": 2002, "player_guid": 1002,
                    "service_key": "food", "status": "active", "outbox_id": 102,
                    "expires_at_mono": now + 30, "expired": False,
                },
                3: {
                    "id": 3, "bot_guid": 2003, "active_bot_guid": 2003, "player_guid": 1003,
                    "service_key": "stamina", "status": "active", "outbox_id": 103,
                    "expires_at_mono": now + 30, "expired": False,
                },
                4: {
                    "id": 4, "bot_guid": 2004, "active_bot_guid": 2004, "player_guid": 1004,
                    "service_key": "mark", "status": "active", "outbox_id": 0,
                    "expires_at_mono": now + 30, "expired": False,
                },
                5: {
                    "id": 5, "bot_guid": 2005, "active_bot_guid": 2005, "player_guid": 1005,
                    "service_key": "water", "status": "active", "outbox_id": 105,
                    "expires_at_mono": now + 30, "expired": False,
                },
            },
            recover_rows=[
                # 1: already delivered -> release as 'released' and sync economy event
                (1, 2001, 1001, "water", 101, 25, "delivered"),
                # 2: still pending with valid outbox_id -> restore to memory
                (2, 2002, 1002, "food", 102, 20, "pending"),
                # 3: outbox expired -> release as 'expired'
                (3, 2003, 1003, "stamina", 103, 20, "expired"),
                # 4: orphan (outbox missing / crash before enqueue) -> release as 'failed'
                (4, 2004, 1004, "mark", 0, 20, None),
                # 5: remain_s <= 0 -> release as 'expired'
                (5, 2005, 1005, "water", 105, 0, "pending"),
            ],
        )
        d = make_daemon(state)

        restored = d._recover_service_holds_on_startup()
        self.assertEqual(restored, 1)

        # Hold 2 restored to memory with outbox_id bound
        self.assertEqual(set(d.active_service_holds.keys()), {2002})
        self.assertEqual(d.active_service_holds[2002]["hold_id"], 2)
        self.assertEqual(d.active_service_holds[2002]["outbox_id"], 102)
        self.assertEqual(state["service_holds_db"][2]["status"], "active")

        # Other holds reconciled to expected terminal statuses
        self.assertEqual(state["service_holds_db"][1]["status"], "released")
        self.assertEqual(state["service_holds_db"][3]["status"], "expired")
        self.assertEqual(state["service_holds_db"][4]["status"], "failed")
        self.assertEqual(state["service_holds_db"][5]["status"], "expired")

        # Delivered hold 1 synced confirmed skill_service economy event
        self.assertEqual(len(state["economy_events"]), 1)
        self.assertEqual(state["economy_events"][0]["event_type"], "skill_service")
        self.assertEqual(state["economy_events"][0]["source_id"], "101")
        self.assertEqual(state["economy_events"][0]["service_key"], "water")

        # DB failure during startup recovery fails open and returns 0
        state2 = make_state(fail_on_service_hold_recover=True)
        d2 = make_daemon(state2)
        self.assertEqual(d2._recover_service_holds_on_startup(), 0)


class TestSkillServiceIntakeAndOutboxBinding(unittest.TestCase):
    def _make_mage_daemon(self, state):
        d = make_daemon(state)
        d._get_bot_rich_profile = lambda bguid: {
            "guid": int(bguid),
            "class_id": 8,
            "team": 0,
            "level": 60,
            "archetype": "guild_elder",
        }
        d._get_player_bot_bond = lambda bguid, pguid: {
            "befriended": True,
            "affinity": 20,
        }
        return d

    def test_service_intake_acquires_hold_binds_outbox_blocks_busy_and_cancels(self):
        state = make_state()
        d = self._make_mage_daemon(state)

        # Player 1001 requests water -> acquires hold, enqueues social outbox, binds outbox_id
        d._service("water", 2001, 1001, busy=False, team=0)

        self.assertIn(2001, d.active_service_holds)
        hold_mem = d.active_service_holds[2001]
        hid = hold_mem["hold_id"]
        oid = hold_mem["outbox_id"]
        self.assertGreater(hid, 0)
        self.assertGreater(oid, 0)
        self.assertEqual(state["service_holds_db"][hid]["outbox_id"], oid)
        self.assertEqual(state["outbox_rows_by_id"][oid]["action_type"], "social")
        self.assertEqual(state["outbox_rows_by_id"][oid]["message"], "water")

        # Another player 1002 requests same bot while busy -> bot_busy whisper, no new social outbox
        d._service("food", 2001, 1002, busy=False, team=0)
        social_rows = [r for r in state["enqueued_outbox"] if r["action_type"] == "social"]
        whisper_rows = [r for r in state["enqueued_outbox"] if r["action_type"] == "whisper"]
        self.assertEqual(len(social_rows), 1)
        self.assertEqual(len(whisper_rows), 1)
        self.assertIn("帮别人", whisper_rows[0]["message"])

        # Player 1001 cancels -> releases hold as failed, skips pending social outbox, enqueues cancel
        d._service("cancel", 2001, 1001, busy=False, team=0)
        self.assertNotIn(2001, d.active_service_holds)
        self.assertEqual(state["service_holds_db"][hid]["status"], "failed")
        self.assertEqual(state["outbox_rows_by_id"][oid]["status"], "skipped")
        self.assertEqual(state["enqueued_outbox"][-1]["action_type"], "social")
        self.assertEqual(state["enqueued_outbox"][-1]["message"], "cancel")

    def test_service_intake_releases_hold_when_enqueue_fails(self):
        state = make_state(fail_on_outbox_insert=True)
        d = self._make_mage_daemon(state)

        with self.assertRaises(RuntimeError):
            d._service("water", 2001, 1001, busy=False, team=0)

        # Hold acquired before enqueue must be released as failed so bot is never stuck
        self.assertNotIn(2001, d.active_service_holds)
        self.assertEqual(len(state["service_holds_db"]), 1)
        hold_row = next(iter(state["service_holds_db"].values()))
        self.assertEqual(hold_row["status"], "failed")
        self.assertIsNone(hold_row["active_bot_guid"])

    def test_service_intake_reagent_guard_and_pending_outbox_dedup(self):
        # Portal without reagent (17032) is rejected before acquiring hold
        state = make_state(inventory={})
        d = self._make_mage_daemon(state)
        d._service("portal_sw", 2001, 1001, busy=False, team=0, in_group=True)
        self.assertEqual(len(state["service_holds_db"]), 0)
        self.assertEqual(len([r for r in state["enqueued_outbox"] if r["action_type"] == "social"]), 0)
        self.assertEqual(len([r for r in state["enqueued_outbox"] if r["action_type"] == "whisper"]), 1)

        # Existing pending social outbox short-circuits before acquiring hold
        state2 = make_state(pending_outbox=[("social", 2001, 1001, "water")])
        d2 = self._make_mage_daemon(state2)
        d2._service("water", 2001, 1001, busy=False, team=0)
        self.assertEqual(len(state2["service_holds_db"]), 0)
        self.assertEqual(len(state2["enqueued_outbox"]), 0)

    def test_sync_confirmed_releases_delivered_and_skipped_service_holds(self):
        state = make_state()
        d = self._make_mage_daemon(state)

        ok1, hid1, _ = d._acquire_service_hold(2001, 1001, "water")
        ok2, hid2, _ = d._acquire_service_hold(2002, 1002, "food")
        self.assertTrue(ok1 and ok2)
        d._bind_service_hold_outbox(hid1, 2001, 601)
        d._bind_service_hold_outbox(hid2, 2002, 602)

        state["delivered_outbox"] = [(601, "social", 2001, 1001, "water")]
        state["failed_social_outbox"] = [(602, "skipped", 2002, 1002, "food")]

        d.sync_confirmed_memory_events()
        self.assertNotIn(2001, d.active_service_holds)
        self.assertNotIn(2002, d.active_service_holds)
        self.assertEqual(state["service_holds_db"][hid1]["status"], "released")
        self.assertEqual(state["service_holds_db"][hid2]["status"], "failed")


if __name__ == "__main__":
    unittest.main()

