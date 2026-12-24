import json
import os
import re
import time
from pathlib import Path

from playwright.sync_api import TimeoutError as PWTimeout

url = "https://jsls.jinritemai.com/mfa/fund-control/account-center"


def log(*args):
    with open("progress.log", "a", encoding="utf8") as f:
        print(time.strftime("%F %T"), *args, file=f)


def check(p):
    if (
        "jinritemai.com/mfa/" not in p.url
        or "登录信息变更提醒" in p.locator("body").inner_text()
        or "请完成安全验证" in p.locator("body").inner_text()
    ):
        raise RuntimeError("登录需确认")


def dismiss(p):
    dialog = p.locator('[role="dialog"]:visible').last
    if not dialog.count():
        return False
    message = dialog.inner_text(timeout=1500)
    if "验证码" in message or "安全验证" in message:
        raise RuntimeError("登录需确认")
    close = dialog.locator(
        'button[aria-label="Close" i],button[aria-label="关闭"],[data-icon="close"],[aria-label="close" i],button[title="关闭"],.ant-modal-close,.auxo-modal-close'
    ).filter(visible=True)
    cancel = dialog.get_by_role(
        "button", name=re.compile("^(取消|关闭|暂不|以后再说|稍后再说|暂不签署)$")
    )
    action = (
        close.first if close.count() else (cancel.first if cancel.count() else None)
    )
    if action is None:
        return False
    title = message.splitlines()[0][:40] if message else "提示"
    action.click(timeout=1600)
    p.wait_for_timeout(250)
    if dialog.count():
        raise RuntimeError("弹窗未关闭：" + title)
    log("关闭弹窗", title)
    return True


def menu(p):
    check(p)
    tag = p.get_by_text("下级门店", exact=True).first
    expected = os.environ["RETAIL_ORGANIZATION"]
    for turn in range(3):
        if p.locator('[role="dialog"]:visible').count():
            if not dismiss(p):
                log("弹窗无安全关闭控件，重试工作台页面")
                p.goto(
                    "https://jsls.jinritemai.com/mfa/homepage",
                    wait_until="domcontentloaded",
                    timeout=20000,
                )
                continue
        if tag.is_visible():
            break
        try:
            p.mouse.move(450, 110)
            p.locator("span.text-zelwvP").first.hover(timeout=1800)
            tag.wait_for(timeout=2200)
        except PWTimeout:
            if turn == 2:
                raise RuntimeError("工作台菜单未恢复")
            p.goto(
                "https://jsls.jinritemai.com/mfa/homepage",
                wait_until="domcontentloaded",
                timeout=20000,
            )
    if not tag.is_visible():
        raise RuntimeError("下级门店菜单不可见")
    try:
        p.get_by_text(expected, exact=True).filter(visible=True).first.wait_for(
            timeout=2500
        )
    except PWTimeout as exc:
        raise RuntimeError("组织不符：" + expected) from exc


def discover(p):
    menu(p)
    box = p.locator(".orgList-QPyGN5")
    item = box.locator(".orgItem-c0rOfP")
    item.first.wait_for()
    box.hover()
    stalls = 0
    while stalls < 3:
        count = item.count()
        p.mouse.wheel(0, 5000)
        try:
            item.nth(count).wait_for(state="attached", timeout=2000)
            stalls = 0
        except PWTimeout:
            if not box.is_visible():
                menu(p)
                box.hover()
                continue
            if box.evaluate("e=>e.scrollHeight-e.scrollTop-e.clientHeight<3"):
                stalls += 1
            else:
                box.hover()
        if count % 200 == 0 or stalls:
            log("列表", count, stalls)
            if "加载失败" in box.inner_text():
                raise RuntimeError("列表加载异常")
    rows = item.evaluate_all(
        """es=>es.map(e=>[e.querySelector('.title-qqTgBQ')?.textContent,e.querySelector('.sp-tag-content')?.textContent])"""
    )
    names = [n for n, s in rows if s == "正常营业"]
    log(
        "总记录",
        len(rows),
        "正常营业",
        len(names),
        "同名",
        len(names) - len(set(names)),
    )
    if not names or not all(names):
        raise RuntimeError("名单不足")
    Path("names.json").write_text(
        json.dumps(names, ensure_ascii=False), encoding="utf8"
    )
    return names


def collect(p):
    if p.is_closed():
        pages = [
            q
            for q in p.context.pages
            if not q.is_closed() and "jinritemai.com/mfa/" in q.url
        ]
        if not pages:
            raise RuntimeError("没有可用的采集页面")
        p = pages[-1]
    p.set_default_timeout(5500)
    p.goto(url, wait_until="domcontentloaded", timeout=30000)
    log("已进入", p.url.split("?")[0])
    p.get_by_text("账户管理", exact=True).first.wait_for(timeout=12000)
    log("当前门店", p.locator("span.text-zelwvP").first.inner_text())
    names = (
        json.loads(Path("names.json").read_text(encoding="utf8"))
        if Path("names.json").exists()
        else discover(p)
    )
    import importlib

    import balances

    importlib.reload(balances).process(p, names)
