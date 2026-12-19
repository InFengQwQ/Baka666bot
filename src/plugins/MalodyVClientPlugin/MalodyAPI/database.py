# MalodyAPI/database.py
"""云端账号绑定客户端（通过 malody.top HTTPS API 读取与获取 session token）。"""
from urllib.parse import urlsplit, urlunsplit

import aiohttp
from nonebot.log import logger
from .core import SITE_BASE, DEFAULT_TIMEOUT
from src.plugins.multiplatform.web_context import current_web_task


def _canonical_site_base(site_base: str) -> str:
    """Use the production canonical hostname and avoid an API redirect."""
    base = site_base.rstrip("/")
    parts = urlsplit(base)
    if parts.hostname and parts.hostname.lower() in {"malody.top", "www.malody.top"}:
        netloc = "malody.top" + (f":{parts.port}" if parts.port else "")
        return urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment)).rstrip("/")
    return base


class CloudDatabase:
    def __init__(self, site_base: str = None):
        self.site_base = _canonical_site_base(site_base or SITE_BASE)
        self.session: aiohttp.ClientSession | None = None

    async def connect(self):
        if self.session is None or self.session.closed:
            timeout = aiohttp.ClientTimeout(total=max(DEFAULT_TIMEOUT, 15))
            self.session = aiohttp.ClientSession(timeout=timeout)

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()
        self.session = None

    async def fetch_session_by_qq(self, qq: str, force_refresh: bool = False) -> dict | None:
        """向 malody.top 请求该 QQ 号绑定的 Malody 账号及 session token。"""
        web_task = current_web_task.get()
        if web_task is not None:
            await self.connect()
            url = f"{web_task.api_base}/worker/tasks/{web_task.task_id}/account"
            headers = {"X-Baka666-Task-Grant": web_task.task_grant}
            params = {"refresh": "1"} if force_refresh else None
            try:
                async with self.session.get(
                    url,
                    params=params,
                    headers=headers,
                    allow_redirects=False,
                ) as resp:
                    payload = await resp.json(content_type=None)
            except Exception as e:
                logger.error(f"请求网页任务账号上下文失败: {e}")
                return None

            if not isinstance(payload, dict) or not payload.get("success"):
                return None
            data = payload.get("data")
            if not isinstance(data, dict) or not data.get("uid"):
                return None
            return {
                "uid": str(data["uid"]),
                "access_token": "baka666-web-task-proxy",
                "store_token": "baka666-web-task-proxy",
            }

        qq_str = str(qq or "").strip()
        if not qq_str:
            return None
        await self.connect()
        url = f"{self.site_base}/api/malody/bot/session-token"
        params = {"qq": qq_str}
        if force_refresh:
            params["refresh"] = "1"
        try:
            async with self.session.get(url, params=params, allow_redirects=False) as resp:
                if resp.status != 200:
                    try:
                        error_payload = await resp.json(content_type=None)
                    except (aiohttp.ContentTypeError, aiohttp.ClientPayloadError, ValueError):
                        error_payload = None
                    code = error_payload.get("code") if isinstance(error_payload, dict) else None
                    logger.warning(
                        "malody.top session token API returned HTTP %s (code=%s)",
                        resp.status,
                        code or "unknown",
                    )
                    return None
                payload = await resp.json(content_type=None)
        except Exception as e:
            logger.error(f"请求 malody.top session token 失败: {type(e).__name__}")
            return None

        if not isinstance(payload, dict) or not payload.get("success"):
            code = payload.get("code") if isinstance(payload, dict) else None
            logger.warning("malody.top session token API rejected the lookup (code=%s)", code or "unknown")
            return None
        data = payload.get("data")
        if not isinstance(data, dict) or not data.get("access_token"):
            return None
        return data

    async def get_uid_by_qq(self, qq: str) -> str | None:
        data = await self.fetch_session_by_qq(qq)
        if not data:
            return None
        uid = data.get("uid")
        return str(uid) if uid is not None else None

    async def get_user_by_qq(self, qq: str, force_refresh: bool = False) -> dict | None:
        return await self.fetch_session_by_qq(qq, force_refresh=force_refresh)

    async def get_user(self, uid: str) -> dict | None:
        return None

    async def save_user(self, *args, **kwargs):
        return None

    async def bind_qq(self, uid: str, qq: str):
        return None

    async def unbind_qq(self, uid: str):
        return None

    async def get_qq_by_uid(self, uid: str) -> str | None:
        return None


db = CloudDatabase()
