"""Memory control for a dedicated, single-page retail Edge profile."""

import os

from playwright.sync_api import Error


def launch(pw, folder):
    lean = os.getenv("RETAIL_LOW_MEMORY", "1") != "0"
    flags = [
        "--disable-background-mode",
        "--blink-settings=imagesEnabled=false",
        "--disable-remote-fonts",
        "--autoplay-policy=user-gesture-required",
    ]
    if lean:
        flags += [
            "--js-flags=--optimize-for-size",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-smooth-scrolling",
            "--disable-features=BackForwardCache",
            "--disable-component-update",
        ]
    return pw.chromium.launch_persistent_context(
        str(folder),
        channel="msedge",
        headless=True,
        args=flags,
        viewport=dict(width=1200, height=760) if lean else dict(width=1500, height=900),
        reduced_motion="reduce" if lean else "no-preference",
    )


class PageMemory:
    def __init__(self, page, log):
        self.session = None
        self.log = log
        if os.getenv("RETAIL_LOW_MEMORY", "1") == "0":
            return
        try:
            cd = page.context.new_cdp_session(page)
            cd.send(
                "Network.enable", dict(maxTotalBufferSize=0, maxResourceBufferSize=0)
            )
            ext = (
                "woff",
                "ttf",
                "otf",
                "mp4",
                "webm",
                "mp3",
                "m4a",
                "webp",
                "jpg",
                "jpeg",
                "png",
                "gif",
                "avif",
            )
            cd.send("Network.setBlockedURLs", {"urls": ["*." + s + "*" for s in ext]})
            self.session = cd
        except Error:
            log("资源过滤不可用，继续正常采集")

    def release(self):
        if self.session is None:
            return
        try:
            self.session.send("HeapProfiler.collectGarbage")
            self.session.send(
                "Memory.simulatePressureNotification", {"level": "critical"}
            )
        except Error:
            self.session = None
            self.log("主动回收不可用，改用浏览器自动回收")
