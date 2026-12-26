"""把随插件附带的“黄豆举牌”网页交给无头浏览器渲染成 GIF。

这里只依赖 Python 标准库和 Playwright；Playwright 在真正渲染时才导入，
这样即使依赖还没装，插件本身也能被 AstrBot 正常加载并提示安装方法。
"""

from __future__ import annotations

import contextlib
import functools
import http.server
import re
import threading
from pathlib import Path
from urllib.parse import quote

_MAX_LEVELS = 8
_CLEAN_RE = re.compile(r"[\s,，、·\-_]+")
_SEQ_RE = re.compile(r"^[01xy]+$")


class RenderError(RuntimeError):
    """渲染失败时抛出，消息可以直接展示给用户。"""


def normalize_sequence(raw: object) -> str:
    """按网页端相同规则整理参数：去空白/分隔符、转小写、校验 1~8 位。"""
    s = _CLEAN_RE.sub("", str(raw if raw is not None else "").lower())
    if not s:
        raise ValueError("请输入制图参数，例如 10101010")
    if not _SEQ_RE.fullmatch(s):
        raise ValueError("只能输入 0、1、x、y")
    if len(s) > _MAX_LEVELS:
        raise ValueError(f"最多 {_MAX_LEVELS} 位（从左到右为外层到内层）")
    return s


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, fmt, *args):  # noqa: A003 - 基类方法签名
        return


@contextlib.contextmanager
def _serve_dir(directory: Path):
    """在 127.0.0.1 的随机端口提供生成器静态资源。"""
    handler = functools.partial(_QuietHandler, directory=str(directory))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, name="bean-sign-http", daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def _launch_browser(playwright):
    """优先用系统 Edge，其次 Chrome，最后 Playwright 自带的 Chromium。"""
    errors = []
    for channel in ("msedge", "chrome", None):
        kwargs = {
            "headless": True,
            "args": ["--no-sandbox", "--disable-gpu", "--hide-scrollbars"],
        }
        if channel:
            kwargs["channel"] = channel
        try:
            return playwright.chromium.launch(**kwargs)
        except Exception as exc:  # Playwright 的启动错误类型随平台变化
            errors.append(f"{channel or 'chromium'}: {exc}")
    raise RenderError(
        "无法启动无头浏览器（已尝试 Edge / Chrome / Playwright Chromium）。"
        "请安装 Microsoft Edge 或 Google Chrome；"
        "也可以执行 `python -m playwright install chromium` 安装内置 Chromium。"
    )


def render_gif(web_dir: Path, seq: str, timeout_ms: int = 120000) -> bytes:
    """把 seq 渲染为 GIF 字节。

    web_dir 应指向包含 index.html、js/、data/、images/ 的目录。
    """
    seq = normalize_sequence(seq)
    web_dir = Path(web_dir)
    if not (web_dir / "index.html").is_file():
        raise RenderError("找不到生成器页面资源（web/index.html）。")

    try:
        from playwright.sync_api import Error as PlaywrightError
        from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RenderError(
            "缺少 Playwright 依赖。请用 AstrBot 使用的 Python 执行："
            "python -m pip install -r requirements.txt"
        ) from exc

    try:
        with sync_playwright() as p:
            with _serve_dir(web_dir) as base_url:
                browser = _launch_browser(p)
                try:
                    context = browser.new_context(
                        accept_downloads=True,
                        viewport={"width": 1100, "height": 1500},
                    )
                    page = context.new_page()
                    page.set_default_timeout(30000)
                    page.goto(
                        f"{base_url}/index.html?seq={quote(seq)}",
                        wait_until="load",
                        timeout=30000,
                    )
                    page.wait_for_function(
                        """() => {
                            const e = document.getElementById('export');
                            const l = document.getElementById('preview-loading');
                            const err = document.getElementById('error');
                            if (!e || !l) return false;
                            return !e.disabled && l.hidden && (!err || err.hidden || !err.textContent);
                        }""",
                        timeout=30000,
                    )
                    with page.expect_download(timeout=timeout_ms) as download_info:
                        page.click("#export", timeout=10000)
                    download = download_info.value
                    path = download.path()
                    if not path:
                        raise RenderError("浏览器没有返回下载文件。")
                    data = Path(path).read_bytes()
                    if not data:
                        raise RenderError("生成的 GIF 为空。")
                    return data
                finally:
                    browser.close()
    except RenderError:
        raise
    except PlaywrightTimeoutError as exc:
        raise RenderError("生成超时：无头浏览器没有在限定时间内完成导出。") from exc
    except PlaywrightError as exc:
        raise RenderError(f"浏览器渲染失败：{exc}") from exc


__all__ = ["RenderError", "normalize_sequence", "render_gif"]
