import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse
from urllib.request import url2pathname

from src import outbound_filter

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
GIF = b"GIF89a" + b"\x01" * 32


def image_segment(payload: bytes) -> dict:
    encoded = base64.b64encode(payload).decode()
    return {"type": "image", "data": {"file": f"base64://{encoded}"}}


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

    def test_keeps_unknown_payloads_inline(self):
        segments = [image_segment(b"\x00" * 32)]
        self.assertFalse(outbound_filter._spool_images(segments))
        self.assertTrue(segments[0]["data"]["file"].startswith("base64://"))

    def test_leaves_non_image_segments_alone(self):
        segments = [{"type": "text", "data": {"text": "hello"}}]
        self.assertFalse(outbound_filter._spool_images(segments))
        self.assertEqual(segments[0]["data"]["text"], "hello")

    async def test_calling_api_hook_spools_image(self):
        data = {"group_id": 1, "message": [image_segment(PNG)]}
        bot = SimpleNamespace(type="OneBot V11")
        await outbound_filter._filter_calling_api(bot, "send_msg", data)
        self.assertTrue(data["message"][0]["data"]["file"].startswith("file://"))


if __name__ == "__main__":
    unittest.main()
