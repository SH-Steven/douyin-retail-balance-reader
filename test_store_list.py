"""Offline checks for ID scope, status handling, pagination and resume."""

import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from playwright.sync_api import sync_playwright

import store_list as sl


class Stores(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(os.chdir, Path.cwd())
        os.chdir(tmp.name)

    def test_input(self):
        path = Path("input.csv")
        path.write_text(
            "store_id,name,营业状态\n001,甲,\n001,甲,\n", encoding="utf-8-sig"
        )
        self.assertEqual(sl.load_list(path), [["001", "甲", ""]])
        for text in (
            "门店ID\n1.2E8",
            "store_id,name\n1,甲\n1,乙",
            "name\n甲",
            "store_id\n",
        ):
            path.write_text(text, encoding="utf8")
            with self.assertRaises(ValueError):
                sl.load_list(path)

    def test_status(self):
        entry = ["001", "甲", "导出未显示"]
        page = Mock()
        page.locator.return_value.first.inner_text.return_value = "甲"
        for live in sl.SKIP | {"", "不明确"}:
            with patch.object(sl, "locate", return_value=(None, "甲", live)):
                r = sl.lookup(page, entry)
                self.assertEqual(r[4], "按范围排除" if live in sl.SKIP else "待复核")
                self.assertFalse(any(r[5:9]))
        for live in sl.ACTIVE:
            with (
                patch.object(sl, "locate", return_value=(None, "甲", "")),
                patch.object(sl.balances, "current_shop_id", return_value="001"),
                patch.object(
                    sl.balances,
                    "read_current",
                    return_value=[
                        "001",
                        "0.00",
                        "已读取",
                        "1.00",
                        "1.00",
                        "0.00",
                        "正常",
                        "time",
                    ],
                ),
            ):
                r = sl.lookup(page, entry, ("甲", live))
                self.assertEqual(r[3:7], [live, "已读取", "0.00", "1.00"])
                self.assertEqual(len(r), len(sl.HEADER))
        self.assertEqual(sl.lookup(page, entry, ("乙", "正常营业"))[4], "待复核")
        with patch.object(sl, "locate", return_value=(None, "甲", "关店中")):
            self.assertEqual(sl.lookup(page, entry, ("甲", "正常营业"))[4], "待复核")

    def test_resume(self):
        stores = [["1", "甲", ""], ["2", "乙", ""]]

        def fake(page, entry, confirmed):
            return sl.result(
                entry, entry[1], "", "待复核" if entry[0] == "1" else "按范围排除"
            )

        with (
            patch.object(sl, "management", return_value={}),
            patch.object(sl, "lookup", side_effect=fake) as lookup,
        ):
            sl.run(Mock(), stores)
            lookup.reset_mock()
            sl.run(Mock(), stores)
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(lookup.call_args.args[1][0], "1")
        with open("指定门店余额.csv", encoding="utf-8-sig") as f:
            self.assertEqual([len(row) for row in csv.reader(f)], [len(sl.HEADER)] * 3)

    @patch.dict(os.environ, RETAIL_ORGANIZATION="示例")
    def test_pagination(self):
        body = """<span class="text-zelwvP">示例</span>
        <table><thead><tr><th></th><th>门店</th><th>营业状态</th></tr></thead>
        <tbody><tr><td></td><td>甲<br>门店ID：100</td><td>暂停营业</td></tr></tbody></table>
        <button title="下一页" onclick="document.querySelector('tbody tr').cells[1].innerHTML='乙<br>门店ID：101';this.disabled=true;this.setAttribute('aria-disabled','true')">下一页</button>"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch(channel="msedge", headless=True)
            page = browser.new_page()
            page.route(
                "**/*",
                lambda route: route.fulfill(
                    content_type="text/html; charset=utf-8", body=body
                ),
            )
            page.goto(sl.HOME)
            self.assertEqual(
                sl.management(page, set(map(str, range(101, 115)))),
                {"101": ("乙", "暂停营业")},
            )
            browser.close()
