import hashlib
import os
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = Path(__file__).resolve().parent
ORGANIZATION = os.environ.get("RETAIL_ORGANIZATION", "").strip()
if not ORGANIZATION:
    raise SystemExit("请设置 RETAIL_ORGANIZATION 为要查询的组织全名")
key = hashlib.sha256(ORGANIZATION.encode()).hexdigest()[:16]
PROFILE = Path(tempfile.gettempdir()) / ("retail-readonly-" + key)
OUTPUT = Path(os.environ.get("RETAIL_OUTPUT_DIR", str(BASE / "output"))).resolve() / key
HOME = "https://jsls.jinritemai.com/mfa/homepage"
OUTPUT.mkdir(parents=True, exist_ok=True)
os.environ["RETAIL_OUTPUT_DIR"] = str(OUTPUT)
os.environ["RETAIL_ORGANIZATION"] = ORGANIZATION
os.chdir(OUTPUT)


def current_organization(page):
    top = page.locator("span.text-zelwvP").first
    return top.inner_text(timeout=1500).strip() if top.count() else ""


def select_organization(page, expected=ORGANIZATION):
    """Select the requested organization through the visible switcher only."""
    from worker import dismiss

    page.set_default_timeout(4000)
    page.goto(HOME, wait_until="domcontentloaded", timeout=45000)
    for _ in range(1200):
        if "fxg.jinritemai.com/login" in page.url:
            time.sleep(1)
            continue
        if "jinritemai.com/mfa/" not in page.url:
            time.sleep(1)
            continue
        if current_organization(page) == expected:
            page.get_by_text("账户管理", exact=True).first.wait_for(timeout=12000)
            return

        if page.locator('[role="dialog"]:visible').count():
            if not dismiss(page):
                page.goto(HOME, wait_until="domcontentloaded", timeout=20000)
                time.sleep(1)
                continue

        top = page.locator("span.text-zelwvP").first
        if top.count():
            top.hover(timeout=2500)
        target = page.locator(".orgList-QPyGN5 .orgItem-c0rOfP").filter(
            has=page.get_by_text(expected, exact=True)
        )
        if target.count() == 1 and target.first.is_visible():
            target.first.click(timeout=2500)
            for _ in range(40):
                if current_organization(page) == expected:
                    page.get_by_text("账户管理", exact=True).first.wait_for(
                        timeout=12000
                    )
                    return
                page.wait_for_timeout(250)
        else:
            time.sleep(1)
    raise TimeoutError(f"未能在可见界面选中组织：{expected}")


def launch(pw, headless):
    if headless:
        import retail_memory

        context = retail_memory.launch(pw, PROFILE)
        page = context.pages[0] if context.pages else context.new_page()
        page.memory_control = retail_memory.PageMemory(page, print)
        return context, page
    context = pw.chromium.launch_persistent_context(
        str(PROFILE),
        channel="msedge",
        headless=headless,
        viewport={"width": 1500, "height": 900},
        args=["--disable-background-mode"],
    )
    context.route(
        "**/*",
        lambda route: (
            route.abort()
            if route.request.resource_type in {"image", "media", "font"}
            else route.continue_()
        ),
    )
    page = context.pages[0] if context.pages else context.new_page()
    return context, page


def main():
    from collect import run

    with sync_playwright() as pw:
        for attempt in range(3):
            headed, login_page = launch(pw, headless=False)
            print(
                f"登录窗口已打开。请登录并选中“{ORGANIZATION}”；脚本只读取可见页面，不会签署协议。"
            )
            try:
                select_organization(login_page)
                headed.close()
                context, page = launch(pw, headless=True)
                try:
                    select_organization(page)
                    print(f"无头复核通过：{ORGANIZATION}。输出目录：{OUTPUT}")
                    run(page)
                    context.close()
                    return
                except Exception:
                    context.close()
                    raise
            except Exception as exc:
                if headed.browser and headed.browser.is_connected():
                    headed.close()
                print(f"登录状态或组织复核未通过（第 {attempt + 1} 次）：{exc}")
                if attempt == 2:
                    raise


if __name__ == "__main__":
    main()
