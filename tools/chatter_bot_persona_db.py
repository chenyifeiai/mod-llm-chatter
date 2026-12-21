"""Soulcore Bot Persona Archive reader for wow-llm-bridge.

Reads the standalone `acore_characters.llm_bot_personas` table into an
in-memory cache so every chatter channel (General, Party, Guild, Raid,
Battleground, Proximity) reflects each bot's permanent archetype,
schedule habit, skill tier, sub-tags, and speaking style with zero
per-message DB overhead.

Disabled by default unless `configure(config)` is called with
`LLMChatter.BotPersona.Enable = 1`.
"""

import logging
import threading
import time
from typing import Dict, Optional

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_enabled: bool = False
_config: Optional[dict] = None
_cache_ttl: float = 300.0
_last_loaded_at: float = 0.0
_by_name: Dict[str, dict] = {}
_by_guid: Dict[int, dict] = {}


def is_enabled() -> bool:
    return _enabled


def configure(config: Optional[dict]) -> bool:
    """Configure the bot persona archive from parsed mod_llm_chatter.conf."""
    global _enabled, _config, _cache_ttl, _last_loaded_at
    cfg = config or {}
    enabled_raw = str(cfg.get("LLMChatter.BotPersona.Enable", "0")).strip().lower()
    _enabled = enabled_raw in ("1", "true", "yes", "on")
    _config = cfg
    try:
        _cache_ttl = max(30.0, float(cfg.get("LLMChatter.BotPersona.CacheTtlSeconds", 300)))
    except (TypeError, ValueError):
        _cache_ttl = 300.0
    _last_loaded_at = 0.0

    if not _enabled:
        logger.info("[BotPersona] Disabled by config.")
        return False

    count = reload_cache(force=True)
    logger.info(
        "[BotPersona] Backend enabled (loaded=%d, ttl=%.0fs)",
        count,
        _cache_ttl,
    )
    return count > 0


def reload_cache(force: bool = False) -> int:
    """Load/refresh `llm_bot_personas` into memory."""
    global _last_loaded_at, _by_name, _by_guid
    if not _enabled or _config is None:
        return 0
    now = time.monotonic()
    if not force and _by_name and (now - _last_loaded_at) < _cache_ttl:
        return len(_by_name)

    with _lock:
        now = time.monotonic()
        if not force and _by_name and (now - _last_loaded_at) < _cache_ttl:
            return len(_by_name)
        db = None
        cursor = None
        try:
            from chatter_db import get_db_connection
            db = get_db_connection(_config)
            cursor = db.cursor()
            cursor.execute(
                "SELECT bot_guid, bot_name, archetype, archetype_label, "
                "schedule_type, schedule_label, skill_tier, skill_label, "
                "sub_tags, speaking_style "
                "FROM llm_bot_personas"
            )
            new_by_name: Dict[str, dict] = {}
            new_by_guid: Dict[int, dict] = {}
            for row in cursor.fetchall():
                rec = {
                    "guid": int(row[0]),
                    "name": str(row[1]),
                    "archetype": str(row[2]),
                    "archetype_label": str(row[3]),
                    "schedule_type": str(row[4]),
                    "schedule_label": str(row[5]),
                    "skill_tier": int(row[6]),
                    "skill_label": str(row[7]),
                    "sub_tags": str(row[8]),
                    "speaking_style": str(row[9]),
                }
                new_by_guid[rec["guid"]] = rec
                key = rec["name"].strip().casefold()
                if key:
                    new_by_name[key] = rec
            _by_guid = new_by_guid
            _by_name = new_by_name
            _last_loaded_at = time.monotonic()
            return len(_by_name)
        except Exception:
            logger.error("[BotPersona] Failed to load llm_bot_personas", exc_info=True)
            _last_loaded_at = time.monotonic()
            return len(_by_name)
        finally:
            if cursor is not None:
                try:
                    cursor.close()
                except Exception:
                    pass
            if db is not None:
                try:
                    db.close()
                except Exception:
                    pass


def get_bot_persona(bot_name: str = "", bot_guid: int = 0) -> Optional[dict]:
    """Return cached persona record for a bot, or None if disabled/missing."""
    if not _enabled:
        return None
    if not _by_name or (time.monotonic() - _last_loaded_at) >= _cache_ttl:
        reload_cache(force=False)
    try:
        guid = int(bot_guid or 0)
    except (TypeError, ValueError):
        guid = 0
    if guid and guid in _by_guid:
        return _by_guid[guid]
    key = str(bot_name or "").strip().casefold()
    if key:
        return _by_name.get(key)
    return None


def format_persona_line(bot_name: str = "", bot_guid: int = 0) -> str:
    """Format a compact single-speaker prompt line for `build_persona_block`."""
    rec = get_bot_persona(bot_name=bot_name, bot_guid=bot_guid)
    if not rec:
        return ""
    return (
        f"Your player archetype: {rec['archetype_label']} "
        f"(作息: {rec['schedule_label']}, 水平: {rec['skill_label']}, "
        f"性格标签: {rec['sub_tags']}). "
        f"Style hint: {rec['speaking_style']} 国服玩家公频真实口吻：极简短句(严格8-28字，禁止写散文或长段回忆)，少用逗号句号多用空格或口语词(来个T/差1奶/有人组吗/刚被守了/顺路)，禁止写攻略小作文，1-59级低级图绝对不要提满级日常任务。"
    )


def format_cast_snippet(bot_name: str = "", bot_guid: int = 0) -> str:
    """Format a terse multi-speaker snippet for `build_cast_lines`."""
    rec = get_bot_persona(bot_name=bot_name, bot_guid=bot_guid)
    if not rec:
        return ""
    return (
        f"archetype: {rec['archetype_label']} "
        f"[{rec['skill_label']}/{rec['schedule_label']}/{rec['sub_tags']}]"
    )
