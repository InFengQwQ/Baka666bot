from __future__ import annotations

import asyncio
import base64
import importlib
import io
import json
import mimetypes
import os
import re
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse
from uuid import uuid4

import aiohttp
from nonebot import get_driver, logger
from nonebot.adapters.onebot.v11 import (
    Adapter as OneBotAdapter,
    Bot as OneBotBot,
    Message as OneBotMessage,
    MessageSegment as OneBotMessageSegment,
    PrivateMessageEvent,
)
from nonebot.adapters.onebot.v11.event import Reply, Sender
from nonebot.exception import IgnoredException, StopPropagation
from nonebot.matcher import Matcher
from nonebot.message import check_and_run_matcher, run_preprocessor
from nonebot.rule import TrieRule

from .web_context import WebTaskContext, current_web_task


def _setting(name: str, default: Any) -> Any:
    value = os.getenv(name)
    if value is not None:
        return value
    try:
        return getattr(get_driver().config, name.lower(), default)
    except Exception:
        return default


WEB_BASE_URL = str(_setting("BAKA666_WEB_URL", "https://malody.top")).rstrip("/")
API_BASE_URL = f"{WEB_BASE_URL}/api/baka666bot"
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_FILES_PER_TASK = 4
MAX_TASK_FILE_BYTES = MAX_FILE_BYTES * MAX_FILES_PER_TASK
MAX_WEB_REWORK_ARCHIVE_BYTES = 128 * 1024 * 1024
MAX_WEB_REWORK_ARCHIVE_ENTRIES = 512
MAX_WEB_REWORK_ARCHIVE_DEPTH = 2
MAX_WEB_REWORK_BEATMAPS = 20
_REWORK_CHART_SUFFIXES = frozenset(
    {
        ".vos", ".vow", ".1", ".bms", ".bme", ".bml", ".pms", ".dtx",
        ".msd", ".ssq", ".sm", ".sma", ".ssc", ".sdf", ".dwi", ".pt",
        ".ksf", ".ucs", ".dance", ".tja", ".ojn", ".xml", ".vox", ".ksh",
        ".imd", ".mde", ".txt", ".json", ".mid", ".aff", ".drb",
        ".mmg", ".mst",
    }
)
MAX_WEB_TASK_RUNTIME_SECONDS = 180
MAX_WEB_SHUTDOWN_DRAIN_SECONDS = 30
_worker_task: asyncio.Task | None = None
_worker_websocket: aiohttp.ClientWebSocketResponse | None = None
_web_worker_stopping = False
_web_matchers: dict[type[Matcher], str] | None = None


def _enabled() -> bool:
    return str(_setting("BAKA666_WEB_ENABLED", "true")).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _websocket_url() -> str:
    parsed = urlparse(WEB_BASE_URL)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("BAKA666_WEB_URL must be an HTTPS origin")
    return f"wss://{parsed.netloc}/api/baka666bot/worker"


def _safe_name(value: Any, fallback: str = "file.bin") -> str:
    name = Path(str(value or fallback)).name
    cleaned = "".join(
        character
        for character in name
        if character.isalnum() or character in " ._-()[]"
    ).strip()
    return cleaned[:160] or fallback


def _synthetic_user_id() -> int:
    reserved = {
        str(user_id)
        for user_id in getattr(get_driver().config, "superusers", set())
    }
    while True:
        user_id = uuid4().int % (2_147_483_647 - 1001) + 1001
        if str(user_id) not in reserved:
            return user_id


def _path_from_source(value: Any) -> Path | None:
    if isinstance(value, os.PathLike):
        candidate = Path(value)
    elif isinstance(value, str):
        if len(value) >= 3 and value[1] == ":" and value[2] in {"\\", "/"}:
            candidate = Path(value)
            return candidate if candidate.is_file() else None
        parsed = urlparse(value)
        if parsed.scheme == "file":
            raw_path = unquote(parsed.path)
            if len(raw_path) >= 3 and raw_path[0] == "/" and raw_path[2] == ":":
                raw_path = raw_path[1:]
            candidate = Path(raw_path)
        elif parsed.scheme:
            return None
        else:
            candidate = Path(value)
    else:
        return None
    return candidate if candidate.is_file() else None


