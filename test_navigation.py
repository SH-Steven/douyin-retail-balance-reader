"""Offline navigation checks with synthetic stores. No account required."""

import os
import unittest
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from balances import read_current
from worker import url

HOME = "https://jsls.jinritemai.com/mfa/homepage"
HEADER = '<span class="text-zelwvP">样例店</span><a href="/?jsls_shop=123">店铺</a>'
PANEL = """<section role="tabpanel" aria-label="货款账户">
账户总览 正常 可提现金额 ¥0.00 总金额 ¥1.00 已冻结金额 ¥1.00 待结算金额 ¥0.00
</section>"""


class Navigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch(headless=True, channel="msedge")

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def test_routes(self):
        for mode, mismatch in [("1", False), ("0", False), ("1", True)]:
            with (
                self.subTest(mode=mode, mismatch=mismatch),
                patch.dict(os.environ, RETAIL_MENU_NAV=mode),
            ):
                page = self.browser.new_page()
                self.addCleanup(page.close)
                docs = []
                account = (
                    HEADER.replace("123", "456") + PANEL if mismatch else HEADER + PANEL
                )
                home = (
                    HEADER
                    + """<button>账户管理</button><script>
    document.querySelector('button').onclick=()=>{
     history.pushState({},'', '/mfa/fund-control/account-center');
     document.body.innerHTML=ACCOUNT;
    }</script>""".replace("ACCOUNT", repr(account))
                )

                def serve(route):
                    docs.append(route.request.url)
                    route.fulfill(
                        content_type="text/html; charset=utf-8",
                        body=home if route.request.url == HOME else account,
                    )

                page.route("**/*", serve)
                page.goto(HOME)
                if mismatch:
                    with self.assertRaisesRegex(RuntimeError, "账户归属变化"):
                        read_current(page, "样例店")
                else:
                    self.assertEqual(
                        read_current(page, "样例店")[:6],
                        ["123", "0.00", "已读取", "1.00", "1.00", "0.00"],
                    )
                self.assertEqual(docs, [HOME] if mode == "1" else [HOME, url])
