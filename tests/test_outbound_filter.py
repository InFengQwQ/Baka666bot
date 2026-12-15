import base64
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse
from urllib.request import url2pathname

from nonebot.adapters.onebot.v11 import Message, MessageSegment
from nonebot.adapters.onebot.v11.exception import ActionFailed

from src import outbound_filter

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
GIF = b"GIF89a" + b"\x01" * 32


def image_segment(payload: bytes) -> dict:
    encoded = base64.b64encode(payload).decode()
    return {"type": "image", "data": {"file": f"base64://{encoded}"}}


def forward_node(content) -> dict:
    return {"type": "node", "data": {"name": "n", "uin": "1", "content": content}}


class _OneBotStub:
    type = "OneBot V11"

    def __getattr__(self, name):
        return lambda *args, **kwargs: None


class _CompatStub(_OneBotStub):
    def __init__(self):
        self.native_bot = object()


class _RecordingBot(_OneBotStub):
    def __init__(self):
        self.calls = []

    async def call_api(self, api, **data):
        self.calls.append((api, data))


class SpoolImageTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        patcher = patch.object(
            outbound_filter.tempfile,
            "gettempdir",
            return_value=self.tmp.name,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_spools_base64_image_into_a_shared_file(self):
        segments = [image_segment(GIF)]
        self.assertTrue(outbound_filter._spool_images(segments))
        file = segments[0]["data"]["file"]
        self.assertTrue(file.startswith("file://"))
        path = Path(url2pathname(urlparse(file).path))
        self.assertEqual(path.suffix, ".gif")
        self.assertEqual(path.read_bytes(), GIF)

    def test_rewrites_real_message_segment(self):
        message = Message([MessageSegment.image(PNG)])
        self.assertTrue(outbound_filter._spool_images(message))
        self.assertTrue(message[0].data["file"].startswith("file://"))

    def test_keeps_unknown_payloads_and_bad_base64_inline(self):
        unknown = [image_segment(b"\x00" * 32)]
        self.assertFalse(outbound_filter._spool_images(unknown))
        self.assertTrue(unknown[0]["data"]["file"].startswith("base64://"))

        broken = [{"type": "image", "data": {"file": "base64://a"}}]
        self.assertFalse(outbound_filter._spool_images(broken))
        self.assertEqual(broken[0]["data"]["file"], "base64://a")

    def test_leaves_non_image_segments_alone(self):
        segments = [{"type": "text", "data": {"text": "hello"}}]
        self.assertFalse(outbound_filter._spool_images(segments))
        self.assertEqual(segments[0]["data"]["text"], "hello")

    def test_falls_back_to_base64_when_writing_fails(self):
        segments = [image_segment(GIF)]
        with patch.object(outbound_filter, "_spool_image", side_effect=OSError("disk full")):
            self.assertFalse(outbound_filter._spool_images(segments))
        self.assertTrue(segments[0]["data"]["file"].startswith("base64://"))

    def test_prunes_expired_spooled_files(self):
        old = Path(self.tmp.name) / "onebot-image-old.png"
        old.write_bytes(b"x")
        past = time.time() - 2 * 24 * 3600
        os.utime(old, (past, past))
        fresh = Path(self.tmp.name) / "onebot-image-fresh.png"
        fresh.write_bytes(b"x")

        self.assertTrue(outbound_filter._spool_images([image_segment(PNG)]))
        self.assertFalse(old.exists())
        self.assertTrue(fresh.exists())

    async def test_calling_api_hook_spools_image(self):
        data = {"group_id": 1, "message": [image_segment(PNG)]}
        bot = SimpleNamespace(type="OneBot V11")
        await outbound_filter._filter_calling_api(bot, "send_msg", data)
        self.assertTrue(data["message"][0]["data"]["file"].startswith("file://"))

    async def test_hook_runs_on_bot_with_dynamic_getattr(self):
        data = {"group_id": 1, "message": [image_segment(PNG)]}
        await outbound_filter._filter_calling_api(_OneBotStub(), "send_msg", data)
        self.assertTrue(data["message"][0]["data"]["file"].startswith("file://"))

    async def test_hook_skips_compat_relay_bot(self):
        data = {"group_id": 1, "message": [image_segment(PNG)]}
        await outbound_filter._filter_calling_api(_CompatStub(), "send_msg", data)
        self.assertTrue(data["message"][0]["data"]["file"].startswith("base64://"))

    async def test_rich_media_failure_notifies_the_target(self):
        for data, target in (
            (
                {"group_id": 1, "message": [image_segment(PNG)]},
                {"group_id": 1},
            ),
            (
                {"user_id": 2, "message": [image_segment(PNG)]},
                {"user_id": 2},
            ),
        ):
            bot = _RecordingBot()
            error = ActionFailed(
                status="failed",
                retcode=1200,
                message="rich media transfer failed",
            )
            await outbound_filter._notify_rich_media_failure(
                bot, error, "send_msg", data, None
            )
            self.assertEqual(
                bot.calls,
                [("send_msg", {"message": "图片过大，发不出去", **target})],
            )

    def test_failure_notice_is_not_filtered_as_chatter(self):
        message, changed, reason = outbound_filter.filter_message(
            "图片过大，发不出去"
        )
        self.assertFalse(changed)
        self.assertEqual(reason, "allowed")

    async def test_other_failures_are_ignored(self):
        bot = _RecordingBot()
        await outbound_filter._notify_rich_media_failure(
            bot,
            ActionFailed(status="failed", retcode=1200, message="network down"),
            "send_msg",
            {"group_id": 1, "message": [image_segment(PNG)]},
            None,
        )
        self.assertEqual(bot.calls, [])

    async def test_forward_nodes_spool_images(self):
        bot = SimpleNamespace(type="OneBot V11")
        for api, data in (
            (
                "send_group_forward_msg",
                {"group_id": 1, "messages": [forward_node([image_segment(GIF)])]},
            ),
            (
                "send_forward_msg",
                {
                    "message_type": "group",
                    "group_id": 1,
                    "messages": [forward_node(Message([MessageSegment.image(PNG)]))],
                },
            ),
        ):
            await outbound_filter._filter_calling_api(bot, api, data)
            content = data["messages"][0]["data"]["content"]
            segment = content[0] if isinstance(content, list) else content
            if isinstance(segment, dict):
                file = segment["data"]["file"]
            else:
                file = segment.data["file"]
            self.assertTrue(file.startswith("file://"))


if __name__ == "__main__":
    unittest.main()