def _get_web_matchers() -> dict[type[Matcher], str]:
    global _web_matchers
    if _web_matchers is None:
        search = importlib.import_module(
            "src.plugins.Malody_toolkit.malody_search_chart"
        )
        rank = importlib.import_module("src.plugins.Malody_toolkit.malody_rank")
        top = importlib.import_module("src.plugins.Malody_toolkit.malody_top100")
        rework = importlib.import_module(
            "src.plugins.nonebot-plugin-for-osumania4k."
            "nonebot_plugin_rework.handler"
        )
        conversion = importlib.import_module("src.plugins.Malody_toolkit.ma2om")
        replay_conversion = importlib.import_module(
            "src.plugins.Malody_toolkit.mrv2mr_cmd"
        )
        tojack = importlib.import_module("src.plugins.Malody_toolkit.tojack_plugin")
        osu_to_malody = importlib.import_module("src.plugins.Malody_toolkit.om2ma")
        malody_commands = importlib.import_module(
            "src.plugins.MalodyVClientPlugin.matcher.ma"
        )
        _web_matchers = {
            matcher: name
            for matcher, name in (
                (search.sm, "sm"),
                (rank.rank_cmd, "rank"),
                (top.exptop_cmd, "exptop"),
                (top.mmtop_cmd, "mmtop"),
                (rework.rework2, "rework"),
                (conversion.ma2om, "ma2om"),
                (osu_to_malody.om2ma, "om2ma"),
                (replay_conversion.mrv2mr_cmd, "mrv2mr"),
                (tojack.tojack, "tojack"),
                (malody_commands.ma_cmd, "ma"),
            )
        }
    return _web_matchers


def _is_allowed_web_matcher(matcher: Matcher) -> bool:
    return matcher.__class__ in _get_web_matchers()


def _normalize_web_rework_command(event: PrivateMessageEvent) -> None:
    for segment in event.message:
        if segment.type != "text":
            continue
        text = str(segment.data.get("text", ""))
        normalized = re.sub(
            r"^([/!])rework2(?=\s|$)",
            r"\1rework",
            text,
            count=1,
            flags=re.IGNORECASE,
        )
        if normalized != text:
            segment.data["text"] = normalized
            event.raw_message = event.message.extract_plain_text()
            event.original_message = OneBotMessage(event.message)
            return


def _event_file_segments(event: PrivateMessageEvent) -> list[Any]:
    files = [
        segment
        for segment in event.get_message()
        if getattr(segment, "type", None) == "file"
    ]
    if event.reply is not None:
        files.extend(
            segment
            for segment in event.reply.message
            if getattr(segment, "type", None) == "file"
        )
    return files


def _validate_web_rework_archive(path: Path) -> None:
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("Rework 网页附件超过单文件大小限制")

    entry_count = 0
    total_uncompressed_bytes = 0
    beatmap_count = 0

    def scan(data: bytes, depth: int) -> None:
        nonlocal entry_count, total_uncompressed_bytes, beatmap_count
        if depth > MAX_WEB_REWORK_ARCHIVE_DEPTH:
            raise ValueError("Rework 压缩包嵌套层数超过网页处理上限")
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                for item in archive.infolist():
                    if item.is_dir() or item.filename.startswith("__MACOSX"):
                        continue
                    entry_count += 1
                    total_uncompressed_bytes += item.file_size
                    if (
                        entry_count > MAX_WEB_REWORK_ARCHIVE_ENTRIES
                        or total_uncompressed_bytes > MAX_WEB_REWORK_ARCHIVE_BYTES
                    ):
                        raise ValueError("Rework 压缩包超过网页处理上限")
                    suffix = Path(item.filename).suffix.lower()
                    if suffix in {".osu", ".mc"} | _REWORK_CHART_SUFFIXES:
                        beatmap_count += 1
                        if beatmap_count > MAX_WEB_REWORK_BEATMAPS:
                            raise ValueError("Rework 谱面数量超过网页处理上限")
                    if suffix in {".zip", ".osz", ".mcz"}:
                        scan(archive.read(item), depth + 1)
        except zipfile.BadZipFile as exc:
            raise ValueError("Rework 网页附件不是有效的压缩包") from exc

    scan(path.read_bytes(), 0)


