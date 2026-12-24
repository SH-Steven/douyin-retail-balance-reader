import csv
import json
import os
import re
import time
from collections import Counter
from decimal import Decimal
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout

from worker import check, log, menu, url

dest = (
    Path(
        os.environ.get(
            "RETAIL_OUTPUT_DIR", str(Path(__file__).resolve().parent / "output")
        )
    )
    / "小时达门店可提现金额.csv"
)


def safe(n):
    return "'" + n if n.startswith(("=", "-", "+", "@")) else n


counts = {}


def read_one(p, n, seq, repeat):
    if seq and counts.get(n) == 1:
        return ["", "", "同名搜索仅一条，未重复计入"]
    if p.locator("span.text-zelwvP").first.inner_text() == n and not repeat:
        return read_current(p, n)
    menu(p)
    inp = p.get_by_placeholder("请输入店铺名称/店铺ID")
    inp.hover()
    inp.fill(n)
    row = (
        p.locator(".orgItem-c0rOfP")
        .filter(has=p.get_by_text(n, exact=True))
        .filter(has_text="正常营业")
    )
    row.first.wait_for(state="attached", timeout=3600)
    if not row.first.is_visible():
        menu(p)
    row.first.wait_for(timeout=2200)
    if repeat:
        p.wait_for_timeout(700)
        counts[n] = row.count()
        log("同名核对", n, seq, row.count())
        if row.count() == 1 and seq > 0:
            return ["", "", "同名搜索仅一条，未重复计入"]
        if seq >= row.count():
            raise RuntimeError("同名门店数量不符")
    top = p.locator("span.text-zelwvP").first
    if top.inner_text() != n or (repeat and row.count() > 1):
        row.nth(seq).click()
        fail = p.get_by_text("该门店无法切换", exact=True)
        for i in range(60):
            if fail.is_visible():
                message = p.get_by_role("dialog").inner_text()
                if "超管未激活" not in message:
                    raise RuntimeError("无法切换")
                p.get_by_role("dialog").get_by_text("知道了", exact=True).click()
                return ["", "", "超管未激活，无法切换"]
            if "/mfa/homepage" in p.url and top.is_visible() and top.inner_text() == n:
                break
            p.wait_for_timeout(150)
        else:
            raise RuntimeError("切店失败")
    return read_current(p, n)


def current_shop_id(p):
    href = p.locator('a[href*="jsls_shop="]').first.get_attribute("href")
    match = re.search(r"[?&]jsls_shop=(\d+)(?:[&#]|$)", href or "")
    if not match:
        raise RuntimeError("无法核验门店 ID")
    return match[1]


def open_account(p):
    from urllib.parse import urlsplit

    from playwright.sync_api import Error

    location = urlsplit(p.url)
    target = "/mfa/fund-control/account-center"
    if (
        os.getenv("RETAIL_MENU_NAV", "1") != "0"
        and location.hostname == "jsls.jinritemai.com"
        and location.path.rstrip("/") == "/mfa/homepage"
    ):
        try:
            link = p.get_by_text("账户管理", exact=True).first
            if not link.is_visible():
                p.get_by_text("资金", exact=True).first.hover(timeout=1600)
            link.click(timeout=4500)
            p.wait_for_url("**/account-center**", timeout=10000)
            if urlsplit(p.url).path.rstrip("/") == target:
                p.get_by_role("tabpanel", name="货款账户").wait_for(timeout=8000)
                return
        except Error:
            if p.is_closed():
                raise
            check(p)
    try:
        p.goto(url, wait_until="domcontentloaded", timeout=20000)
    except Error as e:
        if "ERR_ABORTED" not in str(e):
            raise
        p.wait_for_timeout(250)
        if urlsplit(p.url).path.rstrip("/") != target:
            p.goto(url, wait_until="domcontentloaded", timeout=20000)


def read_current(p, n):
    top = p.locator("span.text-zelwvP").first
    if top.inner_text() != n:
        raise RuntimeError("店名异常")
    sid = current_shop_id(p)
    open_account(p)
    top.wait_for()
    if top.inner_text() != n or current_shop_id(p) != sid:
        raise RuntimeError("账户归属变化")
    panel = p.get_by_role("tabpanel", name="货款账户")
    panel.wait_for()
    for i in range(45):
        body = panel.inner_text()
        if "当前店铺未开通相关支付账户" in body:
            return [sid, "", "未开通支付账户"]
        fields = ["可提现金额", "总金额", "已冻结金额", "待结算金额"]
        head = body.split("账户总览", 1)[-1].split("全部提现")[0][:600]
        ms = [
            re.search(
                re.escape(k) + r"\s*(-?)\s*[¥￥]\s*(-?[0-9,]+\.\d{2})(?!\d)", head
            )
            for k in fields
        ]
        if all(ms) and "账户总览" in body:
            check(p)
            if top.inner_text() != n or current_shop_id(p) != sid:
                raise RuntimeError("账户归属变化")
            values = [
                format(Decimal((m[1] + m[2]).replace(",", "")), ".2f") for m in ms
            ]
            status = head.split("可提现金额")[0].strip().splitlines()
            return [
                sid,
                values[0],
                "已读取",
                *values[1:],
                status[0] if status else "未显示",
                time.strftime("%Y-%m-%d %H:%M:%S"),
            ]
        p.wait_for_timeout(150)
    raise RuntimeError("金额未显示")


