"""OpenViking long-term Markdown + vector recall backend for Soulcore bots.

Pure Python stdlib client talking to the local reverse-tunneled OpenViking
HTTP server (default http://127.0.0.1:11933).

Design goals:
- Disabled by default unless configure(config) enables it (keeps unit tests
  100% offline and deterministic).
- On-demand directory creation: only creates viking://.../<bot>/<player>
  namespaces when a bot actually interacts with a real player.
- Strict per-bot + per-player isolation on both write and recall.
- Filters out OpenViking's synthetic .abstract.md / .overview.md files.
- Never raises into the bridge loop; falls back cleanly to MySQL on error.
"""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

logger = logging.getLogger(__name__)

DEFAULT_BASE_URL = "http://127.0.0.1:11933"
DEFAULT_API_KEY_FILE = "/srv/wow/etc/openviking.key"
DEFAULT_ROOT_URI = "viking://user/chenyifei/memories/soulcore"
DEFAULT_MIN_SCORE = 0.66
DEFAULT_TIMEOUT_SECONDS = 3.0

_state_lock = threading.Lock()
_state = {
    "enabled": False,
    "base_url": DEFAULT_BASE_URL,
    "api_key": "",
    "api_key_file": DEFAULT_API_KEY_FILE,
    "root_uri": DEFAULT_ROOT_URI,
    "min_score": DEFAULT_MIN_SCORE,
    "timeout": DEFAULT_TIMEOUT_SECONDS,
}
_created_dirs = set()
_dirs_lock = threading.Lock()
_write_executor = ThreadPoolExecutor(
    max_workers=2,
    thread_name_prefix="ov-mem",
)


def _truthy(val) -> bool:
    return str(val or "").strip().lower() in ("1", "true", "yes", "on")


def _read_key_file(path: str) -> str:
    if not path:
        return ""
    try:
        with open(path, "r", encoding="utf-8") as f:
            return f.read().strip()
    except OSError as exc:
        logger.warning(
            "[OpenViking] Cannot read api key file %s: %s", path, exc
        )
        return ""


def _build_cfg(config) -> dict:
    base_url = str(
        config.get("LLMChatter.Memory.OpenViking.BaseUrl", DEFAULT_BASE_URL)
    ).strip().rstrip("/")
    key_file = str(
        config.get(
            "LLMChatter.Memory.OpenViking.ApiKeyFile",
            DEFAULT_API_KEY_FILE,
        )
    ).strip()
    root_uri = str(
        config.get("LLMChatter.Memory.OpenViking.RootUri", DEFAULT_ROOT_URI)
    ).strip().rstrip("/")
    try:
        min_score = float(
            config.get(
                "LLMChatter.Memory.OpenViking.MinScore",
                DEFAULT_MIN_SCORE,
            )
        )
    except (TypeError, ValueError):
        min_score = DEFAULT_MIN_SCORE
    try:
        timeout = float(
            config.get(
                "LLMChatter.Memory.OpenViking.TimeoutSeconds",
                DEFAULT_TIMEOUT_SECONDS,
            )
        )
    except (TypeError, ValueError):
        timeout = DEFAULT_TIMEOUT_SECONDS
    api_key = _read_key_file(key_file)
    enabled = _truthy(
        config.get("LLMChatter.Memory.OpenViking.Enable", "0")
    ) and bool(api_key)
    return {
        "enabled": enabled,
        "base_url": base_url or DEFAULT_BASE_URL,
        "api_key": api_key,
        "api_key_file": key_file,
        "root_uri": root_uri or DEFAULT_ROOT_URI,
        "min_score": min_score,
        "timeout": max(0.5, timeout),
    }


def configure(config) -> bool:
    """Configure runtime OpenViking state from parsed mod_llm_chatter.conf."""
    if not config:
        with _state_lock:
            _state["enabled"] = False
        return False
    cfg = _build_cfg(config)
    with _state_lock:
        _state.update(cfg)
    if cfg["enabled"]:
        logger.info(
            "[OpenViking] Backend enabled: base=%s root=%s min_score=%.2f timeout=%.1fs",
            cfg["base_url"],
            cfg["root_uri"],
            cfg["min_score"],
            cfg["timeout"],
        )
    else:
        want = _truthy(config.get("LLMChatter.Memory.OpenViking.Enable", "0"))
        if want and not cfg["api_key"]:
            logger.warning(
                "[OpenViking] Enabled in config but API key could not be loaded from %s; staying disabled.",
                cfg["api_key_file"],
            )
    return cfg["enabled"]