async def _validate_web_task_matcher(
    event: PrivateMessageEvent,
    command_name: str,
) -> None:
    if command_name in {"sm", "rank", "exptop", "mmtop"}:
        if _event_file_segments(event):
            raise ValueError("Malody 查询命令不接受附件")
        return

    text = event.get_plaintext().strip()
    command_patterns = {
        "rework": r"[/!]?rework2?",
        "ma2om": r"[/!]?(?:ma2om|ma2osu|mc2osu|mc2om)",
        "om2ma": r"[/!]?(?:om2ma|osu2mc|osu2ma|om2mc)",
        "mrv2mr": r"[/!]?mrv2mr",
        "tojack": r"[/!]?tojack(?:\s+(\d+))?",
    }
    if command_name == "ma":
        ma_prefix = r"[/!]?(?:ma|malody)"
        create_chart_pattern = rf"{ma_prefix}\s+createchart(?:\s+\S+){{4,6}}"
        create_song_pattern = rf"{ma_prefix}\s+createsong\s+\S+\s+.+"
        if not (
            re.fullmatch(create_chart_pattern, text, re.IGNORECASE)
            or re.fullmatch(create_song_pattern, text, re.IGNORECASE)
        ):
            raise ValueError("网页 Malody 命令仅开放创建谱面和创建歌曲")
        files = _event_file_segments(event)
        if files:
            raise ValueError("此 Malody 创建命令仅创建资料，不接受附件")
        return
    pattern = command_patterns[command_name]
    if not re.fullmatch(pattern, text, re.IGNORECASE):
        raise ValueError("网页文件工具不接受额外命令参数")
    if command_name == "tojack":
        match = re.fullmatch(pattern, text, re.IGNORECASE)
        if match and match.group(1) and not 1 <= int(match.group(1)) <= 10000:
            raise ValueError("tojack 参数必须在 1 到 10000 之间")

    files = _event_file_segments(event)
    if len(files) != 1:
        raise ValueError("网页文件工具需要且只接受一个文件附件")
    if command_name == "mrv2mr" and (
        event.reply is None
        or not any(segment.type == "file" for segment in event.reply.message)
        or any(segment.type == "file" for segment in event.message)
    ):
        raise ValueError("mrv2mr 仅支持回复一条包含 .mrv 文件的消息")
    if command_name == "rework" and (
        event.reply is None
        or not any(segment.type == "file" for segment in event.reply.message)
        or any(segment.type == "file" for segment in event.message)
    ):
        raise ValueError("Rework 仅支持引用一条包含谱面的消息")

    segment = files[0]
    data = segment.data or {}
    filename = _safe_name(data.get("name") or data.get("file"))
    suffix = Path(filename).suffix.lower()
    allowed_suffixes = {
        "rework": {".osu", ".mc", ".osz", ".mcz", ".zip"} | _REWORK_CHART_SUFFIXES,
        "ma2om": {".mc", ".mcz", ".osz", ".zip"},
        "om2ma": {".osu", ".osz", ".zip"},
        "mrv2mr": {".mrv"},
        "tojack": {".osu", ".mc", ".mcz", ".osz"},
    }[command_name]
    if suffix not in allowed_suffixes:
        raise ValueError("附件格式不受网页文件工具支持")

    path = _path_from_source(data.get("file") or data.get("url"))
    if path is None:
        raise ValueError("网页附件已失效")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("网页附件超过单文件大小限制")
    if command_name == "rework" and suffix in {".osz", ".mcz", ".zip"}:
        await asyncio.to_thread(_validate_web_rework_archive, path)


@run_preprocessor
async def _restrict_web_matchers(
    bot: OneBotBot,
    event: PrivateMessageEvent,
    matcher: Matcher,
) -> None:
    if not isinstance(bot, WebWorkerBot) or current_web_task.get() is None:
        return
    command_name = _get_web_matchers().get(matcher.__class__)
    if command_name is None:
        raise IgnoredException("Matcher is not available to web users")
    if not isinstance(event, PrivateMessageEvent):
        raise IgnoredException("Web task event is not a private message")
    try:
        await _validate_web_task_matcher(event, command_name)
    except (OSError, ValueError) as exc:
        logger.info("Baka666_web rejected {}: {}", command_name, exc)
        await bot.send(event, str(exc))
        raise IgnoredException("Web task input is outside the allowed policy")


