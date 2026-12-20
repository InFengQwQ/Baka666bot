from __future__ import annotations

import hashlib
import json
from collections.abc import Awaitable, Callable
from typing import Any

import httpx


MESSAGE_CLAIM_URL = "https://malody.top/api/malody/bot/message-claim"
_UPDATE_COMMANDS = {
    "检查更新": "check",
    "checkupdate": "check",
    "手动更新": "apply",
    "manualupdate": "apply",
}


class MessageClaimUnavailable(RuntimeError):
    pass


def _digest(parts: list[Any]) -> str:
    value = json.dumps(parts, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def message_claim_payload(bot_id: str, event: Any) -> dict[str, str]:
    group_id = str(event.group_id)
    user_id = str(event.user_id)
    event_time = int(event.time)
    message_id = getattr(event, "message_id", None)
    sequence = getattr(event, "real_seq", None)
    original_message = getattr(event, "original_message", None)
    if original_message is None:
        original_message = event.get_message()
    if message_id is not None and str(message_id).isdigit() and int(message_id) > 0:
        identity = [group_id, user_id, "message_id", str(message_id)]
        identity_kind = "sequence"
    elif sequence is not None and str(sequence).isdigit() and int(sequence) > 0:
        identity = [group_id, user_id, event_time, "sequence", str(sequence)]
        identity_kind = "sequence"
    else:
        identity = [group_id, user_id, event_time, "message", str(original_message)]
        identity_kind = "fingerprint"

    payload = {
        "message_key": _digest(identity),
        "bot_id": str(bot_id),
        "identity_kind": identity_kind,
    }
    command = event.get_plaintext().lstrip().split(maxsplit=1)[0].lstrip("/").lower()
    action = _UPDATE_COMMANDS.get(command)
    if action:
        payload["update_scope"] = _digest([group_id, user_id])
        payload["update_action"] = action
    return payload


async def _post_claim(payload: dict[str, str]) -> dict[str, Any]:
    async with httpx.AsyncClient() as client:
        response = await client.post(MESSAGE_CLAIM_URL, json=payload)
        response.raise_for_status()
        return response.json()


async def claim_egg_message(
    bot_id: str,
    event: Any,
    *,
    request: Callable[[dict[str, str]], Awaitable[dict[str, Any]]] | None = None,
) -> bool:
    try:
        response = await (request or _post_claim)(message_claim_payload(bot_id, event))
        claimed = response["data"]["claimed"]
        if response.get("success") is not True or not isinstance(claimed, bool):
            raise ValueError("Invalid message claim response")
        return claimed
    except (httpx.HTTPError, OSError, KeyError, TypeError, ValueError) as error:
        raise MessageClaimUnavailable("Shared message coordination is unavailable") from error