def _resolve_cfg(config=None) -> dict:
    with _state_lock:
        current = dict(_state)
    if current["enabled"]:
        return current
    if config and _truthy(
        config.get("LLMChatter.Memory.OpenViking.Enable", "0")
    ):
        return _build_cfg(config)
    return current


def is_enabled(config=None) -> bool:
    return bool(_resolve_cfg(config).get("enabled"))


def _request_json(cfg, method, path, body=None, params=None, timeout=None):
    url = cfg["base_url"] + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    headers = {"X-API-Key": cfg["api_key"]}
    data = None
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json; charset=utf-8"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout or cfg["timeout"]) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return resp.status, (json.loads(raw) if raw else {})


def _pair_dir(cfg, bot_guid, player_guid) -> str:
    return f"{cfg['root_uri']}/bot_{int(bot_guid)}/player_{int(player_guid)}"


def _ensure_pair_dir(cfg, bot_guid, player_guid) -> str:
    bot_dir = f"{cfg['root_uri']}/bot_{int(bot_guid)}"
    pair_dir = f"{bot_dir}/player_{int(player_guid)}"
    for uri in (cfg["root_uri"], bot_dir, pair_dir):
        with _dirs_lock:
            if uri in _created_dirs:
                continue
        try:
            _request_json(cfg, "POST", "/api/v1/fs/mkdir", {"uri": uri})
            with _dirs_lock:
                _created_dirs.add(uri)
        except urllib.error.HTTPError as exc:
            body = ""
            try:
                body = exc.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            if exc.code in (400, 409) and "exist" in body.lower():
                with _dirs_lock:
                    _created_dirs.add(uri)
            else:
                raise
    return pair_dir


