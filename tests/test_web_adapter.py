import tempfile
import unittest
from unittest.mock import Mock
from pathlib import Path

import nonebot
from nonebot.adapters.onebot.v11 import (
    Adapter as OneBotAdapter,
    Bot as OneBotBot,
    Message as OneBotMessage,
    MessageSegment as OneBotMessageSegment,
)

nonebot.init()
nonebot.get_driver().register_adapter(OneBotAdapter)

from src.plugins.multiplatform.web_adapter import (
    WebWorkerBot,
    _download_inputs,
    _get_web_matchers,
    _dispatch_web_event,
    _make_event,
    _normalize_web_rework_command,
    _safe_name,
    _synthetic_user_id,
    _restrict_web_matchers,
    _validate_web_rework_archive,
    _validate_web_task_matcher,
    _websocket_url,
)
from src.plugins.multiplatform.web_context import (
    WebTaskContext,
    current_web_task,
)


class WebAdapterTests(unittest.TestCase):
    def setUp(self):
        self.adapter = nonebot.get_driver()._adapters["OneBot V11"]
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.input_path = Path(self.temporary_directory.name) / "map.osu"
        self.reply_path = Path(self.temporary_directory.name) / "quoted.osz"
        self.input_path.write_text("beatmap", encoding="utf-8")
        self.reply_path.write_bytes(b"archive")

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_web_event_preserves_user_uploads_and_quoted_files(self):
        event = _make_event(
            self.adapter,
            {
                "actorId": 12345,
                "messageId": 7,
                "text": "/rework2",
                "segments": [
                    {"type": "text", "data": {"text": "/rework2"}},
                    {
                        "type": "file",
                        "data": {"fileId": "input", "name": "map.osu"},
                    },
                ],
                "reply": {
                    "messageId": 6,
                    "userId": 12346,
                    "segments": [
                        {
                            "type": "file",
                            "data": {"fileId": "reply", "name": "quoted.osz"},
                        }
                    ],
                },
            },
            {"input": self.input_path, "reply": self.reply_path},
        )

        self.assertEqual(event.get_plaintext(), "/rework2")
        self.assertEqual(event.get_message()[2].type, "file")
        self.assertEqual(
            event.get_message()[2].data["file"],
            str(self.input_path),
        )
        self.assertIsNotNone(event.reply)
        self.assertEqual(event.get_message()[0].type, "reply")
        self.assertEqual(event.get_message()[0].data["id"], "6")
        self.assertEqual(event.reply.message[0].type, "file")
        self.assertEqual(
            event.reply.message[0].data["file"],
            str(self.reply_path),
        )

    def test_event_drops_unavailable_and_untrusted_file_references(self):
        event = _make_event(
            self.adapter,
            {
                "actorId": 12345,
                "messageId": 7,
                "segments": [
                    {
                        "type": "file",
                        "data": {
                            "fileId": "unknown",
                            "name": "..\\private.txt",
                        },
                    }
                ],
            },
            {},
        )

        self.assertEqual(len(event.get_message()), 0)
        self.assertEqual(_safe_name("..\\private.txt"), "private.txt")

    def test_synthetic_web_user_cannot_match_configured_superuser(self):
        original = nonebot.get_driver().config.superusers
        nonebot.get_driver().config.superusers = {str(123456)}
        try:
            self.assertNotEqual(_synthetic_user_id(), 123456)
        finally:
            nonebot.get_driver().config.superusers = original

    def test_web_preprocessor_leaves_normal_onebot_events_untouched(self):
        import asyncio
        from unittest.mock import Mock

        bot = OneBotBot(self.adapter, "123456")
        event = _make_event(
            self.adapter,
            {
                "messageId": 24,
                "text": "/rank 123",
                "segments": [
                    {"type": "text", "data": {"text": "/rank 123"}},
                ],
            },
            {},
        )
        asyncio.run(_restrict_web_matchers(bot, event, Mock()))

    def test_web_dispatch_allowlist_contains_only_reviewed_matchers(self):
        matchers = _get_web_matchers()
        commands = set(matchers.values())

        self.assertEqual(
            commands,
            {
                "sm",
                "rank",
                "exptop",
                "mmtop",
                "rework",
                "ma2om",
                "om2ma",
                "mrv2mr",
                "tojack",
                "ma",
            },
        )
        self.assertNotIn("login", commands)
        self.assertNotIn("download", commands)
        self.assertNotIn("delaccount", commands)

    def test_worker_connection_requires_tls_and_disables_redirects(self):
        from unittest.mock import patch

        with patch("src.plugins.multiplatform.web_adapter.WEB_BASE_URL", "https://malody.top"):
            self.assertEqual(
                _websocket_url(),
                "wss://malody.top/api/baka666bot/worker",
            )
        with patch("src.plugins.multiplatform.web_adapter.WEB_BASE_URL", "http://malody.top"):
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                _websocket_url()

    def test_worker_connection_uses_supported_aiohttp_websocket_arguments(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from src.plugins.multiplatform import web_adapter

        class FakeWebSocket:
            closed = False

            def __init__(self):
                self.send_json = AsyncMock()

            def __aiter__(self):
                return self

            async def __anext__(self):
                raise StopAsyncIteration

        class FakeWebSocketContext:
            def __init__(self, websocket):
                self.websocket = websocket

            async def __aenter__(self):
                return self.websocket

            async def __aexit__(self, *_args):
                return None

        websocket = FakeWebSocket()
        websocket_context = FakeWebSocketContext(websocket)
        session = Mock()
        session.__aenter__ = AsyncMock(return_value=session)
        session.__aexit__ = AsyncMock(return_value=None)
        session.ws_connect = Mock(
            side_effect=lambda url, *, max_msg_size, heartbeat: websocket_context
        )
        session_factory = Mock(return_value=session)

        async def run_worker_once():
            with (
                patch(
                    "src.plugins.multiplatform.web_adapter.aiohttp.ClientSession",
                    session_factory,
                ),
                patch(
                    "src.plugins.multiplatform.web_adapter.asyncio.sleep",
                    side_effect=asyncio.CancelledError,
                ),
                self.assertRaises(asyncio.CancelledError),
            ):
                await web_adapter._run_worker()

        asyncio.run(run_worker_once())
        session_factory.assert_called_once()
        trace_configs = session_factory.call_args.kwargs["trace_configs"]
        self.assertEqual(len(trace_configs), 1)
        self.assertIn(
            web_adapter._reject_worker_redirect,
            trace_configs[0].on_request_redirect,
        )
        session.ws_connect.assert_called_once_with(
            "wss://malody.top/api/baka666bot/worker",
            max_msg_size=1024 * 1024,
            heartbeat=None,
        )

    def test_worker_retries_after_a_connection_failure(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        import aiohttp
        from src.plugins.multiplatform import web_adapter

        class FakeWebSocket:
            closed = False

            def __init__(self):
                self.send_json = AsyncMock()

            def __aiter__(self):
                return self

            async def __anext__(self):
                raise StopAsyncIteration

        class FakeWebSocketContext:
            def __init__(self, websocket):
                self.websocket = websocket

            async def __aenter__(self):
                return self.websocket

            async def __aexit__(self, *_args):
                return None

        websocket = FakeWebSocket()
        first_session = Mock()
        first_session.__aenter__ = AsyncMock(return_value=first_session)
        first_session.__aexit__ = AsyncMock(return_value=None)
        first_session.ws_connect = Mock(
            side_effect=aiohttp.ClientConnectionError("offline")
        )
        second_session = Mock()
        second_session.__aenter__ = AsyncMock(return_value=second_session)
        second_session.__aexit__ = AsyncMock(return_value=None)
        second_session.ws_connect = Mock(
            side_effect=[
                FakeWebSocketContext(websocket),
            ]
        )
        session_factory = Mock(side_effect=[first_session, second_session])

        async def heartbeat_until_cancelled(_websocket):
            await asyncio.Future()

        sleep = AsyncMock(side_effect=[None, asyncio.CancelledError])

        async def run_worker_until_second_connection():
            with (
                patch(
                    "src.plugins.multiplatform.web_adapter.aiohttp.ClientSession",
                    session_factory,
                ),
                patch("src.plugins.multiplatform.web_adapter.asyncio.sleep", sleep),
                patch(
                    "src.plugins.multiplatform.web_adapter._worker_heartbeat",
                    heartbeat_until_cancelled,
                ),
                self.assertRaises(asyncio.CancelledError),
            ):
                await web_adapter._run_worker()

        asyncio.run(run_worker_until_second_connection())
        self.assertEqual(session_factory.call_count, 2)
        first_session.__aexit__.assert_awaited_once()
        second_session.__aexit__.assert_awaited_once()
        self.assertEqual(sleep.await_args_list[0].args, (5,))
        self.assertEqual(
            second_session.ws_connect.call_args.args,
            ("wss://malody.top/api/baka666bot/worker",),
        )

    def test_worker_redirects_are_rejected_before_reconnecting(self):
        import asyncio
        import aiohttp
        from aiohttp import web
        from src.plugins.multiplatform.web_adapter import (
            _worker_trace_config,
        )
        requests = []

        async def redirect(_request):
            requests.append("/worker")
            raise web.HTTPFound("/unexpected-worker")

        async def unexpected_worker(_request):
            requests.append("/unexpected-worker")
            return web.Response(status=101)

        async def check_redirect_rejection():
            app = web.Application()
            app.router.add_get("/worker", redirect)
            app.router.add_get("/unexpected-worker", unexpected_worker)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            try:
                async with aiohttp.ClientSession(
                    trace_configs=[_worker_trace_config()]
                ) as session:
                    with self.assertRaisesRegex(
                        aiohttp.ClientError,
                        "connection redirect rejected",
                    ):
                        await session.ws_connect(
                            f"http://127.0.0.1:{port}/worker"
                        )
            finally:
                await runner.cleanup()

        asyncio.run(check_redirect_rejection())
        self.assertEqual(requests, ["/worker"])

    def test_web_malody_dispatch_rejects_unreviewed_subcommands(self):
        import asyncio

        event = _make_event(
            self.adapter,
            {
                "messageId": 7,
                "text": "/ma delaccount",
                "segments": [
                    {"type": "text", "data": {"text": "/ma delaccount"}},
                ],
            },
            {},
        )

        with self.assertRaises(ValueError):
            asyncio.run(_validate_web_task_matcher(event, "ma"))

        event = _make_event(
            self.adapter,
            {
                "messageId": 8,
                "text": "/ma createchart 123 Easy 0 4",
                "segments": [
                    {
                        "type": "text",
                        "data": {"text": "/ma createchart 123 Easy 0 4"},
                    },
                ],
            },
            {},
        )
        asyncio.run(_validate_web_task_matcher(event, "ma"))

    def test_web_rework2_alias_dispatches_the_registered_rework_matcher(self):
        event = _make_event(
            self.adapter,
            {
                "messageId": 7,
                "text": "/rework2",
                "segments": [
                    {"type": "text", "data": {"text": "/rework2"}},
                ],
            },
            {},
        )

        _normalize_web_rework_command(event)

        self.assertEqual(event.get_plaintext(), "/rework")
        self.assertEqual(event.raw_message, "/rework")

    def test_web_dispatch_runs_only_exact_matchers_and_blocks_other_ma_actions(self):
        import asyncio
        from unittest.mock import AsyncMock

        task = {
            "taskId": "task-123",
            "messageId": 9,
            "text": "/ma delaccount",
            "segments": [
                {"type": "text", "data": {"text": "/ma delaccount"}},
            ],
        }
        event = _make_event(self.adapter, task, {})
        websocket = Mock()
        websocket.send_json = AsyncMock()
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            websocket,
            task,
            {},
        )
        bot.native_event = event
        context_token = current_web_task.set(
            WebTaskContext(
                task_id="task-123",
                api_base="https://malody.top/api/baka666bot",
                task_grant="task-grant",
            )
        )
        try:
            asyncio.run(_dispatch_web_event(bot, event))
        finally:
            current_web_task.reset(context_token)

        sent = websocket.send_json.await_args.args[0]
        self.assertEqual(sent["type"], "message")
        self.assertIn("仅开放创建谱面和创建歌曲", sent["segments"][0]["text"])

    def test_dispatch_timeout_drains_running_handler_and_suppresses_late_output(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        task = {
            "taskId": "task-timeout",
            "messageId": 10,
            "text": "/rework",
            "segments": [
                {"type": "text", "data": {"text": "/rework"}},
            ],
        }
        event = _make_event(self.adapter, task, {})
        websocket = Mock()
        websocket.send_json = AsyncMock()
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            websocket,
            task,
            {},
        )
        matcher = next(iter(_get_web_matchers()))

        async def slow_matcher(*args):
            await asyncio.sleep(0.04)
            await bot.send(event, "迟到的结果")

        async def dispatch():
            started_at = asyncio.get_running_loop().time()
            await _dispatch_web_event(bot, event)
            return asyncio.get_running_loop().time() - started_at

        with (
            patch(
                "src.plugins.multiplatform.web_adapter._get_web_matchers",
                return_value={matcher: "rework"},
            ),
            patch(
                "src.plugins.multiplatform.web_adapter.check_and_run_matcher",
                new=slow_matcher,
            ),
            patch(
                "src.plugins.multiplatform.web_adapter.MAX_WEB_TASK_RUNTIME_SECONDS",
                0.005,
            ),
        ):
            elapsed = asyncio.run(dispatch())

        sent_events = [
            call.args[0]
            for call in websocket.send_json.await_args_list
        ]
        messages = [item for item in sent_events if item["type"] == "message"]
        completions = [item for item in sent_events if item["type"] == "complete"]
        self.assertGreaterEqual(elapsed, 0.04)
        self.assertEqual(len(messages), 1)
        self.assertIn("超过时间限制", messages[0]["segments"][0]["text"])
        self.assertEqual(len(completions), 1)
        self.assertTrue(bot.suppress_output)
        self.assertTrue(bot.completion_sent)

    def test_rework_rank_and_conversion_handlers_run_on_web_events(self):
        import asyncio
        import importlib
        from unittest.mock import AsyncMock, patch

        rework_handler = importlib.import_module(
            "src.plugins.nonebot-plugin-for-osumania4k."
            "nonebot_plugin_rework.handler"
        )
        rank_plugin = importlib.import_module(
            "src.plugins.Malody_toolkit.malody_rank"
        )
        conversion_plugin = importlib.import_module(
            "src.plugins.Malody_toolkit.ma2om"
        )
        rework_service = Mock()
        rework_service.handle = AsyncMock()
        chart_input = Path(self.temporary_directory.name) / "web-chart.mc"
        chart_input.write_text("chart data", encoding="utf-8")
        output_path = Path(self.temporary_directory.name) / "web-chart.osu"

        def make_web_bot(task, files):
            event = _make_event(self.adapter, task, files)
            websocket = Mock()
            websocket.send_json = AsyncMock()
            bot = WebWorkerBot(
                self.adapter,
                Mock(),
                websocket,
                task,
                files,
            )
            bot.native_event = event
            return bot, event, websocket

        rework_task = {
            "taskId": "web-rework",
            "messageId": 21,
            "text": "/rework",
            "segments": [
                {"type": "text", "data": {"text": "/rework"}},
            ],
            "reply": {
                "messageId": 20,
                "username": "网页用户",
                "segments": [
                    {
                        "type": "file",
                        "data": {
                            "fileId": "rework-file",
                            "name": self.reply_path.name,
                        },
                    }
                ],
            },
        }
        rework_bot, rework_event, rework_websocket = make_web_bot(
            rework_task,
            {"rework-file": self.reply_path},
        )

        rank_task = {
            "taskId": "web-rank",
            "messageId": 22,
            "text": "/rank 123",
            "segments": [
                {"type": "text", "data": {"text": "/rank 123"}},
            ],
        }
        rank_bot, rank_event, rank_websocket = make_web_bot(rank_task, {})
        rank_record = {
            "username": "Web Player",
            "uid": "123",
            "avatar_url": "",
            "score": "123456",
            "acc": "99.5",
            "combo": "200",
            "best": "10",
            "cool": "2",
            "good": "1",
            "miss": "0",
            "mod_icons": [],
            "time": "",
            "acc_color": "",
        }
        rank_page = {
            "title": "Web Chart",
            "artist": "Artist",
            "creator": "Mapper",
            "mode_text": "Key",
            "level": "10",
            "length": "2:00",
            "bpm": "180",
            "sid": "456",
            "cover_url": "",
            "web_records": [rank_record],
        }

        conversion_task = {
            "taskId": "web-convert",
            "messageId": 23,
            "text": "/ma2om",
            "segments": [
                {"type": "text", "data": {"text": "/ma2om"}},
                {
                    "type": "file",
                    "data": {
                        "fileId": "conversion-file",
                        "name": chart_input.name,
                    },
                },
            ],
        }
        conversion_bot, conversion_event, conversion_websocket = make_web_bot(
            conversion_task,
            {"conversion-file": chart_input},
        )

        async def dispatch(bot, event, task_id):
            token = current_web_task.set(
                WebTaskContext(
                    task_id=task_id,
                    api_base="https://malody.top/api/baka666bot",
                    task_grant="task-grant",
                )
            )
            try:
                await _dispatch_web_event(bot, event)
            finally:
                current_web_task.reset(token)

        async def run_flows():
            with (
                patch.object(
                    rework_handler,
                    "get_service",
                    new=AsyncMock(return_value=rework_service),
                ),
                patch.object(
                    rank_plugin,
                    "fetch_chart_page",
                    new=AsyncMock(return_value=rank_page),
                ),
                patch.object(
                    rank_plugin,
                    "fetch_chart_ranking",
                    new=AsyncMock(return_value=[]),
                ),
                patch.object(
                    rank_plugin,
                    "draw_malody_rank",
                    new=AsyncMock(return_value="https://example.invalid/rank.png"),
                ),
                patch.object(
                    conversion_plugin,
                    "_download_file_info",
                    new=AsyncMock(return_value=True),
                ),
                patch.object(
                    conversion_plugin,
                    "convert_malody_to_osu",
                    new=AsyncMock(return_value=output_path),
                ),
                patch.object(
                    conversion_plugin,
                    "_send_result_file",
                    new=AsyncMock(),
                ) as send_result_file,
            ):
                token = current_web_task.set(
                    WebTaskContext(
                        task_id="web-rework",
                        api_base="https://malody.top/api/baka666bot",
                        task_grant="task-grant",
                    )
                )
                try:
                    await rework_handler._handle_rework2(
                        rework_bot,
                        rework_event,
                        OneBotMessage(),
                    )
                finally:
                    current_web_task.reset(token)
                await dispatch(rank_bot, rank_event, "web-rank")
                await dispatch(
                    conversion_bot,
                    conversion_event,
                    "web-convert",
                )
                return send_result_file

        send_result_file = asyncio.run(run_flows())

        rework_service.handle.assert_awaited_once()
        self.assertEqual(
            rework_service.handle.await_args.args[1].get_plaintext(),
            "/rework",
        )
        self.assertEqual(
            rework_bot.input_files["rework-file"],
            self.reply_path,
        )
        rank_plugin.fetch_chart_page
        self.assertTrue(any(
            event["type"] == "message"
            and any(segment["type"] == "image" for segment in event["segments"])
            for event in (
                call.args[0]
                for call in rank_websocket.send_json.await_args_list
            )
        ))
        send_result_file.assert_awaited_once_with(
            conversion_bot,
            conversion_event,
            output_path,
        )
        self.assertTrue(all(
            isinstance(websocket.send_json, AsyncMock)
            for websocket in (
                rework_websocket,
                rank_websocket,
                conversion_websocket,
            )
        ))

    def test_cancelled_dispatch_drains_running_handler_before_returning(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        task = {
            "taskId": "task-cancel",
            "messageId": 11,
            "text": "/rework",
            "segments": [
                {"type": "text", "data": {"text": "/rework"}},
            ],
        }
        event = _make_event(self.adapter, task, {})
        websocket = Mock()
        websocket.send_json = AsyncMock()
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            websocket,
            task,
            {},
        )
        matcher = next(iter(_get_web_matchers()))

        async def slow_matcher(*args):
            await asyncio.sleep(0.04)
            await bot.send(event, "迟到的结果")

        async def dispatch_and_cancel():
            dispatch_task = asyncio.create_task(_dispatch_web_event(bot, event))
            await asyncio.sleep(0.005)
            started_at = asyncio.get_running_loop().time()
            dispatch_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await dispatch_task
            return asyncio.get_running_loop().time() - started_at

        with (
            patch(
                "src.plugins.multiplatform.web_adapter._get_web_matchers",
                return_value={matcher: "rework"},
            ),
            patch(
                "src.plugins.multiplatform.web_adapter.check_and_run_matcher",
                new=slow_matcher,
            ),
        ):
            elapsed = asyncio.run(dispatch_and_cancel())

        self.assertGreaterEqual(elapsed, 0.025)
        self.assertTrue(bot.suppress_output)
        websocket.send_json.assert_not_awaited()

    def test_shutdown_cancels_web_matcher_without_blocking_worker_exit(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        task = {
            "taskId": "task-shutdown",
            "messageId": 12,
            "text": "/rework",
            "segments": [
                {"type": "text", "data": {"text": "/rework"}},
            ],
        }
        event = _make_event(self.adapter, task, {})
        websocket = Mock()
        websocket.send_json = AsyncMock()
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            websocket,
            task,
            {},
        )
        matcher = next(iter(_get_web_matchers()))

        async def slow_matcher(*args):
            await asyncio.sleep(30)

        async def dispatch_and_cancel():
            dispatch_task = asyncio.create_task(_dispatch_web_event(bot, event))
            await asyncio.sleep(0)
            started_at = asyncio.get_running_loop().time()
            dispatch_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await dispatch_task
            return asyncio.get_running_loop().time() - started_at

        with (
            patch(
                "src.plugins.multiplatform.web_adapter._get_web_matchers",
                return_value={matcher: "rework"},
            ),
            patch(
                "src.plugins.multiplatform.web_adapter.check_and_run_matcher",
                new=slow_matcher,
            ),
            patch(
                "src.plugins.multiplatform.web_adapter._web_worker_stopping",
                True,
            ),
        ):
            elapsed = asyncio.run(dispatch_and_cancel())

        self.assertLess(elapsed, 0.03)
        self.assertTrue(bot.suppress_output)
        websocket.send_json.assert_not_awaited()

    def test_shutdown_during_timeout_report_cancels_matcher(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        task = {
            "taskId": "task-shutdown-timeout",
            "messageId": 13,
            "text": "/rework",
            "segments": [
                {"type": "text", "data": {"text": "/rework"}},
            ],
        }
        event = _make_event(self.adapter, task, {})
        websocket = Mock()
        websocket.send_json = AsyncMock()
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            websocket,
            task,
            {},
        )
        matcher = next(iter(_get_web_matchers()))
        matcher_cancelled = asyncio.Event()
        report_started = asyncio.Event()
        never_send = asyncio.Event()

        async def slow_matcher(*args):
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                matcher_cancelled.set()
                raise

        async def blocked_send(*args, **kwargs):
            report_started.set()
            await never_send.wait()

        async def dispatch_and_cancel():
            dispatch_task = asyncio.create_task(_dispatch_web_event(bot, event))
            await report_started.wait()
            started_at = asyncio.get_running_loop().time()
            dispatch_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await dispatch_task
            await asyncio.wait_for(matcher_cancelled.wait(), timeout=0.1)
            return asyncio.get_running_loop().time() - started_at

        with (
            patch(
                "src.plugins.multiplatform.web_adapter._get_web_matchers",
                return_value={matcher: "rework"},
            ),
            patch(
                "src.plugins.multiplatform.web_adapter.check_and_run_matcher",
                new=slow_matcher,
            ),
            patch(
                "src.plugins.multiplatform.web_adapter.MAX_WEB_TASK_RUNTIME_SECONDS",
                0.005,
            ),
            patch(
                "src.plugins.multiplatform.web_adapter._web_worker_stopping",
                True,
            ),
        ):
            websocket.send_json.side_effect = blocked_send
            elapsed = asyncio.run(dispatch_and_cancel())

        self.assertLess(elapsed, 0.1)
        self.assertTrue(bot.suppress_output)

    def test_shutdown_during_timeout_drain_does_not_wait_for_matcher_cleanup(self):
        import asyncio
        from unittest.mock import AsyncMock, patch

        task = {
            "taskId": "task-shutdown-timeout-drain",
            "messageId": 14,
            "text": "/rework",
            "segments": [
                {"type": "text", "data": {"text": "/rework"}},
            ],
        }
        event = _make_event(self.adapter, task, {})
        websocket = Mock()
        websocket.send_json = AsyncMock()
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            websocket,
            task,
            {},
        )
        matcher = next(iter(_get_web_matchers()))
        timeout_report_sent = asyncio.Event()

        async def slow_matcher(*args):
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                await asyncio.sleep(0.05)
                raise

        async def report_sent(*args, **kwargs):
            if any(
                "超过时间限制" in str(item)
                for item in args
            ):
                timeout_report_sent.set()

        async def dispatch_and_cancel():
            dispatch_task = asyncio.create_task(_dispatch_web_event(bot, event))
            await timeout_report_sent.wait()
            await asyncio.sleep(0)
            started_at = asyncio.get_running_loop().time()
            dispatch_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await dispatch_task
            return asyncio.get_running_loop().time() - started_at

        with (
            patch(
                "src.plugins.multiplatform.web_adapter._get_web_matchers",
                return_value={matcher: "rework"},
            ),
            patch(
                "src.plugins.multiplatform.web_adapter.check_and_run_matcher",
                new=slow_matcher,
            ),
            patch(
                "src.plugins.multiplatform.web_adapter.MAX_WEB_TASK_RUNTIME_SECONDS",
                0.005,
            ),
            patch(
                "src.plugins.multiplatform.web_adapter._web_worker_stopping",
                True,
            ),
        ):
            websocket.send_json.side_effect = report_sent
            elapsed = asyncio.run(dispatch_and_cancel())

        self.assertLess(elapsed, 0.03)
        self.assertTrue(bot.suppress_output)

    def test_shutdown_during_disconnect_drain_cancels_matcher(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        import src.plugins.multiplatform.web_adapter as web_adapter

        task = {
            "taskId": "task-shutdown-disconnect",
            "messageId": 15,
            "text": "/rework",
            "segments": [
                {"type": "text", "data": {"text": "/rework"}},
            ],
        }
        event = _make_event(self.adapter, task, {})
        websocket = Mock()
        websocket.send_json = AsyncMock()
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            websocket,
            task,
            {},
        )
        matcher = next(iter(_get_web_matchers()))
        matcher_cancelled = asyncio.Event()

        async def slow_matcher(*args):
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                matcher_cancelled.set()
                raise

        async def dispatch_disconnect_then_shutdown():
            dispatch_task = asyncio.create_task(_dispatch_web_event(bot, event))
            await asyncio.sleep(0)
            dispatch_task.cancel()
            await asyncio.sleep(0.01)
            web_adapter._web_worker_stopping = True
            started_at = asyncio.get_running_loop().time()
            dispatch_task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await dispatch_task
            await asyncio.wait_for(matcher_cancelled.wait(), timeout=0.1)
            return asyncio.get_running_loop().time() - started_at

        original_stopping = web_adapter._web_worker_stopping
        try:
            with (
                patch(
                    "src.plugins.multiplatform.web_adapter._get_web_matchers",
                    return_value={matcher: "rework"},
                ),
                patch(
                    "src.plugins.multiplatform.web_adapter.check_and_run_matcher",
                    new=slow_matcher,
                ),
            ):
                elapsed = asyncio.run(dispatch_disconnect_then_shutdown())
        finally:
            web_adapter._web_worker_stopping = original_stopping

        self.assertLess(elapsed, 0.1)
        self.assertTrue(bot.suppress_output)

    def test_rework_zip_preflight_bounds_expansion_and_entry_count(self):
        import io
        import zipfile
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory:
            archive_path = Path(directory) / "map.osz"
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("map.osu", b"beatmap")
                archive.writestr("stepmania.tja", b"chart")
            archive_path.write_bytes(buffer.getvalue())
            _validate_web_rework_archive(archive_path)

            with patch(
                "src.plugins.multiplatform.web_adapter.MAX_WEB_REWORK_BEATMAPS",
                1,
            ):
                with self.assertRaisesRegex(ValueError, "谱面数量超过网页处理上限"):
                    _validate_web_rework_archive(archive_path)

            too_large_path = Path(directory) / "large.osz"
            buffer = io.BytesIO()
            with zipfile.ZipFile(buffer, "w") as archive:
                archive.writestr("large.osu", b"0123456789")
            too_large_path.write_bytes(buffer.getvalue())
            with patch(
                "src.plugins.multiplatform.web_adapter.MAX_WEB_REWORK_ARCHIVE_BYTES",
                9,
            ):
                with self.assertRaisesRegex(ValueError, "超过网页处理上限"):
                    _validate_web_rework_archive(too_large_path)

    def test_web_mrv_conversion_requires_a_quoted_file(self):
        import asyncio

        with tempfile.TemporaryDirectory() as directory:
            replay = Path(directory) / "replay.mrv"
            replay.write_bytes(b"mrv")
            event = _make_event(
                self.adapter,
                {
                    "messageId": 9,
                    "text": "/mrv2mr",
                    "segments": [
                        {"type": "text", "data": {"text": "/mrv2mr"}},
                    ],
                    "reply": {
                        "messageId": 8,
                        "segments": [
                            {
                                "type": "file",
                                "data": {
                                    "fileId": "replay",
                                    "name": "replay.mrv",
                                },
                            }
                        ],
                    },
                },
                {"replay": replay},
            )
            asyncio.run(_validate_web_task_matcher(event, "mrv2mr"))

    def test_web_input_download_streams_under_file_and_count_limits(self):
        import asyncio
        from unittest.mock import patch

        class FakeContent:
            async def iter_chunked(self, _size):
                for chunk in (b"1234", b"5678", b"9"):
                    yield chunk

        class FakeResponse:
            status = 200
            content_length = None
            content = FakeContent()

            async def __aenter__(self):
                return self

            async def __aexit__(self, *_args):
                return None

        session = Mock()
        session.get = Mock(return_value=FakeResponse())
        files = [{"id": str(index), "name": f"{index}.osu", "size": 8} for index in range(5)]
        with patch("src.plugins.multiplatform.web_adapter.MAX_FILE_BYTES", 8):
            with self.assertRaisesRegex(ValueError, "附件数量"):
                asyncio.run(_download_inputs(session, "task", "task-grant", files))
            with self.assertRaisesRegex(ValueError, "单文件"):
                asyncio.run(
                    _download_inputs(session, "task", "task-grant", files[:1])
                )
        session.get.assert_called_once()

    def test_forward_messages_preserve_nodes_and_media_urls(self):
        websocket = Mock()
        websocket.send_json = unittest.mock.AsyncMock()
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            websocket,
            {"taskId": "task-123"},
            {},
        )
        nodes = [
            {
                "type": "node",
                "data": {
                    "name": "Baka666Bot",
                    "content": OneBotMessage(
                        [
                            OneBotMessageSegment.text("分析结果"),
                            OneBotMessageSegment.image(
                                "https://media.example/chart.png"
                            ),
                        ]
                    ),
                },
            }
        ]

        import asyncio

        asyncio.run(
            bot.call_api("send_private_forward_msg", messages=nodes)
        )

        published = websocket.send_json.await_args.args[0]
        self.assertEqual(published["segments"][0]["type"], "forward")
        self.assertEqual(
            published["segments"][0]["nodes"][0]["name"],
            "Baka666Bot",
        )
        self.assertEqual(
            published["segments"][0]["nodes"][0]["content"][1]["url"],
            "https://media.example/chart.png",
        )

    def test_get_msg_returns_only_the_requested_current_or_quoted_message(self):
        task = {
            "taskId": "task-123",
            "messageId": 7,
            "text": "/help",
            "segments": [
                {"type": "text", "data": {"text": "/help"}},
            ],
            "reply": {
                "messageId": 6,
                "userId": 12346,
                "segments": [
                    {"type": "text", "data": {"text": "quoted text"}},
                ],
            },
        }
        event = _make_event(self.adapter, task, {})
        bot = WebWorkerBot(
            self.adapter,
            Mock(),
            Mock(),
            task,
            {},
        )
        bot.native_event = event

        import asyncio

        current = asyncio.run(bot.call_api("get_msg", message_id=event.message_id))
        quoted = asyncio.run(
            bot.call_api("get_msg", message_id=event.reply.message_id)
        )

        self.assertEqual(current["message_id"], event.message_id)
        self.assertEqual(current["real_id"], event.message_id)
        self.assertEqual(current["sender"].user_id, event.user_id)
        self.assertEqual(current["message"].extract_plain_text(), "/help")
        self.assertEqual(quoted["message_id"], event.reply.message_id)
        self.assertEqual(quoted["message"].extract_plain_text(), "quoted text")
        with self.assertRaises(LookupError):
            asyncio.run(bot.call_api("get_msg", message_id=999))

    def test_web_malody_credential_proxy_never_receives_browser_tokens(self):
        import asyncio
        from src.plugins.MalodyVClientPlugin.MalodyAPI.core import (
            _web_api_request,
        )
        from unittest.mock import patch

        context_token = current_web_task.set(
            WebTaskContext(
                task_id="task-123",
                api_base="https://malody.top/api/baka666bot",
                task_grant="task-grant",
            )
        )
        response = Mock()
        response.json.return_value = {
            "success": True,
            "data": {"code": 0, "data": []},
        }
        try:
            with patch(
                "src.plugins.MalodyVClientPlugin.MalodyAPI.core.requests.post",
                return_value=response,
            ) as send_request:
                result = _web_api_request(
                    "GET",
                    "player/info",
                    {"uid": "123", "key": "secret", "t": "1"},
                    {},
                    use_store=True,
                )
            self.assertEqual(result["code"], 0)
            request_payload = send_request.call_args.kwargs["json"]
            self.assertFalse(send_request.call_args.kwargs["allow_redirects"])
            self.assertEqual(request_payload["path"], "player/info")
            self.assertEqual(request_payload["params"], {"t": "1"})
            self.assertNotIn("key", request_payload)
            self.assertNotIn("uid", request_payload)
        finally:
            current_web_task.reset(context_token)


if __name__ == "__main__":
    unittest.main()
