from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from typing import Any

import aiosqlite

CLAIM_TTL_SECONDS = 120
FINGERPRINT_TTL_SECONDS = 3


def _digest(identity: list[Any]) -> str:
    encoded = json.dumps(identity, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _cache_root() -> Path:
    configured_root = os.environ.get("BAKA666BOT_CACHE_ROOT")
    if configured_root:
        return Path(configured_root)
    if os.name == "nt" and Path("G:/").is_dir():
        return Path("G:/CodexCache/Baka666Bot")
    return Path(tempfile.gettempdir()) / "baka666bot"


def _message_keys(event: Any) -> list[tuple[str, int]]:
    group_id = str(event.group_id)
    candidates: list[tuple[str, int]] = []
    sequence = getattr(event, "real_seq", None)
    if sequence is not None and str(sequence).isdigit() and int(sequence) > 0:
        identity = [group_id, "sequence", str(sequence)]
        candidates.append((_digest(identity), CLAIM_TTL_SECONDS))
    message_id = getattr(event, "message_id", None)
    if message_id is not None and str(message_id).lstrip("-").isdigit():
        identity = [group_id, "message_id", str(message_id)]
        candidates.append((_digest(identity), CLAIM_TTL_SECONDS))
    original_message = getattr(event, "original_message", None)
    if original_message is None:
        original_message = event.get_message()
    fingerprint = [
        group_id,
        str(event.user_id),
        int(event.time),
        "message",
        str(original_message),
    ]
    candidates.append((_digest(fingerprint), FINGERPRINT_TTL_SECONDS))
    return list(dict.fromkeys(candidates))


async def claim_egg_message(event: Any) -> bool:
    state_directory = _cache_root() / "state"
    state_directory.mkdir(parents=True, exist_ok=True)
    database_path = state_directory / "free-egg-message-claims.sqlite3"
    now = int(time.time())
    candidates = _message_keys(event)
    async with aiosqlite.connect(database_path, timeout=10) as database:
        await database.execute("PRAGMA busy_timeout = 10000")
        await database.execute(
            "CREATE TABLE IF NOT EXISTS message_claims ("
            "message_key TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)"
        )
        await database.execute("BEGIN IMMEDIATE")
        await database.execute("DELETE FROM message_claims WHERE expires_at <= ?", (now,))
        placeholders = ",".join("?" for _ in candidates)
        existing_cursor = await database.execute(
            f"SELECT 1 FROM message_claims WHERE message_key IN ({placeholders}) LIMIT 1",
            tuple(key for key, _ in candidates),
        )
        existing = await existing_cursor.fetchone()
        if existing:
            await database.commit()
            return False
        await database.executemany(
            "INSERT INTO message_claims (message_key, expires_at) VALUES (?, ?)",
            [(key, now + ttl) for key, ttl in candidates],
        )
        await database.commit()
        return True