class WebWorkerBot(OneBotBot):
    def __init__(
        self,
        adapter: OneBotAdapter,
        session: aiohttp.ClientSession,
        websocket: aiohttp.ClientWebSocketResponse,
        task: dict[str, Any],
        input_files: dict[str, Path],
    ):
        super().__init__(adapter, "1")
        self.session = session
        self.websocket = websocket
        self.task = task
        self.task_id = str(task["taskId"])
        self.task_grant = str(task.get("taskGrant") or "")
        self.input_files = input_files
        self.api_base_url = API_BASE_URL
        self.native_event: PrivateMessageEvent | None = None
        self.sent_message = False
        self.suppress_output = False
        self.completion_sent = False

    async def send(self, event, message, **kwargs):
        segments = await self._serialize_message(message)
        if kwargs.get("reply_message") and getattr(event, "message_id", None):
            segments.insert(
                0,
                {"type": "reply", "id": str(event.message_id)},
            )
        await self._publish(segments)
        return {"message_id": int(time.time() * 1000)}

    async def call_api(self, api: str, **data: Any) -> Any:
        if api in {"send_msg", "send_private_msg", "send_group_msg"}:
            return await self.send(None, data.get("message", ""))

        if api in {"send_private_forward_msg", "send_group_forward_msg", "send_forward_msg"}:
            nodes = data.get("messages") or data.get("message") or []
            rendered_nodes = []
            for node in nodes:
                node_data = getattr(node, "data", node)
                if not isinstance(node_data, dict):
                    node_data = {"content": node_data}
                elif isinstance(node_data.get("data"), dict):
                    node_data = node_data["data"]
                content = node_data.get("content", "")
                rendered_nodes.append(
                    {
                        "name": str(node_data.get("name") or node_data.get("nickname") or "Baka666Bot"),
                        "content": await self._serialize_message(content),
                    }
                )
            await self._publish([{"type": "forward", "nodes": rendered_nodes}])
            return {"status": "ok"}

        if api in {"upload_private_file", "upload_group_file"}:
            path = Path(str(data.get("file", "")))
            if not path.is_file():
                raise FileNotFoundError("要发送的文件不存在")
            if path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError("文件超过网页适配器的单文件大小限制")
            attachment = await self._upload_output(
                path.read_bytes(),
                str(data.get("name") or path.name),
                mimetypes.guess_type(str(data.get("name") or path.name))[0]
                or "application/octet-stream",
            )
            await self._publish([{"type": "file", **attachment}])
            return {"status": "ok", "file": attachment}

        if api == "get_file":
            file_id = str(data.get("file_id", ""))
            local_path = self.input_files.get(file_id)
            if local_path is None:
                local_path = _path_from_source(file_id)
            if local_path is None:
                raise FileNotFoundError("网页附件已失效")
            return {
                "file": str(local_path),
                "url": local_path.as_uri(),
                "file_name": local_path.name,
            }

        if api == "get_msg":
            if self.native_event is None:
                raise RuntimeError("网页消息上下文不可用")
            message_id = int(data.get("message_id", 0))
            if message_id == self.native_event.message_id:
                return {
                    "message_id": self.native_event.message_id,
                    "real_id": self.native_event.message_id,
                    "time": self.native_event.time,
                    "message_type": "private",
                    "sender": self.native_event.sender,
                    "message": self.native_event.original_message,
                    "raw_message": self.native_event.raw_message,
                }
            reply = self.native_event.reply
            if reply is not None and message_id == reply.message_id:
                return {
                    "message_id": reply.message_id,
                    "real_id": reply.real_id,
                    "time": reply.time,
                    "message_type": reply.message_type,
                    "sender": reply.sender,
                    "message": reply.message,
                }
            raise LookupError("网页聊天记录中找不到该消息")

        if api in {"send_like", "send_poke"}:
            return {"status": "unsupported"}

        return {"status": "unsupported", "api": api}

    def _task_message(self) -> OneBotMessage:
        message = OneBotMessage()
        for segment in self.task.get("segments") or []:
            kind = str(segment.get("type", "text"))
            data = segment.get("data") or {}
            if kind == "reply":
                message.append(
                    OneBotMessageSegment.reply(str(data.get("id", "")))
                )
                continue
            if kind == "text":
                message.append(OneBotMessageSegment.text(str(data.get("text", ""))))
            elif kind == "file":
                file_id = str(data.get("fileId") or data.get("file_id") or "")
                path = self.input_files.get(file_id)
                if path is None:
                    continue
                message.append(
                    OneBotMessageSegment(
                        "file",
                        {
                            "file": str(path),
                            "file_id": file_id,
                            "url": path.as_uri(),
                            "name": str(data.get("name") or path.name),
                        },
                    )
                )
            elif kind in {"image", "video", "record"}:
                file_id = str(data.get("fileId") or data.get("file_id") or "")
                path = self.input_files.get(file_id)
                if path is not None:
                    message.append(getattr(OneBotMessageSegment, kind)(str(path)))
        return message

    async def _serialize_message(self, message: Any) -> list[dict[str, Any]]:
        if isinstance(message, str):
            return [{"type": "text", "text": message}] if message else []
        if isinstance(message, OneBotMessageSegment):
            segments = [message]
        elif isinstance(message, OneBotMessage):
            segments = list(message)
        elif isinstance(message, (list, tuple)):
            segments = []
            for item in message:
                if isinstance(item, OneBotMessageSegment):
                    segments.append(item)
                elif isinstance(item, dict) and item.get("type"):
                    segments.append(
                        OneBotMessageSegment(
                            str(item["type"]),
                            dict(item.get("data") or {}),
                        )
                    )
                elif isinstance(item, str):
                    segments.append(OneBotMessageSegment.text(item))
        elif isinstance(message, dict) and message.get("type"):
            segments = [
                OneBotMessageSegment(
                    str(message["type"]),
                    dict(message.get("data") or {}),
                )
            ]
        elif message is None:
            segments = []
        else:
            return [{"type": "text", "text": str(message)}]

        result = []
        for segment in segments:
            if not isinstance(segment, OneBotMessageSegment):
                if isinstance(segment, str):
                    result.append({"type": "text", "text": segment})
                continue
            kind = segment.type
            data = dict(segment.data)
            if kind == "node":
                node_data = data.get("content", data.get("message", ""))
                result.append(
                    {
                        "type": "forward",
                        "nodes": [
                            {
                                "name": str(data.get("name") or "Baka666Bot"),
                                "content": await self._serialize_message(node_data),
                            }
                        ],
                    }
                )
                continue
            if kind == "text":
                result.append({"type": "text", "text": str(data.get("text", ""))})
            elif kind == "reply":
                result.append({"type": "reply", "id": str(data.get("id", ""))})
            elif kind in {"image", "video", "record", "file"}:
                result.append(await self._serialize_attachment(kind, data))
            elif kind == "forward":
                node_data = data.get("content", data.get("message", ""))
                result.append(
                    {
                        "type": "forward",
                        "nodes": [
                            {
                                "name": str(data.get("name") or "Baka666Bot"),
                                "content": await self._serialize_message(node_data),
                            }
                        ],
                    }
                )
            elif kind == "at":
                result.append({"type": "text", "text": f"@{data.get('qq', '')}"})
            else:
                result.append({"type": "text", "text": f"[{kind}]"})
        return result

    async def _serialize_attachment(
        self,
        kind: str,
        data: dict[str, Any],
    ) -> dict[str, Any]:
        source = data.get("url") or data.get("file") or data.get("path")
        fallback_name = {
            "image": "image.png",
            "video": "video.mp4",
            "record": "audio.mp3",
        }.get(kind, "file.bin")
        name = _safe_name(
            data.get("name") or data.get("file_name") or source,
            fallback_name,
        )
        mime = {
            "image": "image/*",
            "video": "video/*",
            "record": "audio/*",
        }.get(kind, "application/octet-stream")

        if isinstance(source, bytes):
            if len(source) > MAX_FILE_BYTES:
                raise ValueError("文件超过网页适配器的单文件大小限制")
            uploaded = await self._upload_output(source, name, mime)
            return {"type": kind, **uploaded}

        if isinstance(source, str) and source.startswith("base64://"):
            encoded = source[9:]
            if len(encoded) > ((MAX_FILE_BYTES + 2) // 3) * 4:
                raise ValueError("文件超过网页适配器的单文件大小限制")
            try:
                content = base64.b64decode(encoded, validate=True)
            except ValueError as exc:
                raise ValueError("文件数据格式无效") from exc
            if len(content) > MAX_FILE_BYTES:
                raise ValueError("文件超过网页适配器的单文件大小限制")
            uploaded = await self._upload_output(content, name, mime)
            return {"type": kind, **uploaded}

        local_path = _path_from_source(source)
        if local_path:
            if local_path.stat().st_size > MAX_FILE_BYTES:
                raise ValueError("文件超过网页适配器的单文件大小限制")
            uploaded = await self._upload_output(
                local_path.read_bytes(),
                _safe_name(data.get("name") or local_path.name),
                mime,
            )
            return {"type": kind, **uploaded}

        if isinstance(source, str) and source.startswith(("https://", "http://")):
            return {"type": kind, "url": source, "name": name, "mime": mime}
        return {"type": "text", "text": f"[{name}]"}

    async def _upload_output(
        self,
        content: bytes,
        filename: str,
        mime: str,
    ) -> dict[str, Any]:
        if self.suppress_output:
            raise RuntimeError("网页任务已超时")
        if len(content) > MAX_FILE_BYTES:
            raise ValueError("文件超过网页适配器的单文件大小限制")
        form = aiohttp.FormData()
        form.add_field(
            "file",
            content,
            filename=_safe_name(filename),
            content_type=(
                mimetypes.guess_type(filename)[0]
                if mime.endswith("/*")
                else mime
            )
            or "application/octet-stream",
        )
        url = f"{API_BASE_URL}/worker/tasks/{self.task_id}/files"
        async with self.session.post(
            url,
            data=form,
            headers={"X-Baka666-Task-Grant": self.task_grant},
            timeout=aiohttp.ClientTimeout(total=60),
            allow_redirects=False,
        ) as response:
            payload = await response.json(content_type=None)
            if response.status >= 400 or not payload.get("success"):
                raise RuntimeError(payload.get("error") or "网页文件上传失败")
            return payload["data"]

    async def _publish(
        self,
        segments: list[dict[str, Any]],
        *,
        force: bool = False,
    ) -> None:
        if self.suppress_output and not force:
            return
        self.sent_message = self.sent_message or bool(segments)
        await self.websocket.send_json(
            {
                "type": "message",
                "taskId": self.task_id,
                "segments": segments,
            }
        )


def _make_event(
    adapter: OneBotAdapter,
    task: dict[str, Any],
    files: dict[str, Path],
) -> PrivateMessageEvent:
    message = OneBotMessage()
    for segment in task.get("segments") or []:
        kind = str(segment.get("type", "text"))
        data = dict(segment.get("data") or {})
        if kind == "text":
            message.append(OneBotMessageSegment.text(str(data.get("text", ""))))
            continue
        file_id = str(data.get("fileId") or data.get("file_id") or "")
        path = files.get(file_id)
        if path is None:
            continue
        data["file"] = str(path)
        if kind in {"image", "video", "record"}:
            message.append(getattr(OneBotMessageSegment, kind)(str(path)))
        else:
            message.append(
                OneBotMessageSegment(
                    "file",
                    {
                        "file": str(path),
                        "name": _safe_name(data.get("name") or path.name),
                        "file_id": file_id,
                        "url": path.as_uri(),
                    },
                )
            )

    actor_id = _synthetic_user_id()
    reply_data = task.get("reply")
    if isinstance(reply_data, dict):
        reply_message_id = int(reply_data.get("messageId", 0)) or 1
        message.insert(
            0,
            OneBotMessageSegment.reply(str(reply_message_id)),
        )
    sender = Sender(
        user_id=actor_id,
        nickname=str(task.get("username") or "网页用户"),
        card=str(task.get("username") or "网页用户"),
        role="member",
    )
    reply = None
    if isinstance(reply_data, dict):
        reply_message = OneBotMessage()
        for segment in reply_data.get("segments") or []:
            kind = str(segment.get("type", "text"))
            data = dict(segment.get("data") or {})
            if kind == "text":
                reply_message.append(
                    OneBotMessageSegment.text(str(data.get("text", "")))
                )
                continue
            if kind == "reply":
                reply_message.append(
                    OneBotMessageSegment.reply(str(data.get("id", "")))
                )
                continue
            file_id = str(data.get("fileId") or data.get("file_id") or "")
            path = files.get(file_id)
            if path is None:
                continue
            if kind == "file":
                reply_message.append(
                    OneBotMessageSegment(
                        "file",
                        {
                            "file": str(path),
                            "file_id": file_id,
                            "url": path.as_uri(),
                            "name": _safe_name(data.get("name") or path.name),
                        },
                    )
                )
            elif kind in {"image", "video", "record"}:
                reply_message.append(
                    getattr(OneBotMessageSegment, kind)(str(path))
                )
        reply_sender_id = _synthetic_user_id()
        reply_sender = Sender(
            user_id=reply_sender_id,
            nickname=str(reply_data.get("username") or "网页用户"),
            card=str(reply_data.get("username") or "网页用户"),
            role="member",
        )
        reply = Reply(
            time=int(time.time()),
            message_type="private",
            message_id=int(reply_data.get("messageId", 0)) or 1,
            real_id=int(reply_data.get("messageId", 0)) or 1,
            sender=reply_sender,
            message=reply_message,
        )

    return PrivateMessageEvent(
        time=int(time.time()),
        self_id=1,
        post_type="message",
        sub_type="normal",
        user_id=actor_id,
        message_type="private",
        message_id=int(task.get("messageId", 0)) or int(time.time() * 1000),
        message=message,
        original_message=OneBotMessage(message),
        raw_message=message.extract_plain_text(),
        font=0,
        sender=sender,
        to_me=True,
        reply=reply,
    )


async def _download_inputs(
    session: aiohttp.ClientSession,
    task_id: str,
    task_grant: str,
    files: list[dict[str, Any]],
) -> tuple[dict[str, Path], tempfile.TemporaryDirectory]:
    temporary_directory = tempfile.TemporaryDirectory(prefix="baka666_web_")
    paths: dict[str, Path] = {}
    try:
        if len(files) > MAX_FILES_PER_TASK:
            raise ValueError("网页任务附件数量超过上限")
        total_size = 0
        for item in files:
            file_id = str(item["id"])
            declared_size = int(item.get("size") or 0)
            if declared_size < 0 or declared_size > MAX_FILE_BYTES:
                raise ValueError("网页附件超过单文件大小限制")
            total_size += declared_size
            if total_size > MAX_TASK_FILE_BYTES:
                raise ValueError("网页任务附件总大小超过上限")
            url = f"{API_BASE_URL}/worker/tasks/{task_id}/files/{file_id}"
            async with session.get(
                url,
                headers={"X-Baka666-Task-Grant": task_grant},
                timeout=aiohttp.ClientTimeout(total=60),
                allow_redirects=False,
            ) as response:
                if response.status >= 400:
                    raise RuntimeError("网页附件下载失败")
                if response.content_length and response.content_length > MAX_FILE_BYTES:
                    raise ValueError("文件超过网页适配器的单文件大小限制")
                target = Path(temporary_directory.name) / (
                    f"{file_id}_{_safe_name(item.get('name'), f'{file_id}.bin')}"
                )
                downloaded_size = 0
                with target.open("wb") as output:
                    async for chunk in response.content.iter_chunked(64 * 1024):
                        downloaded_size += len(chunk)
                        if downloaded_size > MAX_FILE_BYTES:
                            raise ValueError("文件超过网页适配器的单文件大小限制")
                        output.write(chunk)
            paths[file_id] = target
        return paths, temporary_directory
    except BaseException:
        temporary_directory.cleanup()
        raise


async def _execute_task(
    session: aiohttp.ClientSession,
    websocket: aiohttp.ClientWebSocketResponse,
    adapter: OneBotAdapter,
    task: dict[str, Any],
) -> None:
    task_id = str(task["taskId"])
    task_started_at = asyncio.get_running_loop().time()
    temporary_directory = None
    context_token = None
    try:
        input_files, temporary_directory = await asyncio.wait_for(
            _download_inputs(
                session,
                task_id,
                str(task["taskGrant"]),
                task.get("files") or [],
            ),
            timeout=MAX_WEB_TASK_RUNTIME_SECONDS,
        )
        event = _make_event(adapter, task, input_files)
        bot = WebWorkerBot(
            adapter,
            session,
            websocket,
            task,
            input_files,
        )
        bot.native_event = event
        context_token = current_web_task.set(
            WebTaskContext(
                task_id=task_id,
                api_base=API_BASE_URL,
                task_grant=str(task["taskGrant"]),
            )
        )
        remaining_runtime = (
            MAX_WEB_TASK_RUNTIME_SECONDS
            - (asyncio.get_running_loop().time() - task_started_at)
        )
        await _dispatch_web_event(
            bot,
            event,
            max_runtime_seconds=remaining_runtime,
        )
        if not bot.sent_message:
            await bot.send(
                event,
                "网页聊天当前仅开放 Malody 查询、Rework 和受限的谱面转换命令。",
            )
        if not bot.completion_sent:
            await websocket.send_json({"type": "complete", "taskId": task_id})
    except asyncio.TimeoutError:
        logger.warning("Baka666_web task exceeded its total runtime: {}", task_id)
        try:
            await websocket.send_json(
                {
                    "type": "message",
                    "taskId": task_id,
                    "segments": [
                        {
                            "type": "text",
                            "text": "网页任务处理超过时间限制，请缩小文件或稍后重试。",
                        }
                    ],
                }
            )
            await websocket.send_json({"type": "complete", "taskId": task_id})
        except Exception as exc:
            logger.info("Baka666_web timeout response could not be sent: {}", exc)
    except Exception as exc:
        logger.opt(exception=exc).error("Baka666_web task failed: {}", task_id)
        try:
            await websocket.send_json(
                {
                    "type": "error",
                    "taskId": task_id,
                    "error": "任务处理失败，请稍后重试。",
                }
            )
        except Exception:
            pass
    finally:
        if context_token is not None:
            current_web_task.reset(context_token)
        if temporary_directory is not None:
            temporary_directory.cleanup()


async def _dispatch_web_event(
    bot: WebWorkerBot,
    event: PrivateMessageEvent,
    *,
    max_runtime_seconds: float | None = None,
) -> None:
    _normalize_web_rework_command(event)
    matchers = _get_web_matchers()
    state: dict[str, Any] = {}
    try:
        TrieRule.get_value(bot, event, state)
    except Exception:
        logger.exception("Baka666_web could not parse command rules")
    if max_runtime_seconds is None:
        max_runtime_seconds = MAX_WEB_TASK_RUNTIME_SECONDS
    deadline = (
        asyncio.get_running_loop().time()
        + max(0.0, max_runtime_seconds)
    )
    for matcher in sorted(matchers, key=lambda item: item.priority):
        remaining_runtime = deadline - asyncio.get_running_loop().time()
        if remaining_runtime <= 0:
            await _report_web_task_timeout(bot)
            break
        matcher_task = asyncio.create_task(
            check_and_run_matcher(
                matcher,
                bot,
                event,
                dict(state),
            )
        )
        try:
            await asyncio.wait_for(
                asyncio.shield(matcher_task),
                timeout=remaining_runtime,
            )
        except asyncio.CancelledError:
            if _web_worker_stopping:
                bot.suppress_output = True
                matcher_task.cancel()
                matcher_task.add_done_callback(_observe_matcher_task)
            else:
                await _finish_interrupted_matcher(bot, matcher_task)
            raise
        except StopPropagation:
            break
        except asyncio.TimeoutError:
            try:
                await _report_web_task_timeout(bot)
                await asyncio.shield(matcher_task)
            except asyncio.CancelledError:
                if _web_worker_stopping:
                    bot.suppress_output = True
                    matcher_task.cancel()
                    matcher_task.add_done_callback(_observe_matcher_task)
                else:
                    await _finish_interrupted_matcher(bot, matcher_task)
                raise
            except (IgnoredException, StopPropagation):
                pass
            except Exception as exc:
                logger.opt(exception=exc).error(
                    "Baka666_web timed-out matcher eventually failed: {}",
                    bot.task_id,
                )
            break


async def _finish_interrupted_matcher(
    bot: WebWorkerBot,
    matcher_task: asyncio.Task,
) -> None:
    bot.suppress_output = True
    while not matcher_task.done():
        try:
            await asyncio.shield(matcher_task)
        except asyncio.CancelledError:
            if matcher_task.done():
                break
            if _web_worker_stopping:
                matcher_task.cancel()
                matcher_task.add_done_callback(_observe_matcher_task)
                return
            continue
        except (IgnoredException, StopPropagation):
            return
        except Exception as exc:
            logger.opt(exception=exc).error(
                "Baka666_web interrupted matcher eventually failed: {}",
                bot.task_id,
            )
            return


async def _report_web_task_timeout(bot: WebWorkerBot) -> None:
    bot.suppress_output = True
    try:
        await bot._publish(
            [
                {
                    "type": "text",
                    "text": "网页任务处理超过时间限制，请缩小文件或稍后重试。",
                }
            ],
            force=True,
        )
        await bot.websocket.send_json(
            {"type": "complete", "taskId": bot.task_id}
        )
        bot.completion_sent = True
    except Exception as exc:
        logger.info("Baka666_web timeout response could not be sent: {}", exc)


def _observe_matcher_task(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exception = task.exception()
    if exception is not None:
        logger.opt(exception=exception).error(
            "Baka666_web matcher failed after cancellation"
        )


async def _worker_heartbeat(websocket: aiohttp.ClientWebSocketResponse) -> None:
    while not websocket.closed:
        await asyncio.sleep(20)
        if websocket.closed:
            return
        await websocket.send_json({"type": "ping"})


async def _reject_worker_redirect(
    _session: aiohttp.ClientSession,
    _trace_config_ctx: Any,
    _params: aiohttp.TraceRequestRedirectParams,
) -> None:
    raise aiohttp.ClientError("Baka666_web connection redirect rejected")


def _worker_trace_config() -> aiohttp.TraceConfig:
    trace_config = aiohttp.TraceConfig()
    trace_config.on_request_redirect.append(_reject_worker_redirect)
    return trace_config


def _worker_task_finished(task: asyncio.Task) -> None:
    global _worker_task
    if _worker_task is task:
        _worker_task = None
    if task.cancelled():
        return
    exception = task.exception()
    if exception is not None:
        logger.opt(exception=exception).error("Baka666_web worker task failed")


def _handle_worker_task_finished(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    exception = task.exception()
    if exception is not None:
        logger.opt(exception=exception).error(
            "Baka666_web task handler failed"
        )


async def _run_worker() -> None:
    global _worker_websocket
    adapter = get_driver()._adapters.get("OneBot V11")
    if adapter is None:
        logger.error("Baka666_web adapter requires OneBot V11 to be registered")
        return

    delay = 5
    while True:
        timeout = aiohttp.ClientTimeout(total=None, sock_connect=15)
        try:
            async with aiohttp.ClientSession(
                timeout=timeout,
                trace_configs=[_worker_trace_config()],
            ) as session:
                async with session.ws_connect(
                    _websocket_url(),
                    max_msg_size=1024 * 1024,
                    heartbeat=None,
                ) as websocket:
                    _worker_websocket = websocket
                    await websocket.send_json(
                        {
                            "type": "hello",
                            "nodeId": uuid4().hex,
                            "protocol": 1,
                        }
                    )
                    delay = 5
                    heartbeat = asyncio.create_task(_worker_heartbeat(websocket))
                    task_handlers: set[asyncio.Task] = set()
                    try:
                        async for message in websocket:
                            if message.type != aiohttp.WSMsgType.TEXT:
                                continue
                            try:
                                payload = json.loads(message.data)
                            except json.JSONDecodeError:
                                continue
                            message_type = payload.get("type")
                            if message_type == "registered":
                                logger.info("Connected to Baka666_web task pool")
                                await websocket.send_json({"type": "ready"})
                            elif message_type == "task":
                                task_handler = asyncio.create_task(
                                    _handle_worker_task(
                                        session,
                                        websocket,
                                        adapter,
                                        payload,
                                    )
                                )
                                task_handlers.add(task_handler)
                                task_handler.add_done_callback(task_handlers.discard)
                                task_handler.add_done_callback(
                                    _handle_worker_task_finished
                                )
                            elif message_type == "error":
                                logger.warning("Baka666_web connection rejected")
                    finally:
                        heartbeat.cancel()
                        try:
                            await heartbeat
                        except asyncio.CancelledError:
                            pass
                        for task_handler in task_handlers:
                            task_handler.cancel()
                        if task_handlers:
                            await asyncio.gather(
                                *task_handlers,
                                return_exceptions=True,
                            )
                    _worker_websocket = None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Baka666_web connection unavailable: {}", exc)
        await asyncio.sleep(delay)
        delay = min(delay * 2, 60)


async def _handle_worker_task(
    session: aiohttp.ClientSession,
    websocket: aiohttp.ClientWebSocketResponse,
    adapter: OneBotAdapter,
    task: dict[str, Any],
) -> None:
    await _execute_task(session, websocket, adapter, task)
    if not websocket.closed:
        try:
            await websocket.send_json({"type": "ready"})
        except Exception as exc:
            logger.info("Baka666_web worker could not return to ready state: {}", exc)


@get_driver().on_startup
async def start_web_worker() -> None:
    global _worker_task, _web_worker_stopping
    if not _enabled():
        logger.info("Baka666_web worker is disabled")
        return
    _web_worker_stopping = False
    _worker_task = asyncio.create_task(_run_worker())
    _worker_task.add_done_callback(_worker_task_finished)


@get_driver().on_shutdown
async def stop_web_worker() -> None:
    global _worker_task, _worker_websocket, _web_worker_stopping
    _web_worker_stopping = True
    if _worker_websocket is not None and not _worker_websocket.closed:
        try:
            await _worker_websocket.close()
        except Exception as exc:
            logger.info("Baka666_web connection could not close cleanly: {}", exc)
        _worker_websocket = None
    if _worker_task is not None:
        worker_task = _worker_task
        worker_task.cancel()
        try:
            done, pending = await asyncio.wait(
                {worker_task},
                timeout=MAX_WEB_SHUTDOWN_DRAIN_SECONDS,
            )
        except asyncio.CancelledError:
            raise
        if pending:
            logger.error(
                "Baka666_web worker is still draining a cancelled plugin task"
            )
        elif done and worker_task.cancelled() and _worker_task is worker_task:
            _worker_task = None