def process(p, names):
    items = p.locator(".orgItem-c0rOfP")
    if items.count() >= len(names):
        rows = items.evaluate_all(
            """es=>es.map(e=>[e.querySelector('.title-qqTgBQ')?.textContent,e.querySelector('.sp-tag-content')?.textContent])"""
        )
        if [n for n, s in rows if s == "正常营业"] == names:
            with open(
                dest.parent / "小时达下级门店全名单.csv",
                "w",
                encoding="utf-8-sig",
                newline="",
            ) as f:
                wr = csv.writer(f)
                wr.writerow(["列表序号", "门店名称", "营业状态"])
                wr.writerows(
                    (i, safe(n), s or "未显示") for i, (n, s) in enumerate(rows, 1)
                )
            log("已保存全名单", len(rows), Counter(s for n, s in rows))
    cnt = Counter(names)
    rec = {}
    journal = Path("checks.jsonl")
    if journal.exists():
        for l in journal.read_text(encoding="utf8").splitlines():
            n, i, r = json.loads(l)
            rec[n, i] = r
    seen = Counter()
    keys = []
    for n in names:
        keys.append((n, seen[n]))
        seen[n] += 1

    def export():
        tmp = Path("export.tmp")
        with tmp.open("w", encoding="utf-8-sig", newline="") as f:
            wr = csv.writer(f)
            wr.writerow(
                [
                    "门店名称",
                    "店铺ID",
                    "营业状态",
                    "可提现金额（元）",
                    "总金额（元）",
                    "已冻结金额（元）",
                    "待结算金额（元）",
                    "账户状态",
                    "读取时间",
                    "读取状态",
                ]
            )
            for key in keys:
                s, a, msg, *extra = rec.get(key, ["", "", "待查询"])
                if not extra and a:
                    msg = "已取可提现，待补查"
                wr.writerow([safe(key[0]), s, "正常营业", a, *(extra or [""] * 5), msg])
        try:
            tmp.replace(dest)
        except PermissionError:
            log("文件被占用")
        nums = [Decimal(v[1]) for v in rec.values() if v[1]]
        log("已处理", len(rec), "已读", len(nums), "合计", sum(nums), "总数", len(keys))

    def rotate_page():
        nonlocal p
        old = p
        fresh = p.context.new_page()
        fresh.set_default_timeout(5500)
        try:
            fresh.goto(url, wait_until="domcontentloaded", timeout=20000)
            fresh.get_by_text("账户管理", exact=True).first.wait_for(timeout=10000)
            current = fresh.locator("span.text-zelwvP").first.inner_text()
            if current != old.locator("span.text-zelwvP").first.inner_text():
                raise RuntimeError("轮换后店名不符")
            fresh.get_by_role("tabpanel", name="货款账户").wait_for(timeout=8000)
            old.close()
            p = fresh
            import retail_memory

            p.memory_control = retail_memory.PageMemory(p, log)
            log("内存轮换完成", current)
        except Exception as e:
            log("内存轮换失败", str(e)[:120])
            if not fresh.is_closed():
                fresh.close()

    export()
    if Path("rotate.flag").exists():
        Path("rotate.flag").unlink()
        rotate_page()
    errors = 0
    for l in Path("progress.log").read_text(encoding="utf8").splitlines():
        if " 同名核对 " in l and l.endswith(" 0 1"):
            counts[l.split(" 同名核对 ")[1][:-4]] = 1
    backfill = [k for k in keys if k in rec and rec[k][1] and len(rec[k]) == 3]
    log("末尾补查", len(backfill))
    for key in [k for k in keys if k not in backfill] + backfill:
        if Path("reload.flag").exists():
            Path("reload.flag").unlink()
            raise RuntimeError("按断点更新")
        if key in rec and rec[key][2] != "待复核" and key not in backfill:
            continue
        n, i = key
        for turn in range(2):
            try:
                start = time.monotonic()
                r = read_one(p, n, i, cnt[n] if cnt[n] > 1 else 0)
                log("耗时", round(time.monotonic() - start, 2), r[2])
                if r[0] and any(rr[0] == r[0] for k, rr in rec.items() if k != key):
                    raise RuntimeError("重复ID")
                if key in backfill and (not r[1] or r[0] != rec[key][0]):
                    raise RuntimeError("补查未匹配原店铺ID")
                errors = 0
                break
            except Exception as e:
                log(n, str(e)[:140], p.url.split("?")[0], "读取异常")
                check(p)
                if p.get_by_role("dialog").count():
                    log("检测到对话框")
                if "验证码" in p.locator("body").inner_text()[-250:]:
                    raise
                if not turn:
                    try:
                        p.goto(
                            "https://jsls.jinritemai.com/mfa/homepage"
                            if p.get_by_role("dialog").count()
                            else url,
                            wait_until="domcontentloaded",
                            timeout=20000,
                        )
                        p.locator("span.text-zelwvP").first.wait_for()
                    except PWTimeout:
                        log("重载超时")
                else:
                    r = ["", "", "待复核"]
                    errors += 1
        if errors >= 4:
            raise RuntimeError("连续错误")
        if key in backfill and not r[1]:
            continue
        rec[key] = r
        with journal.open("a", encoding="utf8") as f:
            print(json.dumps([n, i, r], ensure_ascii=False), file=f)
        export()
        if hasattr(p, "memory_control"):
            p.memory_control.release()
        if len(rec) % 50 == 0:
            rotate_page()
    if (
        any(v[2] == "待复核" for v in rec.values())
        and not Path("recheck.flag").exists()
    ):
        Path("recheck.flag").touch()
        return process(p, names)
    log("已结束", Counter(r[2] for r in rec.values()))
