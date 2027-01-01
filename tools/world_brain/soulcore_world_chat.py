#!/usr/bin/env python3
"""Soulcore World Channel + Whisper + LFG Real-Action & Organic Banter Brain (v2).

Upgrades over v1:
  1. Fixes 20-race Alliance/Horde routing bug (10v10 playable races).
  2. Imports full 2,308 official zhCN zone/subzone names from locales.zhCN
     and adds new 5-man dungeon 艾尔文瀑布秘境 (Lv 18-25).
  3. Persistent 30 server regulars (15 Alliance + 15 Horde) stored in
     `soulcore_bot_regulars`, covering all 9 archetypes + new races.
  4. Organic Multi-Bot Banter Thread Engine: 2-3 contrasting online bots
     generate natural staggered World-chat exchanges about live Soulcore 7.x
     happenings (20 races, 320 mounts, Dalaran transmog curator, Elwynn Falls
     delve, Warband camp, real AH count, real guilds, dungeon/PvP banter).
  5. Relationship-aware & Server-aware replies: queries `bot_social_bond`
     and `soulcore_bot_regulars` so bots remember grouped players and grudges.
     Casual player messages in World chat can spark a 2-bot natural follow-up!
"""

import autonomous_brain
import bot_intent
import collections
import datetime
import json
import logging
import math
import os
import queue
import random
import re
import signal
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, wait
import time
import urllib.error
import urllib.request

import mysql.connector

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("world-chat")

CONF_PATH = "/srv/wow/etc/modules/mod_llm_chatter.conf"
MYSQL_ENV_PATH = "/srv/wow/.mysql.env"

# 10v10 playable races in Soulcore 7.x
ALLIANCE_RACES = (1, 3, 4, 7, 11, 12, 13, 14, 16, 20)
HORDE_RACES = (2, 5, 6, 8, 9, 10, 15, 17, 18, 19)
NEW_ALLIANCE_RACES = (12, 13, 14, 16, 20)
NEW_HORDE_RACES = (9, 15, 17, 18, 19)
ALLIANCE_SQL = "c.race IN (1,3,4,7,11,12,13,14,16,20)"
HORDE_SQL = "c.race IN (2,5,6,8,9,10,15,17,18,19)"

RACE_NAMES_ZH = {
    1: "人类", 2: "兽人", 3: "矮人", 4: "暗夜精灵", 5: "亡灵",
    6: "牛头人", 7: "侏儒", 8: "巨魔", 9: "地精", 10: "血精灵",
    11: "德莱尼", 12: "狼人", 13: "高等精灵", 14: "熊猫人", 15: "熊猫人",
    16: "狐人", 17: "狐人", 18: "夜之子", 19: "食人魔", 20: "地精",
}

ZONE_NAMES_ZH = {
    1: "丹莫罗", 3: "荒芜之地", 4: "诅咒之地", 8: "悲伤沼泽", 10: "暮色森林",
    11: "湿地", 12: "艾尔文森林", 14: "杜隆塔尔", 15: "尘泥沼泽", 16: "艾萨拉",
    17: "贫瘠之地", 28: "西瘟疫之地", 33: "荆棘谷", 36: "奥特兰克山脉",
    38: "洛克莫丹", 40: "西部荒野", 41: "逆风小径", 44: "赤脊山", 45: "阿拉希高地",
    46: "燃烧平原", 47: "辛特兰", 51: "灼热峡谷", 65: "龙骨荒野", 66: "祖达克",
    67: "风暴峭壁", 85: "提瑞斯法林地", 130: "银松森林", 139: "东瘟疫之地",
    141: "泰达希尔", 148: "黑海岸", 210: "冰冠冰川", 215: "莫高雷", 267: "希尔斯布莱德",
    331: "灰谷", 357: "菲拉斯", 361: "费伍德森林", 394: "灰熊丘陵", 400: "千针石林",
    405: "凄凉之地", 406: "石爪山脉", 440: "塔纳利斯", 490: "安戈洛环形山",
    491: "剃刀沼泽", 493: "月光林地", 495: "嚎风峡湾", 618: "冬泉谷", 722: "剃刀高地",
    907: "艾尔文瀑布秘境",
    1377: "希利苏斯", 1497: "幽暗城", 1519: "暴风城", 1537: "铁炉堡", 1637: "奥格瑞玛",
    1638: "雷霆崖", 1657: "达纳苏斯", 2597: "奥特兰克山谷", 2817: "晶歌森林",
    3430: "永歌森林", 3431: "逐日岛", 3433: "幽魂之地", 3483: "地狱火半岛",
    3487: "银月城", 3518: "纳格兰", 3519: "泰罗卡森林", 3520: "影月谷",
    3521: "赞加沼泽", 3522: "刀锋山", 3523: "虚空风暴", 3524: "秘蓝岛",
    3525: "秘血岛", 3526: "埃门谷", 3537: "北风苔原", 3557: "埃索达",
    3703: "沙塔斯城", 3711: "索拉查盆地", 4080: "奎尔丹纳斯岛", 4197: "冬拥湖",
    4395: "达拉然",
}

try:
    if "/srv/wow/tools" not in sys.path:
        sys.path.insert(0, "/srv/wow/tools")
    from locales import zhCN as _zhcn_mod
    if hasattr(_zhcn_mod, "ZONE_NAMES"):
        for _zid, _zname in _zhcn_mod.ZONE_NAMES.items():
            ZONE_NAMES_ZH.setdefault(int(_zid), _zname)
except Exception as _exc:
    log.warning("Optional locales.zhCN import skipped: %s", _exc)

DUNGEONS = [
    ("怒焰裂谷", 13, 18, 1),
    ("死亡矿井", 17, 24, 0),
    ("哀嚎洞穴", 17, 24, 2),
    ("艾尔文瀑布秘境", 18, 25, 2),
    ("影牙城堡", 22, 28, 2),
    ("黑暗深渊", 24, 30, 2),
    ("监狱", 24, 30, 0),
    ("诺莫瑞根", 29, 36, 2),
    ("血色修道院", 34, 42, 2),
    ("剃刀高地", 37, 43, 2),
    ("奥达曼", 41, 47, 2),
    ("祖尔法拉克", 44, 50, 2),
    ("玛拉顿", 46, 52, 2),
    ("神庙", 50, 56, 2),
    ("黑石深渊", 52, 60, 2),
    ("地狱火城墙", 59, 64, 2),
    ("鲜血熔炉", 61, 65, 2),
    ("法力陵墓", 64, 68, 2),
    ("乌特加德城堡", 70, 74, 2),
    ("魔枢", 71, 75, 2),
    ("艾卓尼鲁布", 72, 76, 2),
    ("达克萨隆要塞", 74, 78, 2),
    ("古达克", 76, 80, 2),
    ("闪电大厅", 78, 80, 2),
    ("英雄随机本", 80, 80, 2),
]

CLASS_ROLE_HINTS = {
    1: "战士", 2: "骑士", 3: "猎人", 4: "盗贼", 5: "牧师",
    6: "死骑", 7: "萨满", 8: "法师", 9: "术士", 11: "小德",
}

SOULCORE_SERVER_KNOWLEDGE = (
    "背景设定（魔兽3.3.5a WLK国服，仅作常识参考，严禁当托儿吹捧宣传本服特色）："
    "包含经典WLK团本(ICC/TOC/ULD/NAXX/宝库/黑龙)与H本、原创练级短本(艾尔文瀑布秘境/遗忘侏儒营地)、"
    "考古学副专业、宏伟宝库、每周主题周、野外变异怪、达拉然下水道搏击俱乐部、重铸与25级公会。"
    "红线：禁止推销腔、禁止文青古风腔、禁止长篇大论，必须像国服大脚世界频道真实老玩家一样简短直白、多用缩写黑话。"
)

LFG_TEMPLATES = [
    "{dg} 来T来奶 随便来DPS 速通 111",
    "{dg} 缺人 我{role} 马上开打 来的打1",
    "{dg} 效率队来{need} 我{role} 不墨迹 密",
    "排个{dg} 我{role} 来几个活人一起清任务 1",
    "{dg} 来奶和DPS 我{role} 直接开搞 111",
    "有打{dg}的吗 我{role} 差队友 来的密",
]

# v3 Real-State-Grounded: fake RAID_80_ADS & TRADE_SERVICE_ADS_* removed!
# Real profession material buy matrix: skill_id -> list of (min_skill, max_skill, item_entry, zh_name, fallback_unit_copper, hard_cap_copper)
PROF_BUY_REAGENTS = {
    164: [  # 锻造
        (1, 120, 2840, "铜锭", 1500, 8000),
        (100, 200, 2842, "银锭", 4000, 20000),
        (125, 225, 3575, "铁锭", 3500, 18000),
        (175, 275, 3860, "秘银锭", 8000, 35000),
        (250, 330, 12359, "瑟银锭", 12000, 50000),
        (300, 375, 23445, "魔铁锭", 15000, 60000),
        (350, 450, 36916, "钴锭", 22000, 90000),
        (390, 450, 36913, "萨隆邪铁锭", 25000, 100000),
    ],
    165: [  # 制皮
        (1, 120, 2318, "轻皮", 1000, 6000),
        (100, 200, 2319, "中皮", 2000, 10000),
        (150, 250, 4234, "重皮", 3500, 16000),
        (200, 300, 4304, "厚皮", 5000, 22000),
        (250, 330, 8170, "硬甲皮", 8000, 32000),
        (300, 375, 21887, "结缔皮", 10000, 40000),
        (350, 450, 33568, "北地皮", 15000, 60000),
    ],
    171: [  # 炼金
        (1, 100, 2447, "宁神花", 1000, 5000),
        (50, 150, 2450, "石南草", 2000, 10000),
        (100, 200, 2453, "魔皇草", 2500, 12000),
        (150, 250, 3820, "荆棘藻", 4500, 18000),
        (200, 300, 8831, "紫莲花", 6000, 26000),
        (300, 375, 22785, "魔草", 8000, 32000),
        (350, 450, 36901, "金苜蓿", 12000, 50000),
        (375, 450, 36905, "巫妖花", 18000, 80000),
    ],
    197: [  # 裁缝
        (1, 100, 2589, "亚麻布", 800, 4000),
        (75, 160, 2592, "毛料", 1500, 8000),
        (125, 220, 4306, "丝绸", 2000, 10000),
        (175, 260, 4338, "魔纹布", 3000, 14000),
        (250, 325, 14047, "符文布", 4500, 20000),
        (300, 375, 21877, "灵纹布", 5000, 22000),
        (350, 450, 33470, "霜纹布", 7000, 30000),
    ],
    202: [  # 工程
        (1, 120, 2840, "铜锭", 1500, 8000),
        (100, 200, 2841, "青铜锭", 2200, 11000),
        (150, 250, 3575, "铁锭", 3500, 18000),
        (200, 300, 3860, "秘银锭", 8000, 35000),
        (300, 375, 23445, "魔铁锭", 15000, 60000),
        (350, 450, 36916, "钴锭", 22000, 90000),
        (380, 450, 36913, "萨隆邪铁锭", 25000, 100000),
    ],
    333: [  # 附魔
        (1, 120, 10940, "奇异之尘", 2500, 12000),
        (100, 200, 11083, "灵魂之尘", 4000, 18000),
        (150, 260, 11137, "幻象之尘", 5500, 24000),
        (225, 315, 16204, "幻影之尘", 8000, 35000),
        (300, 375, 22445, "奥法之尘", 10000, 45000),
        (350, 450, 34054, "无限之尘", 12000, 55000),
    ],
    755: [  # 珠宝
        (1, 120, 2770, "铜矿石", 1200, 7000),
        (100, 200, 2771, "锡矿石", 2000, 10000),
        (150, 250, 2772, "铁矿石", 3000, 15000),
        (200, 300, 3858, "秘银矿石", 6500, 28000),
        (300, 375, 23424, "魔铁矿石", 12000, 50000),
        (350, 450, 36909, "钴矿石", 18000, 75000),
        (385, 450, 36912, "萨隆邪铁矿石", 20000, 85000),
    ],
    773: [  # 铭文
        (1, 120, 2449, "地根草", 1000, 6000),
        (100, 200, 2452, "雨燕草", 3000, 15000),
        (150, 250, 3356, "皇血草", 3500, 16000),
        (225, 315, 8838, "太阳草", 6000, 26000),
        (300, 375, 22789, "泰罗果", 8500, 38000),
        (350, 450, 36906, "冰棘草", 14000, 65000),
    ],
}

def fmt_price(copper: int) -> str:
    c = max(0, int(copper or 0))
    g = c // 10000
    s = (c % 10000) // 100
    if g > 0 and s > 0:
        return f"{g}G{s}Y"
    if g > 0:
        return f"{g}G"
    if s > 0:
        return f"{s}Y"
    return f"{max(1, c)}T"

