"""将命令或引用消息中的 QQ 表情和 Unicode Emoji 贴到对应消息上。"""

from nonebot import logger, on_command
from nonebot.adapters import Bot
from nonebot.adapters.onebot.v11 import Message, MessageEvent
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.plugin import PluginMetadata

__plugin_meta__ = PluginMetadata(
    name="贴表情回应",
    description="将命令或引用消息中的 QQ 表情 / Unicode Emoji 回应到对应消息上。",
    usage="/贴表情 [一个或多个 QQ 表情/Emoji]，也可引用消息后使用。",
)

sticker_reaction = on_command("贴表情", priority=5, block=True)

# NapCat 将部分超级表情拆分为独立消息段，需映射回 QQ 表情 ID
SPECIAL_SEGMENT_FACE_IDS = {
    "rps": "358",   # 猜拳
    "dice": "359",  # 骰子
}

# BMP 平面（< 0x10000）内常见的 Emoji 码点集合与区间
_BMP_SINGLE_EMOJIS = {
    0x00A9, 0x00AE, 0x203C, 0x2049, 0x2122, 0x2139, 0x21A9, 0x21AA,
    0x231A, 0x231B, 0x2328, 0x23CF, 0x24C2, 0x25AA, 0x25AB, 0x25B6,
    0x25C0, 0x2934, 0x2935, 0x2B1B, 0x2B1C, 0x2B50, 0x2B55, 0x3030,
    0x303D, 0x3297, 0x3299,
}


def _is_unicode_emoji_codepoint(cp: int) -> bool:
    # 排除肤色修饰符（紧跟在基础 Emoji 后，不能单独作为回应）
    if 0x1F3FB <= cp <= 0x1F3FF:
        return False
    # 辅助平面 Emoji 主区间（表情、手势、物品、符号、新扩展表情等）
    if 0x1F000 <= cp <= 0x1FAFF:
        return True
    # BMP 平面常用 Emoji 区间
    if (
        0x2600 <= cp <= 0x27BF
        or 0x23E9 <= cp <= 0x23F3
        or 0x23F8 <= cp <= 0x23FA
        or 0x25FB <= cp <= 0x25FE
        or 0x2194 <= cp <= 0x2199
        or 0x2B05 <= cp <= 0x2B07
        or cp in _BMP_SINGLE_EMOJIS
    ):
        return True
    return False


def _extract_unicode_emoji_ids(text: str) -> list[str]:
    """从文本中按顺序提取单码点 Unicode Emoji 的十进制码点字符串。"""
    ids: list[str] = []
    skip_next = False
    for ch in text:
        cp = ord(ch)
        # 跳过变体选择符 (FE0E/FE0F) 和按键组合符 (20E3)
        if cp in (0xFE0E, 0xFE0F, 0x20E3):
            continue
        # 遇到零宽连接符 (ZWJ)，跳过后续被拼接的组件，避免一个复合 Emoji 拆成多个无关表情
        if cp == 0x200D:
            skip_next = True
            continue
        if skip_next:
            skip_next = False
            continue
        if _is_unicode_emoji_codepoint(cp):
            ids.append(str(cp))
    return ids


def _segments(message):
    if isinstance(message, str):
        return Message(message)
    if isinstance(message, dict):
        return (message,)
    return message or ()


def _segment_fields(segment):
    if isinstance(segment, dict):
        return segment.get("type"), segment.get("data") or {}
    return getattr(segment, "type", None), getattr(segment, "data", {}) or {}


