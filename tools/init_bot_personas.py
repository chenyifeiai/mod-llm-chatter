#!/usr/bin/env python3
"""Create and populate standalone `acore_characters.llm_bot_personas` table.

- Only touches random bots (`acore_auth.account.username LIKE 'RNDBOT%'`).
- Strictly preserves human accounts and AHBOT.
- Does NOT alter `characters`, `bot_social_profile`, or any existing table.
- Idempotent: uses INSERT IGNORE so re-running only fills newly created bots.
- Rollback: DROP TABLE acore_characters.llm_bot_personas; (or set
  LLMChatter.BotPersona.Enable = 0 in mod_llm_chatter.conf).
"""

import argparse
import hashlib
import os
import random
import sys
from collections import Counter

import mysql.connector


CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS `llm_bot_personas` (
  `bot_guid` int unsigned NOT NULL,
  `bot_name` varchar(64) NOT NULL,
  `archetype` varchar(24) NOT NULL,
  `archetype_label` varchar(32) NOT NULL,
  `schedule_type` varchar(24) NOT NULL,
  `schedule_label` varchar(32) NOT NULL,
  `jitter_weight` tinyint unsigned NOT NULL DEFAULT 100,
  `skill_tier` tinyint unsigned NOT NULL DEFAULT 2,
  `skill_label` varchar(16) NOT NULL,
  `sub_tags` varchar(128) NOT NULL,
  `speaking_style` varchar(255) NOT NULL,
  `source` varchar(24) NOT NULL DEFAULT 'soulcore_v1',
  `created_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `updated_at` timestamp NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`bot_guid`),
  KEY `idx_archetype` (`archetype`),
  KEY `idx_schedule` (`schedule_type`),
  KEY `idx_skill` (`skill_tier`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""

# Doubao 9-archetype distribution (sums to 100%)
ARCHETYPES = [
    (
        "dungeoneer",
        "五人本/日常党",
        20,
        [
            "讲话利索讲究效率，常提日常本、随机排本、求组缺T缺奶、快刷。",
            "务实派，聊五人本节奏、交日常、顺路逛拍卖行，偶尔催队友别磨蹭。",
            "热衷效率刷本，会提醒跳过没必要的怪，说话接地气。",
        ],
    ),
    (
        "raider",
        "团本核心",
        15,
        [
            "老练沉稳，会提合剂药水、修装备、集合石开荒、团本时间表。",
            "团队意识强，爱分析boss机制和站位，对开荒进度有追求。",
            "说话干脆像公会主力，偶尔吐槽团本灭团和药水涨价。",
        ],
    ),
    (
        "casual_collector",
        "休闲观光/成就收藏",
        15,
        [
            "佛系温和，喜欢聊坐骑、宠物、成就、钓鱼和艾泽拉斯风景。",
            "不卷装备，爱拍照站街看别人幻化，说话轻松友善。",
            "心态超好，灭团也不急，常在主城发呆顺便聊趣事。",
        ],
    ),
    (
        "pvper",
        "PvP战场/竞技场",
        12,
        [
            "好胜有火气，爱聊战场胜负、主城门口插旗、竞技场配合和韧性装备。",
            "反应快嘴上不饶人但不恶意骂人，常提排队等战场和荣誉点数。",
            "竞技心态强，会点评控制链和打断时机，聊起PVP就来劲。",
        ],
    ),
    (
        "leveler",
        "练级/小号党",
        10,
        [
            "带点萌新或小号气息，常问任务去哪交、哪里升级快、低级本有没有人。",
            "碎片时间上线，喜欢聊练级进度、刚学的新技能和换新蓝绿装。",
            "谦虚好奇，遇到热心老玩家会道谢，说话自然朴实。",
        ],
    ),
    (
        "crafter_gatherer",
        "专业/采集制造",
        10,
        [
            "勤快务实，爱聊采矿采药路线、被人抢点、搓药水附魔和日常CD。",
            "手艺人风格，常提材料价格、图纸收集、接单代工赚点零花钱。",
            "熟悉地图刷新点，会顺口提醒哪块矿草最近人多。",
        ],
    ),
    (
        "guild_elder",
        "社交挂机/公会老人",
        10,
        [
            "人缘好热心肠，常在主城或公会聊家常、带小号、答疑当气氛组。",
            "老服熟面孔口吻，说话随和爱接话，偶尔组织大家一起打本吹牛。",
            "佛系长挂机，看淡输赢，喜欢讲以前版本的老梗。",
        ],
    ),
    (
        "world_ganker",
        "野外PvP/红名党",
        5,
        [
            "带点江湖气和火药味，爱聊荆棘谷、加基森、冬拥湖野外遭遇和守点。",
            "爱蹲人也怕被反杀，偶尔嘴硬喊人来打群架，有野外老油条味。",
            "说话嚣张又好玩，聊起部落联盟恩怨很上头，但不爆粗骂脏话。",
        ],
    ),
    (
        "goblin_trader",
        "地精商人",
        3,
        [
            "满脑子生意经，常聊拍卖行扫货、压价节奏、囤材料和赚G心得。",
            "精明客气，爱喊收矿石草药布匹，偶尔吐槽行情被反扫。",
            "对物价极其敏感，团本日前后总会算计着涨价出货。",
        ],
    ),
]

SCHEDULES_BY_ARCHETYPE = {
    "raider": [("evening_worker", 65), ("night_owl", 20), ("weekend_gamer", 15)],
    "dungeoneer": [("evening_worker", 55), ("weekend_gamer", 25), ("short_burst", 20)],
    "pvper": [("evening_worker", 45), ("night_owl", 35), ("weekend_gamer", 20)],
    "world_ganker": [("night_owl", 40), ("evening_worker", 35), ("short_burst", 25)],
    "casual_collector": [("weekend_gamer", 40), ("early_bird", 30), ("short_burst", 30)],
    "leveler": [("short_burst", 50), ("weekend_gamer", 30), ("evening_worker", 20)],
    "goblin_trader": [("short_burst", 55), ("early_bird", 25), ("night_owl", 20)],
    "crafter_gatherer": [("early_bird", 40), ("evening_worker", 40), ("short_burst", 20)],
    "guild_elder": [("evening_worker", 50), ("weekend_gamer", 30), ("night_owl", 20)],
}

SCHEDULE_LABELS = {
    "early_bird": "早鸟党",
    "evening_worker": "晚间上班族",
    "night_owl": "夜猫子",
    "weekend_gamer": "周末党",
    "short_burst": "碎片时间党",
}

SKILL_LABELS = {
    1: "菜鸟",
    2: "普通",
    3: "熟练",
    4: "高手",
}

SKILL_WEIGHTS_BY_ARCHETYPE = {
    "raider": [(2, 10), (3, 45), (4, 45)],
    "dungeoneer": [(1, 10), (2, 40), (3, 35), (4, 15)],
    "pvper": [(2, 25), (3, 45), (4, 30)],
    "world_ganker": [(1, 15), (2, 35), (3, 35), (4, 15)],
    "casual_collector": [(1, 30), (2, 45), (3, 20), (4, 5)],
    "leveler": [(1, 45), (2, 40), (3, 12), (4, 3)],
    "goblin_trader": [(1, 20), (2, 45), (3, 25), (4, 10)],
    "crafter_gatherer": [(1, 15), (2, 50), (3, 25), (4, 10)],
    "guild_elder": [(1, 15), (2, 40), (3, 35), (4, 10)],
}

SUB_TAG_POOL = [
    "热心答疑", "爱吐槽", "佛系", "急性子", "话痨",
    "慢热", "幽默感强", "爱讲老梗", "精打细算", "护短",
    "谦虚", "爱凑热闹", "稳重", "好胜", "随性",
    "细节控", "爱钓鱼", "爱捡便宜", "讲义气", "爱发呆",
]


def load_mysql_env(path="/srv/wow/.mysql.env"):
    env = {}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip().strip('"').strip("'")
    return env


def weighted_choice(rng, pairs):
    total = sum(w for _, w in pairs)
    pick = rng.uniform(0, total)
    acc = 0.0
    for val, w in pairs:
        acc += w
        if pick <= acc:
            return val
    return pairs[-1][0]


def deterministic_rng(guid, name):
    digest = hashlib.sha256(f"soulcore_persona_v1:{guid}:{name}".encode("utf-8")).digest()
    return random.Random(int.from_bytes(digest[:8], "big"))


def build_archetype_assignments(bots, existing_arch_map):
    """Assign archetypes to hit exact Doubao percentage quotas across `bots`."""
    n = len(bots)
    quotas = {}
    allocated = 0
    for arch, _, pct, _ in ARCHETYPES:
        cnt = int(n * pct / 100)
        quotas[arch] = cnt
        allocated += cnt
    # Give rounding remainder to dungeoneer
    quotas["dungeoneer"] += n - allocated

    arch_meta = {a[0]: a for a in ARCHETYPES}
    assigned = {}
    remaining = []

    # First pass: honor matching archetypes from bot_social_profile where quota allows
    for bot_guid, bot_name in bots:
        social_arch = existing_arch_map.get(bot_guid, "unset")
        if social_arch in quotas and quotas[social_arch] > 0:
            assigned[bot_guid] = social_arch
            quotas[social_arch] -= 1
        else:
            remaining.append((bot_guid, bot_name))

    # Deterministic shuffle for remaining bots
    rng = random.Random(20261220)
    rng.shuffle(remaining)

    pool = []
    for arch, cnt in quotas.items():
        pool.extend([arch] * cnt)
    rng.shuffle(pool)

    for (bot_guid, _), arch in zip(remaining, pool):
        assigned[bot_guid] = arch

    return assigned, arch_meta


def print_report(cur):
    cur.execute("SELECT COUNT(*) FROM llm_bot_personas")
    total = cur.fetchone()[0]
    print(f"=== llm_bot_personas total: {total} ===")

    print("\n-- By archetype --")
    cur.execute(
        "SELECT archetype, archetype_label, COUNT(*) AS cnt "
        "FROM llm_bot_personas GROUP BY archetype, archetype_label ORDER BY cnt DESC"
    )
    for arch, label, cnt in cur.fetchall():
        pct = (cnt / total * 100) if total else 0
        print(f"  {arch:<18} {label:<16} {cnt:>5} ({pct:5.1f}%)")

    print("\n-- By schedule_type --")
    cur.execute(
        "SELECT schedule_type, schedule_label, COUNT(*) AS cnt "
        "FROM llm_bot_personas GROUP BY schedule_type, schedule_label ORDER BY cnt DESC"
    )
    for st, label, cnt in cur.fetchall():
        pct = (cnt / total * 100) if total else 0
        print(f"  {st:<18} {label:<14} {cnt:>5} ({pct:5.1f}%)")

    print("\n-- By skill_tier --")
    cur.execute(
        "SELECT skill_tier, skill_label, COUNT(*) AS cnt "
        "FROM llm_bot_personas GROUP BY skill_tier, skill_label ORDER BY skill_tier ASC"
    )
    for tier, label, cnt in cur.fetchall():
        pct = (cnt / total * 100) if total else 0
        print(f"  tier {tier} ({label:<4}) {cnt:>5} ({pct:5.1f}%)")

    print("\n-- Sample rows (5) --")
    cur.execute(
        "SELECT bot_guid, bot_name, archetype_label, schedule_label, skill_label, sub_tags, speaking_style "
        "FROM llm_bot_personas ORDER BY bot_guid ASC LIMIT 5"
    )
    for row in cur.fetchall():
        print(" ", row)

    print("\n-- Human/AHBOT safety check (should be 0) --")
    cur.execute(
        "SELECT COUNT(*) FROM llm_bot_personas p "
        "JOIN characters c ON c.guid = p.bot_guid "
        "JOIN acore_auth.account a ON a.id = c.account "
        "WHERE a.username NOT LIKE 'RNDBOT%'"
    )
    print(f"  non-RNDBOT rows in llm_bot_personas: {cur.fetchone()[0]}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report", action="store_true", help="Only print distribution report")
    parser.add_argument("--env", default="/srv/wow/.mysql.env")
    args = parser.parse_args()

    env = load_mysql_env(args.env)
    conn = mysql.connector.connect(
        host=env.get("MYSQL_HOST", "127.0.0.1"),
        port=int(env.get("MYSQL_PORT", "3306")),
        user=env["MYSQL_USER"],
        password=env["MYSQL_PASSWORD"],
        database="acore_characters",
        charset="utf8mb4",
        autocommit=False,
    )
    try:
        with conn.cursor() as cur:
            cur.execute(CREATE_TABLE_SQL)
            conn.commit()

            if args.report:
                print_report(cur)
                return

            # Fetch ONLY RNDBOT% characters
            cur.execute(
                "SELECT c.guid, c.name "
                "FROM characters c "
                "JOIN acore_auth.account a ON a.id = c.account "
                "WHERE a.username LIKE 'RNDBOT%' "
                "ORDER BY c.guid ASC"
            )
            bots = cur.fetchall()
            if not bots:
                print("ERROR: No RNDBOT% characters found!", file=sys.stderr)
                sys.exit(1)

            # Check already inserted
            cur.execute("SELECT bot_guid FROM llm_bot_personas")
            existing_ids = {r[0] for r in cur.fetchall()}

            # Read existing bot_social_profile archetypes/skill_tier if present
            existing_arch_map = {}
            existing_skill_map = {}
            cur.execute("SHOW TABLES LIKE 'bot_social_profile'")
            if cur.fetchone():
                cur.execute("SELECT bot_guid, archetype, skill_tier FROM bot_social_profile")
                for bguid, arch, stier in cur.fetchall():
                    if arch and arch != "unset":
                        existing_arch_map[bguid] = arch
                    if stier in (1, 2, 3, 4):
                        existing_skill_map[bguid] = int(stier)

            assigned, arch_meta = build_archetype_assignments(bots, existing_arch_map)

            rows_to_insert = []
            for bot_guid, bot_name in bots:
                if bot_guid in existing_ids:
                    continue
                arch = assigned[bot_guid]
                _, arch_label, _, styles = arch_meta[arch]
                rng = deterministic_rng(bot_guid, bot_name)
                schedule_type = weighted_choice(rng, SCHEDULES_BY_ARCHETYPE[arch])
                schedule_label = SCHEDULE_LABELS[schedule_type]
                jitter_weight = rng.randint(60, 140)
                skill_tier = existing_skill_map.get(bot_guid)
                if skill_tier is None:
                    skill_tier = weighted_choice(rng, SKILL_WEIGHTS_BY_ARCHETYPE[arch])
                skill_label = SKILL_LABELS[skill_tier]
                sub_tags = ",".join(rng.sample(SUB_TAG_POOL, 2))
                speaking_style = rng.choice(styles)
                rows_to_insert.append((
                    bot_guid, bot_name, arch, arch_label,
                    schedule_type, schedule_label, jitter_weight,
                    skill_tier, skill_label, sub_tags, speaking_style,
                    "soulcore_v1",
                ))

            if rows_to_insert:
                cur.executemany(
                    "INSERT IGNORE INTO llm_bot_personas ("
                    "bot_guid, bot_name, archetype, archetype_label, "
                    "schedule_type, schedule_label, jitter_weight, "
                    "skill_tier, skill_label, sub_tags, speaking_style, source"
                    ") VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    rows_to_insert,
                )
                conn.commit()
                print(f"Inserted {cur.rowcount} new bot persona rows (skipped {len(existing_ids)} existing).")
            else:
                print(f"All {len(bots)} RNDBOT characters already have persona rows.")

            print_report(cur)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