def round_clean_copper(copper: int) -> int:
    c = max(100, int(copper or 0))
    if c >= 100000:
        return max(10000, (c // 10000) * 10000)
    if c >= 10000:
        return max(1000, (c // 500) * 500)
    return max(100, (c // 100) * 100)

BUY_CONFIRM_WORDS = ("买", "我要买", "我买", "买了", "要了", "收了", "成交", "交易", "1")
SELL_CONFIRM_WORDS = ("卖", "我卖", "卖给你", "出给你", "成交", "交易", "1")
TRADE_NEGATION_WORDS = ("不买", "不要", "不卖", "没有", "没货", "没带", "不够", "算了", "不用", "不要了", "不收", "不出")

LFG_FOLLOWUPS_GENERIC = [
    "祝你们出好东西啊 我这会儿在做别的",
    "我也刚打完这本 记得别拉太快",
    "这本摸奖全看脸 我上次连空三把",
    "加油 早点凑齐早点开",
    "缺不缺远程啊 不过我得先回城修下装",
]

LFG_FOLLOWUPS_NEW_DELVE = [
    "艾尔文瀑布秘境风景真不错 记得最后开秘境宝箱",
    "那本三个首领打完挺爽 18级就能排着去了",
    "瀑布秘境里注意别拉两波一起A 治疗有点吃紧",
    "刚排过艾尔文瀑布秘境 节奏挺轻快",
]

GATHER_TEMPLATES = {
    186: ["在{z}挖了会儿矿 点还行", "刚在{z}逛了一圈 顺手采矿", "{z}今天矿点抢的人不多 挺顺"],
    182: ["在{z}采药呢 顺便看看风景", "刚在{z}路过 摸了点草药", "在{z}采了一包草药 回头丢拍卖行"],
    393: ["在{z}边打怪边剥皮 效率还行", "这会儿在{z}刷点皮", "{z}这边剥皮怪刷新挺快"],
    356: ["在{z}钓了会儿鱼 挺解压", "这会儿在{z}蹲鱼点呢", "在{z}钓鱼发呆 比刷本轻松"],
}

CRAFT_SKILL_NAMES = {
    333: "附魔", 755: "珠宝", 171: "炼金", 164: "锻造",
    165: "制皮", 197: "裁缝", 202: "工程", 773: "铭文",
}

CRAFT_TEMPLATES = [
    "在{z}站着 {prof}可免费代工 自带材料密",
    "刚在{z}清包 有要{prof}代工的吗 免费",
    "这会儿在{z}挂机 {prof}自带材料直接密我",
]

CONTESTED_PVP_ZONES = (33, 45, 267, 440, 3483, 3518, 4197, 65, 210, 67, 3711)

CONTESTED_PVP_TEMPLATES = [
    "{z} 这会儿有对面阵营的 路过小心点",
    "注意一下 {z} 刚看到对面阵营在附近",
    "{z} 挺热闹的 两边人都在",
]

GUILD_RECRUIT_TEMPLATES = [
    "<{g}> 休闲养老团 周四五晚8点25ICC 缺稳定NQ暗牧 欢迎萌新回归",
    "<{g}> 25级满级公会招各职业活人 平时一起刷H本/大秘境/挖考古 来的密",
    "<{g}> 固定团补强 来强力DPS和双修治疗 分配透明不压力 进会打1",
    "<{g}> 招晚上在线活人 一起打随机本/清周常/做宏伟宝库 不卷进度 密",
    "<{g}> 休闲公会收人 萌新老手都欢迎 平时公会吹水打本互助 111",
    "<{g}> 备战25HICC 缺稳定FQ/奶萨/鸟德 补贴到位 详情密",
]

ZONE_CHAT_TEMPLATES = [
    "{z} 这会儿人还不少 怪刷挺快",
    "在{z}附近跑任务 跑得腿疼",
    "{z} 这边任务怪掉率感觉一般",
    "有没有在{z}附近的 一起顺路清怪啊",
    "{z} 风景还挺舒服 歇会儿",
    "包快满了 准备从{z}回城清一下",
    "有人知道{z}这边稀有一般几点刷吗",
    "{z} 这会儿挺清静 刷怪没人抢",
    "刚在{z}找了块空地准备扎个战团营地歇会儿",
    "在{z}练新种族感觉手感还真挺新鲜",
]

CITY_ZONE_IDS = {1497, 1519, 1537, 1637, 1638, 1657, 3487, 3557, 3703, 4395}

CITY_CHAT_TEMPLATES = [
    "在{z}拍卖行逛了半天 物价还挺稳",
    "刚回{z}修完装备 邮箱顺便清一下",
    "今天在{z}发会儿呆 看看门口插旗",
    "{z}这会儿人还挺多 站街都热闹",
    "刚在{z}学完技能 歇两分钟再出门",
    "有没有在{z}的 一起蹲个日常或本啊",
    "在{z}门口看了两把决斗 真刺激",
    "{z}邮箱旁边永远站满人 挺有氛围",
    "刚去达拉然克拉苏斯平台看了圈幻化 眼都挑花了",
    "站在{z}试了下新坐骑 确实比老版帅不少",
]

BUSY_WHISPER_REPLIES = [
    "刚打怪没看见 咋了",
    "正忙着清怪呢 等我打完",
    "在副本/战场里 晚点回你",
    "不好意思刚切出去回消息了",
    "这边怪有点多 一会儿说",
]

GROUP_REFUSE_REPLIES = [
    "这会儿有点事 下次一起吧",
    "我马上要下了 改天组",
    "刚准备去做别的任务 你们先组吧",
    "现在没空呢 抱歉",
]

GROUP_ACCEPT_REPLIES = ["拉你了", "发了，点下邀请", "组你了，进吧"]

LFG_KEYWORDS = ("求组", "组队", "来T", "来t", "来奶", "来治疗", "来DPS", "来dps", "差", "缺", "一起", "带", "开组", "有打")
QUESTION_KEYWORDS = ("?", "？", "在哪", "怎么", "哪儿", "谁知道", "请问", "哪里", "咋", "多少级")
QUESTION_MARKERS = ("?", "？", "几级", "多少级", "在哪", "怎么", "咋", "能去吗", "可以吗", "什么本", "带吗")

# An active recruitment gives short replies their context. Do not match digits inside prices or levels.
_GROUP_REQUEST = re.compile(r"组我|拉我|邀我|带我|加我进[队组]|组个队|一起组队|求组")
_LFG_ROLE = r"(?:[1-8]?\d级?)?(?:牧师|奶牧|神牧|暗牧|戒律牧|防战|狂暴战|战士|法师|冰法|火法|术士|萨满|增强萨|元素萨|小德|德鲁伊|熊德|鸟德|猎人|盗贼|骑士|防骑|惩戒骑|奶骑|奶德|奶萨|治疗|输出|[坦奶]|坦克|dps|t|dk|fs|zs|ms|lr|dz|ss|sm|qs|xd|nq|fq|nd|mt)"


def classify_lfg_whisper(msg: str) -> str:
    text = re.sub(r"[\s,，。！？!?~～、]+", "", strip_wow_links(msg).lower())
    if text in ("pass", "no", "不", "不了", "免了"):
        return "decline"
    if re.search(r"别[组拉邀带加]|不用|不要|算了|没空|已.{0,2}队|有队了|不(?:想|能|用)?[去来组进打拉]|[去来打进]不了|发错|密错|下线", text):
        return "decline"
    if re.search(r"公会|工会|入会|附魔|传送|开门|金币|买|卖|交易|多少钱|加好友", text):
        return "other"
    if _GROUP_REQUEST.search(text) or re.fullmatch(r"1|\++1?|＋+|去|进|来|我去|我来|我要去|我也去|我也来|进组|申请入队", text):
        return "apply"
    if re.search(r"还缺|缺不缺|缺.*[吗么不]|还有.*[坑位人]|有位置|有坑|满[了没吗]|几级|多少级|什么本|哪个本", text):
        return "inquiry"
    if re.fullmatch(rf"(?:我是|我)?{_LFG_ROLE}(?:能去|可以去|能来|要|能进|可以|行)?[吗么不]?", text):
        return "apply"
    if re.search(r"(?:我|咱)(?:能|可以)(?:去|来|进组|一起)", text):
        return "apply"
    return "other"


def recruitment_blocker(snapshot, expected_group=0):
    group_id, can_invite, group_type, members, player_group, quest_active, online = snapshot
    if not online:
        return "人不在线了", True
    if not quest_active:
        return "这个任务我已经不做了", True
    if expected_group and group_id != expected_group:
        return "刚才那队散了", True
    if group_id and group_type != 0:
        return "现在这个队不能直接拉人了", True
    if group_id and not can_invite:
        return "我现在不是队长了", True
    if members >= 5:
        return "刚满了", True
    if player_group:
        return ("咱俩已经在一队了" if player_group == group_id else "你已经有队了"), False
    return "", False


def format_lfg_inquiry_reply(label: str, msg: str = "", min_lv=None, members=None) -> str:
    activity = label if label and label != "组队" else ""
    if re.search(r"多少级|几级|等级", msg) and min_lv:
        return f"{activity}大概{min_lv}级起，想来的话回个1"
    if re.search(r"装等|\bgs\b|多少gs|gs多少", msg, re.I):
        return f"{activity}招募没写装等，想来的话回个1"
    if members and re.search(r"几[个名位人]|差几|缺几|还剩|多少人|几等几", msg):
        return f"{activity}现在{members}人，还差{5 - members}个，来的话回个1"
    return f"{activity}还在找人，来的话回个1"


def requests_one_gold(msg: str) -> bool:
    text = re.sub(r"[\s,，。！？!?~～]+", "", msg.lower())
    if re.search(r"不要|别给|不用|不给|给你|给他|给她|还钱|买|卖|交易|[2-9二两三四五六七八九十百千万]|\d\d|[.点]\d", text):
        return False
    return bool(re.search(
        r"(?:给|送|赏|讨|求|施舍)(?:给)?(?:我|咱)?(?:点|个|一点|一枚|1个|一个|一|1)?(?:金币?|钱|g)"
        r"(?:吧|呗|呀|啊|嘛|行吗|可以吗|好吗|求求了|谢谢|老板|大佬|大哥)*$", text))


AI_SLOP_MARKERS = (
    "请问有什么", "很高兴为您", "作为一名", "作为一个ai", "我是ai",
    "祝您游戏愉快", "随时为您", "感谢您的", "您好，", "亲，", "有什么可以帮",
)

# V1.3 Batch 1: Bounded structured long-term memory constants (MySQL-backed, fail-open).
MEMORY_ALLOWED_EVENT_TYPES = frozenset({
    "group_joined",    # Confirmed group/dungeon/quest team-up
    "trade_sell",      # Confirmed bot-to-player sale
    "trade_buy",       # Confirmed bot-from-player purchase
    "gift_gold",       # Confirmed gold gift delivery
    "skill_service",   # Confirmed utility skill service (water/food/buff/heal/portal)
    "guild_invite",    # Confirmed guild invite delivery
    "guild_interact",  # Confirmed guild interaction milestone
    "conflict",        # Explicit conflict/grudge event
})

MEMORY_SERVICE_LABELS = {
    "water": "搓了点水",
    "food": "搓了点面包",
    "heal": "加了口血",
    "resurrect": "复活了对方",
    "intellect": "拍了智力",
    "stamina": "拍了耐力",
    "mark": "拍了野性印记",
    "portal_org": "开了奥格瑞玛传送门",
    "portal_sw": "开了暴风城传送门",
    "quest_help": "帮打了任务怪",
}

MEMORY_SUMMARY_MAX_CHARS = 160
MEMORY_RECALL_MAX_ITEMS = 3
MEMORY_RECALL_MAX_CHARS = 220
MEMORY_MIN_IMPORTANCE = 1
MEMORY_MAX_IMPORTANCE = 5


def clean_memory_summary(text, max_chars=MEMORY_SUMMARY_MAX_CHARS) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"[\r\n\t]+", " ", str(text))
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    cap = max(1, min(int(max_chars or MEMORY_SUMMARY_MAX_CHARS), MEMORY_SUMMARY_MAX_CHARS))
    if len(cleaned) > cap:
        cleaned = cleaned[: max(1, cap - 1)].rstrip() + "…"
    return cleaned


def format_memory_prompt_hint(events, target_name="", max_chars=MEMORY_RECALL_MAX_CHARS) -> str:
    if not events:
        return ""
    cap = max(32, min(int(max_chars or MEMORY_RECALL_MAX_CHARS), MEMORY_RECALL_MAX_CHARS))
    prefix = f"你记得和「{target_name}」的近期真实交集：" if target_name else "你记得最近的真实交集："
    suffix = "。相关时可自然提起，别生硬背诵。"
    body_budget = cap - len(prefix) - len(suffix)
    if body_budget <= 8:
        return ""
    parts = []
    used = 0
    for ev in events[:MEMORY_RECALL_MAX_ITEMS]:
        raw = ev.get("summary") if isinstance(ev, dict) else str(ev)
        piece = clean_memory_summary(raw, max_chars=min(80, body_budget))
        if not piece:
            continue
        sep = 1 if parts else 0
        remain = body_budget - used - sep
        if remain <= 0:
            break
        if len(piece) > remain:
            if remain < 6:
                break
            piece = piece[: remain - 1].rstrip() + "…"
        parts.append(piece)
        used += sep + len(piece)
    if not parts:
        return ""
    return f"{prefix}{'；'.join(parts)}{suffix}"


# V1.3 Batch 2: Deterministic, auditable social bond delta rules & bounded context.
BOND_MIN_AFFINITY = -100
BOND_MAX_AFFINITY = 150
BOND_MIN_FAVOURS = -50
BOND_MAX_FAVOURS = 50
BOND_LAST_GRUDGE_MAX_CHARS = 24
BOND_REASON_MAX_CHARS = 160
BOND_PROMPT_MAX_CHARS = 160
BOND_GUILD_MAX_NOTES = 3
BOND_GUILD_MAX_CHARS = 180

# Only confirmed real-action outcomes may trigger bond deltas; AI replies are never allowed.
BOND_EVENT_RULES = {
    "group_joined": {
        "affinity": 6,
        "encounters": 1,
        "times_grouped": 1,
        "dungeons_together": 0,
        "grudge_events": 0,
        "favours_owed": 0,
        "default_grudge": "",
    },
    "trade_sell": {
        "affinity": 3,
        "encounters": 1,
        "times_grouped": 0,
        "dungeons_together": 0,
        "grudge_events": 0,
        "favours_owed": 0,
        "default_grudge": "",
    },
    "trade_buy": {
        "affinity": 4,
        "encounters": 1,
        "times_grouped": 0,
        "dungeons_together": 0,
        "grudge_events": 0,
        "favours_owed": 0,
        "default_grudge": "",
    },
    "gift_gold": {
        "affinity": 5,
        "encounters": 1,
        "times_grouped": 0,
        "dungeons_together": 0,
        "grudge_events": 0,
        "favours_owed": -1,
        "default_grudge": "",
    },
    "skill_service": {
        "affinity": 2,
        "encounters": 1,
        "times_grouped": 0,
        "dungeons_together": 0,
        "grudge_events": 0,
        "favours_owed": -1,
        "default_grudge": "",
    },
    "guild_invite": {
        "affinity": 8,
        "encounters": 1,
        "times_grouped": 0,
        "dungeons_together": 0,
        "grudge_events": 0,
        "favours_owed": 0,
        "default_grudge": "",
    },
    "guild_interact": {
        "affinity": 2,
        "encounters": 1,
        "times_grouped": 0,
        "dungeons_together": 0,
        "grudge_events": 0,
        "favours_owed": 0,
        "default_grudge": "",
    },
    "conflict": {
        "affinity": -15,
        "encounters": 1,
        "times_grouped": 0,
        "dungeons_together": 0,
        "grudge_events": 1,
        "favours_owed": 0,
        "default_grudge": "conflict",
    },
}


def clamp_bond_value(value: int, lo: int, hi: int) -> int:
    try:
        v = int(value)
    except (TypeError, ValueError):
        v = 0
    return max(lo, min(hi, v))


def format_bond_prompt_hint(bond: dict, target_name: str, max_chars: int = BOND_PROMPT_MAX_CHARS) -> str:
    """Format a bounded single-target relationship hint for whisper/targeted prompts."""
    if not isinstance(bond, dict):
        return ""
    cap = max(32, min(int(max_chars or BOND_PROMPT_MAX_CHARS), BOND_PROMPT_MAX_CHARS))
    pname = clean_memory_summary(target_name or "对方", max_chars=24) or "对方"
    aff = int(bond.get("affinity", 0) or 0)
    dgs = int(bond.get("dungeons_together", 0) or 0)
    grp = int(bond.get("times_grouped", 0) or 0)
    grudges = int(bond.get("grudge_events", 0) or 0)
    last_grudge = clean_memory_summary(bond.get("last_grudge") or "", max_chars=BOND_LAST_GRUDGE_MAX_CHARS)
    befriended = int(bond.get("befriended", 0) or 0)
    favours = int(bond.get("favours_owed", 0) or 0)

    parts = []
    if aff <= -20 or (grudges > 0 and aff < 15):
        detail = f"，曾有摩擦:{last_grudge}" if last_grudge else (f"，摩擦{grudges}次" if grudges > 0 else "")
        parts.append(f"你对「{pname}」有点芥蒂（好感度{aff}{detail}），语气冷淡一点")
    elif befriended or aff >= 25:
        parts.append(f"你跟「{pname}」关系不错（好感度{aff}），语气熟络热情一点")
    elif aff >= 10:
        parts.append(f"你跟「{pname}」打过照面（好感度{aff}），语气挺友善")

    if grudges > 0 and aff >= 15:
        parts.append(f"以前有过摩擦({last_grudge})" if last_grudge else "以前闹过小别扭")

    if dgs > 0:
        parts.append(f"一起下过{dgs}次副本")
    elif grp > 0:
        parts.append(f"以前组队玩过{grp}次")

    if favours >= 2:
        parts.append("你欠对方人情")
    elif favours <= -2:
        parts.append("帮过对方几次")

    if not parts:
        return ""

    # Fit within hard cap (reserve 1 char for trailing '。').
    body_budget = cap - 1
    chosen = []
    used = 0
    for piece in parts:
        sep = 1 if chosen else 0
        remain = body_budget - used - sep
        if remain <= 0:
            break
        if len(piece) > remain:
            if not chosen and remain >= 6:
                chosen.append(piece[: remain - 1].rstrip() + "…")
            elif remain >= 8:
                chosen.append(piece[: remain - 1].rstrip() + "…")
            break
        chosen.append(piece)
        used += sep + len(piece)
    if not chosen:
        return ""
    return "；".join(chosen) + "。"


def format_guild_bond_notes(
    notes,
    max_items: int = BOND_GUILD_MAX_NOTES,
    max_chars: int = BOND_GUILD_MAX_CHARS,
) -> list:
    """Enforce hard item and total-character caps on guild relationship context."""
    if not notes:
        return []
    eff_items = max(1, min(int(max_items or BOND_GUILD_MAX_NOTES), BOND_GUILD_MAX_NOTES))
    eff_chars = max(32, min(int(max_chars or BOND_GUILD_MAX_CHARS), BOND_GUILD_MAX_CHARS))
    out = []
    used = 0
    for raw in notes:
        if len(out) >= eff_items:
            break
        note = clean_memory_summary(raw, max_chars=72)
        if not note:
            continue
        sep = 1 if out else 0
        remain = eff_chars - used - sep
        if remain <= 0:
            break
        if len(note) > remain:
            if remain < 10:
                break
            note = note[: remain - 1].rstrip() + "…"
        out.append(note)
        used += sep + len(note)
    return out


# V1.4: Real economy guards, executable skill service capabilities, profession matrix,
# dynamic price bounds, short-lived service holds, and auditable events.
ECONOMY_ALLOWED_EVENT_TYPES = frozenset({
    "trade_sell",
    "trade_buy",
    "gift_gold",
    "skill_service",
})

ECONOMY_MIN_UNIT_COPPER = 100
ECONOMY_MAX_UNIT_COPPER = 2000000
ECONOMY_MAX_TOTAL_COPPER = 5000000
ECONOMY_DAILY_BUY_CAP_COPPER = 200 * 10000  # 200G / day / real player (aligned with Lua)
ECONOMY_DAILY_TX_CAP = 10                   # max 10 bot-trade transactions / day / player
SERVICE_HOLD_DEFAULT_TTL_SEC = 45           # aligned with C++ SocialPlan 35s timeout + buffer
SERVICE_HOLD_MIN_TTL_SEC = 10
SERVICE_HOLD_MAX_TTL_SEC = 180
SERVICE_HOLD_RELEASE_STATUSES = frozenset({"released", "failed", "expired"})

# Strictly aligned with C++ PlayerbotAI::StartSocialPlan supported utility services.
# class_id: 2=Paladin, 5=Priest, 7=Shaman, 8=Mage, 11=Druid. team: None=both, 0=Alliance, 1=Horde.
EXECUTABLE_SKILL_SERVICES = {
    "water": {
        "classes": frozenset({8}),
        "min_level": 4,
        "team": None,
        "label": "搓水",
        "ad_eligible": True,
        "ad_phrase": "免费搓水，要的密我",
        "requires_group": False,
        "reagent_entry": 0,
        "fee_copper": 0,
        "hold_ttl_sec": 45,
    },
    "food": {
        "classes": frozenset({8}),
        "min_level": 6,
        "team": None,
        "label": "搓面包",
        "ad_eligible": True,
        "ad_phrase": "免费搓面包，要的密我",
        "requires_group": False,
        "reagent_entry": 0,
        "fee_copper": 0,
        "hold_ttl_sec": 45,
    },
    "intellect": {
        "classes": frozenset({8}),
        "min_level": 1,
        "team": None,
        "label": "拍智力",
        "ad_eligible": True,
        "ad_phrase": "顺手免费拍智力，要的密我",
        "requires_group": False,
        "reagent_entry": 0,
        "fee_copper": 0,
        "hold_ttl_sec": 35,
    },
    "portal_sw": {
        "classes": frozenset({8}),
        "min_level": 40,
        "team": 0,
        "label": "开暴风城门",
        "ad_eligible": True,
        "ad_phrase": "可开暴风城传送门，需要的先组或密我",
        "requires_group": True,
        "reagent_entry": 17032,
        "fee_copper": 0,
        "hold_ttl_sec": 45,
    },
    "portal_org": {
        "classes": frozenset({8}),
        "min_level": 40,
        "team": 1,
        "label": "开奥格瑞玛门",
        "ad_eligible": True,
        "ad_phrase": "可开奥格瑞玛传送门，需要的先组或密我",
        "requires_group": True,
        "reagent_entry": 17032,
        "fee_copper": 0,
        "hold_ttl_sec": 45,
    },
    "stamina": {
        "classes": frozenset({5}),
        "min_level": 1,
        "team": None,
        "label": "拍耐力",
        "ad_eligible": True,
        "ad_phrase": "顺手免费拍耐力，要的密我",
        "requires_group": False,
        "reagent_entry": 0,
        "fee_copper": 0,
        "hold_ttl_sec": 35,
    },
    "mark": {
        "classes": frozenset({11}),
        "min_level": 1,
        "team": None,
        "label": "拍爪子",
        "ad_eligible": True,
        "ad_phrase": "顺手免费拍野性印记，要的密我",
        "requires_group": False,
        "reagent_entry": 0,
        "fee_copper": 0,
        "hold_ttl_sec": 35,
    },
    "heal": {
        "classes": frozenset({2, 5, 7, 11}),
        "min_level": 1,
        "team": None,
        "label": "加血",
        "ad_eligible": False,
        "ad_phrase": "",
        "requires_group": False,
        "reagent_entry": 0,
        "fee_copper": 0,
        "hold_ttl_sec": 35,
    },
    "resurrect": {
        "classes": frozenset({2, 5, 7, 11}),
        "min_level": 12,
        "team": None,
        "label": "复活",
        "ad_eligible": False,
        "ad_phrase": "",
        "requires_group": False,
        "reagent_entry": 0,
        "fee_copper": 0,
        "hold_ttl_sec": 45,
    },
    "quest_help": {
        "classes": None,
        "min_level": 1,
        "team": None,
        "label": "帮打任务怪",
        "ad_eligible": False,
        "ad_phrase": "",
        "requires_group": False,
        "reagent_entry": 0,
        "fee_copper": 0,
        "hold_ttl_sec": 45,
    },
}

# Real WLK 3.3.5 profession capability matrix grounded in character_skills + PROF_BUY_REAGENTS.
# Note: auto_craft_executable is strictly False because C++ does not yet expose an automated
# player-to-bot craft trade window; bots must never fabricate recipes or promise automated crafting.
PROFESSION_SERVICE_MATRIX = {
    164: {"name": "锻造", "category": "crafting", "max_skill": 450, "buy_reagents_executable": True, "auto_craft_executable": False},
    165: {"name": "制皮", "category": "crafting", "max_skill": 450, "buy_reagents_executable": True, "auto_craft_executable": False},
    171: {"name": "炼金", "category": "crafting", "max_skill": 450, "buy_reagents_executable": True, "auto_craft_executable": False},
    197: {"name": "裁缝", "category": "crafting", "max_skill": 450, "buy_reagents_executable": True, "auto_craft_executable": False},
    202: {"name": "工程", "category": "crafting", "max_skill": 450, "buy_reagents_executable": True, "auto_craft_executable": False},
    333: {"name": "附魔", "category": "crafting", "max_skill": 450, "buy_reagents_executable": True, "auto_craft_executable": False},
    755: {"name": "珠宝", "category": "crafting", "max_skill": 450, "buy_reagents_executable": True, "auto_craft_executable": False},
    773: {"name": "铭文", "category": "crafting", "max_skill": 450, "buy_reagents_executable": True, "auto_craft_executable": False},
    182: {"name": "草药学", "category": "gathering", "max_skill": 450, "buy_reagents_executable": False, "auto_craft_executable": False},
    186: {"name": "采矿", "category": "gathering", "max_skill": 450, "buy_reagents_executable": False, "auto_craft_executable": False},
    393: {"name": "剥皮", "category": "gathering", "max_skill": 450, "buy_reagents_executable": False, "auto_craft_executable": False},
    356: {"name": "钓鱼", "category": "gathering", "max_skill": 450, "buy_reagents_executable": False, "auto_craft_executable": False},
    185: {"name": "烹饪", "category": "secondary", "max_skill": 450, "buy_reagents_executable": False, "auto_craft_executable": False},
    129: {"name": "急救", "category": "secondary", "max_skill": 450, "buy_reagents_executable": False, "auto_craft_executable": False},
}

SERVICE_AD_CONFIRM_WORDS = ("1", "要", "来", "来一个", "来组", "帮我弄一下", "麻烦了", "求", "给点", "给我")


def can_bot_perform_profession_service(skill_id: int, skill_val: int, action: str = "buy_reagents") -> tuple:
    """Deterministically verify whether a bot can perform a profession-backed economy action."""
    if isinstance(skill_id, bool) or isinstance(skill_val, bool):
        return False, "专业数据异常"
    try:
        sid = int(skill_id or 0)
        val = int(skill_val or 0)
    except (TypeError, ValueError):
        return False, "专业数据异常"
    spec = PROFESSION_SERVICE_MATRIX.get(sid)
    if not spec:
        return False, "这专业我没学"
    if val <= 0:
        return False, f"我还没练{spec['name']}"
    act = str(action or "buy_reagents").strip().lower()
    if act in ("auto_craft", "craft", "enchant"):
        return False, f"我会{spec['name']}，但现在还不支持直接代工"
    if act == "buy_reagents":
        if not spec.get("buy_reagents_executable"):
            return False, f"{spec['name']}不用收制造材料"
        if val < 50:
            return False, f"我{spec['name']}才{val}点，还不用收材料"
        return True, ""
    return False, "这个专业操作还不支持"


def can_bot_perform_skill_service(
    service_key: str,
    class_id: int,
    level: int = 60,
    team=None,
    in_group=None,
) -> tuple:
    """Deterministically verify whether a bot can execute a real C++ social skill service."""
    key = str(service_key or "").strip().lower()
    spec = EXECUTABLE_SKILL_SERVICES.get(key)
    if not spec:
        return False, "这个我帮不上忙"
    try:
        cid = int(class_id or 0)
        lv = int(level or 0)
    except (TypeError, ValueError):
        return False, "这会儿帮不上"
    allowed_classes = spec["classes"]
    if allowed_classes is not None and cid not in allowed_classes:
        return False, f"我这职业不会{spec['label']}呀"
    if lv < int(spec["min_level"]):
        return False, f"我才{lv}级，还没学{spec['label']}呢"
    req_team = spec["team"]
    if req_team is not None and team is not None:
        try:
            if int(team) != int(req_team):
                return False, f"阵营不对，我开不了{spec['label']}"
        except (TypeError, ValueError):
            return False, f"阵营不对，我开不了{spec['label']}"
    if in_group is False and spec.get("requires_group"):
        return False, f"{spec['label']}得先组队，咱俩站近点"
    return True, ""


def get_profession_reagent_bounds(item_entry: int, skill_id: int = 0):
    """Return (min_unit_copper, max_unit_copper, fallback_unit_copper) for a real profession reagent, or None."""
    try:
        ientry = int(item_entry or 0)
        sid = int(skill_id or 0)
    except (TypeError, ValueError):
        return None
    if ientry <= 0:
        return None
    skill_lists = []
    if sid > 0 and sid in PROF_BUY_REAGENTS:
        skill_lists.append(PROF_BUY_REAGENTS[sid])
    else:
        skill_lists.extend(PROF_BUY_REAGENTS.values())
    floors = []
    caps = []
    fallbacks = []
    for entries in skill_lists:
        for _min_sk, _max_sk, entry, _zh, fb, hc in entries:
            if int(entry) == ientry:
                eff_fb = max(ECONOMY_MIN_UNIT_COPPER, int(fb))
                eff_floor = max(ECONOMY_MIN_UNIT_COPPER, eff_fb // 2)
                eff_cap = min(ECONOMY_MAX_UNIT_COPPER, max(eff_floor, int(hc)))
                floors.append(eff_floor)
                caps.append(eff_cap)
                fallbacks.append(eff_fb)
    if not caps:
        return None
    return min(floors), max(caps), int(fallbacks[0])


def get_bot_profession_capabilities(skills: dict) -> list:
    """Build deterministic real profession capabilities from character_skills {skill_id: skill_val}."""
    if not isinstance(skills, dict):
        return []
    out = []
    for raw_sid in sorted(skills.keys(), key=lambda x: str(x)):
        try:
            sid = int(raw_sid)
            raw_val = skills[raw_sid]
            if isinstance(raw_val, bool):
                continue
            val = int(raw_val)
        except (TypeError, ValueError):
            continue
        spec = PROFESSION_SERVICE_MATRIX.get(sid)
        if not spec or val <= 0:
            continue
        clamped = max(1, min(val, int(spec["max_skill"])))
        reagents = [
            int(r[2]) for r in PROF_BUY_REAGENTS.get(sid, ())
            if int(r[0]) <= clamped <= int(r[1])
        ]
        out.append({
            "skill_id": sid,
            "name": spec["name"],
            "category": spec["category"],
            "level": clamped,
            "max_skill": int(spec["max_skill"]),
            "buy_reagents_executable": bool(spec["buy_reagents_executable"]),
            "auto_craft_executable": bool(spec["auto_craft_executable"]),
            "reagent_entries": reagents,
        })
    return out


def get_item_dynamic_price_bounds(
    item_entry: int,
    *,
    mode: str = "sell",
    sell_price: int = 0,
    quality: int = 1,
    ah_prices: dict = None,
    fallback_u: int = 0,
    hard_cap: int = 0,
    skill_id: int = 0,
) -> tuple:
    """Compute bounded dynamic (min_unit_copper, max_unit_copper, suggested_unit_copper).

    Clamps AH median quotes inside deterministic item/reagent floors and hard safety ceilings so
    neither AH anomalies nor LLM hallucinations can produce extreme prices.
    """
    raw_med = (ah_prices or {}).get(int(item_entry)) if isinstance(ah_prices, dict) and not isinstance(item_entry, bool) else None
    med = None
    if raw_med is not None and not isinstance(raw_med, bool):
        try:
            mf = float(raw_med)
            if math.isfinite(mf) and mf > 0:
                med = int(mf)
        except (TypeError, ValueError):
            med = None

    eff_mode = str(mode or "sell").strip().lower()
    if eff_mode == "buy":
        reagent_bounds = get_profession_reagent_bounds(item_entry, skill_id=skill_id)
        if fallback_u and not isinstance(fallback_u, bool):
            fb = max(ECONOMY_MIN_UNIT_COPPER, int(fallback_u))
        elif reagent_bounds is not None:
            fb = reagent_bounds[2]
        else:
            fb = ECONOMY_MIN_UNIT_COPPER
        if hard_cap and not isinstance(hard_cap, bool):
            cap = min(ECONOMY_MAX_UNIT_COPPER, max(fb, int(hard_cap)))
        elif reagent_bounds is not None:
            cap = reagent_bounds[1]
        else:
            cap = min(ECONOMY_MAX_UNIT_COPPER, max(fb, fb * 4))
        floor_p = max(ECONOMY_MIN_UNIT_COPPER, fb // 2)
        if cap < floor_p:
            cap = floor_p
        base_p = int(med * 0.90) if (med and med > 0) else fb
        suggested = round_clean_copper(min(cap, max(floor_p, base_p)))
        suggested = max(floor_p, min(cap, suggested))
        return floor_p, cap, suggested

    sp = max(50, int(sell_price or 50))
    min_p = max(ECONOMY_MIN_UNIT_COPPER, sp * 2)
    max_p = min(ECONOMY_MAX_UNIT_COPPER, max(min_p * 2, sp * 50))
    if med and med > 0:
        suggested = round_clean_copper(max(min_p, min(max_p, med)))
    else:
        q_mult = {1: 3, 2: 4, 3: 6, 4: 10}.get(int(quality or 1), 3)
        suggested = round_clean_copper(max(min_p, min(max_p, sp * q_mult)))
    suggested = max(min_p, min(max_p, suggested))
    return min_p, max_p, suggested


def format_bot_capability_hint(
    class_id: int,
    level: int = 60,
    team=None,
    skills: dict = None,
    max_chars: int = 96,
) -> str:
    """Format a compact factual capability hint from real class/level/skills to prevent LLM fabrication."""
    try:
        cid = int(class_id or 0)
        lv = int(level or 0)
    except (TypeError, ValueError):
        return ""
    parts = []
    if cid > 0 and lv > 0:
        svc_labels = []
        for skey, spec in EXECUTABLE_SKILL_SERVICES.items():
            if not spec.get("ad_eligible"):
                continue
            ok, _ = can_bot_perform_skill_service(skey, cid, lv, team)
            if ok:
                svc_labels.append(spec["label"])
        if svc_labels:
            parts.append("你真实可免费帮做：" + "/".join(svc_labels[:4]))
    profs = get_bot_profession_capabilities(skills or {})
    if profs:
        prof_strs = [f"{p['name']}{p['level']}" for p in profs[:2]]
        parts.append("真实专业：" + "、".join(prof_strs) + "（暂不支持自动代工）")
    if not parts:
        return ""
    text = "。".join(parts) + "。"
    cap = max(32, min(int(max_chars or 96), 140))
    if len(text) > cap:
        text = text[: cap - 1].rstrip("。、/") + "。"
    return text


def validate_trade_price(
    unit_copper,
    item_count,
    total_copper=None,
    *,
    min_unit: int = ECONOMY_MIN_UNIT_COPPER,
    max_unit: int = ECONOMY_MAX_UNIT_COPPER,
    max_total: int = ECONOMY_MAX_TOTAL_COPPER,
) -> tuple:
    """Validate trade unit price, count, and total copper within hard safety bounds."""
    if isinstance(unit_copper, bool) or isinstance(item_count, bool) or isinstance(total_copper, bool):
        return False, "invalid_bool"
    try:
        u_f = float(unit_copper)
        c_f = float(item_count)
    except (TypeError, ValueError):
        return False, "invalid_number"
    if not (math.isfinite(u_f) and math.isfinite(c_f)):
        return False, "non_finite"
    u = int(u_f)
    cnt = int(c_f)
    if cnt <= 0 or cnt > 200:
        return False, "invalid_count"
    if u < int(min_unit) or u > int(max_unit):
        return False, "unit_out_of_bounds"
    expected_total = u * cnt
    if total_copper is not None:
        try:
            t_f = float(total_copper)
        except (TypeError, ValueError):
            return False, "invalid_total"
        if not math.isfinite(t_f):
            return False, "non_finite_total"
        tot = int(t_f)
        if tot <= 0 or tot > int(max_total):
            return False, "total_out_of_bounds"
        if tot != expected_total:
            return False, "total_mismatch"
    elif expected_total <= 0 or expected_total > int(max_total):
        return False, "total_out_of_bounds"
    return True, ""


# V1.5 Batch 1: Autonomous bot life events (Lua-confirmed only), bounded recall, and fail-open sync.
LIFE_ALLOWED_EVENT_TYPES = frozenset({
    "life_action",
    "homestead_rest",
    "homestead_farm",
    "homestead_workshop",
    "camp_rest",
    "patrol",
    "social_idle",
    "expedition",
})

LIFE_ALLOWED_ACTION_KEYS = frozenset({
    "rest_home",
    "farm",
    "workshop",
    "camp",
    "patrol",
    "social_idle",
})

LIFE_ALLOWED_SOURCE_ORIGINS = frozenset({
    "lua_action",
    "lua_life",
    "lua_homestead",
    "lua_island",
})

LIFE_RECALL_MAX_ITEMS = 2
LIFE_RECALL_MAX_CHARS = 160
LIFE_SUMMARY_MAX_CHARS = 120
LIFE_EVENT_WINDOW_HOURS = 24
LIFE_ENERGY_MIN = 0
LIFE_ENERGY_MAX = 100
LIFE_MOOD_MIN = 0
LIFE_MOOD_MAX = 100
LIFE_LOW_ENERGY_REST = 25
LIFE_SLEEPY_ENERGY_REST = 45
LIFE_LOW_MOOD_RELAX = 30


def clamp_life_metric(value, lo: int = 0, hi: int = 100) -> int:
    """Clamp life metrics (energy/mood/hour) safely into [lo, hi], rejecting bool/NaN/inf."""
    if isinstance(value, bool) or value is None:
        return int(lo)
    try:
        fv = float(value)
    except (TypeError, ValueError):
        return int(lo)
    if not math.isfinite(fv):
        return int(lo)
    iv = int(round(fv))
    return max(int(lo), min(int(hi), iv))


def get_life_schedule_state(schedule_hint: str, hour: int) -> tuple:
    """Mirror SoulcoreIslandLife.GetScheduleState for deterministic schedule-window selection."""
    hint = str(schedule_hint or "")
    h = clamp_life_metric(hour, 0, 23)
    is_night_owl = ("夜" in hint) or ("凌晨" in hint) or ("晚" in hint)
    is_early = ("清" in hint) or ("早" in hint) or ("白" in hint)
    if is_night_owl and (h >= 20 or h < 4):
        return "active", 1.0
    if is_early and (6 <= h < 14):
        return "active", 1.0
    if (1 <= h < 6) and not is_night_owl:
        return "sleepy", 0.35
    return "normal", 0.75


def select_life_action(
    hour: int,
    *,
    schedule_hint: str = "",
    archetype: str = "",
    class_id: int = 0,
    energy: int = 80,
    mood: int = 75,
    has_home: bool = False,
    has_camp: bool = False,
    island_job_key: str = "",
) -> str:
    """Deterministic V1.5 action selector aligned with 05_BotAutonomousLife.lua."""
    h = clamp_life_metric(hour, 0, 23)
    e = clamp_life_metric(energy, LIFE_ENERGY_MIN, LIFE_ENERGY_MAX)
    m = clamp_life_metric(mood, LIFE_MOOD_MIN, LIFE_MOOD_MAX)
    hint = str(schedule_hint or "")
    arch = str(archetype or "").strip().lower()
    job_key = str(island_job_key or "").strip().lower()
    try:
        cid = int(class_id or 0) if not isinstance(class_id, bool) else 0
    except (TypeError, ValueError):
        cid = 0

    sched_state, _ = get_life_schedule_state(hint, h)
    if e <= LIFE_LOW_ENERGY_REST:
        return "rest_home" if has_home else "camp"
    if sched_state == "sleepy" and e <= LIFE_SLEEPY_ENERGY_REST:
        return "rest_home" if has_home else "camp"

    if m <= LIFE_LOW_MOOD_RELAX:
        if has_camp or not has_home:
            return "camp" if (h >= 18 or h < 6) else "social_idle"
        return "social_idle"

    if sched_state == "sleepy":
        return "rest_home" if has_home else "camp"

    if h in (23, 0):
        is_night_owl = ("夜" in hint) or ("凌晨" in hint) or ("晚" in hint)
        if not is_night_owl:
            return "rest_home" if has_home else "camp"

    if 6 <= h < 11:
        if job_key == "forging" or arch in ("crafter_gatherer", "goblin_trader"):
            return "workshop"
        if job_key in ("herbal", "fishing") or arch == "casual_collector" or has_home:
            return "farm"
        if cid in (1, 2, 3, 4, 6):
            return "patrol"
        return "camp"

    if 11 <= h < 18:
        if job_key == "forging" or arch in ("crafter_gatherer", "goblin_trader"):
            return "workshop"
        if job_key == "herbal" or arch == "casual_collector":
            return "farm" if has_home else "social_idle"
        if arch == "guild_elder":
            return "social_idle"
        if arch in ("pvper", "world_ganker", "raider", "dungeoneer"):
            return "patrol"
        if cid in (1, 2, 3, 4, 6):
            return "patrol"
        if cid in (11, 7):
            return "farm"
        return "social_idle"

    if 18 <= h < 23:
        if arch == "crafter_gatherer" or job_key == "forging":
            return "workshop"
        if arch in ("guild_elder", "casual_collector"):
            return "social_idle"
        if has_camp or arch in ("raider", "dungeoneer"):
            return "camp"
        if arch in ("pvper", "world_ganker"):
            return "patrol"
        return "social_idle"

    if arch == "crafter_gatherer":
        return "workshop"
    if arch in ("pvper", "world_ganker", "dungeoneer"):
        return "patrol"
    return "camp" if has_camp else "social_idle"


def format_life_prompt_hint(
    events,
    bot_name: str = "",
    *,
    max_items: int = LIFE_RECALL_MAX_ITEMS,
    max_chars: int = LIFE_RECALL_MAX_CHARS,
) -> str:
    """Format up to 2 recent confirmed bot life events into a compact prompt hint."""
    if not events:
        return ""
    eff_items = max(1, min(int(max_items or LIFE_RECALL_MAX_ITEMS), LIFE_RECALL_MAX_ITEMS))
    eff_chars = max(32, min(int(max_chars or LIFE_RECALL_MAX_CHARS), LIFE_RECALL_MAX_CHARS))
    prefix = "你最近的生活动态（仅作自然闲聊背景，别生硬背诵）："
    suffix = "。"
    body_budget = eff_chars - len(prefix) - len(suffix)
    if body_budget <= 8:
        return ""
    parts = []
    used = 0
    for ev in list(events)[:eff_items]:
        raw = ev.get("summary") if isinstance(ev, dict) else str(ev)
        piece = clean_memory_summary(raw, max_chars=min(68, body_budget))
        if not piece:
            continue
        sep = 1 if parts else 0
        remain = body_budget - used - sep
        if remain <= 0:
            break
        if len(piece) > remain:
            if remain < 6:
                break
            piece = piece[: remain - 1].rstrip() + "…"
        parts.append(piece)
        used += sep + len(piece)
    if not parts:
        return ""
    return prefix + "；".join(parts) + suffix


def format_multi_bot_life_notes(
    events,
    bot_names: dict,
    *,
    max_items: int = LIFE_RECALL_MAX_ITEMS,
    max_chars: int = LIFE_RECALL_MAX_CHARS,
) -> list:
    """Format up to 2 recent confirmed life events across cast bots for world/guild prompts."""
    if not events:
        return []
    eff_items = max(1, min(int(max_items or LIFE_RECALL_MAX_ITEMS), LIFE_RECALL_MAX_ITEMS))
    eff_chars = max(32, min(int(max_chars or LIFE_RECALL_MAX_CHARS), LIFE_RECALL_MAX_CHARS))
    out = []
    used = 0
    for ev in list(events):
        if len(out) >= eff_items:
            break
        if not isinstance(ev, dict):
            continue
        bguid = int(ev.get("bot_guid") or 0)
        bname = (bot_names or {}).get(bguid)
        clean_s = clean_memory_summary(ev.get("summary") or "", max_chars=64)
        if not bname or not clean_s:
            continue
        note = f"{bname}刚{clean_s}" if not clean_s.startswith(bname) else clean_s
        sep = 1 if out else 0
        remain = eff_chars - used - sep
        if remain <= 0:
            break
        if len(note) > remain:
            if remain < 8:
                break
            note = note[: remain - 1].rstrip() + "…"
        out.append(note)
        used += sep + len(note)
    return out

# 15 vivid archetype quirks used to seed persistent server regulars
REGULAR_QUIRKS_BY_ARCH = {
    "dungeoneer": [
        ("熟门熟路老油条", "说话利索爱提醒打断和拉怪节奏，常聊随机本和艾尔文瀑布秘境", "五人本配队/艾尔文瀑布秘境"),
        ("随缘混本王", "佛系凑队，打完爱问队友摸奖出了啥", "随机本手气/掉率玄学"),
    ],
    "raider": [
        ("配装数据控", "爱琢磨装备重铸、命中熟练和合剂成本，偶尔嘴硬", "团本配装/重铸手感"),
        ("开荒老团长", "喜欢聊站位节奏和老版本团本回忆，语气稳当", "团本指挥/经典怀旧"),
    ],
    "casual_collector": [
        ("外观幻化狂", "天天泡达拉然克拉苏斯平台试穿795件经典套装，审美挑剔", "高版本幻化/传说武器"),
        ("坐骑风景党", "最爱试骑320只新坐骑、找湖边扎战团营地发呆", "新坐骑收藏/战团营地"),
    ],
    "pvper": [
        ("门口插旗党", "爱在主城门口观战决斗，顺嘴点评手法和爆发时机", "插旗决斗/冬拥湖"),
        ("战场指挥控", "讲究报点转点，聊起战歌阿拉希就来劲", "战场配合/PvP"),
    ],
    "crafter_gatherer": [
        ("佛系采矿工", "边挖矿采药边在世界频道吹水，爱说今天矿点多不多", "采集路线/专业代工"),
        ("免费代工热心肠", "站城里乐意帮人代工，爱提醒自备材料", "附魔珠宝/材料行情"),
    ],
    "guild_elder": [
        ("热心老大哥", "爱接萌新话茬、指路讲常识，语气像老朋友", "带萌新/公会热闹事"),
        ("频道活宝", "什么话题都能接两句梗，活跃气氛第一名", "频道吹水/熟人打趣"),
    ],
    "leveler": [
        ("新种族小号党", "沉迷体验20个新种族的外形和天赋，到处跑图", "新种族体验/练级"),
        ("任务党慢行客", "不爱快餐冲级，喜欢看剧情和风景", "练级路线/秘境尝鲜"),
    ],
    "world_ganker": [
        ("野外盯梢客", "爱在荆棘谷和纳格兰晃悠，说话带点江湖味和调侃", "野外遭遇战/蹲点"),
    ],
    "goblin_trader": [
        ("精明倒爷", "三句不离拍卖行物价和矿草涨跌，精打细算但说话好玩", "拍卖行物价/赚钱门路"),
    ],
}

SCHEMA_SQL = [
    """
    CREATE TABLE IF NOT EXISTS `llm_world_inbox` (
      `id` int unsigned NOT NULL AUTO_INCREMENT,
      `kind` enum('world','general','whisper','nearby') NOT NULL,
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
      `status` enum('pending','done','skipped') NOT NULL DEFAULT 'pending',
      `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      `processed_at` timestamp NULL DEFAULT NULL,
      PRIMARY KEY (`id`),
      KEY `idx_status_id` (`status`, `id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS `llm_world_outbox` (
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
      PRIMARY KEY (`id`),
      KEY `idx_due` (`status`, `deliver_at`, `priority`, `id`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
        """
    CREATE TABLE IF NOT EXISTS `soulcore_bot_commitments` (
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
      PRIMARY KEY (`id`),
      KEY `idx_bot_status` (`bot_guid`, `status`, `expires_at`),
      KEY `idx_status_exp` (`status`, `expires_at`),
      KEY `idx_player_status` (`target_player_guid`, `status`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
    """
    CREATE TABLE IF NOT EXISTS `soulcore_bot_trade_daily` (
      `day_key` char(10) NOT NULL,
      `player_guid` int unsigned NOT NULL,
      `bot_buy_copper` bigint unsigned NOT NULL DEFAULT 0,
      `bot_sell_copper` bigint unsigned NOT NULL DEFAULT 0,
      `tx_count` int unsigned NOT NULL DEFAULT 0,
      PRIMARY KEY (`day_key`, `player_guid`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
"""
    CREATE TABLE IF NOT EXISTS `soulcore_bot_regulars` (
      `bot_guid` int unsigned NOT NULL,
      `team` tinyint unsigned NOT NULL DEFAULT 0,
      `bot_name` varchar(64) NOT NULL,
      `archetype` varchar(32) NOT NULL,
      `persona_tag` varchar(64) NOT NULL,
      `signature_quirk` varchar(255) NOT NULL,
      `favorite_topic` varchar(128) NOT NULL,
      `weight` tinyint unsigned NOT NULL DEFAULT 35,
      `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
      PRIMARY KEY (`bot_guid`),
      KEY `idx_team` (`team`)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
    """,
]


def load_env(path):
    env = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def parse_llm_conf(path):
    cfg = {}
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, v = s.split("=", 1)
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    return cfg


def db_connect(env):
    return mysql.connector.connect(
        host=env.get("MYSQL_HOST", "127.0.0.1"),
        port=int(env.get("MYSQL_PORT", "3306")),
        user=env["MYSQL_USER"],
        password=env["MYSQL_PASSWORD"],
        database="acore_characters",
        charset="utf8mb4",
        autocommit=True,
    )


def strip_wow_links(text):
    if not text:
        return ""
    text = re.sub(r"\|c[0-9a-fA-F]{8}\|H[^|]+\|h(\[[^\]]+\])\|h\|r", r"\1", text)
    text = re.sub(r"\|c[0-9a-fA-F]{8}|\|r", "", text)
    return text.strip()


# Stable speech habits are layered onto the saved personality, including after restarts.
SPEECH_HABITS = (
    "惜字，常用两三个字接茬", "爱问具体的小事", "熟人面前爱拆台", "常用反问，语气轻松",
    "自嘲，偶尔打个哈哈", "语气淡，偶尔冷幽默", "想到哪说到哪，常省主语", "说话直，少用语气词",
    "喜欢拿自己的职业开玩笑", "爱接梗，偶尔只回个表情", "慢性子，不爱下结论", "好奇，偶尔追问一句",
)


def speech_habit(guid):
    return SPEECH_HABITS[int(guid) % len(SPEECH_HABITS)]


def repeats_chat(line, history):
    """Compare a small window of recent lines, ignoring punctuation and word order."""
    def normalize(text):
        return re.sub(r"[\W_]+", "", text.lower())

    current = normalize(line)
    if not current:
        return True
    pairs = set(zip(current, current[1:]))
    for previous in history:
        prior = normalize(previous)
        if current == prior:
            return True
        if min(len(current), len(prior)) < 6:
            continue
        other = set(zip(prior, prior[1:]))
        if len(pairs & other) >= 0.58 * min(len(pairs), len(other)):
            return True
        if len(set(current) & set(prior)) >= 0.8 * max(len(set(current)), len(set(prior))):
            return True
    return False


def clean_player_line(raw: str, max_len: int = 44) -> str:
    if not raw:
        return ""
    s = re.sub(r"<think>.*?</think>", "", str(raw), flags=re.DOTALL)
    s = re.sub(r"[\r\n\t]+", " ", s).strip()
    s = re.sub(r"^(\[[^\]]{1,8}\]|【[^】]{1,8}】)\s*", "", s)
    s = s.strip('"\'“”‘’「」『』')
    # Strip trailing period/exclamation spam for authentic chat feel
    s = re.sub(r"[。]+$", "", s).strip()
    if not s or len(s) < 2 or len(s) > max_len:
        return ""
    low = s.lower()
    if any(bad in low for bad in AI_SLOP_MARKERS):
        return ""
    return s


def parse_banter_json(raw: str, max_speakers: int = 3):
    if not raw:
        return []
    txt = re.sub(r"<think>.*?</think>", "", str(raw), flags=re.DOTALL).strip()
    # Extract fenced json or first [...] array
    m = re.search(r"```(?:json)?\s*(\[[\s\S]*?\])\s*```", txt)
    if m:
        txt = m.group(1)
    else:
        m2 = re.search(r"\[[\s\S]*\]", txt)
        if m2:
            txt = m2.group(0)
    try:
        arr = json.loads(txt)
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    out = []
    for item in arr:
        if not isinstance(item, dict):
            continue
        sp = item.get("speaker")
        try:
            sp_idx = int(sp)
        except Exception:
            continue
        if sp_idx < 1 or sp_idx > max_speakers:
            continue
        line = clean_player_line(item.get("text") or "", max_len=46)
        if not line:
            continue
        out.append((sp_idx, line))
    return out[:3]


def race_to_team(race_id: int) -> int:
    return 0 if int(race_id) in ALLIANCE_RACES else 1


class ChatBudget:
    """Only one ambient generation per daemon. Player requests never wait on it."""
    def __init__(self):
        self.lock = threading.Lock()
        self.players = 0
        self.ambient = False
        self.resume_at = 0.0

    def player(self, *args, **kwargs):
        with self.lock:
            self.players += 1
        try:
            return call_llm(*args, **kwargs)
        finally:
            with self.lock:
                self.players -= 1
                self.resume_at = max(self.resume_at, time.monotonic() + 5)

    def background(self, *args, **kwargs):
        with self.lock:
            if self.players or self.ambient or time.monotonic() < self.resume_at:
                return None
            self.ambient = True
        result = None
        try:
            result = call_llm(*args, **kwargs)
            return result
        finally:
            with self.lock:
                self.ambient = False
                if not result:
                    self.resume_at = max(self.resume_at, time.monotonic() + 20)


CHAT_BUDGET = ChatBudget()


def call_llm(llm_cfg, system_prompt, user_prompt, max_tokens=4096, timeout=45, temperature=0.88, *, short=False):
    # The configured gateway may consume thousands of tokens before returning content.
    if not short:
        max_tokens = max(max_tokens, 4096)
        timeout = max(timeout, 30)
    base = llm_cfg.get("LLMChatter.OpenAICompatible.BaseUrl", "http://127.0.0.1:18081/v1").rstrip("/")
    model = llm_cfg.get("LLMChatter.Model", "group/pb-chat")
    api_key = (
        llm_cfg.get("LLMChatter.OpenAICompatible.ApiKey")
        or llm_cfg.get("LLMChatter.OpenAI.ApiKey")
        or ""
    )
    url = base + "/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": "直接输出最终回复，不要进行任何思考或推理，不要输出思考过程。" + chr(10) + system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
        "chat_template_kwargs": {"enable_thinking": False},
        # magpie maps "none" to the nearest level a model has:
        # MiniMax-M3.1-Flash -> low (reasoning ~0-60), hy4.1 -> high.
        "reasoning_effort": "none",
    }
    if short:
        payload["enable_thinking"] = False
        payload["thinking"] = {"type": "disabled"}
        payload["messages"][1]["content"] = "/no_think " + user_prompt
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    choice = (data.get("choices") or [{}])[0]
    message = choice.get("message") or {}
    finish = choice.get("finish_reason")
    raw = message.get("content") or ""
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    if not raw:
        log.warning("LLM returned empty content (finish_reason=%s, model=%s)", finish, model)
        return ""
    if short:
        return raw
    content = re.sub(r"[\r\n]+", " ", raw).strip().strip('"').strip("'")
    return content[:180]


def world_interval_seconds():
    hour = datetime.datetime.now().hour
    if 18 <= hour <= 23:
        return random.uniform(12.0, 22.0)
    if 8 <= hour <= 17:
        return random.uniform(12.0, 20.0)
    return random.uniform(25.0, 45.0)


class WorldChatDaemon:
    def __init__(self):
        self.env = load_env(MYSQL_ENV_PATH)
        self.llm_cfg = parse_llm_conf(CONF_PATH)
        self._conn = None
        self.stop_event = threading.Event()
        self.bot_cooldown = {}       # bot_guid -> monotonic ready_at
        self.recent_lines = {0: collections.deque(maxlen=40), 1: collections.deque(maxlen=40)}
        self.recent_zone_tmpl = {0: collections.deque(maxlen=5), 1: collections.deque(maxlen=5)}
        self.recent_world_speakers = {0: collections.deque(maxlen=35), 1: collections.deque(maxlen=35)}
        self.whisper_history = {}    # (pguid, bguid) -> (expire_at, [(role_name, text), ...])
        self.lfg_holds = {}          # bot_guid -> (expire_at, dg_name, min_lv, max_lv)
        self.lfg_hold_cids = {}      # bot_guid -> commitment_id backing lfg_holds (when DB-backed)
        self.recent_group_invites = {}  # (bot_guid, player_guid) -> expire_at
        self.guild_holds = {}        # bot_guid -> (expire_at, guild_name)
        self.player_lfg_cd = {}      # player_guid -> next_allowed_at
        self.player_whisper_cd = {}  # player_guid -> next_allowed_at
        self.player_world_chat_cd = {}
        self.next_ambient = {0: time.monotonic() + 3.0, 1: time.monotonic() + 8.0}
        self.pending_banter = None
        self.next_banter = {0: time.monotonic() + 12.0, 1: time.monotonic() + 28.0}
        self.next_idle_guild = 0.0
        self.guild_fallback_after = {}
        self.next_guild_chat = {}     # guild_id -> next monotonic ts
        self.recent_guild_lines = {}  # guild_id -> deque(maxlen=36)
        self.guild_threads = {}       # guild_id -> active multi-wave discussion state
        self.last_human_hist_id = {}  # guild_id -> last seen real-player llm_guild_session_history.id
        self.next_pvp_report = {0: 0.0, 1: 0.0}
        self._live_facts_cache = (0.0, {})
        self._ah_price_cache = (0.0, {})
        self.item_ad_cd = {}        # (team, item_entry) -> ready_at
        self.dg_ad_cd = {}          # (team, dg_name) -> ready_at
        self.quest_ad_cd = {}       # (team, quest_id) -> ready_at
        self.guild_ad_cd = {}       # (team, guild_id) -> ready_at
        self.service_holds = {}     # bot_guid -> (expire_at, service_key, label)
        self.service_ad_cd = {}     # (team, service_key) -> ready_at
        self.active_service_holds = {}  # bot_guid -> {"player_guid", "service_key", "expires_at", "hold_id", "outbox_id"}
        self.trade_req_cd = {}      # (kind, cid, player_guid) -> expire_at
        self.last_expire_sweep = 0.0
        self.direct_lane = None
        self.direct_workers = []
        self.pending_holds = queue.SimpleQueue()
        self.service_cd = {}
        self.intent_history = {}
        self.last_memory_sync = 0.0
        self.last_life_sync = 0.0
        self._synced_memory_keys = collections.deque(maxlen=256)
        self._synced_memory_set = set()
        self._synced_bond_keys = collections.deque(maxlen=256)
        self._synced_bond_set = set()
        self._synced_economy_keys = collections.deque(maxlen=256)
        self._synced_economy_set = set()
        self._synced_life_keys = collections.deque(maxlen=256)
        self._synced_life_set = set()
        self._recent_life_cache = {}
        self.social_budget = autonomous_brain.SocialBudgetGuard()
        self.followup_cd = {}
        self._synced_result_keys = collections.deque(maxlen=256)
        self._synced_result_set = set()

    def conn(self):
        if self._conn is None or not self._conn.is_connected():
            self._conn = db_connect(self.env)
        return self._conn

    def ensure_schema(self):
        cur = self.conn().cursor()
        for sql in SCHEMA_SQL:
            cur.execute(sql)
        cur.close()
        self.ensure_regulars()

    def ensure_regulars(self):
        """Seed 30 persistent server regulars (15 Alliance + 15 Horde) once."""
        cur = self.conn().cursor()
        cur.execute("SELECT COUNT(*) FROM soulcore_bot_regulars")
        existing = int(cur.fetchone()[0] or 0)
        if existing >= 30:
            cur.close()
            return
        log.info("Seeding persistent soulcore_bot_regulars (current=%d)...", existing)
        arch_order = [
            "dungeoneer", "dungeoneer", "raider", "raider",
            "casual_collector", "casual_collector", "pvper", "pvper",
            "crafter_gatherer", "crafter_gatherer", "guild_elder", "guild_elder",
            "leveler", "world_ganker", "goblin_trader",
        ]
        used_guids = set()
        for team, race_sql, new_races in (
            (0, ALLIANCE_SQL, NEW_ALLIANCE_RACES),
            (1, HORDE_SQL, NEW_HORDE_RACES),
        ):
            cur.execute(
                "SELECT bot_guid FROM soulcore_bot_regulars WHERE team=%s", (team,)
            )
            team_existing = [r[0] for r in cur.fetchall()]
            used_guids.update(team_existing)
            need = 15 - len(team_existing)
            if need <= 0:
                continue

            new_race_sql = "c.race IN (" + ",".join(str(x) for x in new_races) + ")"
            chosen = []
            # Guarantee at least 5 new-race bots per faction
            cur.execute(
                f"SELECT c.guid, c.name, c.race, IFNULL(p.archetype, 'dungeoneer') "
                f"FROM characters c "
                f"JOIN acore_auth.account a ON a.id = c.account "
                f"LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
                f"WHERE a.username LIKE 'RNDBOT%%' AND {new_race_sql} "
                f"ORDER BY c.online DESC LIMIT 120"
            )
            _rows = list(cur.fetchall())
            random.shuffle(_rows)
            for row in _rows:
                if len(chosen) >= min(5, need):
                    break
                if row[0] not in used_guids:
                    chosen.append(row)
                    used_guids.add(row[0])

            # Fill remaining slots covering all 9 archetypes
            arch_used_idx = {}
            for arch in arch_order:
                if len(chosen) >= need:
                    break
                cur.execute(
                    f"SELECT c.guid, c.name, c.race, IFNULL(p.archetype, %s) "
                    f"FROM characters c "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
                    f"WHERE a.username LIKE 'RNDBOT%%' AND {race_sql} AND p.archetype = %s "
                    f"ORDER BY c.online DESC LIMIT 60",
                    (arch, arch),
                )
                _rows = list(cur.fetchall())
                random.shuffle(_rows)
                for row in _rows:
                    if row[0] not in used_guids:
                        chosen.append(row)
                        used_guids.add(row[0])
                        break

            # Fallback if any archetype fell short
            if len(chosen) < need:
                cur.execute(
                    f"SELECT c.guid, c.name, c.race, IFNULL(p.archetype, 'dungeoneer') "
                    f"FROM characters c "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
                    f"WHERE a.username LIKE 'RNDBOT%%' AND {race_sql} "
                    f"ORDER BY c.online DESC LIMIT 120"
                )
                _rows = list(cur.fetchall())
                random.shuffle(_rows)
                for row in _rows:
                    if len(chosen) >= need:
                        break
                    if row[0] not in used_guids:
                        chosen.append(row)
                        used_guids.add(row[0])

            for guid, bname, _race, arch in chosen[:need]:
                qlist = REGULAR_QUIRKS_BY_ARCH.get(arch) or REGULAR_QUIRKS_BY_ARCH["dungeoneer"]
                qidx = arch_used_idx.get(arch, 0) % len(qlist)
                arch_used_idx[arch] = qidx + 1
                ptag, quirk, fav = qlist[qidx]
                cur.execute(
                    "INSERT IGNORE INTO soulcore_bot_regulars "
                    "(bot_guid, team, bot_name, archetype, persona_tag, signature_quirk, favorite_topic, weight) "
                    "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (int(guid), int(team), bname, arch, ptag, quirk, fav, 40),
                )
        cur.execute("SELECT team, COUNT(*) FROM soulcore_bot_regulars GROUP BY team")
        counts = dict(cur.fetchall())
        cur.close()
        log.info("soulcore_bot_regulars ready: alliance=%d horde=%d", counts.get(0, 0), counts.get(1, 0))

    def enqueue(self, action_type, bot_guid, target_guid=0, message="", priority=5, delay_s=0):
        cur = self.conn().cursor()
        try:
            cur.execute(
                "INSERT INTO llm_world_outbox (priority, action_type, bot_guid, target_guid, message, deliver_at) "
                "VALUES (%s, %s, %s, %s, %s, DATE_ADD(NOW(), INTERVAL %s SECOND))",
                (priority, action_type, int(bot_guid), int(target_guid), message[:500], max(0, int(delay_s))),
            )
            raw_id = getattr(cur, "lastrowid", 0)
            return int(raw_id) if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0 else 0
        finally:
            cur.close()

    def enqueue_autonomous(
        self,
        action_type,
        bot_guid,
        target_guid=0,
        *,
        speech="",
        emote_text="",
        reply_channel="whisper",
        action_args=None,
        followup_policy="failure_or_major",
        priority=1,
        delay_s=0,
    ):
        cur = self.conn().cursor()
        try:
            args_str = json.dumps(action_args or {}, ensure_ascii=False)
            if len(args_str) > 1024:
                log.warning("enqueue_autonomous action_args exceeded 1024 chars for %s; falling back to {}", action_type)
                args_str = "{}"
            cur.execute(
                "INSERT INTO llm_world_outbox "
                "(priority, action_type, reply_channel, bot_guid, target_guid, message, emote_text, action_args, followup_policy, deliver_at) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, DATE_ADD(NOW(), INTERVAL %s SECOND))",
                (
                    int(priority),
                    str(action_type)[:32],
                    str(reply_channel or "whisper")[:16],
                    int(bot_guid),
                    int(target_guid),
                    str(speech or "")[:500],
                    str(emote_text or "")[:160],
                    args_str,
                    str(followup_policy or "failure_or_major")[:24],
                    max(0, int(delay_s)),
                ),
            )
            raw_id = getattr(cur, "lastrowid", 0)
            return int(raw_id) if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0 else 0
        finally:
            cur.close()

    def _clean_holds(self):
        now = time.monotonic()
        while not self.pending_holds.empty():
            guid, expires, level, requester = self.pending_holds.get_nowait()
            self.lfg_holds[guid] = (expires, "组队", max(1, level - 10), min(80, level + 10), requester)
            self.lfg_hold_cids.pop(guid, None)
        for d in (self.lfg_holds, self.guild_holds, getattr(self, "service_holds", {})):
            expired = [k for k, v in d.items() if v[0] <= now]
            for k in expired:
                del d[k]
                if d is self.lfg_holds:
                    self.lfg_hold_cids.pop(k, None)
        active_holds = getattr(self, "active_service_holds", None)
        if isinstance(active_holds, dict):
            for k in [k for k, v in active_holds.items() if float(v.get("expires_at", 0) or 0) <= now]:
                del active_holds[k]
        trade_cd = getattr(self, "trade_req_cd", None)
        if isinstance(trade_cd, dict):
            for k in [k for k, until in trade_cd.items() if until <= now]:
                del trade_cd[k]
        for k in [k for k, v in self.recent_group_invites.items() if v <= now]:
            del self.recent_group_invites[k]
        for k in [k for k, v in self.whisper_history.items() if v[0] <= now]:
            del self.whisper_history[k]
        for d in (self.item_ad_cd, self.dg_ad_cd, self.quest_ad_cd, self.guild_ad_cd, getattr(self, "service_ad_cd", {})):
            for k in [k for k, v in d.items() if v <= now]:
                del d[k]
        for cache in (self.service_cd, self.player_whisper_cd):
            for key in [key for key, until in cache.items() if until <= now]:
                del cache[key]
        for key in [key for key, (until, _) in self.intent_history.items() if until <= now]:
            del self.intent_history[key]
        if self.direct_lane is None and now - self.last_expire_sweep >= 15.0:
            self.last_expire_sweep = now
            try:
                cur = self.conn().cursor()
                cur.execute("UPDATE llm_world_inbox SET status='skipped', processed_at=NOW() "
                            "WHERE status='pending' AND created_at < NOW() - INTERVAL 90 SECOND LIMIT 100")
                cur.execute(
                    "UPDATE soulcore_bot_commitments "
                    "SET status='expired' "
                    "WHERE status IN ('open','reserved') AND expires_at < NOW()"
                )
                cur.close()
            except Exception as exc:
                log.warning("Failed expiring stale commitments: %s", exc)
            self._expire_stale_service_holds()

    def _recent_bot_utterances(self, bot_guid):
        """Return up to 4 recent channel/whisper lines sent by this bot in last 10m."""
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT action_type, message FROM llm_world_outbox "
                "WHERE bot_guid=%s AND created_at >= DATE_SUB(NOW(), INTERVAL 10 MINUTE) "
                "AND message <> '' ORDER BY id DESC LIMIT 4",
                (int(bot_guid),),
            )
            rows = cur.fetchall()
            cur.close()
            return [f"{m}" for _, m in reversed(rows) if m]
        except Exception as exc:
            log.warning("Failed loading recent utterances for bot=%s: %s", bot_guid, exc)
            return []

    def _get_player_bot_bond(self, bguid: int, pguid: int) -> dict:
        info = {
            "affinity": 0, "times_grouped": 0, "dungeons_together": 0,
            "grudge_events": 0, "last_grudge": "", "befriended": 0,
            "favours_owed": 0, "encounters": 0, "ignored": 0,
        }
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT affinity, times_grouped, dungeons_together, grudge_events, last_grudge, befriended, "
                "favours_owed, encounters, ignored "
                "FROM bot_social_bond WHERE bot_guid=%s AND other_guid=%s LIMIT 1",
                (int(bguid), int(pguid)),
            )
            row = cur.fetchone()
            if not row:
                cur.execute(
                    "SELECT affinity, times_grouped, dungeons_together, grudge_events, last_grudge, befriended, "
                    "favours_owed, encounters, ignored "
                    "FROM bot_social_bond WHERE bot_guid=%s AND other_guid=%s LIMIT 1",
                    (int(pguid), int(bguid)),
                )
                row = cur.fetchone()
            if row:
                info = {
                    "affinity": int(row[0] or 0),
                    "times_grouped": int(row[1] or 0),
                    "dungeons_together": int(row[2] or 0),
                    "grudge_events": int(row[3] or 0),
                    "last_grudge": str(row[4] or ""),
                    "befriended": int(row[5] or 0),
                    "favours_owed": int(row[6] or 0) if len(row) > 6 else 0,
                    "encounters": int(row[7] or 0) if len(row) > 7 else 0,
                    "ignored": int(row[8] or 0) if len(row) > 8 else 0,
                }
        except Exception as exc:
            log.warning("Failed querying bot_social_bond (%s, %s): %s", bguid, pguid, exc)
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
        return info

    def _bond_prompt_hint(self, bond: dict, pname: str, max_chars: int = BOND_PROMPT_MAX_CHARS) -> str:
        return format_bond_prompt_hint(bond, pname, max_chars=max_chars)

    def _remember_synced_bond_key(self, key) -> bool:
        keys_dq = getattr(self, "_synced_bond_keys", None)
        keys_set = getattr(self, "_synced_bond_set", None)
        if keys_dq is None or keys_set is None:
            keys_dq = collections.deque(maxlen=256)
            keys_set = set()
            self._synced_bond_keys = keys_dq
            self._synced_bond_set = keys_set
        if key in keys_set:
            return False
        if len(keys_dq) == keys_dq.maxlen:
            evicted = keys_dq.popleft()
            keys_set.discard(evicted)
        keys_dq.append(key)
        keys_set.add(key)
        return True

    def _apply_bond_event_status(
        self,
        bot_guid: int,
        other_guid: int,
        event_type: str,
        *,
        source_kind: str = "",
        source_id: str = "",
        reason: str = "",
        grudge_label: str = "",
        confirmed: bool = True,
    ) -> str:
        """Apply one confirmed bond rule idempotently.

        Returns 'applied' | 'duplicate' | 'rejected' | 'error'. Fail-open on DB errors.
        """
        if not confirmed:
            return "rejected"
        try:
            bguid = int(bot_guid)
            oguid = int(other_guid)
        except (TypeError, ValueError):
            return "rejected"
        if bguid <= 0 or oguid <= 0 or bguid == oguid:
            return "rejected"

        etype = str(event_type or "").strip().lower()
        rule = BOND_EVENT_RULES.get(etype)
        if not rule:
            return "rejected"

        sid = str(source_id or "").strip()[:64]
        if not sid:
            return "rejected"
        skind = str(source_kind or etype).strip().lower()[:32]
        if not skind:
            return "rejected"

        d_aff = int(rule["affinity"])
        d_enc = int(rule["encounters"])
        d_grp = int(rule["times_grouped"])
        d_dg = int(rule["dungeons_together"])
        d_grudge = int(rule["grudge_events"])
        d_fav = int(rule["favours_owed"])
        clean_reason = clean_memory_summary(reason, max_chars=BOND_REASON_MAX_CHARS)
        g_label = (
            clean_memory_summary(grudge_label or rule["default_grudge"], max_chars=BOND_LAST_GRUDGE_MAX_CHARS)
            if d_grudge > 0 else ""
        )
        init_aff = clamp_bond_value(d_aff, BOND_MIN_AFFINITY, BOND_MAX_AFFINITY)
        init_fav = clamp_bond_value(d_fav, BOND_MIN_FAVOURS, BOND_MAX_FAVOURS)

        conn = None
        cur = None
        in_tx = False
        try:
            conn = self.conn()
            if hasattr(conn, "start_transaction"):
                try:
                    conn.start_transaction()
                    in_tx = True
                except Exception:
                    in_tx = False
            cur = conn.cursor()
            cur.execute(
                "INSERT IGNORE INTO soulcore_bot_bond_events "
                "(bot_guid, other_guid, event_type, source_kind, source_id, "
                "delta_affinity, delta_encounters, delta_times_grouped, "
                "delta_dungeons_together, delta_grudge_events, delta_favours_owed, "
                "grudge_label, reason) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    bguid, oguid, etype, skind, sid,
                    d_aff, d_enc, d_grp, d_dg, d_grudge, d_fav,
                    g_label, clean_reason,
                ),
            )
            if int(getattr(cur, "rowcount", 0) or 0) <= 0:
                if in_tx and hasattr(conn, "rollback"):
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                return "duplicate"

            cur.execute(
                "INSERT INTO bot_social_bond "
                "(bot_guid, other_guid, affinity, encounters, times_grouped, "
                "dungeons_together, grudge_events, favours_owed, last_grudge) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON DUPLICATE KEY UPDATE "
                "affinity = GREATEST(%s, LEAST(%s, affinity + %s)), "
                "encounters = encounters + %s, "
                "times_grouped = times_grouped + %s, "
                "dungeons_together = dungeons_together + %s, "
                "grudge_events = grudge_events + %s, "
                "favours_owed = GREATEST(%s, LEAST(%s, favours_owed + %s)), "
                "last_grudge = IF(%s <> '', %s, last_grudge)",
                (
                    bguid, oguid, init_aff, d_enc, d_grp, d_dg, d_grudge, init_fav, g_label,
                    BOND_MIN_AFFINITY, BOND_MAX_AFFINITY, d_aff,
                    d_enc, d_grp, d_dg, d_grudge,
                    BOND_MIN_FAVOURS, BOND_MAX_FAVOURS, d_fav,
                    g_label, g_label,
                ),
            )
            if in_tx and hasattr(conn, "commit"):
                conn.commit()
            return "applied"
        except mysql.connector.IntegrityError as exc:
            if in_tx and conn is not None and hasattr(conn, "rollback"):
                try:
                    conn.rollback()
                except Exception:
                    pass
            if getattr(exc, "errno", None) == 1062:
                return "duplicate"
            log.warning("Failed applying bond event (%s,%s,%s): %s", bguid, oguid, etype, exc)
            return "error"
        except Exception as exc:
            if in_tx and conn is not None and hasattr(conn, "rollback"):
                try:
                    conn.rollback()
                except Exception:
                    pass
            log.warning("Failed applying bond event (%s,%s,%s): %s", bguid, oguid, etype, exc)
            return "error"
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def apply_bond_event(
        self,
        bot_guid: int,
        other_guid: int,
        event_type: str,
        *,
        source_kind: str = "",
        source_id: str = "",
        reason: str = "",
        grudge_label: str = "",
        confirmed: bool = True,
    ) -> bool:
        """Apply one confirmed real-action bond update idempotently. Never raises."""
        return self._apply_bond_event_status(
            bot_guid, other_guid, event_type,
            source_kind=source_kind, source_id=source_id,
            reason=reason, grudge_label=grudge_label,
            confirmed=confirmed,
        ) == "applied"

    def _recall_guild_bond_notes(
        self,
        bot_guids: list,
        human_guids: list,
        bot_names: dict,
        human_names: dict,
        *,
        human_active: bool = False,
        limit: int = BOND_GUILD_MAX_NOTES,
        max_chars: int = BOND_GUILD_MAX_CHARS,
    ) -> list:
        """Recall bounded positive & conflict bond snippets for guild chat. Fail-open returns []."""
        b_list = []
        for g in bot_guids or []:
            try:
                gi = int(g)
            except (TypeError, ValueError):
                continue
            if gi > 0 and gi not in b_list:
                b_list.append(gi)
            if len(b_list) >= 6:
                break
        if not b_list:
            return []

        h_list = []
        for g in human_guids or []:
            try:
                gi = int(g)
            except (TypeError, ValueError):
                continue
            if gi > 0 and gi not in h_list:
                h_list.append(gi)
            if len(h_list) >= 8:
                break

        eff_limit = max(1, min(int(limit or BOND_GUILD_MAX_NOTES), BOND_GUILD_MAX_NOTES))
        eff_chars = max(32, min(int(max_chars or BOND_GUILD_MAX_CHARS), BOND_GUILD_MAX_CHARS))
        raw_notes = []
        seen_pairs = set()
        cur = None
        try:
            cur = self.conn().cursor()
            bph = ",".join(["%s"] * len(b_list))
            # 1. Prioritize relationships with online human guildmates (both positive and conflict).
            if h_list:
                hph = ",".join(["%s"] * len(h_list))
                cur.execute(
                    "SELECT bot_guid, other_guid, affinity, dungeons_together, times_grouped, grudge_events, last_grudge "
                    f"FROM bot_social_bond WHERE bot_guid IN ({bph}) AND other_guid IN ({hph}) "
                    "AND (affinity >= 15 OR affinity <= -15 OR dungeons_together >= 1 OR times_grouped >= 1 OR grudge_events >= 1) "
                    "ORDER BY (grudge_events > 0) DESC, ABS(affinity) DESC, dungeons_together DESC, times_grouped DESC LIMIT %s",
                    b_list + h_list + [eff_limit],
                )
                for row in (cur.fetchall() or []):
                    bg = int(row[0])
                    og = int(row[1])
                    aff = int(row[2] or 0)
                    dgs = int(row[3] or 0)
                    grp = int(row[4] or 0) if len(row) > 4 else 0
                    grudges = int(row[5] or 0) if len(row) > 5 else 0
                    last_g = clean_memory_summary(row[6] if len(row) > 6 else "", max_chars=16)
                    bn, hn = bot_names.get(bg), human_names.get(og)
                    hkey = ("h", bg, og)
                    if not bn or not hn or hkey in seen_pairs:
                        continue
                    if grudges > 0 or aff <= -15:
                        tag = f"({last_g})" if last_g else ""
                        raw_notes.append(f"{bn}对同公会真人「{hn}」有芥蒂{tag}(好感{aff})")
                        seen_pairs.add(hkey)
                    elif human_active or aff >= 20 or dgs >= 1 or grp >= 1:
                        if dgs > 0:
                            raw_notes.append(f"{bn}和同公会真人「{hn}」下过{dgs}次本(好感{aff})")
                        elif grp > 0:
                            raw_notes.append(f"{bn}和同公会真人「{hn}」组过{grp}次队(好感{aff})")
                        else:
                            raw_notes.append(f"{bn}和同公会真人「{hn}」挺熟(好感{aff})")
                        seen_pairs.add(hkey)

            # 2. Fill remaining budget with bot-to-bot cast bonds.
            if len(raw_notes) < eff_limit:
                cur.execute(
                    "SELECT bot_guid, other_guid, affinity, dungeons_together, times_grouped, grudge_events, last_grudge "
                    f"FROM bot_social_bond WHERE bot_guid IN ({bph}) AND other_guid IN ({bph}) "
                    "AND bot_guid <> other_guid "
                    "AND (ABS(affinity) >= 15 OR dungeons_together > 0 OR times_grouped > 0 OR grudge_events > 0) "
                    "ORDER BY (grudge_events > 0) DESC, ABS(affinity) DESC, dungeons_together DESC, times_grouped DESC LIMIT %s",
                    b_list + b_list + [eff_limit + 2],
                )
                for row in (cur.fetchall() or []):
                    bg = int(row[0])
                    og = int(row[1])
                    aff = int(row[2] or 0)
                    dgs = int(row[3] or 0)
                    grp = int(row[4] or 0) if len(row) > 4 else 0
                    grudges = int(row[5] or 0) if len(row) > 5 else 0
                    n1, n2 = bot_names.get(bg), bot_names.get(og)
                    pair_key = ("b", min(bg, og), max(bg, og))
                    if not n1 or not n2 or n1 == n2 or pair_key in seen_pairs:
                        continue
                    if grudges > 0 or aff <= -15:
                        raw_notes.append(f"{n1}和{n2}爱抬杠有摩擦(好感{aff})")
                    elif dgs > 0:
                        raw_notes.append(f"{n1}和{n2}挺熟(下过{dgs}次本，好感{aff})")
                    elif grp > 0:
                        raw_notes.append(f"{n1}和{n2}组过{grp}次队(好感{aff})")
                    elif aff >= 15:
                        raw_notes.append(f"{n1}和{n2}挺熟(好感{aff})")
                    else:
                        continue
                    seen_pairs.add(pair_key)
                    if len(raw_notes) >= eff_limit:
                        break
        except Exception as exc:
            log.warning("Failed recalling guild social bonds: %s", exc)
            return []
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

        return format_guild_bond_notes(raw_notes, max_items=eff_limit, max_chars=eff_chars)

    def _insert_memory_event(
        self,
        bot_guid: int,
        other_guid: int,
        event_type: str,
        summary: str,
        importance: int = 2,
        source_kind: str = "",
        source_id: str = "",
        *,
        confirmed: bool = True,
    ) -> str:
        """Internal writer returning 'inserted' | 'duplicate' | 'rejected' | 'error'."""
        if not confirmed:
            return "rejected"
        try:
            bguid = int(bot_guid)
            oguid = int(other_guid)
        except (TypeError, ValueError):
            return "rejected"
        if bguid <= 0 or oguid < 0:
            return "rejected"
        etype = str(event_type or "").strip().lower()
        if etype not in MEMORY_ALLOWED_EVENT_TYPES:
            return "rejected"
        clean_summary = clean_memory_summary(summary, max_chars=MEMORY_SUMMARY_MAX_CHARS)
        if not clean_summary:
            return "rejected"
        sid = str(source_id or "").strip()[:64]
        if not sid:
            return "rejected"
        skind = str(source_kind or etype).strip().lower()[:32]
        if not skind:
            return "rejected"
        try:
            imp = int(importance)
        except (TypeError, ValueError):
            imp = 2
        imp = max(MEMORY_MIN_IMPORTANCE, min(MEMORY_MAX_IMPORTANCE, imp))

        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "INSERT IGNORE INTO soulcore_bot_memory_events "
                "(bot_guid, other_guid, event_type, summary, importance, source_kind, source_id) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (bguid, oguid, etype, clean_summary, imp, skind, sid),
            )
            return "inserted" if int(getattr(cur, "rowcount", 0) or 0) > 0 else "duplicate"
        except mysql.connector.IntegrityError as exc:
            if getattr(exc, "errno", None) == 1062:
                return "duplicate"
            log.warning("Failed recording memory event (%s,%s,%s): %s", bguid, oguid, etype, exc)
            return "error"
        except Exception as exc:
            log.warning("Failed recording memory event (%s,%s,%s): %s", bguid, oguid, etype, exc)
            return "error"
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def record_memory_event(
        self,
        bot_guid: int,
        other_guid: int,
        event_type: str,
        summary: str,
        importance: int = 2,
        source_kind: str = "",
        source_id: str = "",
        *,
        confirmed: bool = True,
    ) -> bool:
        """Persist one confirmed real-action memory event. Never raises to caller."""
        return self._insert_memory_event(
            bot_guid, other_guid, event_type, summary,
            importance=importance, source_kind=source_kind, source_id=source_id,
            confirmed=confirmed,
        ) == "inserted"

    def recall_memory_events(
        self,
        bot_guid: int,
        other_guid=None,
        *,
        other_guids=None,
        limit: int = MEMORY_RECALL_MAX_ITEMS,
        max_chars: int = MEMORY_RECALL_MAX_CHARS,
        touch_last_used: bool = True,
    ) -> list:
        """Recall bounded structured memory events for a bot and target(s). Fail-open returns []."""
        try:
            bguid = int(bot_guid)
        except (TypeError, ValueError):
            return []
        if bguid <= 0:
            return []

        try:
            eff_limit = max(1, min(int(limit), MEMORY_RECALL_MAX_ITEMS))
        except (TypeError, ValueError):
            eff_limit = MEMORY_RECALL_MAX_ITEMS
        try:
            eff_max_chars = max(20, min(int(max_chars), MEMORY_RECALL_MAX_CHARS))
        except (TypeError, ValueError):
            eff_max_chars = MEMORY_RECALL_MAX_CHARS

        targets = []
        if other_guid is not None:
            try:
                og = int(other_guid)
                if og >= 0:
                    targets.append(og)
            except (TypeError, ValueError):
                return []
        if other_guids:
            for item in other_guids:
                try:
                    og = int(item)
                except (TypeError, ValueError):
                    continue
                if og >= 0 and og not in targets:
                    targets.append(og)
                if len(targets) >= 8:
                    break
        if not targets:
            return []

        cur = None
        try:
            cur = self.conn().cursor()
            if len(targets) == 1:
                cur.execute(
                    "SELECT id, bot_guid, other_guid, event_type, summary, importance, source_kind, source_id, created_at "
                    "FROM soulcore_bot_memory_events "
                    "WHERE bot_guid=%s AND other_guid=%s "
                    "ORDER BY importance DESC, created_at DESC, id DESC LIMIT %s",
                    (bguid, targets[0], eff_limit),
                )
            else:
                ph = ",".join(["%s"] * len(targets))
                cur.execute(
                    "SELECT id, bot_guid, other_guid, event_type, summary, importance, source_kind, source_id, created_at "
                    f"FROM soulcore_bot_memory_events WHERE bot_guid=%s AND other_guid IN ({ph}) "
                    "ORDER BY importance DESC, created_at DESC, id DESC LIMIT %s",
                    [bguid] + targets + [eff_limit],
                )
            rows = cur.fetchall() or []
            recalled = []
            used_chars = 0
            recalled_ids = []
            for row in rows[:eff_limit]:
                eid, r_bguid, r_oguid, etype, summary, imp, skind, sid, created_at = row[:9]
                clean_s = clean_memory_summary(summary, max_chars=MEMORY_SUMMARY_MAX_CHARS)
                if not clean_s:
                    continue
                remain = eff_max_chars - used_chars
                if remain <= 0:
                    break
                if len(clean_s) > remain:
                    if remain < 6:
                        break
                    clean_s = clean_s[: remain - 1].rstrip() + "…"
                used_chars += len(clean_s)
                recalled.append({
                    "id": int(eid),
                    "bot_guid": int(r_bguid),
                    "other_guid": int(r_oguid),
                    "event_type": str(etype),
                    "summary": clean_s,
                    "importance": int(imp or 1),
                    "source_kind": str(skind or ""),
                    "source_id": str(sid or ""),
                    "created_at": created_at,
                })
                recalled_ids.append(int(eid))
            if touch_last_used and recalled_ids:
                try:
                    iph = ",".join(["%s"] * len(recalled_ids))
                    cur.execute(
                        f"UPDATE soulcore_bot_memory_events SET last_used_at=NOW() WHERE id IN ({iph})",
                        recalled_ids,
                    )
                except Exception as exc:
                    log.warning("Failed updating memory last_used_at: %s", exc)
            return recalled
        except Exception as exc:
            log.warning("Failed recalling memory events (bot=%s): %s", bguid, exc)
            return []
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _recall_guild_memory_notes(
        self,
        bot_guids: list,
        other_guids: list,
        bot_names: dict,
        other_names: dict,
        *,
        limit: int = MEMORY_RECALL_MAX_ITEMS,
        max_chars: int = MEMORY_RECALL_MAX_CHARS,
    ) -> list:
        """Recall bounded memory snippets for guild chat cast. Fail-open returns []."""
        b_list = []
        for g in bot_guids or []:
            try:
                gi = int(g)
            except (TypeError, ValueError):
                continue
            if gi > 0 and gi not in b_list:
                b_list.append(gi)
            if len(b_list) >= 6:
                break
        o_list = []
        for g in other_guids or []:
            try:
                gi = int(g)
            except (TypeError, ValueError):
                continue
            if gi > 0 and gi not in o_list:
                o_list.append(gi)
            if len(o_list) >= 10:
                break
        if not b_list or not o_list:
            return []

        eff_limit = max(1, min(int(limit or MEMORY_RECALL_MAX_ITEMS), MEMORY_RECALL_MAX_ITEMS))
        eff_max_chars = max(32, min(int(max_chars or MEMORY_RECALL_MAX_CHARS), MEMORY_RECALL_MAX_CHARS))

        cur = None
        try:
            cur = self.conn().cursor()
            bph = ",".join(["%s"] * len(b_list))
            oph = ",".join(["%s"] * len(o_list))
            cur.execute(
                "SELECT id, bot_guid, other_guid, summary "
                f"FROM soulcore_bot_memory_events "
                f"WHERE bot_guid IN ({bph}) AND other_guid IN ({oph}) AND bot_guid <> other_guid "
                "ORDER BY importance DESC, created_at DESC, id DESC LIMIT %s",
                b_list + o_list + [eff_limit],
            )
            rows = cur.fetchall() or []
            notes = []
            used_chars = 0
            recalled_ids = []
            for eid, bguid, oguid, summary in rows[:eff_limit]:
                bn = bot_names.get(int(bguid))
                on = other_names.get(int(oguid))
                clean_s = clean_memory_summary(summary, max_chars=72)
                if not bn or not on or not clean_s:
                    continue
                note = f"{bn}记得和{on}：{clean_s}"
                sep = 1 if notes else 0
                remain = eff_max_chars - used_chars - sep
                if remain <= 0:
                    break
                if len(note) > remain:
                    if remain < 10:
                        break
                    note = note[: remain - 1].rstrip() + "…"
                notes.append(note)
                used_chars += sep + len(note)
                recalled_ids.append(int(eid))
            if recalled_ids:
                try:
                    iph = ",".join(["%s"] * len(recalled_ids))
                    cur.execute(
                        f"UPDATE soulcore_bot_memory_events SET last_used_at=NOW() WHERE id IN ({iph})",
                        recalled_ids,
                    )
                except Exception as exc:
                    log.warning("Failed updating guild memory last_used_at: %s", exc)
            return notes
        except Exception as exc:
            log.warning("Failed recalling guild memory events: %s", exc)
            return []
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _remember_synced_key(self, key) -> bool:
        keys_dq = getattr(self, "_synced_memory_keys", None)
        keys_set = getattr(self, "_synced_memory_set", None)
        if keys_dq is None or keys_set is None:
            keys_dq = collections.deque(maxlen=256)
            keys_set = set()
            self._synced_memory_keys = keys_dq
            self._synced_memory_set = keys_set
        if key in keys_set:
            return False
        if len(keys_dq) == keys_dq.maxlen:
            evicted = keys_dq.popleft()
            keys_set.discard(evicted)
        keys_dq.append(key)
        keys_set.add(key)
        return True

    def _remember_synced_economy_key(self, key) -> bool:
        keys_dq = getattr(self, "_synced_economy_keys", None)
        keys_set = getattr(self, "_synced_economy_set", None)
        if keys_dq is None or keys_set is None:
            keys_dq = collections.deque(maxlen=256)
            keys_set = set()
            self._synced_economy_keys = keys_dq
            self._synced_economy_set = keys_set
        if key in keys_set:
            return False
        if len(keys_dq) == keys_dq.maxlen:
            evicted = keys_dq.popleft()
            keys_set.discard(evicted)
        keys_dq.append(key)
        keys_set.add(key)
        return True

    def _insert_economy_event(
        self,
        event_type: str,
        bot_guid: int,
        player_guid: int,
        *,
        source_kind: str = "",
        source_id: str = "",
        item_entry: int = 0,
        item_name: str = "",
        item_count: int = 0,
        unit_price_copper: int = 0,
        total_price_copper: int = 0,
        service_key: str = "",
        skill_id: int = 0,
        summary: str = "",
        confirmed: bool = True,
    ) -> str:
        """Persist one confirmed real economy event idempotently.

        Returns 'inserted' | 'duplicate' | 'rejected' | 'error'. Never raises.
        """
        if not confirmed:
            return "rejected"
        try:
            bguid = int(bot_guid)
            pguid = int(player_guid)
        except (TypeError, ValueError):
            return "rejected"
        if bguid <= 0 or pguid <= 0 or bguid == pguid:
            return "rejected"

        etype = str(event_type or "").strip().lower()
        if etype not in ECONOMY_ALLOWED_EVENT_TYPES:
            return "rejected"

        sid = str(source_id or "").strip()[:64]
        if not sid:
            return "rejected"
        skind = str(source_kind or etype).strip().lower()[:32]
        if not skind:
            return "rejected"

        try:
            i_entry = max(0, int(item_entry or 0))
            i_cnt = max(0, int(item_count or 0))
            u_price = max(0, int(unit_price_copper or 0))
            t_price = max(0, int(total_price_copper or 0))
            s_id = max(0, int(skill_id or 0))
        except (TypeError, ValueError):
            return "rejected"

        i_name = clean_memory_summary(item_name, max_chars=128)
        svc_key = str(service_key or "").strip().lower()[:32]
        clean_sum = clean_memory_summary(summary, max_chars=MEMORY_SUMMARY_MAX_CHARS)

        if etype in ("trade_sell", "trade_buy"):
            if i_cnt <= 0 or t_price <= 0:
                return "rejected"
            if u_price <= 0:
                u_price = max(1, t_price // i_cnt)
        elif etype == "gift_gold":
            if t_price <= 0:
                t_price = 10000
        elif etype == "skill_service":
            if svc_key not in MEMORY_SERVICE_LABELS:
                return "rejected"

        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "INSERT IGNORE INTO soulcore_bot_economy_events "
                "(event_type, bot_guid, player_guid, source_kind, source_id, "
                "item_entry, item_name, item_count, unit_price_copper, total_price_copper, "
                "service_key, skill_id, summary) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                (
                    etype, bguid, pguid, skind, sid,
                    i_entry, i_name, i_cnt, u_price, t_price,
                    svc_key, s_id, clean_sum,
                ),
            )
            return "inserted" if int(getattr(cur, "rowcount", 0) or 0) > 0 else "duplicate"
        except mysql.connector.IntegrityError as exc:
            if getattr(exc, "errno", None) == 1062:
                return "duplicate"
            log.warning("Failed recording economy event (%s,%s,%s): %s", etype, bguid, pguid, exc)
            return "error"
        except Exception as exc:
            log.warning("Failed recording economy event (%s,%s,%s): %s", etype, bguid, pguid, exc)
            return "error"
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def record_economy_event(
        self,
        event_type: str,
        bot_guid: int,
        player_guid: int,
        *,
        source_kind: str = "",
        source_id: str = "",
        item_entry: int = 0,
        item_name: str = "",
        item_count: int = 0,
        unit_price_copper: int = 0,
        total_price_copper: int = 0,
        service_key: str = "",
        skill_id: int = 0,
        summary: str = "",
        confirmed: bool = True,
    ) -> bool:
        """Persist one confirmed real economy event. Fail-open, never raises."""
        return self._insert_economy_event(
            event_type, bot_guid, player_guid,
            source_kind=source_kind, source_id=source_id,
            item_entry=item_entry, item_name=item_name, item_count=item_count,
            unit_price_copper=unit_price_copper, total_price_copper=total_price_copper,
            service_key=service_key, skill_id=skill_id, summary=summary,
            confirmed=confirmed,
        ) == "inserted"

    def sync_confirmed_memory_events(self, limit: int = 20) -> int:
        """Sync confirmed real-action outcomes into memory, bond, and V1.4 economy tables. Fail-open."""
        eff_limit = max(1, min(int(limit or 20), 50))
        written = 0
        cur = None
        try:
            cur = self.conn().cursor()
            # 1. Fulfilled commitments (Lua verified actual item/gold swap or party join).
            cur.execute(
                "SELECT id, kind, bot_guid, target_player_guid, item_name, item_count, total_price_copper, meta_json, "
                "item_entry, unit_price_copper "
                "FROM soulcore_bot_commitments "
                "WHERE status='fulfilled' AND target_player_guid > 0 "
                "AND updated_at >= NOW() - INTERVAL 10 MINUTE "
                "ORDER BY updated_at DESC, id DESC LIMIT %s",
                (eff_limit,),
            )
            commit_rows = cur.fetchall() or []

            # 2. Delivered real-action outbox rows (excludes AI chat messages, cancel,
            #    and SocialPlan actions which are now exclusively synced from llm_world_action_results
            #    upon true C++ completion to eliminate optimistic false memories).
            cur.execute(
                "SELECT o.id, o.action_type, o.bot_guid, o.target_guid, o.message "
                "FROM llm_world_outbox o "
                "WHERE o.status='delivered' AND o.target_guid > 0 "
                "AND o.processed_at >= NOW() - INTERVAL 10 MINUTE "
                "AND (o.action_type = 'group_invite' "
                "     AND EXISTS (SELECT 1 FROM group_member gm1 "
                "                 JOIN group_member gm2 ON gm2.guid = gm1.guid "
                "                 WHERE gm1.memberGuid = o.bot_guid AND gm2.memberGuid = o.target_guid) "
                "     AND NOT EXISTS (SELECT 1 FROM soulcore_bot_commitments sbc "
                "                     WHERE sbc.bot_guid = o.bot_guid AND sbc.target_player_guid = o.target_guid "
                "                     AND sbc.kind IN ('lfg_real', 'quest_help') AND sbc.status = 'fulfilled' "
                "                     AND sbc.updated_at >= NOW() - INTERVAL 10 MINUTE)) "
                "ORDER BY o.processed_at DESC, o.id DESC LIMIT %s",
                (eff_limit,),
            )
            outbox_rows = cur.fetchall() or []
        except Exception as exc:
            log.warning("Failed querying confirmed events for memory sync: %s", exc)
            return 0
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

        for row in commit_rows:
            cid, kind, bguid, pguid, item_name, item_count, total_p, meta_raw = row[:8]
            item_entry = int(row[8] or 0) if len(row) > 8 else 0
            unit_p = int(row[9] or 0) if len(row) > 9 else 0
            cache_key = ("commitment", int(cid))
            mem_done = cache_key in getattr(self, "_synced_memory_set", ())
            bond_done = cache_key in getattr(self, "_synced_bond_set", ())
            is_econ = kind in ("trade_sell", "trade_buy")
            econ_done = (not is_econ) or (cache_key in getattr(self, "_synced_economy_set", ()))
            if mem_done and bond_done and econ_done:
                continue
            meta = {}
            if meta_raw:
                try:
                    meta = json.loads(meta_raw)
                except Exception:
                    meta = {}
            etype = ""
            summary = ""
            imp = 2
            if kind == "lfg_real":
                dg = str(meta.get("dg") or "").strip()
                etype = "group_joined"
                summary = f"一起组队打{dg}" if dg else "一起组队下本"
                imp = 3
            elif kind == "quest_help":
                qt = str(meta.get("qtitle") or "").strip()
                etype = "group_joined"
                summary = f"一起组队做任务《{qt}》" if qt else "一起组队清野外任务"
                imp = 3
            elif kind == "trade_sell":
                cnt = max(1, int(item_count or 1))
                iname = str(item_name or "物品").strip()
                etype = "trade_sell"
                summary = f"卖给对方[{iname}]x{cnt}（{fmt_price(total_p)}）"
                imp = 2
            elif kind == "trade_buy":
                cnt = max(1, int(item_count or 1))
                iname = str(item_name or "材料").strip()
                etype = "trade_buy"
                summary = f"从对方收了[{iname}]x{cnt}（{fmt_price(total_p)}）"
                imp = 2
            else:
                continue
            if not mem_done:
                status = self._insert_memory_event(
                    bguid, pguid, etype, summary,
                    importance=imp, source_kind="commitment", source_id=str(cid), confirmed=True,
                )
                if status == "inserted":
                    written += 1
                if status in ("inserted", "duplicate"):
                    self._remember_synced_key(cache_key)
            if not bond_done:
                b_status = self._apply_bond_event_status(
                    bguid, pguid, etype,
                    source_kind="commitment", source_id=str(cid),
                    reason=summary, confirmed=True,
                )
                if b_status in ("applied", "duplicate"):
                    self._remember_synced_bond_key(cache_key)
            if is_econ and not econ_done:
                eff_cnt = max(0, int(item_count or 0))
                eff_tot = max(0, int(total_p or 0))
                eff_unit = unit_p if unit_p > 0 else (eff_tot // max(1, eff_cnt) if eff_tot > 0 else 0)
                e_status = self._insert_economy_event(
                    etype, bguid, pguid,
                    source_kind="commitment", source_id=str(cid),
                    item_entry=item_entry, item_name=str(item_name or ""),
                    item_count=eff_cnt, unit_price_copper=eff_unit, total_price_copper=eff_tot,
                    skill_id=int(meta.get("skill") or 0),
                    summary=summary, confirmed=True,
                )
                if e_status in ("inserted", "duplicate"):
                    self._remember_synced_economy_key(cache_key)

        for oid, action_type, bguid, pguid, msg in outbox_rows:
            cache_key = ("outbox", int(oid))
            mem_done = cache_key in getattr(self, "_synced_memory_set", ())
            bond_done = cache_key in getattr(self, "_synced_bond_set", ())
            etype = ""
            summary = ""
            imp = 2
            svc_key = ""
            if action_type == "gift_gold":
                etype = "gift_gold"
                summary = "送了对方1金币帮忙"
                imp = 3
            elif action_type == "guild_invite":
                etype = "guild_invite"
                summary = "拉对方进了公会"
                imp = 3
            elif action_type == "group_invite":
                etype = "group_joined"
                summary = "和对方确认组队同行"
                imp = 3
            elif action_type == "social":
                svc_key = str(msg or "").strip().lower()
                label = MEMORY_SERVICE_LABELS.get(svc_key)
                if not label:
                    continue
                etype = "skill_service"
                summary = f"帮对方{label}"
                imp = 2
            else:
                continue
            is_econ = etype in ECONOMY_ALLOWED_EVENT_TYPES
            econ_done = (not is_econ) or (cache_key in getattr(self, "_synced_economy_set", ()))
            if mem_done and bond_done and econ_done:
                if action_type == "social" and svc_key:
                    active_holds = getattr(self, "active_service_holds", None)
                    if isinstance(active_holds, dict) and int(bguid) in active_holds:
                        self._release_service_hold(
                            outbox_id=int(oid), bot_guid=int(bguid), player_guid=int(pguid),
                            service_key=svc_key, status="released",
                        )
                continue
            if not mem_done:
                status = self._insert_memory_event(
                    bguid, pguid, etype, summary,
                    importance=imp, source_kind="outbox", source_id=str(oid), confirmed=True,
                )
                if status == "inserted":
                    written += 1
                if status in ("inserted", "duplicate"):
                    self._remember_synced_key(cache_key)
            if not bond_done:
                b_status = self._apply_bond_event_status(
                    bguid, pguid, etype,
                    source_kind="outbox", source_id=str(oid),
                    reason=summary, confirmed=True,
                )
                if b_status in ("applied", "duplicate"):
                    self._remember_synced_bond_key(cache_key)
            if is_econ and not econ_done:
                e_status = self._insert_economy_event(
                    etype, bguid, pguid,
                    source_kind="outbox", source_id=str(oid),
                    total_price_copper=10000 if etype == "gift_gold" else 0,
                    service_key=svc_key,
                    summary=summary, confirmed=True,
                )
                if e_status in ("inserted", "duplicate"):
                    self._remember_synced_economy_key(cache_key)
            if action_type == "social" and svc_key:
                self._release_service_hold(
                    outbox_id=int(oid), bot_guid=int(bguid), player_guid=int(pguid),
                    service_key=svc_key, status="released",
                )

        # 3. Release any active service holds whose outbox delivery was skipped/expired, and sweep expired holds.
        cur_fail = None
        try:
            cur_fail = self.conn().cursor()
            cur_fail.execute(
                "SELECT o.id, o.status, o.bot_guid, o.target_guid, o.message "
                "FROM llm_world_outbox o "
                "WHERE o.status IN ('skipped', 'expired') AND o.action_type='social' "
                "AND o.target_guid > 0 AND o.processed_at >= NOW() - INTERVAL 10 MINUTE "
                "ORDER BY o.processed_at DESC, o.id DESC LIMIT %s",
                (eff_limit,),
            )
            failed_rows = cur_fail.fetchall() or []
        except Exception as exc:
            log.warning("Failed querying skipped/expired social outbox rows: %s", exc)
            failed_rows = []
        finally:
            if cur_fail is not None:
                try:
                    cur_fail.close()
                except Exception:
                    pass

        for oid, ostatus, bguid, pguid, msg in failed_rows:
            svc_key = str(msg or "").strip().lower()
            rel_status = "expired" if str(ostatus or "").strip().lower() == "expired" else "failed"
            self._release_service_hold(
                outbox_id=int(oid), bot_guid=int(bguid), player_guid=int(pguid),
                service_key=svc_key, status=rel_status,
            )

        self._expire_stale_service_holds()
        return written

    def _remember_synced_life_key(self, key) -> bool:
        keys_dq = getattr(self, "_synced_life_keys", None)
        keys_set = getattr(self, "_synced_life_set", None)
        if keys_dq is None or keys_set is None:
            keys_dq = collections.deque(maxlen=256)
            keys_set = set()
            self._synced_life_keys = keys_dq
            self._synced_life_set = keys_set
        if key in keys_set:
            return False
        if len(keys_dq) == keys_dq.maxlen:
            evicted = keys_dq.popleft()
            keys_set.discard(evicted)
        keys_dq.append(key)
        keys_set.add(key)
        return True

    def _insert_life_event(
        self,
        source_id: str,
        bot_guid: int,
        event_type: str,
        action_key: str,
        summary: str,
        *,
        player_guid: int = 0,
        account_id: int = 0,
        source_origin: str = "lua_action",
        confirmed: bool = True,
    ) -> str:
        """Idempotently record a Lua-confirmed bot life event.

        AI replies and unconfirmed events are strictly rejected. Never raises.
        Returns 'inserted' | 'duplicate' | 'rejected' | 'error'.
        """
        if confirmed is not True:
            return "rejected"
        origin = str(source_origin or "").strip().lower()
        if origin not in LIFE_ALLOWED_SOURCE_ORIGINS:
            return "rejected"
        if isinstance(bot_guid, bool) or isinstance(player_guid, bool) or isinstance(account_id, bool):
            return "rejected"
        try:
            bguid = int(bot_guid)
            pguid = int(player_guid or 0)
            acc_id = int(account_id or 0)
        except (TypeError, ValueError):
            return "rejected"
        if bguid <= 0 or pguid < 0 or acc_id < 0:
            return "rejected"

        sid = str(source_id or "").strip()[:64]
        if not sid:
            return "rejected"
        etype = str(event_type or "").strip().lower()
        if etype not in LIFE_ALLOWED_EVENT_TYPES:
            return "rejected"
        akey = str(action_key or "").strip().lower()
        if akey not in LIFE_ALLOWED_ACTION_KEYS:
            return "rejected"
        clean_sum = clean_memory_summary(summary, max_chars=LIFE_SUMMARY_MAX_CHARS)
        if not clean_sum:
            return "rejected"

        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "INSERT IGNORE INTO soulcore_bot_life_events "
                "(source_id, bot_guid, player_guid, account_id, event_type, action_key, summary, confirmed) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, 1)",
                (sid, bguid, pguid, acc_id, etype, akey, clean_sum),
            )
            return "inserted" if int(getattr(cur, "rowcount", 0) or 0) > 0 else "duplicate"
        except mysql.connector.IntegrityError as exc:
            if getattr(exc, "errno", None) == 1062:
                return "duplicate"
            log.warning("Failed recording life event (%s,%s): %s", bguid, sid, exc)
            return "error"
        except Exception as exc:
            log.warning("Failed recording life event (%s,%s): %s", bguid, sid, exc)
            return "error"
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def record_life_event(
        self,
        source_id: str,
        bot_guid: int,
        event_type: str,
        action_key: str,
        summary: str,
        *,
        player_guid: int = 0,
        account_id: int = 0,
        source_origin: str = "lua_action",
        confirmed: bool = True,
    ) -> bool:
        """Persist one Lua-confirmed life event idempotently. Fail-open, never raises."""
        return self._insert_life_event(
            source_id, bot_guid, event_type, action_key, summary,
            player_guid=player_guid, account_id=account_id,
            source_origin=source_origin, confirmed=confirmed,
        ) == "inserted"

    def sync_confirmed_life_events(self, limit: int = 20) -> int:
        """Idempotently sync recent Lua-confirmed life events into bounded in-memory cache. Fail-open."""
        try:
            eff_limit = max(1, min(int(limit or 20), 50))
        except (TypeError, ValueError):
            eff_limit = 20
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT id, source_id, bot_guid, player_guid, account_id, event_type, action_key, summary, confirmed, created_at "
                "FROM soulcore_bot_life_events "
                "WHERE confirmed = 1 AND created_at >= NOW() - INTERVAL %s HOUR "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                (LIFE_EVENT_WINDOW_HOURS, eff_limit),
            )
            rows = cur.fetchall() or []
        except Exception as exc:
            log.warning("Failed syncing confirmed life events: %s", exc)
            return 0
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

        if not isinstance(rows, (list, tuple)):
            return 0

        cache = getattr(self, "_recent_life_cache", None)
        if not isinstance(cache, dict):
            cache = {}
            self._recent_life_cache = cache

        synced = 0
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 9:
                continue
            eid, sid, bguid, pguid, acc_id, etype, akey, summary, conf = row[:9]
            created_at = row[9] if len(row) > 9 else None
            try:
                if int(conf or 0) != 1:
                    continue
                bi = int(bguid)
                ei = int(eid)
            except (TypeError, ValueError):
                continue
            sid_s = str(sid or "").strip()
            akey_s = str(akey or "").strip().lower()
            etype_s = str(etype or "").strip().lower()
            clean_s = clean_memory_summary(summary, max_chars=LIFE_SUMMARY_MAX_CHARS)
            if bi <= 0 or not sid_s or akey_s not in LIFE_ALLOWED_ACTION_KEYS or not clean_s:
                continue
            if not self._remember_synced_life_key(sid_s):
                continue
            item = {
                "id": ei,
                "source_id": sid_s,
                "bot_guid": bi,
                "player_guid": int(pguid or 0),
                "account_id": int(acc_id or 0),
                "event_type": etype_s if etype_s in LIFE_ALLOWED_EVENT_TYPES else "life_action",
                "action_key": akey_s,
                "summary": clean_s,
                "confirmed": 1,
                "created_at": created_at,
            }
            bucket = cache.setdefault(bi, [])
            bucket = [x for x in bucket if x.get("source_id") != sid_s]
            bucket.insert(0, item)
            cache[bi] = bucket[:LIFE_RECALL_MAX_ITEMS]
            synced += 1
        return synced

    def recall_bot_life_events(
        self,
        bot_guid: int,
        *,
        limit: int = LIFE_RECALL_MAX_ITEMS,
        max_chars: int = LIFE_RECALL_MAX_CHARS,
    ) -> list:
        """Recall at most 2 recent Lua-confirmed life events for a single bot. Fail-open returns []."""
        if isinstance(bot_guid, bool):
            return []
        try:
            bguid = int(bot_guid)
        except (TypeError, ValueError):
            return []
        if bguid <= 0:
            return []
        try:
            eff_limit = max(1, min(int(limit), LIFE_RECALL_MAX_ITEMS))
        except (TypeError, ValueError):
            eff_limit = LIFE_RECALL_MAX_ITEMS
        try:
            eff_max_chars = max(24, min(int(max_chars), LIFE_RECALL_MAX_CHARS))
        except (TypeError, ValueError):
            eff_max_chars = LIFE_RECALL_MAX_CHARS

        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT id, source_id, bot_guid, player_guid, account_id, event_type, action_key, summary, confirmed, created_at "
                "FROM soulcore_bot_life_events "
                "WHERE bot_guid=%s AND confirmed=1 AND created_at >= NOW() - INTERVAL %s HOUR "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                (bguid, LIFE_EVENT_WINDOW_HOURS, eff_limit),
            )
            rows = cur.fetchall() or []
        except Exception as exc:
            log.warning("Failed recalling bot life events (bot=%s): %s", bguid, exc)
            return []
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

        if not isinstance(rows, (list, tuple)):
            return []

        recalled = []
        used_chars = 0
        seen_sids = set()
        for row in rows:
            if len(recalled) >= eff_limit:
                break
            if not isinstance(row, (list, tuple)) or len(row) < 9:
                continue
            eid, sid, r_bguid, pguid, acc_id, etype, akey, summary, conf = row[:9]
            created_at = row[9] if len(row) > 9 else None
            try:
                if int(conf or 0) != 1 or int(r_bguid) != bguid:
                    continue
                ei = int(eid)
            except (TypeError, ValueError):
                continue
            sid_s = str(sid or "").strip()
            akey_s = str(akey or "").strip().lower()
            if not sid_s or sid_s in seen_sids or akey_s not in LIFE_ALLOWED_ACTION_KEYS:
                continue
            clean_s = clean_memory_summary(summary, max_chars=LIFE_SUMMARY_MAX_CHARS)
            if not clean_s:
                continue
            remain = eff_max_chars - used_chars
            if remain <= 0:
                break
            if len(clean_s) > remain:
                if remain < 6:
                    break
                clean_s = clean_s[: remain - 1].rstrip() + "…"
            seen_sids.add(sid_s)
            used_chars += len(clean_s)
            recalled.append({
                "id": ei,
                "source_id": sid_s,
                "bot_guid": bguid,
                "player_guid": int(pguid or 0),
                "account_id": int(acc_id or 0),
                "event_type": str(etype or "life_action"),
                "action_key": akey_s,
                "summary": clean_s,
                "confirmed": 1,
                "created_at": created_at,
            })
        return recalled

    def _recall_cast_life_notes(
        self,
        bot_guids: list,
        bot_names: dict,
        *,
        limit: int = LIFE_RECALL_MAX_ITEMS,
        max_chars: int = LIFE_RECALL_MAX_CHARS,
    ) -> list:
        """Recall up to 2 recent Lua-confirmed life notes for world/guild cast. Fail-open returns []."""
        b_list = []
        for g in bot_guids or []:
            if isinstance(g, bool):
                continue
            try:
                gi = int(g)
            except (TypeError, ValueError):
                continue
            if gi > 0 and gi not in b_list:
                b_list.append(gi)
            if len(b_list) >= 6:
                break
        if not b_list:
            return []
        try:
            eff_limit = max(1, min(int(limit or LIFE_RECALL_MAX_ITEMS), LIFE_RECALL_MAX_ITEMS))
        except (TypeError, ValueError):
            eff_limit = LIFE_RECALL_MAX_ITEMS
        try:
            eff_max_chars = max(32, min(int(max_chars or LIFE_RECALL_MAX_CHARS), LIFE_RECALL_MAX_CHARS))
        except (TypeError, ValueError):
            eff_max_chars = LIFE_RECALL_MAX_CHARS

        cur = None
        try:
            cur = self.conn().cursor()
            bph = ",".join(["%s"] * len(b_list))
            cur.execute(
                "SELECT id, source_id, bot_guid, action_key, summary, confirmed, created_at "
                "FROM soulcore_bot_life_events "
                f"WHERE bot_guid IN ({bph}) AND confirmed=1 AND created_at >= NOW() - INTERVAL %s HOUR "
                "ORDER BY created_at DESC, id DESC LIMIT %s",
                b_list + [LIFE_EVENT_WINDOW_HOURS, eff_limit],
            )
            rows = cur.fetchall() or []
        except Exception as exc:
            log.warning("Failed recalling cast life events: %s", exc)
            return []
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

        if not isinstance(rows, (list, tuple)):
            return []

        events = []
        seen_sids = set()
        for row in rows:
            if len(events) >= eff_limit:
                break
            if not isinstance(row, (list, tuple)) or len(row) < 6:
                continue
            _eid, sid, r_bguid, akey, summary, conf = row[:6]
            try:
                if int(conf or 0) != 1:
                    continue
                bi = int(r_bguid)
            except (TypeError, ValueError):
                continue
            sid_s = str(sid or "").strip()
            akey_s = str(akey or "").strip().lower()
            if not sid_s or sid_s in seen_sids or akey_s not in LIFE_ALLOWED_ACTION_KEYS:
                continue
            seen_sids.add(sid_s)
            events.append({
                "source_id": sid_s,
                "bot_guid": bi,
                "action_key": akey_s,
                "summary": str(summary or ""),
            })
        return format_multi_bot_life_notes(
            events, bot_names, max_items=eff_limit, max_chars=eff_max_chars
        )

    def _get_bot_rich_profile(self, bguid: int) -> dict:
        prof = {
            "guid": int(bguid), "name": "", "race_zh": "冒险者", "class_zh": "冒险者",
            "class_id": 0, "team": None,
            "level": 40, "zone_zh": "野外", "archetype": "dungeoneer",
            "archetype_label": "普通玩家", "skill_label": "普通",
            "sub_tags": "随性", "speaking_style": "说话简短接地气",
            "persona_tag": "", "signature_quirk": "", "guild": "",
        }
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT c.name, c.race, c.class, c.level, c.zone, "
                "p.archetype, p.archetype_label, p.skill_label, p.sub_tags, p.speaking_style, "
                "r.persona_tag, r.signature_quirk, g.name "
                "FROM characters c "
                "LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
                "LEFT JOIN soulcore_bot_regulars r ON r.bot_guid = c.guid "
                "LEFT JOIN guild_member gm ON gm.guid = c.guid "
                "LEFT JOIN guild g ON g.guildid = gm.guildid "
                "WHERE c.guid = %s LIMIT 1",
                (int(bguid),),
            )
            row = cur.fetchone()
            cur.close()
            if row:
                prof["name"] = row[0] or ""
                race_id = int(row[1] or 0)
                class_id = int(row[2] or 0)
                prof["race_zh"] = RACE_NAMES_ZH.get(race_id, "冒险者")
                prof["class_zh"] = CLASS_ROLE_HINTS.get(class_id, "冒险者")
                prof["class_id"] = class_id
                prof["team"] = race_to_team(race_id) if race_id else None
                prof["level"] = int(row[3] or 40)
                prof["zone_zh"] = ZONE_NAMES_ZH.get(int(row[4] or 0), "野外")
                if row[5]:
                    prof["archetype"] = row[5]
                if row[6]:
                    prof["archetype_label"] = row[6]
                if row[7]:
                    prof["skill_label"] = row[7]
                if row[8]:
                    prof["sub_tags"] = row[8]
                if row[9]:
                    prof["speaking_style"] = row[9]
                prof["persona_tag"] = row[10] or ""
                prof["signature_quirk"] = row[11] or ""
                prof["guild"] = row[12] or ""
        except Exception as exc:
            log.warning("Failed loading rich profile for bot=%s: %s", bguid, exc)
        prof["speaking_style"] += "。聊天习惯：" + speech_habit(bguid)
        return prof

    def _get_player_race_zh(self, pguid: int) -> str:
        try:
            cur = self.conn().cursor()
            cur.execute("SELECT race FROM characters WHERE guid=%s LIMIT 1", (int(pguid),))
            r = cur.fetchone()
            cur.close()
            if r:
                return RACE_NAMES_ZH.get(int(r[0]), "")
        except Exception:
            pass
        return ""

    def _get_live_facts(self) -> dict:
        now = time.monotonic()
        exp, cached = self._live_facts_cache
        if now < exp and cached:
            return cached
        facts = {"ah_cnt": 9500, "guilds": ["黑锋骑士团", "翠谷之翼"], "awaken_zones": [], "awaken_wanted": []}
        try:
            cur = self.conn().cursor()
            cur.execute("SELECT COUNT(*) FROM auctionhouse")
            r = cur.fetchone()
            if r:
                facts["ah_cnt"] = int(r[0] or 0)
            cur.execute("SELECT name FROM guild WHERE name REGEXP '[\u4e00-\u9fa5]' LIMIT 60")
            _gs_pool = [row[0] for row in cur.fetchall() if row[0] and not re.search(r"[A-Za-z]{4,}", row[0])]
            random.shuffle(_gs_pool)
            gs = _gs_pool[:4]
            if gs:
                facts["guilds"] = gs
            try:
                dom_cn = {"lantern": "执灯人", "veilbreak": "裂幕会", "graycloak": "灰袍客"}
                cur.execute(
                    "SELECT zone_name, dominant FROM sc_awakening_zone_state "
                    "WHERE dominant <> 'contested' ORDER BY updated_at DESC LIMIT 3"
                )
                facts["awaken_zones"] = [
                    (z, dom_cn.get(d, d)) for z, d in cur.fetchall() if z and d in dom_cn
                ]
                cur.execute(
                    "SELECT char_name, bounty_gold FROM sc_awakening_player_state "
                    "WHERE wanted=1 ORDER BY bounty_gold DESC LIMIT 2"
                )
                facts["awaken_wanted"] = [
                    (n, int(g or 0)) for n, g in cur.fetchall() if n
                ]
            except Exception:
                pass
            cur.close()
        except Exception as exc:
            log.warning("Failed loading live facts: %s", exc)
        self._live_facts_cache = (now + 300.0, facts)
        return facts

    def _build_qa_or_banter_prompt(self, team: int, mode: str) -> str:
        """mode='qa' (short player Q&A) or mode='banter' (ultra-short grounded WoW remark)."""
        if mode == "qa":
            return random.choice((
                "跑图时怎么找银行？守卫可以指路", "背包满了，灰装卖商人还是扔掉",
                "问随机本排队，聊不同职责的等待体验", "问怎么和朋友一起做任务，提到共享任务",
                "问怎么找职业训练师，可以问城里卫兵", "聊小号练级选哪两个专业，回答个人偏好",
            ))
        return random.choice((
            "聊各自职业最怕碰到谁", "调侃排本时不敢离开电脑", "拿自己现在所在地图的地形开个玩笑",
            "聊练级更喜欢做任务还是排本", "随口争一下哪个主城最绕", "调侃两人职业之间的差别",
            "说说最不爱做的任务类型", "吐槽副本门口找不到路", "讨论练小号最想跳过哪张图",
        ))

    def _pick_banter_cast(self, team: int, count: int = 2):
        """Pick 2 distinct real online bots for short Q&A or grounded banter."""
        now = time.monotonic()
        race_sql = ALLIANCE_SQL if team == 0 else HORDE_SQL
        cur = self.conn().cursor()
        cast = []
        used = set()
        cur.execute(
            f"SELECT c.guid, c.name, c.race, c.class, c.level, c.zone, "
            f"IFNULL(p.archetype,'dungeoneer'), IFNULL(p.archetype_label,'普通玩家'), "
            f"IFNULL(p.skill_label,'普通'), IFNULL(p.sub_tags,'随性'), "
            f"IFNULL(p.speaking_style,'说话简短'), '', '', g.name "
            f"FROM characters c "
            f"JOIN acore_auth.account a ON a.id = c.account "
            f"LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
            f"LEFT JOIN guild_member gm ON gm.guid = c.guid "
            f"LEFT JOIN guild g ON g.guildid = gm.guildid "
            f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
            f"LIMIT 100"
        )
        _rows = list(cur.fetchall())
        random.shuffle(_rows)
        for row in _rows[:40]:
            if row[0] in used or self.bot_cooldown.get(row[0], 0) > now:
                continue
            cast.append(row)
            used.add(row[0])
            if len(cast) >= count:
                break
        cur.close()
        return [
            {
                "guid": r[0], "name": r[1], "race_id": r[2],
                "race_zh": RACE_NAMES_ZH.get(r[2], "冒险者"),
                "class_id": r[3], "class_zh": CLASS_ROLE_HINTS.get(r[3], "玩家"),
                "level": r[4], "zone": r[5],
                "zone_zh": ZONE_NAMES_ZH.get(r[5], "艾泽拉斯"),
                "archetype": r[6], "archetype_label": r[7],
                "skill_label": r[8], "sub_tags": r[9],
                "speaking_style": r[10], "persona_tag": r[11],
                "signature_quirk": r[12], "guild": r[13] or "",
            }
            for r in cast
        ]

    def _get_ah_median_prices(self) -> dict:
        """Trimmed median unit buyout price per itemEntry from auctionhouse (refreshed every 10m)."""
        now = time.monotonic()
        exp, cached = self._ah_price_cache
        if now < exp:
            return cached
        prices = {}
        try:
            with self.conn().cursor() as cur:
                cur.execute(
                    "SELECT /*+ MAX_EXECUTION_TIME(1500) */ ii.itemEntry, ah.buyoutprice / GREATEST(ii.count, 1) AS unit_p "
                    "FROM auctionhouse ah "
                    "JOIN item_instance ii ON ii.guid = ah.itemguid "
                    "WHERE ah.buyoutprice > 0 AND ii.count > 0"
                )
                rows = cur.fetchall()
            buckets = collections.defaultdict(list)
            for item_entry, unit_p in rows:
                if unit_p and unit_p > 0:
                    buckets[int(item_entry)].append(int(unit_p))
            for item_entry, vals in buckets.items():
                if len(vals) < 3:
                    continue
                vals.sort()
                lo = max(0, len(vals) // 5)
                hi = max(lo + 1, len(vals) - len(vals) // 5)
                trimmed = vals[lo:hi]
                prices[item_entry] = int(trimmed[len(trimmed) // 2])
        except Exception as exc:
            log.warning("Failed refreshing AH median prices: %s", exc)
            self._ah_price_cache = (now + 60.0, {})
            return {}
        self._ah_price_cache = (now + 600.0, prices)
        return prices

    def _estimate_item_unit_price(self, item_entry: int, sell_price: int, quality: int, ah_prices: dict) -> int:
        _lo, _hi, suggested = get_item_dynamic_price_bounds(
            item_entry, mode="sell", sell_price=sell_price, quality=quality, ah_prices=ah_prices,
        )
        return suggested

    def _estimate_buy_unit_price(self, item_entry: int, fallback_u: int, hard_cap: int, ah_prices: dict) -> int:
        _lo, _hi, suggested = get_item_dynamic_price_bounds(
            item_entry, mode="buy", fallback_u=fallback_u, hard_cap=hard_cap, ah_prices=ah_prices,
        )
        return suggested

    def _verify_bot_sell_inventory(self, bot_guid: int, item_entry: int, required_count: int) -> tuple:
        """Re-check real bot bag inventory before transitioning a sell commitment to executing.

        Returns (ok, actual_count_or_None). Fail-open returns (True, None) so Lua performs
        the final authoritative in-world check if DB read fails.
        """
        try:
            bguid = int(bot_guid)
            ientry = int(item_entry)
            req = int(required_count)
        except (TypeError, ValueError):
            return False, 0
        if bguid <= 0 or ientry <= 0 or req <= 0:
            return False, 0
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT COALESCE(SUM(ii.count), 0) "
                "FROM character_inventory ci "
                "JOIN item_instance ii ON ii.guid = ci.item "
                "WHERE ci.guid = %s AND ii.itemEntry = %s "
                "AND (ci.bag >= 19 OR (ci.bag = 0 AND ci.slot BETWEEN 23 AND 38))",
                (bguid, ientry),
            )
            row = cur.fetchone()
            if isinstance(row, (tuple, list)) and len(row) == 1:
                actual = int(row[0] or 0)
                return actual >= req, actual
            return True, None
        except Exception as exc:
            log.warning("Failed verifying bot sell inventory (bot=%s, item=%s): %s", bguid, ientry, exc)
            return True, None
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _has_pending_outbox(self, action_type: str, bot_guid: int, target_guid: int, message=None) -> bool:
        """Idempotency guard against duplicate pending outbox actions. Fail-open returns False."""
        cur = None
        try:
            cur = self.conn().cursor()
            if message is None:
                cur.execute(
                    "SELECT COUNT(*) FROM llm_world_outbox "
                    "WHERE action_type=%s AND bot_guid=%s AND target_guid=%s AND status='pending'",
                    (str(action_type), int(bot_guid), int(target_guid)),
                )
            else:
                cur.execute(
                    "SELECT COUNT(*) FROM llm_world_outbox "
                    "WHERE action_type=%s AND bot_guid=%s AND target_guid=%s AND message=%s AND status='pending'",
                    (str(action_type), int(bot_guid), int(target_guid), str(message)),
                )
            row = cur.fetchone()
            if isinstance(row, (tuple, list)) and len(row) == 1:
                return int(row[0] or 0) > 0
            return False
        except Exception as exc:
            log.warning("Failed checking pending outbox (%s,%s,%s): %s", action_type, bot_guid, target_guid, exc)
            return False
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _verify_player_sell_inventory(self, player_guid: int, item_entry: int, required_count: int = 1) -> tuple:
        """Check real player bag inventory before transitioning trade_buy to executing. Fail-open on DB errors."""
        return self._verify_bot_sell_inventory(player_guid, item_entry, required_count)

    def _get_player_daily_trade(self, player_guid: int):
        """Fetch today's (bot_buy_copper, bot_sell_copper, tx_count) for player_guid.

        Returns None on DB failure or unexpected mock shape (fail-open; Lua enforces authoritative cap).
        """
        try:
            pguid = int(player_guid)
        except (TypeError, ValueError):
            return None
        if pguid <= 0:
            return None
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT bot_buy_copper, bot_sell_copper, tx_count "
                "FROM soulcore_bot_trade_daily "
                "WHERE day_key = CURDATE() AND player_guid = %s LIMIT 1",
                (pguid,),
            )
            row = cur.fetchone()
            if row is None:
                return (0, 0, 0)
            if isinstance(row, (tuple, list)) and len(row) == 3:
                return (int(row[0] or 0), int(row[1] or 0), int(row[2] or 0))
            return None
        except Exception as exc:
            log.warning("Failed querying soulcore_bot_trade_daily (player=%s): %s", pguid, exc)
            return None
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _check_trade_daily_quota(self, kind: str, player_guid: int, unit_p: int, total_p: int) -> tuple:
        """Verify daily transaction count & bot-buy gold cap before trade executing. Fail-open on DB errors."""
        stats = self._get_player_daily_trade(player_guid)
        if stats is None:
            return True, ""
        used_buy, _used_sell, tx_cnt = stats
        if tx_cnt >= ECONOMY_DAILY_TX_CAP:
            msg = "今天咱俩交易次数够多啦，明天再聊哈" if kind == "trade_sell" else "今天我收得够多啦，明天再继续收你的货哈"
            return False, msg
        if kind == "trade_buy":
            remain_cap = ECONOMY_DAILY_BUY_CAP_COPPER - used_buy
            if remain_cap < max(1, int(unit_p or 0)):
                return False, "今天我收得够多啦，明天再继续收你的货哈"
        return True, ""

    def _has_active_executing_trade(self, player_guid: int, bot_guid: int, exclude_cid: int = 0) -> bool:
        """Check whether player or bot already has another trade commitment in executing state. Fail-open."""
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT COUNT(*) FROM soulcore_bot_commitments "
                "WHERE kind IN ('trade_sell','trade_buy') AND status='executing' AND expires_at > NOW() "
                "AND (bot_guid=%s OR target_player_guid=%s) AND id <> %s",
                (int(bot_guid), int(player_guid), int(exclude_cid or 0)),
            )
            row = cur.fetchone()
            if isinstance(row, (tuple, list)) and len(row) == 1:
                return int(row[0] or 0) > 0
            return False
        except Exception as exc:
            log.warning("Failed checking executing trades (bot=%s, player=%s): %s", bot_guid, player_guid, exc)
            return False
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _enqueue_whisper_idempotent(
        self, bot_guid: int, target_guid: int, message: str, *, priority: int = 1, delay_s: int = 0
    ) -> bool:
        """Enqueue a whisper only if an identical pending whisper is not already queued."""
        text = str(message or "")[:500]
        if not text:
            return False
        if self._has_pending_outbox("whisper", bot_guid, target_guid, text):
            return False
        self.enqueue("whisper", bot_guid, target_guid, text, priority=priority, delay_s=delay_s)
        return True

    def _get_bot_skills(self, bot_guid: int) -> dict:
        """Load real profession skill levels from character_skills. Fail-open returns {}."""
        try:
            bguid = int(bot_guid)
        except (TypeError, ValueError):
            return {}
        if bguid <= 0:
            return {}
        skill_ids = sorted(PROFESSION_SERVICE_MATRIX.keys())
        ph = ",".join(["%s"] * len(skill_ids))
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                f"SELECT skill, value FROM character_skills WHERE guid=%s AND skill IN ({ph})",
                tuple([bguid] + skill_ids),
            )
            rows = cur.fetchall() or []
            out = {}
            for row in rows:
                if isinstance(row, (tuple, list)) and len(row) == 2:
                    sid, sval = int(row[0] or 0), int(row[1] or 0)
                    if sid in PROFESSION_SERVICE_MATRIX and sval > 0:
                        out[sid] = sval
            return out
        except Exception as exc:
            log.warning("Failed loading character_skills (bot=%s): %s", bguid, exc)
            return {}
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _expire_stale_service_holds(self, bot_guid: int = 0) -> int:
        """Expire stale short-lived service holds in memory and DB. Fail-open, never raises."""
        now = time.monotonic()
        try:
            bguid = int(bot_guid or 0)
        except (TypeError, ValueError):
            bguid = 0
        active_holds = getattr(self, "active_service_holds", None)
        if isinstance(active_holds, dict):
            if bguid > 0:
                rec = active_holds.get(bguid)
                if rec and float(rec.get("expires_at", 0) or 0) <= now:
                    active_holds.pop(bguid, None)
            else:
                for k in [k for k, v in active_holds.items() if float(v.get("expires_at", 0) or 0) <= now]:
                    active_holds.pop(k, None)
        cur = None
        try:
            cur = self.conn().cursor()
            if bguid > 0:
                cur.execute(
                    "UPDATE soulcore_bot_service_holds "
                    "SET status='expired', active_bot_guid=NULL, released_at=NOW() "
                    "WHERE bot_guid=%s AND status='active' AND expires_at <= NOW()",
                    (bguid,),
                )
            else:
                cur.execute(
                    "UPDATE soulcore_bot_service_holds "
                    "SET status='expired', active_bot_guid=NULL, released_at=NOW() "
                    "WHERE status='active' AND expires_at <= NOW()"
                )
            rc = getattr(cur, "rowcount", 0)
            return int(rc) if isinstance(rc, int) and not isinstance(rc, bool) and rc > 0 else 0
        except Exception as exc:
            log.warning("Failed expiring stale service holds (bot=%s): %s", bguid, exc)
            return 0
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _acquire_service_hold(
        self, bot_guid: int, player_guid: int, service_key: str, ttl_sec: int = None
    ) -> tuple:
        """Acquire a short-lived executable service hold in DB and memory before enqueueing social outbox.

        Returns (acquired: bool, hold_id: int, reject_reason: str).
        Fail-open on DB errors (falls back to in-memory short hold so main flow is never blocked).
        """
        skey = str(service_key or "").strip().lower()
        spec = EXECUTABLE_SKILL_SERVICES.get(skey)
        if not spec:
            return False, 0, "invalid_service"
        try:
            bguid = int(bot_guid)
            pguid = int(player_guid)
        except (TypeError, ValueError):
            return False, 0, "invalid_guid"
        if bguid <= 0 or pguid <= 0 or bguid == pguid:
            return False, 0, "invalid_guid"

        raw_ttl = spec.get("hold_ttl_sec", SERVICE_HOLD_DEFAULT_TTL_SEC) if ttl_sec is None else ttl_sec
        try:
            eff_ttl = max(SERVICE_HOLD_MIN_TTL_SEC, min(int(raw_ttl), SERVICE_HOLD_MAX_TTL_SEC))
        except (TypeError, ValueError):
            eff_ttl = SERVICE_HOLD_DEFAULT_TTL_SEC

        now = time.monotonic()
        active_holds = getattr(self, "active_service_holds", None)
        if not isinstance(active_holds, dict):
            active_holds = {}
            self.active_service_holds = active_holds

        existing = active_holds.get(bguid)
        if existing:
            if float(existing.get("expires_at", 0) or 0) <= now:
                active_holds.pop(bguid, None)
            else:
                if int(existing.get("player_guid", 0) or 0) == pguid:
                    return False, 0, "duplicate_player"
                return False, 0, "bot_busy"

        # Clear any expired DB hold for this bot so UNIQUE(active_bot_guid) never blocks unnecessarily.
        self._expire_stale_service_holds(bot_guid=bguid)

        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "INSERT INTO soulcore_bot_service_holds "
                "(bot_guid, active_bot_guid, player_guid, service_key, status, outbox_id, expires_at) "
                "VALUES (%s, %s, %s, %s, 'active', 0, DATE_ADD(NOW(), INTERVAL %s SECOND))",
                (bguid, bguid, pguid, skey, eff_ttl),
            )
            raw_id = getattr(cur, "lastrowid", 0)
            hold_id = int(raw_id) if isinstance(raw_id, int) and not isinstance(raw_id, bool) and raw_id > 0 else 0
            active_holds[bguid] = {
                "hold_id": hold_id,
                "player_guid": pguid,
                "service_key": skey,
                "expires_at": now + eff_ttl,
                "outbox_id": 0,
            }
            return True, hold_id, ""
        except mysql.connector.IntegrityError as exc:
            if getattr(exc, "errno", None) == 1062:
                holder_pguid = 0
                try:
                    cur.execute(
                        "SELECT player_guid, service_key FROM soulcore_bot_service_holds "
                        "WHERE active_bot_guid=%s AND status='active' LIMIT 1",
                        (bguid,),
                    )
                    hrow = cur.fetchone()
                    if isinstance(hrow, (tuple, list)) and len(hrow) >= 1:
                        holder_pguid = int(hrow[0] or 0)
                        active_holds[bguid] = {
                            "hold_id": 0,
                            "player_guid": holder_pguid,
                            "service_key": str(hrow[1] or skey) if len(hrow) >= 2 else skey,
                            "expires_at": now + eff_ttl,
                            "outbox_id": 0,
                        }
                except Exception:
                    pass
                return False, 0, "duplicate_player" if holder_pguid == pguid else "bot_busy"
            log.warning("Failed acquiring DB service hold (bot=%s, svc=%s): %s", bguid, skey, exc)
            active_holds[bguid] = {
                "hold_id": 0,
                "player_guid": pguid,
                "service_key": skey,
                "expires_at": now + eff_ttl,
                "outbox_id": 0,
            }
            return True, 0, ""
        except Exception as exc:
            log.warning("Failed acquiring DB service hold (bot=%s, svc=%s): %s", bguid, skey, exc)
            active_holds[bguid] = {
                "hold_id": 0,
                "player_guid": pguid,
                "service_key": skey,
                "expires_at": now + eff_ttl,
                "outbox_id": 0,
            }
            return True, 0, ""
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _bind_service_hold_outbox(self, hold_id: int, bot_guid: int, outbox_id: int) -> None:
        """Bind a created outbox_id onto an active service hold in memory and DB. Fail-open."""
        try:
            hid = int(hold_id or 0)
            bguid = int(bot_guid or 0)
            oid = int(outbox_id or 0)
        except (TypeError, ValueError):
            return
        if oid <= 0:
            return
        active_holds = getattr(self, "active_service_holds", None)
        if isinstance(active_holds, dict) and bguid > 0:
            rec = active_holds.get(bguid)
            if rec and (hid <= 0 or int(rec.get("hold_id", 0) or 0) in (0, hid)):
                rec["outbox_id"] = oid
        if hid <= 0:
            return
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "UPDATE soulcore_bot_service_holds SET outbox_id=%s WHERE id=%s AND status='active'",
                (oid, hid),
            )
        except Exception as exc:
            log.warning("Failed binding outbox_id=%s to service hold=%s: %s", oid, hid, exc)
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _release_service_hold(
        self,
        *,
        hold_id: int = 0,
        outbox_id: int = 0,
        bot_guid: int = 0,
        player_guid: int = 0,
        service_key: str = "",
        status: str = "released",
    ) -> bool:
        """Release an active service hold in both memory and DB. Fail-open, never raises."""
        eff_status = str(status or "released").strip().lower()
        if eff_status not in SERVICE_HOLD_RELEASE_STATUSES:
            eff_status = "released"
        try:
            hid = int(hold_id or 0)
            oid = int(outbox_id or 0)
            bguid = int(bot_guid or 0)
            pguid = int(player_guid or 0)
        except (TypeError, ValueError):
            return False
        skey = str(service_key or "").strip().lower()

        mem_released = False
        active_holds = getattr(self, "active_service_holds", None)
        if isinstance(active_holds, dict):
            if bguid > 0 and bguid in active_holds:
                rec = active_holds[bguid]
                rec_hid = int(rec.get("hold_id", 0) or 0)
                rec_oid = int(rec.get("outbox_id", 0) or 0)
                rec_pguid = int(rec.get("player_guid", 0) or 0)
                hid_ok = (hid <= 0) or (rec_hid in (0, hid))
                oid_ok = (oid <= 0) or (rec_oid in (0, oid))
                pguid_ok = (pguid <= 0) or (rec_pguid == pguid)
                if hid_ok and oid_ok and pguid_ok:
                    active_holds.pop(bguid, None)
                    mem_released = True
            elif hid > 0 or oid > 0:
                for k, rec in list(active_holds.items()):
                    if (hid > 0 and int(rec.get("hold_id", 0) or 0) == hid) or (
                        oid > 0 and int(rec.get("outbox_id", 0) or 0) == oid
                    ):
                        active_holds.pop(k, None)
                        mem_released = True

        db_released = False
        cur = None
        try:
            cur = self.conn().cursor()
            if hid > 0:
                cur.execute(
                    "UPDATE soulcore_bot_service_holds "
                    "SET status=%s, active_bot_guid=NULL, released_at=NOW() "
                    "WHERE id=%s AND status='active'",
                    (eff_status, hid),
                )
            elif oid > 0:
                cur.execute(
                    "UPDATE soulcore_bot_service_holds "
                    "SET status=%s, active_bot_guid=NULL, released_at=NOW() "
                    "WHERE outbox_id=%s AND status='active'",
                    (eff_status, oid),
                )
                rc0 = getattr(cur, "rowcount", 0)
                if (not isinstance(rc0, int) or isinstance(rc0, bool) or rc0 <= 0) and bguid > 0 and pguid > 0:
                    if skey:
                        cur.execute(
                            "UPDATE soulcore_bot_service_holds "
                            "SET status=%s, active_bot_guid=NULL, released_at=NOW() "
                            "WHERE bot_guid=%s AND player_guid=%s AND service_key=%s AND status='active'",
                            (eff_status, bguid, pguid, skey),
                        )
                    else:
                        cur.execute(
                            "UPDATE soulcore_bot_service_holds "
                            "SET status=%s, active_bot_guid=NULL, released_at=NOW() "
                            "WHERE bot_guid=%s AND player_guid=%s AND status='active'",
                            (eff_status, bguid, pguid),
                        )
            elif bguid > 0 and pguid > 0 and skey:
                cur.execute(
                    "UPDATE soulcore_bot_service_holds "
                    "SET status=%s, active_bot_guid=NULL, released_at=NOW() "
                    "WHERE bot_guid=%s AND player_guid=%s AND service_key=%s AND status='active'",
                    (eff_status, bguid, pguid, skey),
                )
            elif bguid > 0 and pguid > 0:
                cur.execute(
                    "UPDATE soulcore_bot_service_holds "
                    "SET status=%s, active_bot_guid=NULL, released_at=NOW() "
                    "WHERE bot_guid=%s AND player_guid=%s AND status='active'",
                    (eff_status, bguid, pguid),
                )
            elif bguid > 0:
                cur.execute(
                    "UPDATE soulcore_bot_service_holds "
                    "SET status=%s, active_bot_guid=NULL, released_at=NOW() "
                    "WHERE bot_guid=%s AND status='active'",
                    (eff_status, bguid),
                )
            rc = getattr(cur, "rowcount", 0)
            db_released = isinstance(rc, int) and not isinstance(rc, bool) and rc > 0
        except Exception as exc:
            log.warning(
                "Failed releasing service hold (hid=%s, oid=%s, bot=%s, status=%s): %s",
                hid, oid, bguid, eff_status, exc,
            )
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
        return mem_released or db_released

    def _recover_service_holds_on_startup(self) -> int:
        """Reconcile active DB service holds after daemon restart so memory and DB stay consistent.

        - Expired holds are released as 'expired'.
        - Holds whose outbox already delivered are released as 'released' and synced to economy events.
        - Holds whose outbox was skipped/expired or missing (orphan from crash before enqueue) are released.
        - Holds with an active pending outbox and remaining TTL are restored into memory.
        Fail-open on DB errors. Returns number of active holds restored to memory.
        """
        self._expire_stale_service_holds()
        active_holds = getattr(self, "active_service_holds", None)
        if not isinstance(active_holds, dict):
            active_holds = {}
            self.active_service_holds = active_holds
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT h.id, h.bot_guid, h.player_guid, h.service_key, h.outbox_id, "
                "TIMESTAMPDIFF(SECOND, NOW(), h.expires_at), o.status "
                "FROM soulcore_bot_service_holds h "
                "LEFT JOIN llm_world_outbox o ON o.id = h.outbox_id "
                "WHERE h.status='active' AND h.expires_at > NOW()"
            )
            rows = cur.fetchall() or []
        except Exception as exc:
            log.warning("Failed recovering service holds on startup: %s", exc)
            return 0
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

        now = time.monotonic()
        restored = 0
        for row in rows:
            if not isinstance(row, (tuple, list)) or len(row) < 7:
                continue
            hid = int(row[0] or 0)
            bguid = int(row[1] or 0)
            pguid = int(row[2] or 0)
            skey = str(row[3] or "").strip().lower()
            oid = int(row[4] or 0)
            remain_s = int(row[5] or 0)
            ostatus = str(row[6] or "").strip().lower() if row[6] is not None else ""

            if remain_s <= 0:
                self._release_service_hold(hold_id=hid, bot_guid=bguid, player_guid=pguid, service_key=skey, status="expired")
                continue
            if ostatus == "delivered":
                self._release_service_hold(hold_id=hid, outbox_id=oid, bot_guid=bguid, player_guid=pguid, service_key=skey, status="released")
                if oid > 0 and skey in MEMORY_SERVICE_LABELS:
                    self._insert_economy_event(
                        "skill_service", bguid, pguid,
                        source_kind="outbox", source_id=str(oid),
                        service_key=skey,
                        summary=f"帮对方{MEMORY_SERVICE_LABELS[skey]}",
                        confirmed=True,
                    )
                continue
            if ostatus == "pending" and oid > 0:
                eff_remain = max(1, min(remain_s, SERVICE_HOLD_MAX_TTL_SEC))
                active_holds[bguid] = {
                    "hold_id": hid,
                    "player_guid": pguid,
                    "service_key": skey,
                    "expires_at": now + eff_remain,
                    "outbox_id": oid,
                }
                restored += 1
                continue
            rel_status = "expired" if ostatus == "expired" else "failed"
            self._release_service_hold(hold_id=hid, outbox_id=oid, bot_guid=bguid, player_guid=pguid, service_key=skey, status=rel_status)
        return restored

    def _skill_service_candidates(self, cur, race_sql):
        """Fetch real online city bots capable of executing C++ utility skill services."""
        city_list = ",".join(str(z) for z in sorted(CITY_ZONE_IDS))
        try:
            cur.execute(
                f"SELECT /*+ MAX_EXECUTION_TIME(1500) */ c.guid, c.name, c.class, c.level, c.zone, c.race "
                f"FROM characters c "
                f"JOIN acore_auth.account a ON a.id = c.account "
                f"LEFT JOIN group_member gm ON gm.memberGuid = c.guid "
                f"LEFT JOIN soulcore_bot_commitments sbc ON sbc.bot_guid = c.guid "
                f"AND sbc.status IN ('open','reserved','executing') AND sbc.expires_at > NOW() "
                f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                f"AND gm.guid IS NULL AND sbc.id IS NULL "
                f"AND c.class IN (5, 8, 11) AND c.zone IN ({city_list}) "
                f"LIMIT 80"
            )
            _rows = list(cur.fetchall())
            random.shuffle(_rows)
            return _rows[:20]
        except Exception as exc:
            log.warning("Skill service candidate lookup failed: %s", exc)
            return []

    def _insert_commitment(
        self, kind: str, team: int, bot_guid: int, bot_name: str,
        ttl_sec: int, ad_text: str,
        item_entry: int = 0, item_name: str = "", item_count: int = 0,
        unit_price_copper: int = 0, total_price_copper: int = 0,
        quest_id: int = 0, zone_id: int = 0, guild_id: int = 0,
        meta_json: str = "",
    ) -> int:
        cur = self.conn().cursor()
        try:
            cur.execute(
                "INSERT INTO soulcore_bot_commitments "
                "(kind, status, team, bot_guid, bot_name, item_entry, item_name, item_count, "
                " unit_price_copper, total_price_copper, quest_id, zone_id, guild_id, ad_text, meta_json, expires_at) "
                "VALUES (%s, 'open', %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, DATE_ADD(NOW(), INTERVAL %s SECOND))",
                (
                    kind, int(team), int(bot_guid), str(bot_name)[:64],
                    int(item_entry), str(item_name)[:128], int(item_count),
                    int(unit_price_copper), int(total_price_copper),
                    int(quest_id), int(zone_id), int(guild_id),
                    str(ad_text)[:500], str(meta_json)[:500], int(ttl_sec),
                ),
            )
            return int(cur.lastrowid or 0)
        finally:
            cur.close()

    def _has_real_player_in_zone(self, team: int, zone_id: int) -> bool:
        race_sql = ALLIANCE_SQL if team == 0 else HORDE_SQL
        cur = self.conn().cursor()
        try:
            cur.execute(
                f"SELECT 1 FROM characters c JOIN acore_auth.account a ON a.id=c.account "
                f"WHERE c.online=1 AND a.username NOT LIKE 'RNDBOT%%' AND a.username <> 'AHBOT' "
                f"AND {race_sql} AND c.zone=%s LIMIT 1",
                (int(zone_id),),
            )
            return cur.fetchone() is not None
        finally:
            cur.close()

    def _sell_candidates(self, cur, race_sql):
        # LIMIT materializes the seller sample before any inventory joins.
        try:
            cur.execute(
                f"SELECT /*+ MAX_EXECUTION_TIME(1500) */ c.guid, c.name, c.level, c.zone, ii.itemEntry, "
                f"COALESCE(NULLIF(itl.Name,''), it.name), ii.count, it.SellPrice, it.Quality "
                f"FROM (SELECT c.guid, c.name, c.level, c.zone FROM characters c "
                f"JOIN acore_auth.account a ON a.id = c.account "
                f"LEFT JOIN group_member gm ON gm.memberGuid = c.guid "
                f"LEFT JOIN soulcore_bot_commitments sbc ON sbc.bot_guid = c.guid "
                f"AND sbc.status IN ('open','reserved','executing') AND sbc.expires_at > NOW() "
                f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%' AND {race_sql} "
                f"AND gm.guid IS NULL AND sbc.id IS NULL LIMIT 48) c "
                f"STRAIGHT_JOIN character_inventory ci FORCE INDEX (guid) ON ci.guid = c.guid "
                f"STRAIGHT_JOIN item_instance ii ON ii.guid = ci.item "
                f"STRAIGHT_JOIN acore_world.item_template it ON it.entry = ii.itemEntry "
                f"LEFT JOIN acore_world.item_template_locale itl ON itl.ID = it.entry AND itl.locale = 'zhCN' "
                f"WHERE (ci.bag >= 19 OR (ci.bag = 0 AND ci.slot BETWEEN 23 AND 38)) "
                f"AND it.bonding IN (0, 2) AND it.Quality BETWEEN 1 AND 4 "
                f"AND it.class IN (0, 2, 4, 7, 9) AND it.duration = 0 AND it.SellPrice > 0 "
                f"AND (it.Flags & 2) = 0 LIMIT 80"
            )
            _rows = list(cur.fetchall())
            random.shuffle(_rows)
            return _rows[:25]
        except mysql.connector.Error as exc:
            if exc.errno != 3024:  # ER_QUERY_TIMEOUT
                raise
            log.warning("Seller lookup timed out, skipping this ad")
            return []

    def _run_llm_world_ad(self, team: int, ad_kind: str) -> bool:
        """v3 100% Real-State-Grounded World Ad Engine.
        Every single shout is backed by real DB state + an active row in `soulcore_bot_commitments`.
        """
        now = time.monotonic()
        race_sql = ALLIANCE_SQL if team == 0 else HORDE_SQL
        cur = self.conn().cursor()
        try:
            if ad_kind == "trade_sell":
                candidates = self._sell_candidates(cur, race_sql)
                if not candidates:
                    return False
                ah_prices = self._get_ah_median_prices()
                for row in candidates:
                    guid, name, lv, zone, item_entry, item_name, cnt, sell_p, qual = row
                    if not item_name or self.bot_cooldown.get(guid, 0) > now:
                        continue
                    if self.item_ad_cd.get((team, int(item_entry)), 0) > now:
                        continue
                    if re.search(r"[A-Za-z]{4,}", str(item_name)):
                        continue
                    cnt = max(1, int(cnt or 1))
                    min_p, max_p, suggested_p = get_item_dynamic_price_bounds(
                        item_entry, mode="sell", sell_price=sell_p, quality=qual, ah_prices=ah_prices,
                    )
                    unit_p = round_clean_copper(int(suggested_p * random.uniform(0.85, 1.00)))
                    unit_p = max(min_p, min(max_p, unit_p))
                    total_p = unit_p * cnt
                    price_ok, _ = validate_trade_price(unit_p, cnt, total_p, min_unit=min_p, max_unit=max_p)
                    if not price_ok:
                        continue
                    line = (
                        f"出 [{item_name}]x{cnt} {fmt_price(total_p)} 包里多的 需要的密我直接交易"
                        if cnt > 1
                        else f"出 [{item_name}] {fmt_price(total_p)} 包里多的 需要的密我直接交易"
                    )
                    if line in self.recent_lines[team]:
                        continue
                    self._insert_commitment(
                        kind="trade_sell", team=team, bot_guid=guid, bot_name=name, ttl_sec=240,
                        ad_text=line, item_entry=item_entry, item_name=item_name, item_count=cnt,
                        unit_price_copper=unit_p, total_price_copper=total_p, zone_id=zone,
                        meta_json=json.dumps({"min_u": min_p, "max_u": max_p}, ensure_ascii=False),
                    )
                    self.recent_lines[team].append(line)
                    self.recent_world_speakers[team].append((guid, name, zone))
                    self.bot_cooldown[guid] = now + random.uniform(650, 1200)
                    self.item_ad_cd[(team, int(item_entry))] = now + random.uniform(360, 600)
                    self.enqueue("world_say", guid, 0, line, priority=8, delay_s=0)
                    log.info("[WorldAd-Real team=%d SELL] %s(Lv%d): %s", team, name, lv, line)
                    return True
                return False

            if ad_kind == "trade_buy":
                ah_prices = self._get_ah_median_prices()
                cur.execute(
                    f"SELECT c.guid, c.name, c.level, c.zone, c.money, cs.skill, cs.value "
                    f"FROM character_skills cs "
                    f"JOIN characters c ON c.guid = cs.guid "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"LEFT JOIN soulcore_bot_commitments sbc ON sbc.bot_guid = c.guid AND sbc.status IN ('open','reserved','executing') AND sbc.expires_at > NOW() "
                    f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                    f"AND sbc.id IS NULL AND c.money >= 50000 "
                    f"AND cs.skill IN (164,165,171,197,202,333,755,773) AND cs.value >= 50 "
                    f"LIMIT 80"
                )
                _rows = list(cur.fetchall())
                random.shuffle(_rows)
                for row in _rows[:25]:
                    guid, name, lv, zone, money, skill_id, skill_val = row
                    if self.bot_cooldown.get(guid, 0) > now:
                        continue
                    reagents = [r for r in PROF_BUY_REAGENTS.get(int(skill_id), []) if r[0] <= int(skill_val) <= r[1]]
                    if not reagents:
                        reagents = list(PROF_BUY_REAGENTS.get(int(skill_id), []))
                    if not reagents:
                        continue
                    random.shuffle(reagents)
                    disposable = min(500000, max(0, int(money) - int(lv) * 2000))
                    if disposable < 20000:
                        continue
                    picked_r = None
                    for r in reagents:
                        _, _, item_entry, zh_name, fallback_u, hard_cap = r
                        if self.item_ad_cd.get((team, int(item_entry)), 0) > now:
                            continue
                        b_lo, b_hi, unit_p = get_item_dynamic_price_bounds(
                            item_entry, mode="buy", fallback_u=fallback_u, hard_cap=hard_cap,
                            ah_prices=ah_prices, skill_id=int(skill_id),
                        )
                        max_cnt = min(20, disposable // max(1, unit_p))
                        if max_cnt >= 4:
                            want_cnt = random.randint(4, max_cnt)
                            price_ok, _ = validate_trade_price(
                                unit_p, want_cnt, unit_p * want_cnt, min_unit=b_lo, max_unit=b_hi,
                            )
                            if price_ok:
                                picked_r = (item_entry, zh_name, unit_p, want_cnt)
                                break
                    if not picked_r:
                        continue
                    item_entry, zh_name, unit_p, cnt = picked_r
                    total_p = unit_p * cnt
                    prof_spec = PROFESSION_SERVICE_MATRIX.get(int(skill_id))
                    prof_name = prof_spec["name"] if prof_spec else CRAFT_SKILL_NAMES.get(int(skill_id), "专业")
                    line = f"冲{prof_name}收 {cnt}个[{zh_name}] 单价{fmt_price(unit_p)}（共{fmt_price(total_p)}） 有的密我直接收"
                    if line in self.recent_lines[team]:
                        continue
                    self._insert_commitment(
                        kind="trade_buy", team=team, bot_guid=guid, bot_name=name, ttl_sec=300,
                        ad_text=line, item_entry=item_entry, item_name=zh_name, item_count=cnt,
                        unit_price_copper=unit_p, total_price_copper=total_p, zone_id=zone,
                        meta_json=json.dumps({"skill": int(skill_id), "skill_val": int(skill_val)}, ensure_ascii=False),
                    )
                    self.recent_lines[team].append(line)
                    self.recent_world_speakers[team].append((guid, name, zone))
                    self.bot_cooldown[guid] = now + random.uniform(700, 1300)
                    self.item_ad_cd[(team, int(item_entry))] = now + random.uniform(360, 600)
                    self.enqueue("world_say", guid, 0, line, priority=8, delay_s=0)
                    log.info("[WorldAd-Real team=%d BUY] %s(Lv%d %s=%d): %s", team, name, lv, prof_name, skill_val, line)
                    return True
                return False

            if ad_kind == "skill_service":
                candidates = self._skill_service_candidates(cur, race_sql)
                if not candidates:
                    return False
                service_holds = getattr(self, "service_holds", None)
                if service_holds is None:
                    service_holds = {}
                    self.service_holds = service_holds
                service_ad_cd = getattr(self, "service_ad_cd", None)
                if service_ad_cd is None:
                    service_ad_cd = {}
                    self.service_ad_cd = service_ad_cd
                ad_services = [k for k, v in EXECUTABLE_SKILL_SERVICES.items() if v.get("ad_eligible")]
                for row in candidates:
                    guid, name, cls_id, lv, zone, race_id = row
                    if self.bot_cooldown.get(guid, 0) > now:
                        continue
                    bot_team = race_to_team(int(race_id)) if race_id else int(team)
                    if bot_team != int(team):
                        continue
                    eligible = []
                    for skey in ad_services:
                        if service_ad_cd.get((team, skey), 0) > now:
                            continue
                        ok, _ = can_bot_perform_skill_service(skey, int(cls_id), int(lv), bot_team)
                        if ok:
                            eligible.append(skey)
                    if not eligible:
                        continue
                    skey = random.choice(eligible)
                    spec = EXECUTABLE_SKILL_SERVICES[skey]
                    zname = ZONE_NAMES_ZH.get(int(zone), "主城")
                    cls_zh = CLASS_ROLE_HINTS.get(int(cls_id), "职业")
                    line = f"在{zname}站着，{cls_zh}{spec['ad_phrase']}"
                    if line in self.recent_lines[team]:
                        continue
                    service_holds[int(guid)] = (now + 240.0, skey, spec["label"])
                    self.recent_lines[team].append(line)
                    self.recent_world_speakers[team].append((guid, name, zone))
                    self.bot_cooldown[guid] = now + random.uniform(650, 1200)
                    service_ad_cd[(team, skey)] = now + random.uniform(360, 600)
                    self.enqueue("world_say", guid, 0, line, priority=8, delay_s=0)
                    log.info("[WorldAd-Real team=%d SKILL/%s] %s(Lv%d %s): %s", team, skey, name, lv, cls_zh, line)
                    return True
                return False

            if ad_kind == "lfg_real":
                # All roster members occupy slots, including disconnected players.
                cur.execute(
                    f"SELECT g.leaderGuid, c.name, c.level, c.class, c.zone, COUNT(*) AS cnt, g.guid "
                    f"FROM `groups` g "
                    f"JOIN group_member gm ON gm.guid = g.guid "
                    f"JOIN characters mc ON mc.guid = gm.memberGuid "
                    f"JOIN characters c ON c.guid = g.leaderGuid AND c.online = 1 "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"LEFT JOIN soulcore_bot_commitments sbc ON sbc.bot_guid = c.guid AND sbc.status IN ('open','reserved','executing') AND sbc.expires_at > NOW() "
                    f"WHERE a.username LIKE 'RNDBOT%%' AND {race_sql} AND sbc.id IS NULL AND c.level >= 15 "
                    f"AND g.groupType = 0 GROUP BY g.guid, g.leaderGuid, c.name, c.level, c.class, c.zone "
                    f"HAVING cnt BETWEEN 2 AND 4 AND SUM(mc.online = 1) >= 2 "
                    f"LIMIT 50"
                )
                _rows = list(cur.fetchall())
                random.shuffle(_rows)
                for guid, name, lv, cls_id, zone, mem_cnt, party_id in _rows[:10]:
                    if self.bot_cooldown.get(guid, 0) > now:
                        continue
                    matched = [d for d in DUNGEONS if d[1] <= int(lv) <= d[2] and (d[3] == 2 or d[3] == team)]
                    if not matched:
                        continue
                    random.shuffle(matched)
                    dg_picked = None
                    for d in matched:
                        if self.dg_ad_cd.get((team, d[0]), 0) <= now:
                            dg_picked = d
                            break
                    if not dg_picked:
                        continue
                    dg_name, dg_min, dg_max = dg_picked[:3]
                    need_cnt = 5 - int(mem_cnt)
                    role_zh = CLASS_ROLE_HINTS.get(int(cls_id), "DPS")
                    line = random.choice([
                        f"{dg_name} {mem_cnt}={need_cnt} 来的密我",
                        f"{dg_name} 还差{need_cnt}个人，有人一起吗",
                        f"{dg_name}继续组，已经{mem_cnt}个了",
                    ])
                    if line in self.recent_lines[team]:
                        continue
                    cid = self._insert_commitment(
                        kind="lfg_real", team=team, bot_guid=guid, bot_name=name, ttl_sec=180,
                        ad_text=line, zone_id=zone,
                        meta_json=json.dumps({"dg": dg_name, "min_lv": dg_min, "max_lv": dg_max, "cur_cnt": int(mem_cnt), "party_id": int(party_id)}, ensure_ascii=False),
                    )
                    self.recent_lines[team].append(line)
                    self.recent_world_speakers[team].append((guid, name, zone))
                    self.bot_cooldown[guid] = now + random.uniform(600, 1100)
                    self.dg_ad_cd[(team, dg_name)] = now + random.uniform(180, 300)
                    self.lfg_holds[guid] = (now + 180.0, dg_name, dg_min, dg_max)
                    if cid:
                        self.lfg_hold_cids[guid] = cid
                    self.enqueue("world_say", guid, 0, line, priority=7, delay_s=0)
                    log.info("[WorldAd-Real team=%d LFG-GRP] %s(Lv%d %d=%d): %s", team, name, lv, mem_cnt, need_cnt, line)
                    return True

                # Priority B: Real solo bot looking for level-matched dungeon teammates
                cur.execute(
                    f"SELECT c.guid, c.name, c.level, c.class, c.zone "
                    f"FROM characters c "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"LEFT JOIN group_member gm ON gm.memberGuid = c.guid "
                    f"LEFT JOIN soulcore_bot_commitments sbc ON sbc.bot_guid = c.guid AND sbc.status IN ('open','reserved','executing') AND sbc.expires_at > NOW() "
                    f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                    f"AND gm.guid IS NULL AND sbc.id IS NULL AND c.level BETWEEN 15 AND 80 "
                    f"LIMIT 80"
                )
                _rows = list(cur.fetchall())
                random.shuffle(_rows)
                for guid, name, lv, cls_id, zone in _rows[:20]:
                    if self.bot_cooldown.get(guid, 0) > now:
                        continue
                    matched = [d for d in DUNGEONS if d[1] <= int(lv) <= d[2] and (d[3] == 2 or d[3] == team)]
                    if not matched:
                        continue
                    random.shuffle(matched)
                    dg_picked = None
                    for d in matched:
                        if self.dg_ad_cd.get((team, d[0]), 0) <= now:
                            dg_picked = d
                            break
                    if not dg_picked:
                        continue
                    dg_name, dg_min, dg_max = dg_picked[:3]
                    role_zh = CLASS_ROLE_HINTS.get(int(cls_id), "DPS")
                    line = random.choice([
                        f"{dg_name}有人去没？{lv}{role_zh}找队友",
                        f"我{lv}级{role_zh}，想去{dg_name}，一起的密我",
                        f"{dg_name} 来人一起打，我{role_zh}",
                        f"有打{dg_name}的没 {role_zh}一个人",
                    ])
                    if line in self.recent_lines[team]:
                        continue
                    cid = self._insert_commitment(
                        kind="lfg_real", team=team, bot_guid=guid, bot_name=name, ttl_sec=180,
                        ad_text=line, zone_id=zone,
                        meta_json=json.dumps({"dg": dg_name, "min_lv": dg_min, "max_lv": dg_max, "cur_cnt": 1}, ensure_ascii=False),
                    )
                    self.recent_lines[team].append(line)
                    self.recent_world_speakers[team].append((guid, name, zone))
                    self.bot_cooldown[guid] = now + random.uniform(600, 1200)
                    self.dg_ad_cd[(team, dg_name)] = now + random.uniform(180, 300)
                    self.lfg_holds[guid] = (now + 180.0, dg_name, dg_min, dg_max)
                    if cid:
                        self.lfg_hold_cids[guid] = cid
                    self.enqueue("world_say", guid, 0, line, priority=7, delay_s=0)
                    log.info("[WorldAd-Real team=%d LFG-SOLO] %s(Lv%d): %s", team, name, lv, line)
                    return True
                return False

            if ad_kind == "quest_help":
                city_list = ",".join(str(z) for z in sorted(CITY_ZONE_IDS))
                cur.execute(
                    f"SELECT c.guid, c.name, c.level, c.class, c.zone, cq.quest, qtl.Title "
                    f"FROM character_queststatus cq "
                    f"JOIN characters c ON c.guid = cq.guid "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"JOIN acore_world.quest_template_locale qtl ON qtl.ID = cq.quest AND qtl.locale = 'zhCN' "
                    f"LEFT JOIN group_member gm ON gm.memberGuid = c.guid "
                    f"LEFT JOIN soulcore_bot_commitments sbc ON sbc.bot_guid = c.guid AND sbc.status IN ('open','reserved','executing') AND sbc.expires_at > NOW() "
                    f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                    f"AND cq.status = 3 AND gm.guid IS NULL AND sbc.id IS NULL "
                    f"AND c.level BETWEEN 10 AND 79 AND c.map IN (0, 1, 530, 571) "
                    f"AND c.zone NOT IN ({city_list}) AND CHAR_LENGTH(qtl.Title) BETWEEN 2 AND 24 "
                    f"LIMIT 80"
                )
                _rows = list(cur.fetchall())
                random.shuffle(_rows)
                for guid, name, lv, cls_id, zone, qid, qtitle in _rows[:20]:
                    if self.bot_cooldown.get(guid, 0) > now:
                        continue
                    if self.quest_ad_cd.get((team, int(qid)), 0) > now:
                        continue
                    zname = ZONE_NAMES_ZH.get(int(zone), "野外")
                    line = f"在{zname}做【{qtitle}】 有顺路一起清的吗 密我组"
                    if line in self.recent_lines[team]:
                        continue
                    cid = self._insert_commitment(
                        kind="quest_help", team=team, bot_guid=guid, bot_name=name, ttl_sec=240,
                        ad_text=line, quest_id=qid, zone_id=zone,
                        meta_json=json.dumps({"qtitle": qtitle, "min_lv": max(1, int(lv) - 10), "max_lv": min(80, int(lv) + 10)}, ensure_ascii=False),
                    )
                    self.recent_lines[team].append(line)
                    self.recent_world_speakers[team].append((guid, name, zone))
                    self.bot_cooldown[guid] = now + random.uniform(700, 1200)
                    self.quest_ad_cd[(team, int(qid))] = now + random.uniform(360, 600)
                    self.lfg_holds[guid] = (now + 240.0, qtitle, max(1, int(lv) - 10), min(80, int(lv) + 10))
                    if cid:
                        self.lfg_hold_cids[guid] = cid
                    chan = "general_say" if self._has_real_player_in_zone(team, int(zone)) else "world_say"
                    self.enqueue(chan, guid, 0, line, priority=7, delay_s=0)
                    log.info("[WorldAd-Real team=%d QUEST/%s] %s(Lv%d %s): %s", team, chan, name, lv, zname, line)
                    return True
                return False

            if ad_kind == "guild_recruit":
                cur.execute(
                    f"SELECT c.guid, c.name, g.guildid, g.name, COALESCE(gp.level, 1) AS glv "
                    f"FROM characters c "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"JOIN guild_member gm ON gm.guid = c.guid "
                    f"JOIN guild_rank gr ON gr.guildid = gm.guildid AND gr.rid = gm.rank "
                    f"JOIN guild g ON g.guildid = gm.guildid "
                    f"LEFT JOIN guild_progress gp ON gp.guildid = g.guildid "
                    f"LEFT JOIN soulcore_bot_commitments sbc ON sbc.bot_guid = c.guid AND sbc.status IN ('open','reserved','executing') AND sbc.expires_at > NOW() "
                    f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                    f"AND sbc.id IS NULL AND (gr.rights & 16) <> 0 "
                    f"LIMIT 80"
                )
                _rows = list(cur.fetchall())
                random.shuffle(_rows)
                for guid, name, gid, gname, glv in _rows[:20]:
                    if self.bot_cooldown.get(guid, 0) > now or re.search(r"[A-Za-z]{4,}", str(gname)):
                        continue
                    if self.guild_ad_cd.get((team, int(gid)), 0) > now:
                        continue
                    line = f"<{gname}> {glv}级公会招各职业活人 平时一起刷本吹水 来的密我拉"
                    if line in self.recent_lines[team]:
                        continue
                    self._insert_commitment(
                        kind="guild_recruit", team=team, bot_guid=guid, bot_name=name, ttl_sec=240,
                        ad_text=line, guild_id=gid,
                        meta_json=json.dumps({"guild_name": gname, "guild_level": int(glv)}, ensure_ascii=False),
                    )
                    self.recent_lines[team].append(line)
                    self.recent_world_speakers[team].append((guid, name, 0))
                    self.bot_cooldown[guid] = now + random.uniform(1200, 2100)
                    self.guild_ad_cd[(team, int(gid))] = now + random.uniform(420, 720)
                    self.guild_holds[guid] = (now + 240.0, gname)
                    self.enqueue("world_say", guid, 0, line, priority=8, delay_s=0)
                    log.info("[WorldAd-Real team=%d GUILD] %s(<%s> Lv%d): %s", team, name, gname, glv, line)
                    return True
                return False
        finally:
            cur.close()
        return False

    def _start_banter(self, team: int, mode: str) -> bool:
        if self.pending_banter is not None:
            return False
        cast = self._pick_banter_cast(team, count=2)
        if len(cast) < 2:
            return False
        topic = self._build_qa_or_banter_prompt(team, mode)
        cast_desc = [
            f"{idx}号「{b['name']}」({b['level']}级{b['class_zh']} 在{b['zone_zh']}，{speech_habit(b['guid'])})"
            for idx, b in enumerate(cast, 1)
        ]
        banter_guids = [b["guid"] for b in cast]
        banter_names = {b["guid"]: b["name"] for b in cast}
        life_notes = self._recall_cast_life_notes(banter_guids, banter_names)
        recent_sample = " / ".join(list(self.recent_lines[team])[-5:])
        style = "第一人随口一问，第二人只答一个具体细节，避免同义反复" if mode == "qa" else "第一人随口吐槽，另一人拿其中一个词开玩笑或追问"
        sys_prompt = (
            f"魔兽3.3.5国服世界频道。{style}，每人2到20字，一人可以只回几个字。别讲攻略、别起假队、别编造经历或价格。"
            '只输出JSON数组 [{"speaker":1,"text":"..."},{"speaker":2,"text":"..."}]'
        )
        user_prompt = (
            f"{'联盟' if team == 0 else '部落'}：\n" + "\n".join(cast_desc) + "\n"
            + (f"近期生活动态：{'；'.join(life_notes)}\n" if life_notes else "")
            + f"方向：{topic}\n"
            + (f"勿重复：{recent_sample}\n" if recent_sample else "")
            + "直接输出JSON："
        )
        # Keep database work on the main thread. Only one ambient HTTP call can be outstanding.
        future = self.banter_pool.submit(
            CHAT_BUDGET.background, self.llm_cfg, sys_prompt, user_prompt,
            max_tokens=4096, timeout=32, temperature=0.88, short=True,
        )
        self.pending_banter = (future, team, mode, cast, time.monotonic())
        return True

    def _finish_banter(self):
        if self.pending_banter is None:
            return
        future, team, mode, cast, started = self.pending_banter
        if not future.done():
            return
        self.pending_banter = None
        try:
            raw = future.result()
        except Exception as exc:
            log.warning("World LLM %s failed (team=%d): %s", mode, team, exc)
            return
        if not raw or time.monotonic() - started > 40:
            return
        turns = parse_banter_json(raw, max_speakers=2)
        if not turns:
            return
        now = time.monotonic()
        accepted = []
        for sp_idx, text in turns:
            text = clean_player_line(text)
            if not text or len(text) > 36 or repeats_chat(text, self.recent_lines[team]):
                continue
            if accepted and (sp_idx == 1 or repeats_chat(text, [accepted[0][1]])):
                continue
            bot = cast[sp_idx - 1]
            if self.bot_cooldown.get(bot["guid"], 0) > now:
                return
            accepted.append((bot, text))
            if len(accepted) >= 2:
                break
        if not accepted or turns[0][0] != 1 or accepted[0][0] != cast[0]:
            return
        if mode == "qa" and len(accepted) == 2 and random.random() < 0.35:
            accepted = accepted[:1]

        delay = 0
        summary = []
        for idx, (bot, line) in enumerate(accepted):
            if idx > 0:
                delay += random.randint(6, 15)
            self.recent_lines[team].append(line)
            self.recent_world_speakers[team].append((bot["guid"], bot["name"], bot["zone"]))
            self.bot_cooldown[bot["guid"]] = now + random.uniform(900, 1800)
            self.enqueue("world_say", bot["guid"], 0, line, priority=7, delay_s=delay)
            summary.append(f"{bot['name']}@{delay}s:{line}")
        self.next_banter[team] = now + random.uniform(60.0, 110.0)
        log.info("[World-%s team=%d] generated_ms=%d %s", mode.upper(), team,
                 (now - started) * 1000, " -> ".join(summary))

    def _pick_world_ambient(self, team):
        """v3/V1.4 Real-State-Grounded World Channel mix:
        22% lfg_real | 18% trade_sell | 14% trade_buy | 10% skill_service | 13% quest_help | 8% guild_recruit | 10% qa | 5% banter
        """
        now = time.monotonic()
        self._clean_holds()

        roll = random.random()
        ad_kinds = ["lfg_real", "trade_sell", "trade_buy", "skill_service", "quest_help", "guild_recruit"]
        for index, threshold in enumerate((0.22, 0.40, 0.54, 0.64, 0.77, 0.85)):
            if roll < threshold:
                ad_kinds.insert(0, ad_kinds.pop(index))
                break
        else:
            mode = "qa" if roll < 0.95 else "banter"
            if now >= self.next_banter[team]:
                self._start_banter(team, mode)

        for fallback_kind in ad_kinds:
            if self.stop_event.is_set():
                return
            if self._run_llm_world_ad(team, fallback_kind):
                return

    def _party_snapshot(self, bguid, pguid, quest_id=0):
        cur = self.conn().cursor()
        try:
            cur.execute(
                "SELECT COALESCE(b.guid,0), COALESCE(g.leaderGuid=c.guid,0), COALESCE(g.groupType,0), "
                "IF(b.guid IS NULL,1,(SELECT COUNT(*) FROM group_member m WHERE m.guid=b.guid)), "
                "COALESCE(p.guid,0), (%s=0 OR q.status=3), c.online "
                "FROM characters c LEFT JOIN group_member b ON b.memberGuid=c.guid "
                "LEFT JOIN `groups` g ON g.guid=b.guid "
                "LEFT JOIN group_member p ON p.memberGuid=%s "
                "LEFT JOIN character_queststatus q ON q.guid=c.guid AND q.quest=%s "
                "WHERE c.guid=%s", (quest_id, pguid, quest_id, bguid),
            )
            return cur.fetchone() or (0, 0, 0, 0, 0, 0, 0)
        finally:
            cur.close()

    def _check_recruitment(self, bguid, pguid, cid=None, quest_id=0, expected_group=0):
        snapshot = self._party_snapshot(bguid, pguid, quest_id)
        reply, close = recruitment_blocker(snapshot, expected_group)
        if not reply:
            return snapshot[3]
        if close:
            if cid:
                cur = self.conn().cursor()
                try:
                    cur.execute("UPDATE soulcore_bot_commitments SET status='cancelled' "
                                "WHERE id=%s AND status='open'", (cid,))
                    if not cur.rowcount:
                        return None
                finally:
                    cur.close()
            self.lfg_holds.pop(bguid, None)
            self.lfg_hold_cids.pop(bguid, None)
        if snapshot[-1]:
            self.enqueue("whisper", bguid, pguid, reply, priority=1, delay_s=1)
        return None

    def _try_handle_commitment_whisper(self, bguid, bname, blv, pguid, pname, plv, team, msg, is_question, lfg_intent=None) -> bool:
        """Handle real commitment follow-through when a player whispers a bot with an active open commitment."""
        if lfg_intent is None:
            lfg_intent = classify_lfg_whisper(msg)
        cur = self.conn().cursor()
        try:
            cur.execute(
                "SELECT id, kind, status, target_player_guid, item_entry, item_name, item_count, "
                "unit_price_copper, total_price_copper, quest_id, zone_id, guild_id, meta_json "
                "FROM soulcore_bot_commitments "
                "WHERE bot_guid=%s AND team=%s AND status IN ('open','executing') AND expires_at > NOW() "
                "ORDER BY id DESC LIMIT 1",
                (int(bguid), int(team)),
            )
            row = cur.fetchone()
            if not row:
                # A recruitment can expire between the player's whisper and this query.
                # Keep that state visible for a short window so an explicit "组我" reply
                # does not fall through to the unrelated random-group path.
                if lfg_intent in ("apply", "inquiry"):
                    cur.execute(
                        "SELECT id, kind, status, target_player_guid, item_entry, item_name, item_count, "
                        "unit_price_copper, total_price_copper, quest_id, zone_id, guild_id, meta_json "
                        "FROM soulcore_bot_commitments "
                        "WHERE bot_guid=%s AND team=%s AND kind IN ('lfg_real','quest_help') "
                        "AND status='expired' AND expires_at > NOW() - INTERVAL 120 SECOND "
                        "ORDER BY id DESC LIMIT 1",
                        (int(bguid), int(team)),
                    )
                    expired_row = cur.fetchone()
                    if expired_row:
                        self.lfg_holds.pop(bguid, None)
                        self.lfg_hold_cids.pop(bguid, None)
                        self.enqueue(
                            "whisper", bguid, pguid,
                            "刚才那条招募过期了，等我重新喊一声",
                            priority=1, delay_s=random.randint(1, 3),
                        )
                        log.info("[Commit-LFG Expired] %s <- %s", bname, pname)
                        return True
                if bguid in self.lfg_hold_cids:
                    # Backed DB commitment already finished/expired externally; clear stale memory hold
                    self.lfg_holds.pop(bguid, None)
                    self.lfg_hold_cids.pop(bguid, None)
                return False
            (cid, kind, cstatus, target_pguid, item_entry, item_name, item_count,
             unit_p, total_p, qid, zid, gid, meta_raw) = row
            if cstatus == "executing":
                if kind in ("lfg_real", "quest_help"):
                    self.lfg_holds.pop(bguid, None)
                    self.lfg_hold_cids.pop(bguid, None)
                    if int(target_pguid or 0) == int(pguid):
                        return True
                    if lfg_intent in ("apply", "inquiry"):
                        self.enqueue(
                            "whisper", bguid, pguid,
                            "前面有人在申请，等下看队伍还有没有空位",
                            priority=1, delay_s=random.randint(1, 3),
                        )
                        log.info("[Commit-%s Busy] #%d %s <- %s", kind.upper(), cid, bname, pname)
                        return True
                    return False
                # Already handed off to 04_BotLivingCommitments.lua; suppress rapid duplicate whispers from leaking to LLM
                if int(target_pguid or 0) == int(pguid):
                    return True
                if kind in ("trade_sell", "trade_buy"):
                    stripped_busy = msg.strip()
                    if (
                        stripped_busy in BUY_CONFIRM_WORDS + SELL_CONFIRM_WORDS
                        or is_question
                        or any(k in msg for k in ("多少", "啥价", "还在", "收几", "单价", "还收"))
                    ):
                        self._enqueue_whisper_idempotent(
                            bguid, pguid, "前面有人正在交易，稍等一下",
                            priority=1, delay_s=random.randint(1, 3),
                        )
                        log.info("[Commit-%s Busy] #%d %s <- %s", kind.upper(), cid, bname, pname)
                        return True
                return False
            meta = {}
            if meta_raw:
                try:
                    meta = json.loads(meta_raw)
                except Exception:
                    meta = {}

            stripped = msg.strip()
            is_trade_neg = any(w in msg for w in TRADE_NEGATION_WORDS)

            if kind == "trade_sell":
                if is_trade_neg and not is_question:
                    self._enqueue_whisper_idempotent(bguid, pguid, "没事，回头有需要再密我哈", priority=1, delay_s=random.randint(1, 3))
                    log.info("[Commit-SELL Decline] #%d %s <- %s", cid, bname, pname)
                    return True
                confirm = (not is_question) and (not is_trade_neg) and stripped in BUY_CONFIRM_WORDS
                if confirm:
                    now = time.monotonic()
                    trade_req_cd = getattr(self, "trade_req_cd", None)
                    if not isinstance(trade_req_cd, dict):
                        trade_req_cd = {}
                        self.trade_req_cd = trade_req_cd
                    req_key = ("trade_sell", int(cid), int(pguid))
                    if trade_req_cd.get(req_key, 0.0) > now:
                        log.info("[Commit-SELL DupReq] #%d %s <- %s", cid, bname, pname)
                        return True
                    trade_req_cd[req_key] = now + 8.0

                    if (
                        self._has_pending_outbox("social", bguid, pguid)
                        or self._has_pending_outbox("gift_gold", bguid, pguid)
                        or self._has_active_executing_trade(pguid, bguid, exclude_cid=cid)
                    ):
                        self._enqueue_whisper_idempotent(
                            bguid, pguid, "前面还有操作正在处理，稍等两秒再密我",
                            priority=1, delay_s=random.randint(1, 2),
                        )
                        log.info("[Commit-SELL PendingGuard] #%d %s <- %s", cid, bname, pname)
                        return True

                    min_u = ECONOMY_MIN_UNIT_COPPER
                    max_u = ECONOMY_MAX_UNIT_COPPER
                    if isinstance(meta.get("min_u"), (int, float)) and not isinstance(meta.get("min_u"), bool):
                        min_u = max(ECONOMY_MIN_UNIT_COPPER, int(meta["min_u"]))
                    if isinstance(meta.get("max_u"), (int, float)) and not isinstance(meta.get("max_u"), bool):
                        max_u = min(ECONOMY_MAX_UNIT_COPPER, max(min_u, int(meta["max_u"])))
                    price_ok, price_reason = (
                        validate_trade_price(unit_p, item_count, total_p, min_unit=min_u, max_unit=max_u)
                        if int(item_entry or 0) > 0
                        else (False, "invalid_item")
                    )
                    if not price_ok:
                        cur.execute(
                            "UPDATE soulcore_bot_commitments SET status='cancelled' WHERE id=%s AND status='open'",
                            (int(cid),),
                        )
                        self._enqueue_whisper_idempotent(
                            bguid, pguid, "这单价格数据有点异常，我先取消了，稍等再重新挂",
                            priority=1, delay_s=random.randint(1, 2),
                        )
                        log.warning("[Commit-SELL PriceReject] #%d %s <- %s (%s)", cid, bname, pname, price_reason)
                        return True

                    quota_ok, quota_msg = self._check_trade_daily_quota("trade_sell", pguid, unit_p, total_p)
                    if not quota_ok:
                        self._enqueue_whisper_idempotent(
                            bguid, pguid, quota_msg, priority=1, delay_s=random.randint(1, 2),
                        )
                        log.info("[Commit-SELL QuotaReject] #%d %s <- %s", cid, bname, pname)
                        return True

                    inv_ok, actual_cnt = self._verify_bot_sell_inventory(bguid, item_entry, item_count)
                    if not inv_ok:
                        cur.execute(
                            "UPDATE soulcore_bot_commitments SET status='cancelled' WHERE id=%s AND status='open'",
                            (int(cid),),
                        )
                        self._enqueue_whisper_idempotent(
                            bguid, pguid,
                            f"哎呀不好意思，刚看包里[{item_name}]已经不够{item_count}个了，下次有货再喊你",
                            priority=1, delay_s=random.randint(1, 2),
                        )
                        log.info("[Commit-SELL NoStock] #%d %s <- %s (have=%s need=%s)", cid, bname, pname, actual_cnt, item_count)
                        return True

                    cur.execute(
                        "UPDATE soulcore_bot_commitments "
                        "SET status='executing', target_player_guid=%s, target_player_name=%s "
                        "WHERE id=%s AND status='open' AND expires_at > NOW()",
                        (int(pguid), str(pname)[:64], int(cid)),
                    )
                    if cur.rowcount > 0:
                        # Do NOT enqueue a delayed optimistic whisper here: 04_BotLivingCommitments.lua polls
                        # every 2s and sends the single authoritative bag/gold/result whisper directly,
                        # preventing out-of-order or contradictory double replies.
                        log.info("[Commit-SELL Exec] #%d %s -> %s (%sx%d %s)", cid, bname, pname, item_name, item_count, fmt_price(total_p))
                        return True
                    self._enqueue_whisper_idempotent(
                        bguid, pguid, "慢了一步，这单刚结束了", priority=1, delay_s=random.randint(1, 2),
                    )
                    log.info("[Commit-SELL AlreadyTaken] #%d %s <- %s", cid, bname, pname)
                    return True
                elif is_question or any(k in msg for k in ("多少", "啥价", "还在", "几", "怎么", "咋")):
                    reply = f"[{item_name}]x{item_count} 一共{fmt_price(total_p)}，要的话直接密我「买」就行"
                    self._enqueue_whisper_idempotent(bguid, pguid, reply, priority=1, delay_s=random.randint(2, 4))
                    log.info("[Commit-SELL Info] #%d %s -> %s", cid, bname, pname)
                    return True
                return False

            if kind == "trade_buy":
                if is_trade_neg and not is_question:
                    self._enqueue_whisper_idempotent(bguid, pguid, "没事，凑够了有货再密我「卖」就行", priority=1, delay_s=random.randint(1, 3))
                    log.info("[Commit-BUY Decline] #%d %s <- %s", cid, bname, pname)
                    return True
                confirm = (not is_question) and (not is_trade_neg) and stripped in SELL_CONFIRM_WORDS
                if confirm:
                    now = time.monotonic()
                    trade_req_cd = getattr(self, "trade_req_cd", None)
                    if not isinstance(trade_req_cd, dict):
                        trade_req_cd = {}
                        self.trade_req_cd = trade_req_cd
                    req_key = ("trade_buy", int(cid), int(pguid))
                    if trade_req_cd.get(req_key, 0.0) > now:
                        log.info("[Commit-BUY DupReq] #%d %s <- %s", cid, bname, pname)
                        return True
                    trade_req_cd[req_key] = now + 8.0

                    if (
                        self._has_pending_outbox("social", bguid, pguid)
                        or self._has_pending_outbox("gift_gold", bguid, pguid)
                        or self._has_active_executing_trade(pguid, bguid, exclude_cid=cid)
                    ):
                        self._enqueue_whisper_idempotent(
                            bguid, pguid, "前面还有操作正在处理，稍等两秒再密我",
                            priority=1, delay_s=random.randint(1, 2),
                        )
                        log.info("[Commit-BUY PendingGuard] #%d %s <- %s", cid, bname, pname)
                        return True

                    r_bounds = get_profession_reagent_bounds(item_entry, skill_id=int(meta.get("skill") or 0))
                    min_u = r_bounds[0] if r_bounds else ECONOMY_MIN_UNIT_COPPER
                    max_u = r_bounds[1] if r_bounds else ECONOMY_MAX_UNIT_COPPER
                    price_ok, price_reason = (
                        validate_trade_price(unit_p, item_count, total_p, min_unit=min_u, max_unit=max_u)
                        if int(item_entry or 0) > 0
                        else (False, "invalid_item")
                    )
                    if not price_ok:
                        cur.execute(
                            "UPDATE soulcore_bot_commitments SET status='cancelled' WHERE id=%s AND status='open'",
                            (int(cid),),
                        )
                        self._enqueue_whisper_idempotent(
                            bguid, pguid, "这单收购价有点异常，我先取消了",
                            priority=1, delay_s=random.randint(1, 2),
                        )
                        log.warning("[Commit-BUY PriceReject] #%d %s <- %s (%s)", cid, bname, pname, price_reason)
                        return True

                    quota_ok, quota_msg = self._check_trade_daily_quota("trade_buy", pguid, unit_p, total_p)
                    if not quota_ok:
                        self._enqueue_whisper_idempotent(
                            bguid, pguid, quota_msg, priority=1, delay_s=random.randint(1, 2),
                        )
                        log.info("[Commit-BUY QuotaReject] #%d %s <- %s", cid, bname, pname)
                        return True

                    inv_ok, actual_cnt = self._verify_player_sell_inventory(pguid, item_entry, 1)
                    if not inv_ok:
                        self._enqueue_whisper_idempotent(
                            bguid, pguid,
                            f"我看你包里好像没有[{item_name}]呀，拿出来再密我「卖」就行",
                            priority=1, delay_s=random.randint(1, 2),
                        )
                        log.info("[Commit-BUY PlayerNoStock] #%d %s <- %s (have=%s)", cid, bname, pname, actual_cnt)
                        return True

                    cur.execute(
                        "UPDATE soulcore_bot_commitments "
                        "SET status='executing', target_player_guid=%s, target_player_name=%s "
                        "WHERE id=%s AND status='open' AND expires_at > NOW()",
                        (int(pguid), str(pname)[:64], int(cid)),
                    )
                    if cur.rowcount > 0:
                        # Do NOT enqueue a delayed optimistic whisper here: 04_BotLivingCommitments.lua polls
                        # every 2s and sends the single authoritative bag/gold/result whisper directly,
                        # preventing out-of-order or contradictory double replies.
                        log.info("[Commit-BUY Exec] #%d %s <- %s (%sx%d @%s)", cid, bname, pname, item_name, item_count, fmt_price(unit_p))
                        return True
                    self._enqueue_whisper_idempotent(
                        bguid, pguid, "慢了一步，这单刚结束了", priority=1, delay_s=random.randint(1, 2),
                    )
                    log.info("[Commit-BUY AlreadyTaken] #%d %s <- %s", cid, bname, pname)
                    return True
                elif is_question or any(k in msg for k in ("多少", "收几", "单价", "啥价", "还收", "怎么", "咋")):
                    reply = f"我还要收{item_count}个[{item_name}]，单价{fmt_price(unit_p)}，包里有货直接密我「卖」就行"
                    self._enqueue_whisper_idempotent(bguid, pguid, reply, priority=1, delay_s=random.randint(2, 4))
                    log.info("[Commit-BUY Info] #%d %s -> %s", cid, bname, pname)
                    return True
                return False

            if kind in ("lfg_real", "quest_help"):
                if lfg_intent == "decline":
                    self.enqueue("whisper", bguid, pguid, "没事，回头有空再一起", priority=1, delay_s=random.randint(1, 3))
                    log.info("[Commit-%s Decline] #%d %s <- %s", kind.upper(), cid, bname, pname)
                    return True
                if lfg_intent not in ("inquiry", "apply"):
                    return False
                if kind == "quest_help" and not qid:
                    return True
                members = self._check_recruitment(
                    bguid, pguid, cid, qid if kind == "quest_help" else 0, meta.get("party_id", 0),
                )
                if members is None:
                    return True
                if lfg_intent == "inquiry":
                    label = meta.get("dg", "副本") if kind == "lfg_real" else meta.get("qtitle", "任务")
                    reply = format_lfg_inquiry_reply(label, msg, meta.get("min_lv"), members)
                    self.enqueue("whisper", bguid, pguid, reply, priority=1, delay_s=random.randint(2, 4))
                    log.info("[Commit-%s Inquiry] #%d %s -> %s", kind.upper(), cid, bname, pname)
                    return True
                if kind == "lfg_real":
                    dg_name = meta.get("dg", "副本")
                    min_lv = int(meta.get("min_lv", max(1, blv - 10)))
                    if plv < min_lv - 3:
                        reply = f"你才{plv}级呢，{dg_name}得{min_lv}级以上，先练练级吧"
                        self.enqueue("whisper", bguid, pguid, reply, priority=1, delay_s=random.randint(2, 4))
                        log.info("[Commit-LFG_REAL LevelReject] #%d %s -> %s (plv=%d < min=%d)", cid, bname, pname, plv, min_lv)
                        return True
                    reply = f"拉你了，准备进{dg_name}"
                else:
                    qtitle = meta.get("qtitle", "任务")
                    if abs(blv - plv) > 12:
                        reply = f"咱俩等级差有点多（我{blv}你{plv}），一起做没啥经验啊"
                        self.enqueue("whisper", bguid, pguid, reply, priority=1, delay_s=random.randint(2, 4))
                        log.info("[Commit-QUEST_HELP LevelReject] #%d %s -> %s (blv=%d plv=%d)", cid, bname, pname, blv, plv)
                        return True
                    reply = f"拉你了，咱俩一起把【{qtitle}】清了"
                conn = self.conn()
                conn.start_transaction()
                try:
                    cur.execute(
                        "UPDATE soulcore_bot_commitments "
                        "SET status='executing', target_player_guid=%s, target_player_name=%s "
                        "WHERE id=%s AND status='open' AND expires_at > NOW()",
                        (int(pguid), str(pname)[:64], int(cid)),
                    )
                    claimed = cur.rowcount == 1
                    if claimed:
                        self.enqueue("group_invite", bguid, pguid, reply, priority=1, delay_s=random.randint(1, 3))
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                self.lfg_holds.pop(bguid, None)
                self.lfg_hold_cids.pop(bguid, None)
                if claimed:
                    self.recent_group_invites[(int(bguid), int(pguid))] = time.monotonic() + 60.0
                    log.info("[Commit-%s Exec] #%d %s -> %s", kind.upper(), cid, bname, pname)
                    return True
                log.info("[Commit-%s AlreadyTaken] #%d %s <- %s", kind.upper(), cid, bname, pname)
                return True

            if kind == "guild_recruit":
                confirm = not is_question and stripped in ("1", "加我", "拉我", "入会", "加公会", "进会", "加工会")
                if not confirm:
                    return False
                gname = meta.get("guild_name", "公会")
                cur.execute(
                    "UPDATE soulcore_bot_commitments "
                    "SET status='fulfilled', target_player_guid=%s, target_player_name=%s "
                    "WHERE id=%s AND status='open'",
                    (int(pguid), str(pname)[:64], int(cid)),
                )
                if cur.rowcount > 0:
                    reply = f"拉你进 <{gname}> 了，点接受就行"
                    self.enqueue("guild_invite", bguid, pguid, reply, priority=1, delay_s=random.randint(1, 3))
                    log.info("[Commit-GUILD Exec] #%d %s -> %s (<%s>)", cid, bname, pname, gname)
                    return True
                return False
            return False
        except Exception as exc:
            log.warning("Commitment whisper check failed: %s", exc)
            # Suppress the fallback invite if the durable claim failed.
            return lfg_intent in ("apply", "inquiry")
        finally:
            cur.close()

    def _request_gift(self, bguid, pguid, busy, level):
        # Only the opt-in deployment with the native trade handler may schedule gifts.
        if os.getenv("SOULCORE_GOLD_GIFTS") != "1" or busy or level < 60:
            self.enqueue("whisper", bguid, pguid, "这会儿不方便", priority=2, delay_s=2)
            return
        if self._has_pending_outbox("gift_gold", bguid, pguid):
            return
        profile = self._get_bot_rich_profile(bguid)
        bond = self._get_player_bot_bond(bguid, pguid)
        chance = {"guild_elder": 65, "goblin_trader": 8, "raider": 15}.get(profile["archetype"], 30)
        if bond["befriended"] or bond["affinity"] >= 15:
            chance += 20
        # A fixed pair rolls once each day, even if the daemon restarts.
        day = datetime.date.today().toordinal()
        if random.Random(f"{day}:{bguid}:{pguid}").randrange(100) >= chance:
            self.enqueue("whisper", bguid, pguid, "我也得攒钱啊", priority=2, delay_s=2)
            return
        conn = self.conn()
        cur = conn.cursor()
        try:
            conn.start_transaction()
            cur.execute(
                "INSERT INTO soulcore_gift_attempts (gift_day, bot_guid, account_id) "
                "SELECT CURDATE(), %s, account FROM characters WHERE guid=%s",
                (bguid, pguid),
            )
            if cur.rowcount != 1:
                conn.rollback()
                return
            self.enqueue("gift_gold", bguid, pguid, priority=1, delay_s=2)
            conn.commit()
        except mysql.connector.IntegrityError as exc:
            conn.rollback()
            if exc.errno != 1062:
                raise
            self.enqueue("whisper", bguid, pguid, "今天就到这儿吧", priority=2, delay_s=2)
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()

    @staticmethod
    def _urgent_intent(msg):
        text = msg.strip()
        compact = re.sub(r"[\s，。？！!?,~～]", "", text)
        if re.fullmatch(r"(?:先)?(?:停手|取消|不用了|算了不用了|刚才的取消吧|别搓了)(?:谢谢)?", compact):
            return "cancel"
        if re.fullmatch(r"(?:快|救命)?(?:奶我一口|奶我|加口血|给我加血|救命)(?:呀|啊|快|顶不住了)?", compact):
            return "heal"
        if re.fullmatch(r"(?:给我|帮我|麻烦)?(?:复活我|拉我起来|复活一下)(?:吧|啊)?", compact):
            return "resurrect"
        return None

    def _direct_llm(self, *args, **kwargs):
        if getattr(self, 'direct_lane', None) is None:
            return CHAT_BUDGET.player(*args, **kwargs)
        # Only HTTP runs off-thread. DB access and state stay on this bot's lane.
        future = self.http_pool.submit(CHAT_BUDGET.player, *args, **kwargs)
        while not wait([future], timeout=0.5).done:
            if not self.stop_event.is_set():
                self.poll_inbox(urgent_only=True)
        return future.result()

    def _understand(self, msg, bguid, pguid, team):
        urgent = self._urgent_intent(msg)
        if urgent:
            return urgent
        text = msg.strip()
        compact = re.sub(r"[\s，。？！!?,~～]", "", text)
        service = re.fullmatch(
            r"(?:法爷|法师|牧师|小德)?(?:麻烦|请|能不能|能|可以)?(?:帮我|给我|给|帮忙|分我|来|求)"
            r"(?:搓|拍|加|开|分)?(?:点|些|个|一组|一叠|一点|一下)?"
            r"(水|喝的|面包|吃的|智力|耐力|韧|爪子|野性印记|奥格门|暴风城门)(?:吗|么|呗|吧|谢谢)?", compact)
        if service:
            return {"水": "water", "喝的": "water", "面包": "food", "吃的": "food",
                    "智力": "intellect", "耐力": "stamina", "韧": "stamina", "爪子": "mark",
                    "野性印记": "mark", "奥格门": "portal_org", "暴风城门": "portal_sw"}[service[1]]
        if requests_one_gold(text) and bot_intent.safe_gold_text(text):
            return "gold"
        group = classify_lfg_whisper(text)
        if (group == "decline" and "不用谢" not in compact) or re.fullmatch(r"你们先打.{0,8}(?:赶不上了|不来了|来不了)", compact):
            return "decline"
        if re.fullmatch(r"(?:请|麻烦|能|可以)?(?:组我|邀请我|拉我|求组)(?:一下|一个|进组)?(?:吗|么|吧)?", compact):
            return "apply"
        if re.fullmatch(r"1|\++1?|＋+|去|进组|进|来|我去|我来|我也去", compact):
            return "apply"
        if group == "inquiry" and re.fullmatch(r"(?:你们|队里|你们队里)?(?:奶|T|输出|治疗)?(?:还缺人|还缺|还有坑|还有空位|还有位置|有位置|满了|缺T|几级能去|什么本)[吗么]?", compact):
            return group
        if compact in BUY_CONFIRM_WORDS + SELL_CONFIRM_WORDS or re.fullmatch(r"\d+级?", compact):
            return "other"
        if group == "apply" and re.fullmatch(rf"(?:我是|我)?{_LFG_ROLE}(?:能去|可以去|能来|要|能进|可以|行)?[吗么不]?", compact.lower()):
            return group
        if not self.llm_cfg:
            return group
        # A restart may have emptied the short-lived recruitment cache.
        recruiting = bguid in self.lfg_holds
        if not recruiting:
            cur = self.conn().cursor()
            try:
                cur.execute("SELECT 1 FROM soulcore_bot_commitments WHERE bot_guid=%s AND team=%s "
                            "AND kind IN ('lfg_real','quest_help') AND status='open' AND expires_at>NOW() LIMIT 1",
                            (bguid, team))
                recruiting = bool(cur.fetchone())
            finally:
                cur.close()
        key = (pguid, bguid)
        history = self.intent_history.get(key, (0, []))[1]
        def ask(system, user):
            try:
                raw = self._direct_llm(self.llm_cfg, system, user, max_tokens=1024, timeout=12, temperature=0.0, short=True)
            except Exception as exc:
                log.warning("BotLife intent unavailable: %s", type(exc).__name__)
                raw = ""
            self.intent_unavailable = not raw
            return raw
        start = time.monotonic()
        result = bot_intent.infer(text, history, recruiting, ask)
        log.info("[BotLife] intent=%s elapsed_ms=%d", result, (time.monotonic()-start)*1000)
        if result == "gold" and not bot_intent.safe_gold_text(text):
            return "other"
        if result == "apply" and not recruiting and not _GROUP_REQUEST.search(text):
            return "other"
        return result

    def _service(self, intent, bguid, pguid, busy, team=None, in_group=None):
        if intent == "cancel":
            self._release_service_hold(bot_guid=bguid, player_guid=pguid, status="failed")
            cur = self.conn().cursor()
            try:
                cur.execute("UPDATE llm_world_outbox SET status='skipped',processed_at=NOW() "
                            "WHERE bot_guid=%s AND target_guid=%s AND status='pending' "
                            "AND action_type IN ('social','gift_gold')", (bguid, pguid))
            finally:
                cur.close()
            self.enqueue("social", bguid, pguid, "cancel", priority=0)
            return
        now = time.monotonic()
        key = (pguid, bguid)
        if self.service_cd.get(key, 0) > now:
            return
        if self._has_pending_outbox("social", bguid, pguid, intent):
            return
        self.service_cd[key] = now + 8.0
        profile = self._get_bot_rich_profile(bguid)
        cls_id = int(profile.get("class_id") or 0)
        if cls_id > 0:
            eff_team = team if team is not None else profile.get("team")
            ok_cap, reject_msg = can_bot_perform_skill_service(
                intent, cls_id, int(profile.get("level") or 60), team=eff_team, in_group=in_group,
            )
            if not ok_cap:
                self._enqueue_whisper_idempotent(bguid, pguid, reject_msg, priority=2, delay_s=1)
                return
            spec = EXECUTABLE_SKILL_SERVICES.get(str(intent or "").strip().lower(), {})
            reagent_entry = int(spec.get("reagent_entry") or 0)
            if reagent_entry > 0:
                has_reagent, _cnt = self._verify_bot_sell_inventory(bguid, reagent_entry, 1)
                if not has_reagent:
                    self._enqueue_whisper_idempotent(
                        bguid, pguid, "包里没带传送门符文，这会儿开不了门", priority=2, delay_s=1,
                    )
                    return
        bond = self._get_player_bot_bond(bguid, pguid)
        chance = {"guild_elder": 95, "goblin_trader": 45, "raider": 60}.get(profile["archetype"], 75)
        if bond["befriended"] or bond["affinity"] >= 15 or intent in ("heal", "resurrect"):
            chance += 25
        if busy or random.randrange(100) >= chance:
            self.enqueue("whisper", bguid, pguid, "手上有事，等会儿吧" if busy else "这会儿不太方便", priority=2, delay_s=1)
            return
        acquired, hold_id, reason = self._acquire_service_hold(bguid, pguid, intent)
        if not acquired:
            if reason == "bot_busy":
                self._enqueue_whisper_idempotent(
                    bguid, pguid, "我这会儿正在帮别人弄，稍等一下", priority=2, delay_s=1,
                )
            return
        try:
            outbox_id = self.enqueue("social", bguid, pguid, intent, priority=1)
        except Exception:
            self._release_service_hold(
                hold_id=hold_id, bot_guid=bguid, player_guid=pguid, service_key=intent, status="failed",
            )
            raise
        if isinstance(outbox_id, int) and not isinstance(outbox_id, bool) and outbox_id > 0:
            self._bind_service_hold_outbox(hold_id, bguid, outbox_id)

    def _has_pending_social_outbox(self, bot_guid: int, target_guid: int) -> bool:
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT 1 FROM llm_world_outbox "
                "WHERE bot_guid=%s AND target_guid=%s AND status='pending' "
                "AND action_type NOT IN ('whisper','say','none','world_say','general_say') "
                "AND deliver_at >= NOW() - INTERVAL 90 SECOND LIMIT 1",
                (int(bot_guid), int(target_guid)),
            )
            return cur.fetchone() is not None
        except Exception:
            return False
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _get_player_name_by_guid(self, pguid: int) -> str:
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute("SELECT name FROM characters WHERE guid=%s LIMIT 1", (int(pguid),))
            r = cur.fetchone()
            return str(r[0] or "玩家") if r else "玩家"
        except Exception:
            return "玩家"
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass

    def _generate_natural_followup(
        self,
        bguid: int,
        pguid: int,
        pname: str,
        action_type: str,
        status: str,
        reason_code: str,
        detail: dict,
    ) -> str:
        prof = self._get_bot_rich_profile(bguid)
        bond = self._get_player_bot_bond(bguid, pguid)
        wkey = (int(pguid), int(bguid))
        prev_hist = list(self.whisper_history.get(wkey, (0, []))[1])
        hist_block = (
            "最近对话记录：" + " | ".join(f"{r}:{t}" for r, t in prev_hist[-6:]) + "。"
            if prev_hist else ""
        )
        quirk_block = f"外号「{prof['persona_tag']}」，性格特征：{prof['signature_quirk']}。" if prof.get("persona_tag") else ""
        persona_block = (
            f"玩家类型：{prof['archetype_label']}（{prof['skill_label']}/{prof['sub_tags']}），"
            f"风格：{prof['speaking_style']}。{quirk_block}"
        )
        bond_block = self._bond_prompt_hint(bond, pname)
        sys_p, user_p = autonomous_brain.build_followup_prompts(
            bot_name=prof.get("name") or f"Bot{bguid}",
            bot_level=int(prof.get("level") or 60),
            race_zh=prof.get("race_zh") or "冒险者",
            class_zh=prof.get("class_zh") or "冒险者",
            persona_block=persona_block,
            bond_block=bond_block,
            hist_block=hist_block,
            player_name=pname,
            action_type=action_type,
            status=status,
            reason_code=reason_code,
            detail=detail,
        )
        try:
            raw = self._direct_llm(self.llm_cfg, sys_p, user_p, max_tokens=512, timeout=10, temperature=0.82, short=True)
            return autonomous_brain.parse_followup_reply(raw)
        except Exception as exc:
            log.warning("Autonomous followup LLM failed: %s", exc)
            return ""

    def poll_action_results(self, limit: int = 10) -> int:
        """Consume real C++ action outcomes: persist confirmed memory/bond/budget & trigger selective follow-up."""
        lane = getattr(self, "direct_lane", None)
        cur = None
        processed = 0
        try:
            cur = self.conn().cursor()
            if lane is None:
                cur.execute(
                    "SELECT id, outbox_id, bot_guid, player_guid, action_type, status, reason_code, detail_json, followup_policy "
                    "FROM llm_world_action_results WHERE consumed=0 ORDER BY id ASC LIMIT %s",
                    (max(1, min(int(limit or 10), 25)),),
                )
            else:
                cur.execute(
                    "SELECT id, outbox_id, bot_guid, player_guid, action_type, status, reason_code, detail_json, followup_policy "
                    "FROM llm_world_action_results WHERE consumed=0 AND MOD(bot_guid,2)=%s ORDER BY id ASC LIMIT %s",
                    (int(lane), max(1, min(int(limit or 10), 25))),
                )
            rows = cur.fetchall() or []
            for row in rows:
                res_id, outbox_id, bguid, pguid, action_type, status, reason_code, detail_raw, followup_policy = row
                detail = autonomous_brain.parse_context_json(detail_raw)
                budget = getattr(self, "social_budget", None)
                conn = self.conn()

                # Keep consumed=1 and persistent budget debit atomic so a mid-flight crash
                # never drops an economic debit or double-charges a succeeded gift.
                in_tx = False
                if hasattr(conn, "start_transaction"):
                    try:
                        conn.start_transaction()
                        in_tx = True
                    except Exception:
                        in_tx = False
                try:
                    cur.execute(
                        "UPDATE llm_world_action_results SET consumed=1, consumed_at=NOW() WHERE id=%s AND consumed=0",
                        (int(res_id),),
                    )
                    if cur.rowcount != 1:
                        if in_tx and hasattr(conn, "rollback"):
                            conn.rollback()
                        continue

                    if status == "succeeded":
                        if budget is not None and action_type in ("trade_gold", "trade_item", "gift_gold"):
                            ok_budget = budget.commit_confirmed_usage(conn, bguid, pguid, action_type, detail)
                            if not ok_budget:
                                raise RuntimeError(f"budget commit failed for action_result id={res_id}")
                        elif budget is not None:
                            budget.release_inflight(bguid, pguid)

                        mem = autonomous_brain.format_confirmed_action_memory(action_type, status, reason_code, detail)
                        if mem and int(pguid or 0) > 0:
                            src_id = f"res:{res_id}"
                            self._insert_memory_event(
                                bguid, pguid, mem["event_type"], mem["summary"],
                                importance=mem["importance"], source_kind="action_result", source_id=src_id, confirmed=True,
                            )
                            self._apply_bond_event_status(
                                bguid, pguid, mem["event_type"],
                                source_kind="action_result", source_id=src_id,
                                reason=mem["summary"], confirmed=True,
                            )
                            if mem["event_type"] in ECONOMY_ALLOWED_EVENT_TYPES:
                                self._insert_economy_event(
                                    mem["event_type"], bguid, pguid,
                                    source_kind="action_result", source_id=src_id,
                                    item_entry=int(mem.get("item_entry") or 0),
                                    item_count=int(mem.get("item_count") or 0),
                                    total_price_copper=int(mem.get("economy_copper") or 0),
                                    service_key=str(mem.get("service_key") or ""),
                                    summary=mem["summary"], confirmed=True,
                                )
                    else:
                        if budget is not None:
                            budget.release_inflight(bguid, pguid)

                    if in_tx and hasattr(conn, "commit"):
                        conn.commit()
                    processed += 1
                except Exception as row_exc:
                    if in_tx and hasattr(conn, "rollback"):
                        try:
                            conn.rollback()
                        except Exception:
                            pass
                    log.warning("poll_action_results rolled back id=%s: %s", res_id, row_exc)
                    continue

                if int(pguid or 0) > 0 and autonomous_brain.should_trigger_followup(
                    action_type, status, reason_code, followup_policy
                ):
                    now = time.monotonic()
                    cd_map = getattr(self, "followup_cd", None)
                    if not isinstance(cd_map, dict):
                        cd_map = {}
                        self.followup_cd = cd_map
                    fkey = (int(bguid), int(pguid))
                    if cd_map.get(fkey, 0.0) <= now:
                        cd_map[fkey] = now + 3.0
                        pname = self._get_player_name_by_guid(pguid)
                        speech = self._generate_natural_followup(
                            bguid, pguid, pname, action_type, status, reason_code, detail
                        )
                        if speech:
                            wkey = (int(pguid), int(bguid))
                            prev_hist = list(self.whisper_history.get(wkey, (0, []))[1])
                            prof = self._get_bot_rich_profile(bguid)
                            prev_hist.append((prof.get("name") or f"Bot{bguid}", speech[:60]))
                            self.whisper_history[wkey] = (time.monotonic() + 600.0, prev_hist[-6:])
                            self.enqueue_autonomous(
                                "whisper", bguid, pguid,
                                speech=speech, reply_channel="whisper", followup_policy="none", priority=1, delay_s=1,
                            )
                            log.info("[AutonomousFollowup] bot=%s -> %s (%s/%s): %s", bguid, pname, action_type, reason_code, speech)
        except Exception as exc:
            # Fail-open if table has not yet been migrated in legacy environments
            if "1146" not in str(exc):
                log.warning("poll_action_results failed: %s", exc)
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
        return processed

    def _get_active_commitment_prompt_hint(self, bguid: int, team: int) -> str:
        parts = []
        hold = self.lfg_holds.get(bguid)
        if hold and hold[0] > time.monotonic():
            dg = hold[1]
            min_lv = hold[2] if len(hold) >= 4 else 1
            max_lv = hold[3] if len(hold) >= 4 else 80
            parts.append(f"你刚在世界频道喊过组队打「{dg}」（建议{min_lv}-{max_lv}级），对方若想来且等级合适可直接发 group_invite")
        ghold = self.guild_holds.get(bguid)
        if ghold and ghold[0] > time.monotonic():
            parts.append(f"你刚在世界频道为公会<{ghold[1]}>招人，对方若想入会可直接发 guild_invite")
        cur = None
        try:
            cur = self.conn().cursor()
            cur.execute(
                "SELECT kind, item_name, item_count, total_price_copper, ad_text "
                "FROM soulcore_bot_commitments "
                "WHERE bot_guid=%s AND team=%s AND status='open' AND expires_at > NOW() "
                "ORDER BY id DESC LIMIT 1",
                (int(bguid), int(team)),
            )
            crow = cur.fetchone()
            if crow:
                ckind, iname, icnt, tot_p, ad_txt = crow
                if ckind == "trade_sell":
                    parts.append(f"你当前挂着出售单：[{iname}]x{icnt}共{fmt_price(tot_p)}（对方若确认直接密「买」即可成交）")
                elif ckind == "trade_buy":
                    parts.append(f"你当前挂着收购单：收[{iname}]x{icnt}（对方若确认直接密「卖」即可成交）")
                elif ckind in ("lfg_real", "quest_help") and ad_txt:
                    parts.append(f"你当前有一条招募喊话：{str(ad_txt)[:60]}")
        except Exception:
            pass
        finally:
            if cur is not None:
                try:
                    cur.close()
                except Exception:
                    pass
        return ("【当前挂单/招募】" + "；".join(parts) + "。") if parts else ""

    def _handle_whisper(self, row):
        if len(row) >= 17:
            (iid, kind, pguid, pname, team, plv, pzone, pmap,
             bguid, bname, b_combat, b_inst, b_grp, blv, bzone, msg, context_raw) = row[:17]
        else:
            (iid, kind, pguid, pname, team, plv, pzone, pmap,
             bguid, bname, b_combat, b_inst, b_grp, blv, bzone, msg) = row[:16]
            context_raw = ""

        now = time.monotonic()
        self._clean_holds()
        is_question = any(q in msg for q in QUESTION_MARKERS)
        stripped = msg.strip()

        # Preserve explicit V1.4 trade_sell / trade_buy commitment confirmation fast-path only.
        if stripped in BUY_CONFIRM_WORDS + SELL_CONFIRM_WORDS:
            if self._try_handle_commitment_whisper(bguid, bname, blv, pguid, pname, plv, team, msg, is_question, lfg_intent="other"):
                return

        self.active_pair = (pguid, bguid)
        self.interrupted = False

        prof = self._get_bot_rich_profile(bguid) or {}
        bond = self._get_player_bot_bond(bguid, pguid) or {"affinity": 0, "times_grouped": 0, "dungeons_together": 0, "grudge_events": 0, "last_grudge": "", "befriended": 0}
        snapshot = autonomous_brain.parse_context_json(context_raw)
        snapshot_block = autonomous_brain.format_snapshot_for_prompt(
            snapshot,
            bot_level=int(blv or prof.get("level") or 60),
            in_combat=bool(b_combat),
            in_inst=bool(b_inst),
            in_group=bool(b_grp),
        )

        zname = ZONE_NAMES_ZH.get(bzone, prof.get("zone_zh") or "野外")
        prace = self._get_player_race_zh(pguid)
        recent_lines = self._recent_bot_utterances(bguid)
        recent_block = (
            "你刚才10分钟内在频道说过：" + " / ".join(recent_lines) + "。如果对方是在问你刚才喊的话，请自然接上。"
            if recent_lines else ""
        )
        wkey = (int(pguid), int(bguid))
        prev_hist = list(self.whisper_history.get(wkey, (0, []))[1])
        hist_block = (
            "最近对话记录：" + " | ".join(f"{r}:{t}" for r, t in prev_hist[-6:]) + "。"
            if prev_hist else ""
        )
        quirk_block = f"外号「{prof.get('persona_tag')}」，性格特征：{prof.get('signature_quirk', '')}。" if prof.get("persona_tag") else ""
        persona_block = (
            f"玩家类型：{prof.get('archetype_label', '普通玩家')}（{prof.get('skill_label', '普通')}/{prof.get('sub_tags', '随性')}），"
            f"风格：{prof.get('speaking_style', '说话简短接地气')}。{quirk_block}"
        )
        bond_block = self._bond_prompt_hint(bond, pname)
        memory_block = format_memory_prompt_hint(self.recall_memory_events(bguid, pguid), pname)
        life_block = format_life_prompt_hint(self.recall_bot_life_events(bguid), bname)
        commit_hint = self._get_active_commitment_prompt_hint(bguid, team)
        default_channel = "say" if kind == "nearby" else "whisper"
        who = f"{pname}（{plv}级{prace}）" if prace else f"{pname}（{plv}级）"

        sys_prompt, user_prompt = autonomous_brain.build_decision_prompts(
            bot_name=bname,
            bot_level=int(blv or prof.get("level") or 60),
            race_zh=prof.get("race_zh") or "冒险者",
            class_zh=prof.get("class_zh") or "冒险者",
            zone_zh=zname,
            persona_block=persona_block,
            bond_block=bond_block,
            memory_block=memory_block,
            life_block=life_block,
            recent_block=recent_block,
            hist_block=hist_block,
            snapshot_block=snapshot_block,
            server_knowledge=SOULCORE_SERVER_KNOWLEDGE,
            player_label=who,
            player_message=msg,
            default_channel=default_channel,
            has_active_commitment_hint=commit_hint,
        )

        try:
            raw = self._direct_llm(self.llm_cfg, sys_prompt, user_prompt, max_tokens=1024, timeout=14, temperature=0.82, short=True)
        except Exception as exc:
            log.warning("[AutonomousBrain] LLM error for %s <- %s: %s", bname, pname, exc)
            return
        if self.interrupted:
            return

        decision = autonomous_brain.parse_decision_response(raw, default_channel=default_channel)
        action = decision["action"]
        args = decision["args"]
        speech = decision["speech"]
        emote_text = decision["emote_text"]
        reply_channel = decision["reply_channel"]
        delay_sec = decision["delay_sec"]
        followup_on = decision["followup_on"]

        budget = getattr(self, "social_budget", None)
        if budget is None:
            budget = autonomous_brain.SocialBudgetGuard()
            self.social_budget = budget

        allowed, blocked_reason = budget.validate_and_reserve(
            decision=decision,
            snapshot=snapshot,
            bot_guid=bguid,
            player_guid=pguid,
            bot_level=int(blv or prof.get("level") or 60),
            in_combat=bool(b_combat),
            in_group=bool(b_grp),
            conn=self.conn(),
            has_pending_outbox_fn=self._has_pending_social_outbox,
        )

        if not allowed:
            # Server economic/physical guardrail intercepted the action: never emit the
            # optimistic speech that promised the blocked action; ask AI for a natural refusal.
            log.info(
                "[AutonomousBrain Blocked] %s <- %s action=%s reason=%s args=%s",
                bname, pname, action, blocked_reason, args,
            )
            prev_hist.append((pname, msg[:60]))
            self.whisper_history[wkey] = (time.monotonic() + 600.0, prev_hist[-6:])
            refusal = self._generate_natural_followup(
                bguid, pguid, pname, action, "failed", blocked_reason, args
            )
            if refusal:
                prev_hist.append((bname, refusal[:60]))
                self.whisper_history[wkey] = (time.monotonic() + 600.0, prev_hist[-6:])
                self.enqueue_autonomous(
                    "none", bguid, pguid,
                    speech=refusal,
                    reply_channel=default_channel,
                    followup_policy="none",
                    priority=1,
                    delay_s=min(delay_sec, 2),
                )
            return

        out_action = action if action != "none" else (reply_channel if reply_channel in ("whisper", "say") else "none")
        if out_action == "none" and not speech and not emote_text:
            log.info("[AutonomousBrain Silent] %s <- %s (%s) thought=%s", bname, pname, kind, decision.get("thought", ""))
            return

        prev_hist.append((pname, msg[:60]))
        if speech:
            prev_hist.append((bname, speech[:60]))
        self.whisper_history[wkey] = (time.monotonic() + 600.0, prev_hist[-6:])
        turns = self.intent_history.get(wkey, (0, []))[1]
        self.intent_history[wkey] = (time.monotonic() + 180, (turns + [("玩家", msg[:120])] + ([("机器人", speech)] if speech else []))[-6:])

        self.enqueue_autonomous(
            out_action,
            bguid,
            pguid,
            speech=speech,
            emote_text=emote_text,
            reply_channel=reply_channel,
            action_args=args,
            followup_policy=followup_on,
            priority=1,
            delay_s=delay_sec,
        )
        if out_action == "group_invite":
            self.lfg_holds.pop(bguid, None)
            self.lfg_hold_cids.pop(bguid, None)
            self.recent_group_invites[(bguid, pguid)] = time.monotonic() + 60.0
            cur_lfg = None
            try:
                cur_lfg = self.conn().cursor()
                cur_lfg.execute(
                    "UPDATE soulcore_bot_commitments "
                    "SET status='executing', target_player_guid=%s, target_player_name=%s "
                    "WHERE bot_guid=%s AND team=%s AND kind IN ('lfg_real','quest_help') "
                    "AND status='open' AND expires_at > NOW() ORDER BY id DESC LIMIT 1",
                    (int(pguid), str(pname)[:64], int(bguid), int(team)),
                )
            except Exception:
                pass
            finally:
                if cur_lfg is not None:
                    try:
                        cur_lfg.close()
                    except Exception:
                        pass
        log.info(
            "[AutonomousBrain] %s(%s,aff=%d) <- %s(%s): action=%s args=%s ch=%s speech=%s",
            bname, prof.get("race_zh", "冒险者"), int(bond.get("affinity") or 0), pname, kind, action, args, reply_channel, speech,
        )

    def _handle_channel_msg(self, row):
        (iid, kind, pguid, pname, team, plv, pzone, pmap,
         _bg, _bn, _bc, _bi, _bgr, _blv, _bz, msg) = row[:16]
        now = time.monotonic()
        race_sql = ALLIANCE_SQL if team == 0 else HORDE_SQL

        # 0. Targeted bot addressing in World channel (点名找某人聊)
        if kind == "world":
            target = None
            for sp_guid, sp_name, sp_zone in reversed(self.recent_world_speakers[team]):
                if sp_name and len(sp_name) >= 2 and sp_name in msg:
                    target = (sp_guid, sp_name, sp_zone)
                    break
            if not target:
                cur = self.conn().cursor()
                cur.execute(
                    f"SELECT c.guid, c.name, c.zone, c.level "
                    f"FROM characters c "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                    f"AND CHAR_LENGTH(c.name) >= 2 AND LOCATE(c.name, %s) > 0 "
                    f"LIMIT 1",
                    (msg,),
                )
                row_t = cur.fetchone()
                cur.close()
                if row_t:
                    target = (row_t[0], row_t[1], row_t[2])
            if target:
                if self.player_world_chat_cd.get(("addr", pguid), 0) > now:
                    return
                self.player_world_chat_cd[("addr", pguid)] = now + 6.0
                bguid, bname, bzone = target
                prof = self._get_bot_rich_profile(bguid)
                bond = self._get_player_bot_bond(bguid, pguid)
                zname = ZONE_NAMES_ZH.get(bzone, prof["zone_zh"])
                recent_lines = self._recent_bot_utterances(bguid)
                recent_block = (
                    "你刚才10分钟内在频道说过：" + " / ".join(recent_lines) + "。"
                    if recent_lines else ""
                )
                quirk_block = f"外号「{prof['persona_tag']}」，性格：{prof['signature_quirk']}。" if prof["persona_tag"] else ""
                bond_block = self._bond_prompt_hint(bond, pname)
                sys_prompt = (
                    f"你是魔兽世界3.3.5国服真实玩家「{bname}」，{prof['level']}级{prof['race_zh']}{prof['class_zh']}，此刻在{zname}。"
                    f"风格：{prof['speaking_style']}。{quirk_block}{bond_block}{recent_block}"
                    f"{SOULCORE_SERVER_KNOWLEDGE}"
                    f"玩家「{pname}」（{plv}级）在世界频道点名跟你说话，顺着他的话接一句，2到24字，不复述，不承诺尚未执行的动作。"
                )
                try:
                    ans = CHAT_BUDGET.player(self.llm_cfg, sys_prompt, msg, max_tokens=4096, timeout=40)
                    ans = clean_player_line(ans, max_len=64) if ans else ""
                    if ans:
                        self.enqueue("world_say", bguid, 0, f"{pname} {ans}", priority=2, delay_s=random.randint(3, 7))
                        log.info("[World Targeted] %s -> %s: %s", bname, pname, ans)
                except Exception as exc:
                    log.warning("World targeted LLM failed: %s", exc)
                return

        is_lfg = any(kw in msg for kw in LFG_KEYWORDS)
        is_q = any(kw in msg for kw in QUESTION_KEYWORDS)

        # 1. LFG shout by real player -> 1-2 matching idle bots whisper & unlock 90s invite
        if is_lfg:
            if self.player_lfg_cd.get(pguid, 0) > now:
                return
            self.player_lfg_cd[pguid] = now + 300.0
            if random.random() < 0.18:
                log.info("[LFG-Skip] Everyone busy for %s: %s", pname, msg)
                return

            cur = self.conn().cursor()
            cur.execute(
                f"SELECT c.guid, c.name, c.level, c.class "
                f"FROM characters c "
                f"JOIN acore_auth.account a ON a.id = c.account "
                f"LEFT JOIN group_member gm ON gm.memberGuid = c.guid "
                f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                f"AND gm.guid IS NULL AND ABS(CAST(c.level AS SIGNED) - %s) <= 8 "
                "AND NOT EXISTS (SELECT 1 FROM soulcore_bot_commitments active "
                "WHERE active.bot_guid=c.guid AND active.status IN ('open','reserved','executing') "
                "AND active.expires_at>NOW()) "
                f"LIMIT 40",
                (plv,),
            )
            _rows = list(cur.fetchall())
            random.shuffle(_rows)
            matches = _rows[:2]
            cur.close()
            for idx, (mguid, mname, mlv, mcls) in enumerate(matches):
                # The responder's direct worker owns the short-lived recruiting state.
                worker = self.direct_workers[mguid % len(self.direct_workers)] if self.direct_workers else self
                worker.pending_holds.put((mguid, now + 90.0, plv, pguid))
                cname = CLASS_ROLE_HINTS.get(mcls, "输出")
                reply = random.choice([f"{mlv}{cname} 可以去 组我", f"有空 {mlv}级{cname} 拉我", "我也想去 组吧"])
                self.enqueue("whisper", mguid, pguid, reply, priority=1, delay_s=random.randint(4 + idx * 3, 10 + idx * 3))
                log.info("[LFG-Respond] %s(Lv%d %s) -> %s", mname, mlv, cname, pname)
            return

        # 2. Newbie Q&A in World channel only (General Q&A handled by wow-llm-bridge)
        if is_q and kind == "world":
            if self.player_whisper_cd.get(("q", pguid), 0) > now:
                return
            self.player_whisper_cd[("q", pguid)] = now + 20.0
            cur = self.conn().cursor()
            cur.execute(
                f"SELECT c.guid, c.name, c.level "
                f"FROM characters c "
                f"JOIN acore_auth.account a ON a.id = c.account "
                f"LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
                f"LEFT JOIN soulcore_bot_regulars r ON r.bot_guid = c.guid "
                f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                f"ORDER BY (r.bot_guid IS NOT NULL) DESC, (p.archetype = 'guild_elder') DESC LIMIT 30"
            )
            _rows = list(cur.fetchall())
            bot = random.choice(_rows) if _rows else None
            cur.close()
            if not bot:
                return
            bguid, bname, blv = bot
            zname = ZONE_NAMES_ZH.get(pzone, "野外")
            sys_prompt = (
                f"你是魔兽世界3.3.5国服老玩家「{bname}」，热心但说话简短口语化。"
                f"{SOULCORE_SERVER_KNOWLEDGE}"
                f"玩家在{zname}({kind})问了一个问题，只答一个确定的细节，最多32字。不知道具体地点、数值或机制时说不清楚，别编答案。"
            )
            try:
                ans = CHAT_BUDGET.player(self.llm_cfg, sys_prompt, msg, max_tokens=4096, timeout=40)
                ans = clean_player_line(ans, max_len=72) if ans else ""
                if ans:
                    self.enqueue("world_say", bguid, 0, ans, priority=2, delay_s=random.randint(4, 9))
                    log.info("[QA %s] %s answered %s: %s", kind, bname, pname, ans)
            except Exception as exc:
                log.warning("QA LLM failed: %s", exc)
            return

        # 3. Casual World channel chatter reply (with 35% chance of 2nd bot chiming in!)
        if kind == "world":
            if self.player_world_chat_cd.get(("casual", pguid), 0) > now:
                return
            self.player_world_chat_cd[("casual", pguid)] = now + 15.0
            if random.random() > 0.72:
                return
            cur = self.conn().cursor()
            cur.execute(
                f"SELECT c.guid, c.name "
                f"FROM characters c "
                f"JOIN acore_auth.account a ON a.id = c.account "
                f"LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
                f"LEFT JOIN soulcore_bot_regulars r ON r.bot_guid = c.guid "
                f"WHERE c.online = 1 AND a.username LIKE 'RNDBOT%%' AND {race_sql} "
                f"ORDER BY (r.bot_guid IS NOT NULL) DESC, (p.archetype IN ('guild_elder','casual_collector','dungeoneer')) DESC LIMIT 40"
            )
            _rows = list(cur.fetchall())
            random.shuffle(_rows)
            cands = _rows[:5]
            cur.close()
            if not cands:
                return
            bguid, bname = cands[0]
            prof = self._get_bot_rich_profile(bguid)
            bond = self._get_player_bot_bond(bguid, pguid)
            bond_block = self._bond_prompt_hint(bond, pname)
            quirk_block = f"外号「{prof['persona_tag']}」，性格：{prof['signature_quirk']}。" if prof["persona_tag"] else ""
            sys_prompt = (
                f"你是魔兽世界3.3.5国服真实玩家「{bname}」，{prof['level']}级{prof['race_zh']}{prof['class_zh']}，此刻在{prof['zone_zh']}。"
                f"风格：{prof['speaking_style']}。{quirk_block}{bond_block}"
                f"{SOULCORE_SERVER_KNOWLEDGE}"
                f"玩家「{pname}」在世界频道闲聊，可以笑、反问或打趣，2到24字。不讲课，不编经历，不承诺动作。"
            )
            try:
                ans = CHAT_BUDGET.player(self.llm_cfg, sys_prompt, msg, max_tokens=4096, timeout=40)
                ans = clean_player_line(ans, max_len=60) if ans else ""
                if ans:
                    self.recent_world_speakers[team].append((bguid, bname, 0))
                    self.enqueue("world_say", bguid, 0, ans, priority=3, delay_s=random.randint(4, 9))
                    log.info("[World Casual] %s -> %s: %s", bname, pname, ans)
                    # 35% chance a 2nd online player naturally joins the chat!
                    if len(cands) >= 2 and random.random() < 0.35:
                        b2_guid, b2_name = cands[1]
                        prof2 = self._get_bot_rich_profile(b2_guid)
                        sys2 = (
                            f"你是魔兽世界3.3.5国服真实玩家「{b2_name}」，{prof2['level']}级{prof2['race_zh']}{prof2['class_zh']}。"
                            f"风格：{prof2['speaking_style']}。"
                            f"刚才「{pname}」在世界频道说：{msg}；随后「{bname}」接了一句：{ans}。"
                            "请你用6到22字顺着两人话茬补一句接地气的吐槽或附和，少用句号，别像客服。"
                        )
                        ans2 = CHAT_BUDGET.player(self.llm_cfg, sys2, "顺着接一句", max_tokens=1024, timeout=10, short=True)
                        ans2 = clean_player_line(ans2, max_len=52) if ans2 else ""
                        if ans2 and ans2 != ans:
                            self.recent_world_speakers[team].append((b2_guid, b2_name, 0))
                            self.enqueue("world_say", b2_guid, 0, ans2, priority=4, delay_s=random.randint(10, 18))
                            log.info("[World Casual-Join] %s -> %s/%s: %s", b2_name, pname, bname, ans2)
            except Exception as exc:
                log.warning("World casual LLM failed: %s", exc)

    def poll_inbox(self, urgent_only=False):
        # The database is the bounded-by-age queue. One owner per bot preserves reply order.
        cur = self.conn().cursor()
        lane = self.direct_lane
        if lane is None:
            selector = "kind IN ('world','general')"
            params = ()
        else:
            selector = "kind IN ('whisper','nearby') AND MOD(target_bot_guid,2)=%s"
            params = (lane,)
        try:
            try:
                cur.execute(
                    "SELECT id, kind, player_guid, player_name, team, player_level, zone_id, map_id, "
                    "target_bot_guid, target_bot_name, bot_in_combat, bot_in_instance, bot_in_group, "
                    "bot_level, bot_zone_id, message, context_json FROM llm_world_inbox WHERE status='pending' AND "
                    + selector + " AND created_at >= NOW() - INTERVAL 90 SECOND ORDER BY id LIMIT 8", params)
            except Exception:
                cur.execute(
                    "SELECT id, kind, player_guid, player_name, team, player_level, zone_id, map_id, "
                    "target_bot_guid, target_bot_name, bot_in_combat, bot_in_instance, bot_in_group, "
                    "bot_level, bot_zone_id, message FROM llm_world_inbox WHERE status='pending' AND "
                    + selector + " AND created_at >= NOW() - INTERVAL 90 SECOND ORDER BY id LIMIT 8", params)
            rows = cur.fetchall()
            for row in rows:
                msg_text = row[15]
                if urgent_only:
                    urgent = self._urgent_intent(msg_text)
                    if not urgent:
                        continue
                cur.execute("UPDATE llm_world_inbox SET status='done', processed_at=NOW() "
                            "WHERE id=%s AND status='pending' AND created_at >= NOW() - INTERVAL 90 SECOND", (row[0],))
                if cur.rowcount != 1:
                    continue
                try:
                    if urgent_only:
                        if (row[2], row[8]) == self.active_pair:
                            self.interrupted = True
                        if urgent == "cancel":
                            cur.execute("UPDATE llm_world_inbox SET status='skipped',processed_at=NOW() "
                                        "WHERE status='pending' AND kind IN ('nearby','whisper') "
                                        "AND target_bot_guid=%s AND player_guid=%s AND id<%s",
                                        (row[8], row[2], row[0]))
                            self.enqueue_autonomous(
                                "cancel_plan", row[8], row[2],
                                reply_channel="none", followup_policy="none", priority=0, delay_s=0,
                            )
                        else:
                            self._handle_whisper(row)
                    elif lane is None:
                        self._handle_channel_msg(row)
                    else:
                        self._handle_whisper(row)
                except Exception:
                    log.exception("Failed handling inbox row id=%s", row[0])
                    cur.execute("UPDATE llm_world_inbox SET status='skipped' WHERE id=%s", (row[0],))
        finally:
            cur.close()

    def _direct_loop(self):
        with ThreadPoolExecutor(max_workers=1) as self.http_pool:
            self._poll_direct()

    def _poll_direct(self):
        while not self.stop_event.is_set():
            try:
                self.poll_inbox()
                self.poll_action_results()
            except Exception:
                log.exception("Direct dialogue worker %s reconnecting", self.direct_lane)
                self._conn = None
                self.stop_event.wait(2)
            self.stop_event.wait(0.5)

    # =========================================================================
    # Lively Normal-Player Persona + Affinity Guild Chat Engine
    # Writes directly to llm_chatter_messages (channel='guild') + llm_guild_session_history
    # =========================================================================
    def _guild_topic_seed(self) -> str:
        return random.choice((
            "根据一个会友所在的地图打趣，聊路好不好找", "问问会友这个等级练起来累不累",
            "拿在场两个职业的差别开玩笑", "找两个会友聊最不想跑的地图",
            "聊回城炉石喜欢绑哪儿", "问问会友有没有想练又嫌麻烦的职业",
            "问在场会友最爱用哪个技能", "拿在场会友的名字开个善意玩笑",
        ))

    def _fetch_online_guild_bots(self, cur, guild_id: int, preferred_guids=None, exclude_guids=None, limit: int = 4, ignore_cooldown: bool = False):
        """Fetch online guild bots with their real llm_bot_personas profiles."""
        now = time.monotonic()
        exclude = set(exclude_guids or [])
        result = []

        # 1. Try preferred (existing core_cast) bots first if requested
        if preferred_guids:
            pref = [int(g) for g in preferred_guids if int(g) not in exclude]
            if pref:
                ph = ",".join(["%s"] * len(pref))
                cur.execute(
                    f"SELECT c.guid, c.name, c.race, c.class, c.level, c.zone, "
                    f"IFNULL(p.archetype_label, '普通玩家'), IFNULL(p.sub_tags, '随性'), "
                    f"IFNULL(p.speaking_style, '说话简短随意') "
                    f"FROM guild_member gm "
                    f"JOIN characters c ON c.guid = gm.guid "
                    f"JOIN acore_auth.account a ON a.id = c.account "
                    f"LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
                    f"WHERE gm.guildid = %s AND c.online = 1 AND a.username LIKE 'RNDBOT%%' "
                    f"AND c.guid IN ({ph})",
                    [guild_id] + pref,
                )
                by_guid = {}
                for row in cur.fetchall():
                    by_guid[int(row[0])] = {
                        "guid": int(row[0]), "name": row[1], "race": row[2],
                        "class_zh": CLASS_ROLE_HINTS.get(row[3], "玩家"),
                        "level": row[4], "zone_zh": ZONE_NAMES_ZH.get(row[5], "艾泽拉斯"),
                        "archetype": row[6], "tags": row[7], "style": row[8],
                    }
                for g in pref:
                    if g in by_guid:
                        result.append(by_guid[g])
                        exclude.add(g)
                        if len(result) >= limit:
                            return result

        # 2. Fill remaining slots with fresh random online guild bots
        need = limit - len(result)
        if need <= 0:
            return result
        cur.execute(
            "SELECT c.guid, c.name, c.race, c.class, c.level, c.zone, "
            "IFNULL(p.archetype_label, '普通玩家'), IFNULL(p.sub_tags, '随性'), "
            "IFNULL(p.speaking_style, '说话简短随意') "
            "FROM guild_member gm "
            "JOIN characters c ON c.guid = gm.guid "
            "JOIN acore_auth.account a ON a.id = c.account "
            "LEFT JOIN llm_bot_personas p ON p.bot_guid = c.guid "
            "WHERE gm.guildid = %s AND c.online = 1 AND a.username LIKE 'RNDBOT%%' "
            "LIMIT 100",
            (guild_id,),
        )
        _rows = list(cur.fetchall())
        random.shuffle(_rows)
        for row in _rows[:35]:
            g = int(row[0])
            if g in exclude:
                continue
            if (not ignore_cooldown) and self.bot_cooldown.get(g, 0) > now:
                continue
            result.append({
                "guid": g, "name": row[1], "race": row[2],
                "class_zh": CLASS_ROLE_HINTS.get(row[3], "玩家"),
                "level": row[4], "zone_zh": ZONE_NAMES_ZH.get(row[5], "艾泽拉斯"),
                "archetype": row[6], "tags": row[7], "style": row[8],
            })
            exclude.add(g)
            if len(result) >= limit:
                break
        return result

    def _run_guild_chat_for_guild(self, guild_id: int, guild_name: str, human_guids: list, human_names: list) -> bool:
        """Continuous multi-wave living guild discussion engine.
        - Sustains an evolving topic across short waves with persistent core_cast + wandering bystanders.
        - Organically deepens or drifts topic instead of rigid 3-line skits.
        - Immediately locks onto real player messages and keeps guildmates discussing/expanding with the player!
        """
        now = time.monotonic()
        cur = self.conn().cursor()
        try:
            # 1. Collision guard: if guild_player_message is currently pending/processing OR undelivered guild msgs exist, defer!
            cur.execute(
                "SELECT COUNT(*) FROM llm_chatter_events "
                "WHERE event_type = 'guild_player_message' AND status IN ('pending', 'processing') "
                "AND (extra_data->>'$.guild_id' = %s OR subject_guid IN "
                "(SELECT guid FROM guild_member WHERE guildid=%s))", (str(guild_id), guild_id)
            )
            if int(cur.fetchone()[0] or 0) > 0:
                self.next_guild_chat[guild_id] = now + 8.0
                return True

            cur.execute(
                "SELECT COUNT(*) FROM llm_chatter_messages "
                "WHERE channel = 'guild' AND delivered = 0 "
                "AND bot_guid IN (SELECT guid FROM guild_member WHERE guildid=%s)", (guild_id,)
            )
            if int(cur.fetchone()[0] or 0) > 0:
                self.next_guild_chat[guild_id] = now + 7.0
                return True

            # 2. Load real recent guild history (last 14 lines, deduplicated consecutively)
            cur.execute(
                "SELECT id, speaker_guid, speaker_name, is_bot, message, UNIX_TIMESTAMP(created_at) "
                "FROM llm_guild_session_history "
                "WHERE guild_id = %s ORDER BY id DESC LIMIT 24",
                (guild_id,),
            )
            raw_hist = list(reversed(cur.fetchall()))
            hist_rows = []
            for r in raw_hist:
                if hist_rows and hist_rows[-1][2] == r[2] and hist_rows[-1][4] == r[4]:
                    continue
                hist_rows.append(r)
            hist_rows = hist_rows[-14:]

            # Check if a real player spoke very recently (<14s ago) — let PlayerReplies deliver first
            last_human_row = None
            for r in reversed(hist_rows):
                if int(r[3]) == 0:
                    last_human_row = r
                    break
            if last_human_row and (time.time() - float(last_human_row[5] or 0)) < 14.0:
                self.next_guild_chat[guild_id] = now + 8.0
                return True

            # 3. Get or initialize active GuildThread
            thread = self.guild_threads.get(guild_id)
            if thread is None:
                thread = {
                    "topic": self._guild_topic_seed(),
                    "wave": 0,
                    "max_waves": random.choice((2, 2, 3)),
                    "core_guids": [],
                    "all_guids": set(),
                    "human_active": False,
                    "last_human_name": "",
                    "last_human_msg": "",
                    "started_at": now,
                    "started_wall_ts": time.time(),
                    "lines": [],  # list of (wall_ts, speaker_name, is_bot, text)
                }
                self.guild_threads[guild_id] = thread

            next_wave = thread["wave"] + 1
            is_opening = (next_wave == 1 and not thread["human_active"])
            is_final = (next_wave >= thread["max_waves"])

            # 4. Assemble speaking cast: persistent core participants + 1-2 fresh bystanders joining mid-chat!
            if is_opening:
                cast = self._fetch_online_guild_bots(cur, guild_id, limit=random.choice((3, 3, 4)), ignore_cooldown=False)
                if len(cast) < 2:
                    cast = self._fetch_online_guild_bots(cur, guild_id, limit=3, ignore_cooldown=True)
            else:
                # Keep 1-2 active core participants (plus bots who spoke recently in history!) so the same people keep debating
                recent_bot_guids = []
                for r in reversed(hist_rows[-8:]):
                    if int(r[3]) == 1 and int(r[1]) > 0 and int(r[1]) not in recent_bot_guids:
                        recent_bot_guids.append(int(r[1]))
                keep_pool = list(thread["core_guids"])
                for g in recent_bot_guids:
                    if g not in keep_pool:
                        keep_pool.append(g)
                # Prefer the people who actually spoke over silent candidates.
                recent_names = [line[1] for line in thread["lines"][-3:] if line[2]]
                returning = thread.get("speakers", {})
                ordered = [returning[name] for name in reversed(recent_names) if name in returning]
                keep_pool = list(dict.fromkeys(ordered + keep_pool))
                keep_cnt = min(2, len(keep_pool))
                kept = self._fetch_online_guild_bots(
                    cur, guild_id, preferred_guids=keep_pool[:4], limit=keep_cnt, ignore_cooldown=True
                ) if keep_cnt > 0 else []
                # Bring in 1-2 fresh online guildmates to chime in with new perspectives / friendly banter
                fresh_cnt = random.choice((1, 2, 2))
                fresh = self._fetch_online_guild_bots(
                    cur, guild_id,
                    exclude_guids=[b["guid"] for b in kept],
                    limit=fresh_cnt,
                    ignore_cooldown=False,
                )
                if len(kept) + len(fresh) < 2:
                    fresh = self._fetch_online_guild_bots(
                        cur, guild_id,
                        exclude_guids=[b["guid"] for b in kept],
                        limit=3 - len(kept),
                        ignore_cooldown=True,
                    )
                cast = kept + fresh
                random.shuffle(cast)

            if len(cast) < 2:
                return False

            # Update persistent cast tracking
            if not is_opening and thread["lines"]:
                last_name = thread["lines"][-1][1]
                cast.sort(key=lambda b: b["name"] == last_name)
            for b in cast:
                if b["guid"] not in thread["core_guids"]:
                    thread["core_guids"].append(b["guid"])
                thread["all_guids"].add(b["guid"])
            if len(thread["core_guids"]) > 6:
                thread["core_guids"] = thread["core_guids"][-6:]

            # 5. Query pairwise bot bonds AND real-player bonds
            guids = [b["guid"] for b in cast]
            ph = ",".join(["%s"] * len(guids))
            if is_opening:
                # Sample only this cast's current quest logs. COMPLETE=1, INCOMPLETE=3.
                cur.execute(
                    f"SELECT cq.guid, qtl.Title FROM character_queststatus cq "
                    "JOIN acore_world.quest_template_locale qtl ON qtl.ID=cq.quest AND qtl.locale='zhCN' "
                    f"WHERE cq.guid IN ({ph}) AND cq.status=3 AND CHAR_LENGTH(qtl.Title) BETWEEN 2 AND 16 "
                    "LIMIT 40", guids,
                )
                _rows = list(cur.fetchall())
                quest = random.choice(_rows) if _rows else None
                thread.pop("quest_owner", None)
                thread.pop("quest_fact", None)
                if quest and random.random() < 0.5:
                    owner = next(b for b in cast if b["guid"] == quest[0])
                    cast.remove(owner)
                    cast.insert(0, owner)
                    thread["quest_owner"] = owner["guid"]
                    thread["quest_fact"] = f"{owner['name']}任务栏有未完成的《{quest[1]}》"
            gmap = {b["guid"]: b["name"] for b in cast}
        finally:
            cur.close()

        hmap = {int(hg): hn for hg, hn in zip(human_guids or [], human_names or [])}
        bond_notes = self._recall_guild_bond_notes(
            guids, list(hmap.keys()), gmap, hmap,
            human_active=bool(thread.get("human_active")),
        )
        other_name_map = dict(gmap)
        other_name_map.update(hmap)
        memory_targets = list(dict.fromkeys([int(g) for g in (human_guids or [])] + guids))
        memory_notes = self._recall_guild_memory_notes(guids, memory_targets, gmap, other_name_map)
        life_notes = self._recall_cast_life_notes(guids, gmap)

        recent_dq = self.recent_guild_lines.setdefault(guild_id, collections.deque(maxlen=36))
        cast_desc = [
            f"{i}号「{b['name']}」({b['level']}级{b['class_zh']} 在{b['zone_zh']}｜{b['archetype']}｜{speech_habit(b['guid'])})"
            for i, b in enumerate(cast, 1)
        ]

        merged = []
        seen_pairs = set()
        # First include DB guild session history (captures real players & PlayerReplies)
        for r in hist_rows:
            ts_val = float(r[5] or 0)
            sp_name, is_b, msg_txt = str(r[2]), int(r[3]), str(r[4])[:65]
            key = (sp_name, msg_txt)
            if key not in seen_pairs:
                seen_pairs.add(key)
                merged.append((ts_val, sp_name, is_b, msg_txt))
        # Then merge our own active thread's in-memory transcript (guarantees Wave 1..k are NEVER lost!)
        for ts_val, sp_name, is_b, msg_txt in thread.get("lines", []):
            msg_s = str(msg_txt)[:65]
            key = (sp_name, msg_s)
            if key not in seen_pairs:
                seen_pairs.add(key)
                merged.append((float(ts_val), sp_name, int(is_b), msg_s))
        merged.sort(key=lambda x: x[0])
        merged = merged[-6:]

        hist_lines = []
        for _, sp_name, is_b, msg_txt in merged:
            tag = "[真人会友]" if is_b == 0 else ""
            hist_lines.append(f"{tag}{sp_name}: {msg_txt}")
        hist_text = "\n".join(hist_lines) if hist_lines else "（频道刚安静了一小会儿）"

        want_min, want_max = 2, 3
        if is_opening:
            hist_text = "（新话题，不接旧对话）"
            if thread.get("quest_fact"):
                stage = "1号先聊自己还没做的任务，其他人只围绕名字或拖延接梗"
            else:
                stage = "开个话题：" + thread["topic"]
        elif is_final:
            stage = "接一个具体细节，玩笑或短答后停住，别总结或道别"
        else:
            stage = "接住会友刚才的具体话题，优先回应玩家。换个角度打趣、反问或说自己的偏好"
        if thread.get("quest_fact") and not thread["human_active"]:
            stage += "。开场事实：" + thread["quest_fact"] + "。只聊任务名或拖延，禁止猜地点、剧情、进度、怪物、掉落和做法"
        if not is_opening and merged and merged[-1][2]:
            stage += "。换个人接上句，刚说话的别抢答"
        sys_prompt = (
            '魔兽3.3.5公会闲聊。' + stage + '。第一句由一名会友说，另一人接茬。每句2到22字，至少一句不超过8字。可以只回哈哈、反问、拆台。'
            '按各自说话习惯，资料只作背景。别复述上一句，别轮流讲攻略或列建议。禁止编经历、报价格、承诺动作、欢迎上线。只输出JSON数组'
            '[{"speaker":1,"text":"..."},{"speaker":2,"text":"..."}]'
        )
        user_prompt = (
            f"公会：<{guild_name}>\n"
            f"本轮可发言的在线会友：\n" + "\n".join(cast_desc) + "\n"
            + (f"已知熟人关系：{'；'.join(bond_notes)}\n" if bond_notes else "")
            + (f"近期真实互动记忆：{'；'.join(memory_notes)}\n" if memory_notes else "")
            + (f"近期生活动态：{'；'.join(life_notes)}\n" if life_notes else "")
            + f"公会最近对话（按时间从旧到新）：\n{hist_text}\n"
            + f"请输出 {want_min} 到 {want_max} 句连续接茬JSON："
        )
        try:
            raw = CHAT_BUDGET.background(self.llm_cfg, sys_prompt, user_prompt, max_tokens=3072, timeout=28, temperature=0.92, short=True)
            if raw is None:
                return False
            turns = parse_banter_json(raw, max_speakers=len(cast))
        except Exception as exc:
            log.warning("GuildChat LLM failed (guild=%d): %s", guild_id, exc)
            turns = []

        accepted = []
        ban_words = ("第一，", "第二，", "第一、", "第二、", "愿圣光", "擦杯子", "老店老板", "当年赶路", "带伞", "暖暖身子", "贴骨", "墓碑")
        previous_lines = list(recent_dq) + [entry[3] for entry in merged]
        for sp_idx, text in turns:
            text = clean_player_line(text, max_len=28)
            if not text or repeats_chat(text, previous_lines):
                continue
            if any(bw in text for bw in ban_words):
                continue
            bot = cast[sp_idx - 1]
            if not accepted and is_opening and thread.get("quest_owner") not in (None, bot["guid"]):
                break
            if not accepted and not is_opening and merged and merged[-1][2] and bot["name"] == merged[-1][1]:
                continue
            if accepted and accepted[-1][0]["guid"] == bot["guid"]:
                continue
            accepted.append((bot, text))
            previous_lines.append(text)
            if len(accepted) >= want_max:
                break
        if len(accepted) < 2:
            if not is_opening and not thread["human_active"]:
                # Let a stale conversation end instead of inserting an unrelated fallback.
                self.guild_threads.pop(guild_id, None)
                self.next_guild_chat[guild_id] = time.monotonic() + random.uniform(40, 65)
                return True
            if thread["human_active"] or now < self.guild_fallback_after.get(guild_id, 0):
                return False
            # Use the speakers' real zones or levels. Never invent a promise or a reply to a player.
            first, second = cast[:2]
            pairs = [
                ("你们都在哪张图啊", f"我在{second['zone_zh']}呢"),
                (f"我在{first['zone_zh']}，你们呢", f"{second['zone_zh']}这边"),
                (f"{second['name']}你几级了啊", f"{second['level']}级了"),
            ]
            if first["zone_zh"] == second["zone_zh"]:
                pairs.append((f"有人也在{first['zone_zh']}吗", "我也在这边啊"))
            choices = [pair for pair in pairs if all(line not in recent_dq for line in pair)]
            if not choices:
                return False
            thread.pop("quest_fact", None)
            accepted = list(zip((first, second), random.choice(choices)))
            self.guild_fallback_after[guild_id] = now + 180
            log.info("GuildLive state fallback guild=%d", guild_id)

        # Re-check human interruption right before inserting (prevent race if human typed during LLM call!)
        c2 = self.conn().cursor()
        try:
            c2.execute(
                "SELECT MAX(id) FROM llm_guild_session_history WHERE guild_id = %s AND is_bot = 0",
                (guild_id,),
            )
            latest_hid = int(c2.fetchone()[0] or 0)
            if latest_hid > self.last_human_hist_id.get(guild_id, 0):
                # Human just spoke while LLM was generating! Abort this stale batch so next tick locks onto human!
                log.info("[GuildLive <%s>] Aborted stale wave because human spoke during LLM call.", guild_name)
                return False

            delay = 0
            summary = []
            for seq, (bot, line) in enumerate(accepted):
                if seq > 0:
                    delay += random.randint(5, 11)
                recent_dq.append(line)
                thread.setdefault("speakers", {})[bot["name"]] = bot["guid"]
                thread.setdefault("lines", []).append((time.time() + delay, bot["name"], 1, line))
                # Note: C++ worldserver automatically logs delivered channel='guild' messages into llm_guild_session_history!
                c2.execute(
                    "INSERT INTO llm_chatter_messages "
                    "(sequence, bot_guid, bot_name, message, channel, owner_subsystem, delivered, deliver_at) "
                    "VALUES (%s, %s, %s, %s, 'guild', 'guild', 0, DATE_ADD(NOW(), INTERVAL %s SECOND))",
                    (seq, bot["guid"], bot["name"], line, delay),
                )
                summary.append(f"{bot['name']}({bot['class_zh']}/{bot['archetype']})@{delay}s:{line}")
            self.conn().commit()
        finally:
            c2.close()

        now = time.monotonic()
        thread["wave"] = next_wave
        if is_final:
            # Put thread participants on moderate cooldown so the next thread brings fresh faces
            for g in thread["all_guids"]:
                self.bot_cooldown[g] = now + random.uniform(140.0, 260.0)
            self.guild_threads.pop(guild_id, None)
            pause = random.uniform(42.0, 72.0)
            self.next_guild_chat[guild_id] = now + delay + pause
            log.info(
                "[GuildLive <%s>(id=%d) W%d/%d-END next=%.0fs] %s",
                guild_name, guild_id, next_wave, thread["max_waves"], delay + pause, " -> ".join(summary),
            )
        else:
            # Keep thread warm! Short natural 15-27s gap between waves of the SAME ongoing discussion
            pause = random.uniform(15.0, 27.0)
            self.next_guild_chat[guild_id] = now + delay + pause
            log.info(
                "[GuildLive <%s>(id=%d) W%d/%d%s next=%.0fs] %s",
                guild_name, guild_id, next_wave, thread["max_waves"],
                "+HUMAN" if thread["human_active"] else "",
                delay + pause, " -> ".join(summary),
            )
        return True

    def _tick_guild_chatter(self):
        now = time.monotonic()
        cur = self.conn().cursor()
        guilds = {}
        try:
            cur.execute(
                "SELECT g.guildid, g.name, c.guid, c.name "
                "FROM characters c "
                "JOIN acore_auth.account a ON a.id = c.account "
                "JOIN guild_member gm ON gm.guid = c.guid "
                "JOIN guild g ON g.guildid = gm.guildid "
                "WHERE c.online = 1 AND a.username NOT LIKE 'RNDBOT%%'"
            )
            for gid, gname, pguid, pname in cur.fetchall():
                rec = guilds.setdefault(gid, {"name": gname, "guids": [], "names": []})
                rec["guids"].append(pguid)
                rec["names"].append(pname)

            # Keep one recently active guild warm at low frequency, even between logins.
            online = set(guilds)
            if now >= self.next_idle_guild:
                self.next_idle_guild = now + random.uniform(55, 85)
                cur.execute(
                    "SELECT g.guildid, g.name FROM guild_member gm "
                    "JOIN guild g ON g.guildid=gm.guildid JOIN characters c ON c.guid=gm.guid "
                    "JOIN acore_auth.account a ON a.id=c.account "
                    "WHERE a.username NOT LIKE 'RNDBOT%' AND a.username<>'AHBOT' "
                    "GROUP BY g.guildid,g.name HAVING MAX(c.online)=0 "
                    "AND MAX(c.logout_time)>UNIX_TIMESTAMP()-86400 LIMIT 30"
                )
                _rows = list(cur.fetchall())
                idle = random.choice(_rows) if _rows else None
                if idle and idle[0] not in online:
                    gid, name = idle
                    guilds[gid] = {"name": name, "guids": [], "names": []}
                    self.next_guild_chat.setdefault(gid, now)

            # Real-time human guild-chat watcher: lock/extend thread immediately whenever a real player speaks!
            for gid, rec in guilds.items():
                cur.execute(
                    "SELECT id, speaker_name, message, UNIX_TIMESTAMP(created_at) "
                    "FROM llm_guild_session_history "
                    "WHERE guild_id = %s AND is_bot = 0 ORDER BY id DESC LIMIT 1",
                    (gid,),
                )
                hrow = cur.fetchone()
                if not hrow:
                    self.last_human_hist_id.setdefault(gid, 0)
                if hrow:
                    hid, hname, hmsg, hts = int(hrow[0]), str(hrow[1]), str(hrow[2]), float(hrow[3] or 0)
                    prev_hid = self.last_human_hist_id.get(gid)
                    if prev_hid is None:
                        # Initialize on startup without treating ancient history as a brand-new message
                        self.last_human_hist_id[gid] = hid
                        if (time.time() - hts) <= 90.0:
                            # Human spoke within last 90s before daemon restart — anchor active thread onto it!
                            self.guild_threads[gid] = {
                                "topic": f"顺着会友「{hname}」刚说的“{hmsg[:35]}”继续聊开和延伸",
                                "wave": 1,
                                "max_waves": 4,
                                "core_guids": [],
                                "all_guids": set(),
                                "human_active": True,
                                "last_human_name": hname,
                                "last_human_msg": hmsg,
                                "started_at": now,
                                "started_wall_ts": hts or time.time(),
                                "lines": [(hts or time.time(), hname, 0, hmsg)],
                            }
                    elif hid > prev_hid:
                        self.last_human_hist_id[gid] = hid
                        thread = self.guild_threads.get(gid)
                        if thread is None:
                            thread = {
                                "topic": f"顺着会友「{hname}」刚说的“{hmsg[:35]}”继续聊开和延伸",
                                "wave": 1,
                                "max_waves": 5,
                                "core_guids": [],
                                "all_guids": set(),
                                "human_active": True,
                                "last_human_name": hname,
                                "last_human_msg": hmsg,
                                "started_at": now,
                                "started_wall_ts": hts or time.time(),
                                "lines": [(hts or time.time(), hname, 0, hmsg)],
                            }
                            self.guild_threads[gid] = thread
                        else:
                            thread["human_active"] = True
                            thread["last_human_name"] = hname
                            thread["last_human_msg"] = hmsg
                            thread["max_waves"] = min(8, max(thread["max_waves"], thread["wave"] + 3))
                            thread.setdefault("lines", []).append((hts or time.time(), hname, 0, hmsg))
                        # Defer our follow-up wave 20-28s so PlayerReplies delivers instant 3-7s reaction first,
                        # then our thread engine seamlessly continues the debate instead of letting it die!
                        self.next_guild_chat[gid] = now + random.uniform(20.0, 28.0)
                        log.info(
                            "[GuildLive-HumanLock <%s>(id=%d)] Anchored thread (max_waves=%d) on %s: %s",
                            rec["name"], gid, thread["max_waves"], hname, hmsg[:50],
                        )
        finally:
            cur.close()

        for gid, rec in guilds.items():
            nxt = self.next_guild_chat.get(gid)
            if nxt is None:
                self.next_guild_chat[gid] = now + random.uniform(4.0, 8.0)
                continue
            if now >= nxt:
                ok = self._run_guild_chat_for_guild(gid, rec["name"], rec["guids"], rec["names"])
                if not ok:
                    self.next_guild_chat[gid] = time.monotonic() + random.uniform(12, 18)


    def _guild_loop(self):
        while not self.stop_event.is_set():
            try:
                self._tick_guild_chatter()
            except Exception:
                log.exception("Guild chat loop failed")
                self._conn = None
            self.stop_event.wait(2.0)

    def run(self):
        self.ensure_schema()
        self._clean_holds()
        self._recover_service_holds_on_startup()
        guild = WorldChatDaemon()
        guild.stop_event = self.stop_event
        threading.Thread(target=guild._guild_loop, name="guild-chat", daemon=True).start()
        for lane in range(2):
            worker = WorldChatDaemon()
            worker.direct_lane = lane
            worker.stop_event = self.stop_event
            worker.social_budget = self.social_budget
            self.direct_workers.append(worker)
            threading.Thread(target=worker._direct_loop, name=f"bot-life-{lane}", daemon=True).start()
        log.info(
            "Soulcore WorldChat v3.3 async world and guild workers started (100%% Real Commitments + AH Median) (LLM=%s, zones=%d, races=20, banter=ON, regulars=ON).",
            self.llm_cfg.get("LLMChatter.Model", "?"),
            len(ZONE_NAMES_ZH),
        )
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="world-banter") as self.banter_pool:
            self._world_loop()

    def _world_loop(self):
        while not self.stop_event.is_set():
            try:
                self._clean_holds()
                self.poll_inbox()
                self._finish_banter()
                now = time.monotonic()
                if now - getattr(self, "last_memory_sync", 0.0) >= 15.0:
                    self.last_memory_sync = now
                    self.sync_confirmed_memory_events()
                if now - getattr(self, "last_life_sync", 0.0) >= 20.0:
                    self.last_life_sync = now
                    self.sync_confirmed_life_events()
                for team in (0, 1):
                    if self.stop_event.is_set():
                        break
                    if now >= self.next_ambient[team]:
                        interval = world_interval_seconds()
                        self.next_ambient[team] = now + interval
                        self._pick_world_ambient(team)
            except Exception:
                log.exception("Main loop error; resetting DB conn")
                self._conn = None
                time.sleep(3)
            self.stop_event.wait(1.0)


def main():
    d = WorldChatDaemon()
    def _sig(*_):
        d.stop_event.set()
    signal.signal(signal.SIGTERM, _sig)
    signal.signal(signal.SIGINT, _sig)
    d.run()


if __name__ == "__main__":
    main()