def _parse_numeric_id(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if text.isascii() and text.isdigit():
        return text
    return None


def extract_reaction_ids(message) -> list[str]:
    """按顺序提取消息中所有可回应的表情 ID（QQ 系统表情、超级表情、Unicode Emoji），并去重。"""
    reaction_ids: list[str] = []
    for segment in _segments(message):
        segment_type, data = _segment_fields(segment)

        if segment_type == "face":
            # 兼容常规 id 与 QQNT 超级表情 / 缩小版可能藏在 raw.faceIndex 里的情况
            raw = data.get("raw") if isinstance(data.get("raw"), dict) else {}
            reaction_id = _parse_numeric_id(data.get("id")) or _parse_numeric_id(
                raw.get("faceIndex")
            )
            if reaction_id:
                reaction_ids.append(reaction_id)

        elif segment_type in SPECIAL_SEGMENT_FACE_IDS:
            reaction_ids.append(SPECIAL_SEGMENT_FACE_IDS[segment_type])

        elif segment_type == "text":
            text = str(data.get("text", ""))
            if text:
                reaction_ids.extend(_extract_unicode_emoji_ids(text))

    # 保序去重，避免重复调用同一 emoji_id
    return list(dict.fromkeys(reaction_ids))


def extract_reply_id(message) -> str | None:
    for segment in _segments(message):
        segment_type, data = _segment_fields(segment)
        if segment_type == "reply" and data.get("id") is not None:
            return str(data["id"]).strip()
    return None


def _to_api_message_id(message_id):
    text = str(message_id).strip()
    if text.lstrip("-").isdigit():
        return int(text)
    return message_id


@sticker_reaction.handle()
async def handle_sticker_reaction(
    bot: Bot,
    event: MessageEvent,
    matcher: Matcher,
    args: Message = CommandArg(),
):
    # 1. 正确获取引用消息 ID（NoneBot 会把 reply 从 event.message 剥离到 event.reply）
    reply_id: str | None = None
    replied_message = None

    if getattr(event, "reply", None) is not None:
        reply_id = str(event.reply.message_id)
        replied_message = event.reply.message
    else:
        reply_id = extract_reply_id(getattr(event, "original_message", ()))

    # 2. 确定目标消息和表情来源：
    #    - 有引用时，目标是被引用消息；否则目标是当前指令消息
    #    - 指令后附带了表情则优先贴指令里的表情；没附带且有引用，则从被引用消息提取
    target_message_id = reply_id if reply_id else event.message_id
    reaction_ids = extract_reaction_ids(args)

    if not reaction_ids and reply_id:
        source_message = replied_message
        if not source_message:
            try:
                quoted = await bot.call_api(
                    "get_msg", message_id=_to_api_message_id(reply_id)
                )
            except Exception as error:
                logger.warning(
                    "sticker_reaction: failed to read replied message {} ({}: {})",
                    reply_id,
                    type(error).__name__,
                    error,
                )
                await matcher.finish("无法读取引用的消息，请稍后重试。")
            if not isinstance(quoted, dict):
                await matcher.finish("无法读取引用的消息，请稍后重试。")
            source_message = quoted.get("message", ())

        reaction_ids = extract_reaction_ids(source_message)
        if not reaction_ids:
            logger.debug(
                "sticker_reaction: no emoji found in replied message {}: {!r}",
                reply_id,
                source_message,
            )

    if not reaction_ids:
        if reply_id:
            await matcher.finish("引用的消息中没有可回应的 QQ 表情或 Emoji。")
        await matcher.finish("请在命令后附上一个或多个 QQ 表情或 Emoji。")

    api_message_id = _to_api_message_id(target_message_id)
    succeeded = 0
    for reaction_id in reaction_ids:
        try:
            result = await bot.call_api(
                "set_msg_emoji_like",
                message_id=api_message_id,
                emoji_id=reaction_id,
                set=True,
            )
            if result is False:
                raise RuntimeError("reaction was rejected")
            succeeded += 1
        except Exception as error:
            logger.warning(
                "sticker_reaction: failed to react with emoji {} on msg {} ({}: {})",
                reaction_id,
                api_message_id,
                type(error).__name__,
                error,
            )

    if succeeded == 0:
        await matcher.finish("表情回应失败，请确认这些表情支持作为消息回应后重试。")
