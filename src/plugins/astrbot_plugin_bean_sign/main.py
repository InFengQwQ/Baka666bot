"""AstrBot 插件：黄豆举牌。

QQ / 群聊里发送：/黄豆 10101010
插件会在本地用无头 Edge 渲染随附的 Lottie 生成器页面，并把导出的 GIF 发回聊天。
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import pathlib
import sys
import threading

from astrbot.api import logger
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools, register

_PLUGIN_NAME = "astrbot_plugin_bean_sign"
_VERSION = "1.0.0"
_PLUGIN_DIR = pathlib.Path(__file__).resolve().parent
_WEB_DIR = _PLUGIN_DIR / "web"
_RENDERER_PATH = _PLUGIN_DIR / "renderer.py"
_CACHE_VERSION = "v1"
_CACHE_KEEP = 16

USAGE = (
    "黄豆举牌用法：\n"
    "/黄豆 10101010（也可以 /bean 10101010）\n"
    "1 = 对的对的，0 = 不对不对，x = 笑脸举不对，y = 哭脸举对\n"
    "从左到右为外层 → 内层，1~8 位。"
)


def _load_renderer():
    spec = importlib.util.spec_from_file_location(
        "astrbot_plugin_bean_sign_renderer", _RENDERER_PATH
    )
    if spec is None or spec.loader is None:
        raise RuntimeError("无法加载 renderer.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_RENDERER = _load_renderer()


@register(
    _PLUGIN_NAME,
    "zelova",
    "黄豆举牌：发送 /黄豆 10101010，本地无头 Edge 渲染举牌递归 GIF",
    _VERSION,
)
class BeanSignPlugin(Star):
    def __init__(self, context: Context) -> None:
        super().__init__(context)
        self.data_dir = StarTools.get_data_dir(_PLUGIN_NAME)
        self.cache_dir = self.data_dir / f"gif_cache_{_CACHE_VERSION}"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        # 无头浏览器 + 导出比较重，串行处理，避免多个命令同时拉起多个 Edge。
        self._lock = threading.Lock()

    def _cache_path(self, seq: str) -> pathlib.Path:
        return self.cache_dir / f"{seq}.gif"

    def _prune_cache(self) -> None:
        files = sorted(
            self.cache_dir.glob("*.gif"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old in files[_CACHE_KEEP:]:
            try:
                old.unlink()
            except OSError:
                pass

    def _render_blocking(self, seq: str) -> pathlib.Path:
        with self._lock:
            path = self._cache_path(seq)
            if path.is_file() and path.stat().st_size > 0:
                try:
                    os.utime(path, None)
                except OSError:
                    pass
                return path

            data = _RENDERER.render_gif(_WEB_DIR, seq)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_bytes(data)
            os.replace(tmp, path)
            self._prune_cache()
            return path

    @filter.command("黄豆", alias={"黄豆举牌", "bean"})
    async def bean_sign(self, event: AstrMessageEvent, seq: str = ""):
        """黄豆举牌：/黄豆 10101010（1/0/x/y，外层→内层，1~8 位）"""
        raw = (seq or "").strip()
        if not raw or raw.lower() in {"help", "帮助", "?", "？", "用法"}:
            yield event.plain_result(USAGE)
            return

        try:
            normalized = _RENDERER.normalize_sequence(raw)
        except ValueError as exc:
            yield event.plain_result(f"{exc}\n\n{USAGE}")
            return

        path = self._cache_path(normalized)
        try:
            if path.is_file() and path.stat().st_size > 0:
                try:
                    os.utime(path, None)
                except OSError:
                    pass
            else:
                path = await asyncio.to_thread(self._render_blocking, normalized)
        except Exception as exc:
            message = str(exc) or exc.__class__.__name__
            logger.error(
                "[bean_sign] 生成失败 seq=%s: %s", normalized, message, exc_info=True
            )
            if "缺少 Playwright" in message:
                requirements = _PLUGIN_DIR / "requirements.txt"
                message += (
                    f"\n请在 AstrBot 的 Python 环境执行：\n"
                    f'{sys.executable} -m pip install -r "{requirements}"'
                )
            elif "无头浏览器" in message:
                message += (
                    "\n也可以在 AstrBot 的 Python 环境执行：\n"
                    f"{sys.executable} -m playwright install chromium"
                )
            yield event.plain_result("黄豆举牌生成失败：" + message)
            return

        # image_result 支持本地文件路径；QQ 端会把它作为动图发送。
        yield event.image_result(str(path))
