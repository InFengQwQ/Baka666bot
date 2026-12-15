import os
import shutil
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont


class MissingBusinessAccount(ValueError):
    pass


class MissingToolError(RuntimeError):
    """系统依赖缺失。"""


def require_executable(name: str, hint: str) -> str:
    path = shutil.which(name)
    if not path:
        raise MissingToolError(f"未找到 {name}，{hint}")
    return path


def current_qq_user():
    from nonebot.matcher import current_event

    try:
        return current_event.get().get_user_id()
    except (LookupError, ValueError):
        return None


def credential(env: str, config_name: str | None = None) -> str:
    if env in os.environ:
        return os.environ[env].strip()
    try:
        import nonebot

        value = getattr(nonebot.get_driver().config, config_name or env.lower(), "")
        return str(value).strip() if value is not None else ""
    except ValueError:
        return ""


@lru_cache(maxsize=None)
def osubot_font(size: int) -> ImageFont.FreeTypeFont:
    """渲染统一使用 osubot 子模块自带的中文字体。"""
    font = (
        Path(__file__).resolve().parent
        / "plugins"
        / "nonebot_plugin_osubot"
        / "osufile"
        / "fonts"
        / "SourceHanSansSC-Bold.otf"
    )
    return ImageFont.truetype(str(font), size)


def import_plugin_module(plugin_id: str, submodule: str = ""):
    from importlib import import_module
    from nonebot import require

    plugin = require(plugin_id)
    return import_module(plugin.__name__ + ("." + submodule if submodule else ""))


def tool_path(name: str) -> Path:
    if Path(name).name != name:
        raise ValueError("invalid tool name")
    configured = os.environ.get("BAKA_TOOLS_DIR")
    root = (
        Path(configured)
        if configured
        else Path(__file__).resolve().parent / "plugins" / "Malody_toolkit" / "tools"
    )
    return root / name


async def malody_store_account(qq: str | None = None):
    from nonebot import require
    from src.plugins.multiplatform.web_context import current_web_task

    web_task = current_web_task.get()
    if web_task is not None:
        plugin = require("MalodyVClientPlugin")
        user = await plugin.MalodyAPI.database.db.fetch_session_by_qq("web")
        if not user:
            return None
        return str(user["uid"]), user["store_token"]

    plugin = require("MalodyVClientPlugin")
    database = plugin.MalodyAPI.database.db
    qq = qq if qq is not None else current_qq_user()
    if qq is None:
        return None
    user = await database.get_user_by_qq(str(qq))
    if user and user.get("uid") is not None and user.get("store_token"):
        return str(user["uid"]), user["store_token"]
    return None


async def required_malody_account():
    account = await malody_download_account()
    if not account:
        raise MissingBusinessAccount(MALODY_DOWNLOAD_HINT)
    return account


MALODY_DOWNLOAD_HINT = "请先登录并绑定 Malody 账号，或在 config/malody.env 配置下载账号。"


async def malody_download_account(qq: str | None = None):
    from src.plugins.multiplatform.web_context import current_web_task

    if current_web_task.get() is not None:
        return await malody_store_account(qq)
    uid = credential("MALODY_DOWNLOAD_UID")
    token = credential("MALODY_DOWNLOAD_TOKEN")
    if uid and uid.isascii() and uid.isdigit() and token:
        return uid, token
    return await malody_store_account(qq)


async def malody_web_cookies():
    from src.plugins.multiplatform.web_context import current_web_task

    if current_web_task.get() is not None:
        return {}
    raw = credential("MALODY_WEB_COOKIES")
    if raw:
        return parse_malody_cookies(raw)
    from nonebot import require

    plugin = require("MalodyVClientPlugin")
    database = plugin.MalodyAPI.database.db
    qq = current_qq_user()
    user = await database.get_user_by_qq(str(qq)) if qq is not None else None
    raw = user.get("web_cookies") if user else None
    return parse_malody_cookies(raw) if raw else {}


class MalodyWebPageResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"Malody 网页暂时不可用（HTTP {self.status_code}）")


async def fetch_malody_webpage(url: str, *, headers: dict | None = None, timeout: int = 15):
    from src.plugins.multiplatform.web_context import current_web_task

    web_task = current_web_task.get()
    if web_task is None:
        return None

    import aiohttp

    request_timeout = aiohttp.ClientTimeout(total=timeout)
    async with aiohttp.ClientSession(timeout=request_timeout) as session:
        async with session.get(
            f"{web_task.api_base}/worker/tasks/{web_task.task_id}/malody/page",
            params={"url": url},
            headers={"X-Baka666-Task-Grant": web_task.task_grant},
            allow_redirects=False,
        ) as response:
            payload = await response.json(content_type=None)
            if response.status >= 400 or not payload.get("success"):
                raise RuntimeError(payload.get("error") or "Malody 网页暂时不可用")
            data = payload.get("data") or {}
            return MalodyWebPageResponse(
                int(data.get("statusCode", 200)),
                str(data.get("html") or ""),
            )


def parse_malody_cookies(raw: str) -> dict[str, str]:
    import json

    try:
        value = json.loads(raw)
        if isinstance(value, dict):
            return {str(key): str(item) for key, item in value.items()}
    except (TypeError, ValueError):
        pass
    return dict(pair.strip().split("=", 1) for pair in str(raw).split(";") if "=" in pair)
