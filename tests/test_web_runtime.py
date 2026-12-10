import unittest
import asyncio
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, Mock, patch

from src.plugins.multiplatform.web_context import (
    WebTaskContext,
    current_web_task,
)


class WebRuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_web_search_page_uses_site_proxy_not_the_bot_cookie_store(self):
        from src.plugin_runtime import (
            MalodyWebPageResponse,
            fetch_malody_webpage,
        )

        context = WebTaskContext(
            task_id="task-123",
            api_base="https://malody.top/api/baka666bot",
            task_grant="task-grant",
        )
        context_token = current_web_task.set(context)
        try:
            response_payload = MagicMock()
            response_payload.status = 200
            response_payload.json = AsyncMock(return_value={
                "success": True,
                "data": {
                    "statusCode": 200,
                    "html": "<html>song</html>",
                }
            })

            @asynccontextmanager
            async def response_context():
                yield response_payload

            session = MagicMock()
            session.__aenter__ = AsyncMock(return_value=session)
            session.__aexit__ = AsyncMock(return_value=None)
            session.get = Mock(return_value=response_context())
            with patch("aiohttp.ClientSession", return_value=session):
                response = await fetch_malody_webpage(
                    "https://m.mugzone.net/song/123",
                    headers={"Cookie": "sessionid=never-forward"},
                )
            self.assertIsInstance(response, MalodyWebPageResponse)
            self.assertEqual(response.text, "<html>song</html>")
            request_url = session.get.call_args.args[0]
            request_kwargs = session.get.call_args.kwargs
            self.assertTrue(request_url.endswith("/worker/tasks/task-123/malody/page"))
            self.assertNotIn("Cookie", request_kwargs.get("headers", {}))
            self.assertNotIn("sessionid=never-forward", str(request_kwargs))
            self.assertFalse(request_kwargs["allow_redirects"])
            self.assertEqual(
                request_kwargs["headers"]["X-Baka666-Task-Grant"],
                "task-grant",
            )
        finally:
            current_web_task.reset(context_token)

    async def test_web_chart_upload_uses_task_proxy_without_exposing_store_token(self):
        from src.plugins.MalodyVClientPlugin.MalodyAPI.store.upload import (
            upload_chart,
        )

        context = WebTaskContext(
            task_id="task-123",
            api_base="https://malody.top/api/baka666bot",
            task_grant="task-grant",
        )
        context_token = current_web_task.set(context)
        try:
            with tempfile.TemporaryDirectory() as directory:
                chart = Path(directory) / "0.mc"
                chart.write_text("chart data", encoding="utf-8")
                response = MagicMock()
                response.status = 200
                response.json = AsyncMock(return_value={
                    "success": True,
                    "data": {"code": 0}
                })

                @asynccontextmanager
                async def response_context():
                    yield response

                session = MagicMock()
                session.__aenter__ = AsyncMock(return_value=session)
                session.__aexit__ = AsyncMock(return_value=None)
                session.post = Mock(return_value=response_context())
                with patch("aiohttp.ClientSession", return_value=session):
                    result = await asyncio.to_thread(
                        upload_chart,
                        "malody-uid",
                        "store-secret",
                        "123",
                        "456",
                        directory,
                        ["0.mc"],
                    )

            self.assertTrue(result[0])
            self.assertIn("/worker/tasks/task-123/malody/chart-upload", session.post.call_args.args[0])
            self.assertEqual(
                session.post.call_args.kwargs["headers"]["X-Baka666-Task-Grant"],
                "task-grant",
            )
            self.assertFalse(session.post.call_args.kwargs["allow_redirects"])
            form = session.post.call_args.kwargs["data"]
            form_fields = {
                field[0]["name"]: field[2]
                for field in form._fields
                if field[0].get("name") in {"sid", "cid"}
            }
            self.assertEqual(form_fields, {"sid": "123", "cid": "456"})
            self.assertNotIn("store-secret", str(session.post.call_args))
        finally:
            current_web_task.reset(context_token)


if __name__ == "__main__":
    unittest.main()
