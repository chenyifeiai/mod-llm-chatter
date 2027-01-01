from pathlib import Path
import json, sys, types, os, unittest
from unittest.mock import MagicMock, patch

here = Path(__file__).resolve().parent
sys.path[:0] = [str(here.parent), str(here.parent / 'deps'), str(here / 'tools')]
from lupa import LuaRuntime

mysql = types.ModuleType('mysql')
mysql.connector = types.ModuleType('mysql.connector')
mysql.connector.IntegrityError = type('IntegrityError', (Exception,), {'errno': 1062})
sys.modules['mysql'] = mysql
sys.modules['mysql.connector'] = mysql.connector
import soulcore_world_chat as chat
import autonomous_brain


class BotLife(unittest.TestCase):
    def setUp(self):
        d = self.d = chat.WorldChatDaemon.__new__(chat.WorldChatDaemon)
        d._clean_holds = MagicMock()
        d._get_bot_rich_profile = lambda g: {
            'name': 'B', 'level': 69, 'race_zh': '血精灵', 'class_zh': '法师',
            'zone_zh': '奥格瑞玛', 'archetype': 'guild_elder',
            'archetype_label': '公会元老', 'skill_label': '熟练',
            'sub_tags': '热心', 'speaking_style': '简短随性',
            'persona_tag': '', 'signature_quirk': '',
        }
        d._get_player_bot_bond = lambda b, p: {'befriended': True, 'affinity': 20}
        d._get_player_race_zh = lambda p: '兽人'
        d._recent_bot_utterances = lambda b: []
        d._bond_prompt_hint = lambda bond, pname: ''
        d.recall_memory_events = lambda b, p: []
        d.recall_bot_life_events = lambda b: []
        d._has_pending_social_outbox = lambda b, p: False
        d.conn = MagicMock()
        d._party_snapshot = MagicMock(return_value=(0, 0, 0, 1, 0, 1, 1))
        d.enqueue = MagicMock()
        d.enqueue_autonomous = MagicMock()
        d.lfg_hold_cids = {}
        d.lfg_holds = {}
        d.intent_history = {}
        d.whisper_history = {}
        d.service_cd = {}
        d.llm_cfg = {'enabled': True}
        d.guild_holds = {}
        d.recent_group_invites = {}
        d.player_whisper_cd = {}
        d.social_budget = autonomous_brain.SocialBudgetGuard()
        d.followup_cd = {}
        self.cur = d.conn().cursor()
        self.cur.rowcount = 1
        self.cur.fetchone.return_value = None
        self.cur.fetchall.return_value = []

    def _snap(self, **overrides):
        snap = {
            'capture': {'address_mode': 'whisper'},
            'bot': {
                'money_copper': 1000000, 'same_map': True, 'distance_yd': 8.0,
                'in_los': True, 'in_bg': False, 'has_master': False,
                'can_duel_here': False, 'active_plan': '',
                'capabilities': {
                    'buffs': ['intellect'], 'heal': False, 'resurrect': False,
                    'conjure': ['water', 'food'], 'portals': ['orgrimmar'],
                    'has_portal_rune': True, 'has_soul_shard': False,
                    'summon_helpers': 0, 'summon_ready': False,
                },
                'tradable_consumables': [],
            },
            'player': {
                'alive': True, 'hp_pct': 100, 'in_combat': False,
                'in_group': True, 'same_group': True,
                'assistable_enemy': {'available': False},
            },
        }
        snap['bot'].update(overrides)
        return json.dumps(snap, ensure_ascii=False)

    def whisper(self, msg, level=60, kind='whisper', snap=None):
        self.d._handle_whisper((1, kind, 2, 'A', 0, level, 1, 1, 3, 'B', 0, 0, 0, 69, 1, msg, snap or self._snap()))

    def test_requests_legacy_helper(self):
        for s in ['大佬 给点钱', '给点钱吧~~ 求求了~~', '给一个金币吧', '大哥，给我1G']:
            self.assertTrue(chat.requests_one_gold(s), s)
        for s in ['给你一个金币', '不用给我钱', '给我100金', '给我2G', '别给我钱', '1', '给他一个金币', '要卖给我1金吗']:
            self.assertFalse(chat.requests_one_gold(s), s)

    def test_autonomous_two_gold_gift_and_duplicate_inflight_guard(self):
        self.cur.fetchone.return_value = (0, 0)
        with patch.object(
            chat, 'call_llm',
            side_effect=[
                '{"reply_channel":"whisper","speech":"拿去修装备吧","action":"trade_gold","args":{"copper":20000}}',
                '{"reply_channel":"whisper","speech":"再给两金","action":"trade_gold","args":{"copper":20000}}',
                '{"speech":"刚给你点了交易，等这笔完事再说"}',
            ],
        ):
            self.whisper('给两金币吧')
            self.whisper('再给两金币吧')
        self.assertEqual(self.d.enqueue_autonomous.call_count, 2)
        self.assertEqual(self.d.enqueue_autonomous.call_args_list[0].args[0], 'trade_gold')
        self.assertEqual(self.d.enqueue_autonomous.call_args_list[0].kwargs['action_args'], {'copper': 20000})
        self.assertEqual(self.d.enqueue_autonomous.call_args_list[1].args[0], 'none')

    def test_nearby_autonomous_water_and_context_history(self):
        self.d.whisper_history[(2, 3)] = (9999999999.0, [('B', '去哪开门')])
        self.d.whisper_history[(4, 3)] = (9999999999.0, [('A', '另一人')])
        with patch.object(
            chat, 'call_llm',
            return_value='{"reply_channel":"say","speech":"等着给你搓组水","action":"conjure_and_trade","args":{"kind":"water"}}',
        ) as ask:
            self.whisper('蓝都见底了能分我点喝的吗', kind='nearby')
        self.assertIn('去哪开门', ask.call_args.args[2])
        self.assertNotIn('去哪开门', ask.call_args.args[1])
        self.assertNotIn('另一人', ask.call_args.args[2])
        self.d.enqueue_autonomous.assert_called_once()
        self.assertEqual(self.d.enqueue_autonomous.call_args.args[0], 'conjure_and_trade')
        self.assertEqual(self.d.enqueue_autonomous.call_args.kwargs['reply_channel'], 'say')

    def test_autonomous_portal_and_lfg_group_invite(self):
        with patch.object(
            chat, 'call_llm',
            return_value='{"reply_channel":"whisper","speech":"站稳，奥格门来了","action":"open_portal","args":{"city":"orgrimmar"}}',
        ):
            self.whisper('开个奥格门')
        self.assertEqual(self.d.enqueue_autonomous.call_args.args[0], 'open_portal')
        self.assertEqual(self.d.enqueue_autonomous.call_args.kwargs['action_args'], {'city': 'orgrimmar'})

        self.d.social_budget.release_inflight(3, 2)
        self.d.enqueue_autonomous.reset_mock()
        self.d.lfg_holds[3] = (9999999999.0, '血色修道院', 35, 42)
        with patch.object(
            chat, 'call_llm',
            return_value='{"reply_channel":"whisper","speech":"来吧拉你","action":"group_invite","args":{}}',
        ):
            self.whisper('有空位就捎上我呗')
        self.assertEqual(self.d.enqueue_autonomous.call_args.args[0], 'group_invite')
        self.assertNotIn(3, self.d.lfg_holds)

    @patch.object(chat, 'call_llm')
    def test_model_failure(self, ask):
        self.d.llm_cfg = {'enabled': True}
        ask.side_effect = [TimeoutError(), 'broken', '{"intent":"heal","confidence":0.2}']
        for _ in range(3):
            self.assertEqual(self.d._understand('有空帮忙吗', 3, 2, 0), 'other')

    @patch.object(chat, 'call_llm')
    def test_cancel_during_inference(self, ask):
        import threading
        d = self.d
        d.llm_cfg = {'enabled': True}
        d.direct_lane = 1
        d.stop_event = threading.Event()
        sent = threading.Event()
        self.cur.fetchall.return_value = [(2, 'whisper', 2, 'A', 0, 60, 1, 1, 3, 'B', 0, 0, 0, 69, 1, '取消', '{}')]
        d.enqueue_autonomous.side_effect = lambda *a, **kw: sent.set()

        def slow(*args, **kwargs):
            sent.wait(2)
            return '{"reply_channel":"whisper","speech":"搓水了","action":"conjure_and_trade","args":{"kind":"water"}}'

        ask.side_effect = slow
        with chat.ThreadPoolExecutor(max_workers=1) as d.http_pool:
            self.whisper('蓝空了能分我点喝的呗')
        d.enqueue_autonomous.assert_called_once()
        self.assertEqual(d.enqueue_autonomous.call_args.args[0], 'cancel_plan')

    def test_gold_limits(self):
        for msg in ('给我2个金币', '给我两枚金币', '给我0.5金币', '帮我朋友给点钱', '不用给我钱'):
            self.assertFalse(chat.bot_intent.safe_gold_text(msg), msg)

    def test_join_does_not_reset_chat(self):
        d = self.d
        d.next_idle_guild = 10**12
        d.next_guild_chat = {10: 0}
        d.guild_threads = {10: {'wave': 2, 'max_waves': 5, 'lines': []}}
        d.last_human_hist_id = {10: 0}
        d._run_guild_chat_for_guild = MagicMock(return_value=True)
        self.cur.fetchall.return_value = [(10, '公会', 2, 'A')]
        self.cur.fetchone.return_value = None
        d._tick_guild_chatter()
        d._run_guild_chat_for_guild.assert_called_once_with(10, '公会', [2], ['A'])
        self.assertEqual(d.guild_threads[10]['wave'], 2)
        self.cur.fetchone.return_value = (7, 'A', '有没有练采矿的', chat.time.time())
        d._tick_guild_chatter()
        self.assertTrue(d.guild_threads[10]['human_active'])
        self.assertEqual(d.guild_threads[10]['last_human_msg'], '有没有练采矿的')
        self.assertEqual(d._run_guild_chat_for_guild.call_count, 1)

    def test_idle_guild_budget(self):
        d = self.d
        d.next_idle_guild = 0
        d.next_guild_chat = {}
        d.last_human_hist_id = {}
        d._run_guild_chat_for_guild = MagicMock(return_value=True)
        # Live optimization uses fetchall() + random.choice() for idle guilds (no ORDER BY RAND())
        self.cur.fetchall.side_effect = [[], [(10, '公会')], []]
        self.cur.fetchone.return_value = None
        d._tick_guild_chatter()
        d._tick_guild_chatter()
        d._run_guild_chat_for_guild.assert_called_once_with(10, '公会', [], [])

    @patch.object(chat, 'call_llm')
    def test_budget(self, ask):
        budget = chat.ChatBudget()

        def generate(kind):
            if kind == 'guild':
                self.assertIsNone(budget.background('world'))
                return budget.player('direct')
            self.assertIsNone(budget.background('guild'))
            return 'ok'

        ask.side_effect = generate
        self.assertEqual(budget.background('guild'), 'ok')
        self.assertIsNone(budget.background('guild'))
        self.assertEqual(ask.call_count, 2)

    @patch.object(chat, 'call_llm', side_effect=TimeoutError())
    def test_budget_timeout(self, ask):
        budget = chat.ChatBudget()
        with self.assertRaises(TimeoutError):
            budget.background('guild')
        self.assertIsNone(budget.background('guild'))
        ask.side_effect = None
        ask.return_value = 'ok'
        self.assertEqual(budget.player('direct'), 'ok')

    @patch.object(chat, 'call_llm')
    def test_service_fast(self, ask):
        self.d.llm_cfg = {'enabled': True}
        for msg, expected in [('给点水', 'water'), ('给我搓个面包', 'food'), ('帮我拍个爪子', 'mark'), ('给我加个智力', 'intellect'), ('给我开个奥格门', 'portal_org')]:
            self.assertEqual(self.d._understand(msg, 3, 2, 0), expected)
        ask.assert_not_called()

    def test_async_banter(self):
        from concurrent.futures import Future
        d = self.d
        d.pending_banter = None
        d.banter_pool = MagicMock()
        future = d.banter_pool.submit.return_value = Future()
        d._pick_banter_cast = lambda team, count: [dict(name='A', level=65, class_zh='法师', zone_zh='银松', guid=i, zone=1) for i in (1, 2)]
        d.recent_lines = {0: []}
        d.recent_world_speakers = {0: []}
        d.next_banter = {}
        d.bot_cooldown = {}
        self.assertTrue(d._start_banter(0, 'banter'))
        d._finish_banter()
        self.assertFalse(d._start_banter(1, 'banter'))
        self.assertEqual(d._understand('队里还有空位吗', 3, 2, 0), 'inquiry')
        d.enqueue.assert_not_called()
        future.set_result('[{"speaker":1,"text":"今天排本好慢"},{"speaker":2,"text":"我也在排"}]')
        d._finish_banter()
        d._finish_banter()
        self.assertIsNone(d.pending_banter)
        self.assertEqual(d.enqueue.call_count, 2)

    def test_failed_banter_releases_slot(self):
        from concurrent.futures import Future
        future = Future()
        future.set_exception(TimeoutError())
        self.d.pending_banter = (future, 0, 'qa', [], chat.time.monotonic())
        self.d._finish_banter()
        self.assertIsNone(self.d.pending_banter)
        self.d.enqueue.assert_not_called()

    def test_lua(self):
        lua = LuaRuntime()
        lua.execute('''
        SoulcoreBotHumanize={hasRealPlayerOnline=function() return true end,isBot=function() return true end,isRealPlayer=function() return true end}
        function CreateLuaEvent(f,delay) if delay==2000 then tick=f end end
        function CharDBExecute(sql) last=sql end
        function CharDBQuery(sql)
            if string.find(sql, "UPDATE soulcore_bot_commitments", 1, true) then
                last = sql
                return nil
            end
            return {GetUInt32=function(_,i) return ({[0]=cid,[2]=3,[3]=2,[11]=expired,[12]=timeout})[i] or 0 end,GetString=function() return 'lfg_real' end,NextRow=function() return false end}
        end
        function GetPlayerByGUID(id) return {IsInWorld=function() return true end,GetTeam=function() return 0 end,GetGUID=function() return id end,GetGUIDLow=function() return id end,GetGroup=function() return {GetMembers=function() return {GetPlayerByGUID(member)} end} end} end
        ''')
        candidates = (
            here / '04_BotLivingCommitments.lua',
            here / 'lua_scripts/BotHumanize/04_BotLivingCommitments.lua',
            here.parents[3] / '_life_v11_Soulcore' / 'lua_scripts' / 'BotHumanize' / '04_BotLivingCommitments.lua',
        )
        script = next((p for p in candidates if p.exists()), candidates[0])
        lua.execute(script.read_text(encoding='utf8'))
        for idx, (member, expired, timeout, status) in enumerate([(9, 0, 0, None), (2, 0, 0, 'fulfilled'), (9, 0, 1, 'open'), (9, 1, 1, 'expired')], start=10):
            lua.execute(f'cid={idx};last=nil;member={member};expired={expired};timeout={timeout};tick()')
            if status:
                self.assertIn("status='" + status + "'", lua.globals().last)
            else:
                self.assertIsNone(lua.globals().last)


if __name__ == '__main__':
    unittest.main()