def _to_iso_utc(created_at=None) -> str:
    if isinstance(created_at, datetime):
        dt = created_at
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if isinstance(created_at, (int, float)):
        return datetime.fromtimestamp(created_at, tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    if isinstance(created_at, str) and created_at.strip():
        return created_at.strip()
    return datetime.now(tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _format_memory_md(
    bot_guid,
    player_guid,
    memory_type,
    memory_text,
    mood="",
    zone_name="",
    companions="",
    created_iso=None,
) -> str:
    lines = [
        f"# 记忆：{memory_type}",
        f"- 时间：{created_iso or _to_iso_utc()}",
        f"- 角色：{int(bot_guid)} / 玩家：{int(player_guid)}",
    ]
    if zone_name:
        lines.append(f"- 地点：{zone_name}")
    if mood:
        lines.append(f"- 情绪：{mood}")
    if companions:
        lines.append(f"- 同伴：{companions}")
    return "\n".join(lines) + "\n\n" + str(memory_text or "").strip() + "\n"


def _safe_slug(memory_type: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(memory_type or "mem")).strip("_")
    return slug[:32] or "mem"


def write_memory_sync(
    bot_guid,
    player_guid,
    memory_type,
    memory_text,
    mood="",
    zone_name="",
    companions="",
    row_id=None,
    created_at=None,
    wait=False,
    config=None,
):
    """Write a single structured .md memory to OpenViking under bot/player isolation."""
    cfg = _resolve_cfg(config)
    if not cfg.get("enabled"):
        return None
    text = str(memory_text or "").strip()
    if not text or not bot_guid or not player_guid:
        return None
    try:
        pair_dir = _ensure_pair_dir(cfg, bot_guid, player_guid)
        created_iso = _to_iso_utc(created_at)
        if memory_type == "first_meeting":
            uri = f"{pair_dir}/first_meeting.md"
        else:
            ts = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S")
            suffix = str(row_id) if row_id is not None else uuid.uuid4().hex[:8]
            uri = f"{pair_dir}/{ts}_{_safe_slug(memory_type)}_{suffix}.md"
        content = _format_memory_md(
            bot_guid=bot_guid,
            player_guid=player_guid,
            memory_type=memory_type,
            memory_text=text,
            mood=mood,
            zone_name=zone_name,
            companions=companions,
            created_iso=created_iso,
        )
        req_timeout = max(cfg["timeout"], 10.0 if wait else cfg["timeout"])
        _request_json(
            cfg,
            "POST",
            "/api/v1/content/write",
            {
                "uri": uri,
                "content": content,
                "mode": "replace",
                "wait": bool(wait),
                "processing_mode": "vectors_only",
                "tags": [
                    f"bot:{int(bot_guid)}",
                    f"player:{int(player_guid)}",
                    f"type:{_safe_slug(memory_type)}",
                ],
            },
            timeout=req_timeout,
        )
        return uri
    except Exception as exc:
        logger.warning(
            "[OpenViking] Write failed for bot=%s player=%s type=%s: %s",
            bot_guid,
            player_guid,
            memory_type,
            exc,
        )
        return None


def enqueue_memory_write(**kwargs) -> None:
    """Fire-and-forget background write so game chat replies are never blocked."""
    if not is_enabled(kwargs.get("config")):
        return
    try:
        _write_executor.submit(write_memory_sync, **kwargs)
    except Exception as exc:
        logger.warning("[OpenViking] Failed to enqueue write: %s", exc)


def _age_label_from_iso(iso_text: str) -> str:
    if not iso_text:
        return ""
    try:
        cleaned = iso_text.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(cleaned)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        secs = max(0, int((datetime.now(tz=timezone.utc) - dt).total_seconds()))
    except Exception:
        return ""
    if secs < 300:
        return "just now"
    if secs < 3600:
        return f"{secs // 60}m ago"
    if secs < 86400:
        return f"{secs // 3600}h ago"
    days = secs // 86400
    if days == 1:
        return "yesterday"
    return f"{days}d ago"


def _extract_body_and_age(raw_md: str):
    text = str(raw_md or "").strip()
    if not text:
        return "", ""
    time_match = re.search(r"^- 时间：([^\n]+)", text, flags=re.MULTILINE)
    age = _age_label_from_iso(time_match.group(1)) if time_match else ""
    if "\n\n" in text:
        body = text.split("\n\n", 1)[1].strip()
    else:
        body = text
    return body, age


def recall_memories(
    bot_guid,
    player_guid,
    query_text=None,
    count=3,
    exclude_first_meeting=False,
    zone_name=None,
    present=None,
    config=None,
):
    """Vector-recall isolated .md memories for a single (bot, player) pair."""
    cfg = _resolve_cfg(config)
    if not cfg.get("enabled") or not bot_guid or not player_guid or int(count or 0) <= 0:
        return []
    pair_dir = _pair_dir(cfg, bot_guid, player_guid)
    parts = []
    if query_text and str(query_text).strip():
        parts.append(str(query_text).strip()[:200])
    if zone_name and (not parts or len(parts[0]) < 8):
        parts.append(str(zone_name).strip())
    if present and not parts:
        names = [str(n).strip() for n in present if n][:4]
        if names:
            parts.append(" ".join(names))
    query = " ".join(parts).strip() or "共同冒险的回忆"

    try:
        _, payload = _request_json(
            cfg,
            "POST",
            "/api/v1/search/find",
            {
                "query": query,
                "target_uri": pair_dir,
                "limit": max(int(count) * 3, 8),
                "read_content": True,
            },
        )
    except Exception as exc:
        logger.warning(
            "[OpenViking] Recall failed for bot=%s player=%s: %s",
            bot_guid,
            player_guid,
            exc,
        )
        return []

    result = payload.get("result") or {}
    candidates = []
    for bucket in ("memories", "resources"):
        for item in result.get(bucket) or []:
            if not isinstance(item, dict):
                continue
            uri = str(item.get("uri") or "")
            if not uri.startswith(pair_dir + "/"):
                continue
            if not uri.endswith(".md"):
                continue
            base = uri.rsplit("/", 1)[-1]
            if base in (".abstract.md", ".overview.md"):
                continue
            if exclude_first_meeting and base == "first_meeting.md":
                continue
            score = item.get("score")
            if isinstance(score, (int, float)) and score < cfg["min_score"]:
                continue
            content = item.get("content") or ""
            body, age = _extract_body_and_age(content)
            if not body:
                continue
            candidates.append((float(score or 0.0), body, age))

    candidates.sort(key=lambda x: x[0], reverse=True)
    seen = set()
    out = []
    for _, body, age in candidates:
        if body in seen:
            continue
        seen.add(body)
        out.append(f"({age}) {body}" if age else body)
        if len(out) >= int(count):
            break
    return out
