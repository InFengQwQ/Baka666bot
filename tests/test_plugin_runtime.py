import os
import sys
import types
import unittest
from contextvars import ContextVar
from unittest.mock import AsyncMock, Mock, patch

from src import plugin_runtime


class MalodyAccountRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.user = {
            "uid": 123,
            "access_token": "session-token",
            "store_token": "store-token",
            "web_cookies": "sessionid=web-session; csrftoken=web-csrf",
        }
        self.database = types.SimpleNamespace(
            get_user_by_qq=AsyncMock(return_value=self.user)
        )
        self.require = Mock(return_value=types.SimpleNamespace(
            MalodyAPI=types.SimpleNamespace(
                database=types.SimpleNamespace(db=self.database)
            )
        ))
        nonebot = types.ModuleType("nonebot")
        nonebot.require = self.require
        web_context = types.ModuleType("src.plugins.multiplatform.web_context")
        self.current_web_task = ContextVar("test_web_task", default=None)
        web_context.current_web_task = self.current_web_task
        modules_patch = patch.dict(sys.modules, {
            "nonebot": nonebot,
            web_context.__name__: web_context,
        })
        modules_patch.start()
        self.addCleanup(modules_patch.stop)
        qq_patch = patch.object(plugin_runtime, "current_qq_user", return_value="10001")
        self.current_qq_user = qq_patch.start()
        self.addCleanup(qq_patch.stop)
        env_patch = patch.dict(os.environ, {
            "MALODY_DOWNLOAD_UID": "",
            "MALODY_DOWNLOAD_TOKEN": "",
            "MALODY_WEB_COOKIES": "",
        })
        env_patch.start()
        self.addCleanup(env_patch.stop)

    async def test_store_account_uses_cloud_qq_binding(self):
        self.assertEqual(
            await plugin_runtime.malody_store_account("20002"),
            ("123", "store-token"),
        )
        self.database.get_user_by_qq.assert_awaited_once_with("20002")
        self.current_qq_user.assert_not_called()

    async def test_download_account_uses_current_qq_binding(self):
        self.assertEqual(
            await plugin_runtime.malody_download_account(),
            ("123", "store-token"),
        )
        self.database.get_user_by_qq.assert_awaited_once_with("10001")

    async def test_environment_download_account_keeps_priority(self):
        with patch.dict(os.environ, {
            "MALODY_DOWNLOAD_UID": "456",
            "MALODY_DOWNLOAD_TOKEN": "environment-token",
        }):
            self.assertEqual(
                await plugin_runtime.malody_download_account("20002"),
                ("456", "environment-token"),
            )
        self.require.assert_not_called()

    async def test_missing_qq_does_not_query_site(self):
        self.current_qq_user.return_value = None
        self.assertIsNone(await plugin_runtime.malody_store_account())
        self.database.get_user_by_qq.assert_not_awaited()

    async def test_web_cookies_use_cloud_binding_when_present(self):
        self.assertEqual(await plugin_runtime.malody_web_cookies(), {
            "sessionid": "web-session",
            "csrftoken": "web-csrf",
        })
        self.database.get_user_by_qq.assert_awaited_once_with("10001")

    async def test_missing_cloud_web_cookies_returns_empty_mapping(self):
        self.user.pop("web_cookies")
        self.assertEqual(await plugin_runtime.malody_web_cookies(), {})


if __name__ == "__main__":
    unittest.main()
