import sys
import unittest
from contextvars import ContextVar
from importlib import import_module
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, Mock, patch


class CloudDatabaseRequestContractTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        package = ModuleType("_cloud_database_contract_tests")
        package.__path__ = [str(
            Path(__file__).resolve().parents[1]
            / "src"
            / "plugins"
            / "MalodyVClientPlugin"
            / "MalodyAPI"
        )]
        driver = SimpleNamespace(config=SimpleNamespace())
        multiplatform = ModuleType("src.plugins.multiplatform")
        multiplatform.__path__ = [str(
            Path(__file__).resolve().parents[1]
            / "src"
            / "plugins"
            / "multiplatform"
        )]
        web_context = ModuleType("src.plugins.multiplatform.web_context")
        web_context.current_web_task = ContextVar(
            "cloud_database_web_task", default=None
        )
        with (
            patch("nonebot.get_driver", return_value=driver),
            patch.dict(sys.modules, {
                package.__name__: package,
                multiplatform.__name__: multiplatform,
                web_context.__name__: web_context,
            }),
        ):
            cls.database_type = import_module(
                f"{package.__name__}.database"
            ).CloudDatabase

    async def test_qq_binding_request_uses_apex_site_without_redirects(self):
        self.assertEqual(self.database_type().site_base, "https://malody.top")

        response = SimpleNamespace(
            status=200,
            json=AsyncMock(return_value={
                "success": True,
                "data": {"uid": "123", "access_token": "opaque"},
            }),
        )
        request = MagicMock()
        request.__aenter__.return_value = response
        session = Mock(closed=False)
        session.get.return_value = request
        database = self.database_type("https://www.malody.top")
        database.session = session

        result = await database.fetch_session_by_qq(" 10001 ")

        self.assertEqual(result["uid"], "123")
        session.get.assert_called_once_with(
            "https://malody.top/api/malody/bot/session-token",
            params={"qq": "10001"},
            allow_redirects=False,
        )
