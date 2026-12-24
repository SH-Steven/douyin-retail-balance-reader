"""Read only explicitly requested store IDs. Keep a separate checkpoint per list."""

import csv
import hashlib
import json
import os
import re
import time
from pathlib import Path

from playwright.sync_api import Error
from playwright.sync_api import TimeoutError as PWTimeout

import balances
import worker

ACTIVE = {"正常营业", "暂停营业", "违规停业", "关店中", "门店清退"}
SKIP = {"关店完成", "尚未开业"}
DONE = {"已读取", "按范围排除", "超管未激活，无法切换", "未开通支付账户"}
HEADER = [
    "门店ID",
    "门店名称",
    "清单营业状态",
    "页面营业状态",
    "读取状态",
    "可提现金额（元）",
    "总金额（元）",
    "已冻结金额（元）",
    "待结算金额（元）",
    "账户状态",
    "读取时间",
    "核验时间",
    "备注",
]
HOME = "https://jsls.jinritemai.com/mfa/homepage"


def load_list(path):
    stores = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames or []

        def column(*aliases):
            matches = [h for h in fields if h.strip() in aliases]
            if len(matches) > 1:
                raise ValueError(f"列名重复或含义不明确 {matches}")
            return matches[0] if matches else None

        key = column("门店ID", "店铺ID", "store_id")
        if not key:
            raise ValueError("清单缺少门店ID列")
        name = column("门店名称", "店铺名称", "name")
        status = column("营业状态", "status")
        for row in reader:
            sid = (row.get(key) or "").strip()
            if None in row or not re.fullmatch("[0-9]+", sid):
                raise ValueError(
                    f"第 {reader.line_num} 行格式有误，ID 必须为纯数字文本"
                )
            entry = [
                sid,
                (row.get(name) or "").strip(),
                (row.get(status) or "").strip(),
            ]
            if stores.setdefault(sid, entry) != entry:
                raise ValueError(f"门店 {sid} 在清单中有冲突")
    if not stores:
        raise ValueError("门店清单为空")
    return list(stores.values())


def batch_key(stores):
    return "ids-" + hashlib.sha256(json.dumps(sorted(stores)).encode()).hexdigest()[:16]


LIST_URL = (
    "https://jsls.jinritemai.com/mfa/organization-management/store/list?"
    + "&".join(
        f"operateStatus[{i}]={value}" for i, value in enumerate((1, 2, 3, 4, 5, 9, 10))
    )
    + "&page=1&pageSize=100"
)


def management(page, pending):
    """Resolve only requested IDs, while the selected organization is active."""
    found = {}
    if not pending:
        return found
    top = page.locator("span.text-zelwvP").first
    expected = os.environ["RETAIL_ORGANIZATION"]
    if top.inner_text().strip() != expected:
        return found

    def rows():
        if top.inner_text().strip() != expected:
            raise RuntimeError("组织不符")
        return page.locator("tr").evaluate_all(
            r"""(rs,ids)=>{
          const wanted=new Set(ids);
          return rs.flatMap(r=>{
            const m=r.cells[1]?.innerText.match(/^([\s\S]*?)\s*门店ID[：:]\s*([0-9]+)\s*$/);
            if (!m || !wanted.has(m[2])) return [];
            const idx=Array.from(r.closest('table').querySelectorAll('thead th')).findIndex(th=>th.innerText.trim()==='营业状态');
            const cell = r.cells[idx>=0?idx:5];
            return [[m[2],m[1].trim(),cell?.innerText.split('\n')[0].trim()||'']];
          });
        }""",
            list(pending),
        )

    def keep():
        for sid, name, status in rows():
            if status in ACTIVE | SKIP:
                found[sid] = (name, status)

    try:
        page.goto(LIST_URL, wait_until="domcontentloaded", timeout=25000)
        first = page.locator("tr").filter(has_text="门店ID：").first
        first.wait_for(timeout=12000)
        if page.get_by_text("知道了", exact=True).first.is_visible():
            page.get_by_text("知道了", exact=True).first.click(timeout=2000)
        keep()
        if len(pending) <= 10:
            field = page.locator("#storeId")
            for sid in sorted(pending - found.keys()):
                field.fill(sid, timeout=2500)
                page.get_by_text("查询", exact=True).first.click(timeout=3000)
                try:
                    page.get_by_text("门店ID：" + sid, exact=False).first.wait_for(
                        timeout=3800
                    )
                    keep()
                except PWTimeout:
                    continue
        else:
            seen = set()
            while not pending.issubset(found):
                key = first.inner_text()
                if key in seen:
                    break
                seen.add(key)
                nxt = page.locator('[title="下一页"]').first
                if (
                    not nxt.is_visible()
                    or nxt.get_attribute("aria-disabled") == "true"
                    or "disabled" in (nxt.get_attribute("class") or "")
                ):
                    break
                nxt.click(timeout=3000)
                page.wait_for_function(
                    """key=>{
                    const row=Array.from(document.querySelectorAll('tr')).find(r=>r.cells[1]?.innerText.includes('门店ID：'));
                    return row && row.innerText!==key
                }""",
                    arg=key,
                    timeout=10000,
                )
                keep()
    except Error:
        if page.is_closed():
            raise
        worker.check(page)
        worker.log("门店管理页未完成，剩余 ID 尝试菜单核验")
    finally:
        if not page.is_closed():
            page.goto(HOME, wait_until="domcontentloaded", timeout=25000)
            top.wait_for(timeout=12000)
    print(f"管理页核实 {len(found)}/{len(pending)} 家", flush=True)
    return found


def locate(page, sid, confirmed=None):
    top = page.locator("span.text-zelwvP").first
    field = page.get_by_placeholder("请输入店铺名称/店铺ID").filter(visible=True).first
    expected = os.environ["RETAIL_ORGANIZATION"]
    for attempt in range(3):
        top.wait_for(timeout=12000)
        worker.check(page)
        dialog = page.locator('[role="dialog"]:visible')
        if dialog.count():
            if not worker.dismiss(page):
                page.keyboard.press("Escape")
                page.wait_for_timeout(250)
            if dialog.count():
                if attempt == 2:
                    raise RuntimeError("弹窗待处理")
                continue
        try:
            if not field.is_visible():
                page.mouse.move(360, 365)
                top.hover(timeout=2400)
                field.wait_for(timeout=2400)
            field.hover(timeout=1800)
            if top.inner_text().strip() != expected:
                parent = (
                    page.get_by_text("返回", exact=True)
                    .locator("..")
                    .get_by_text(expected, exact=True)
                    .filter(visible=True)
                )
                parent.first.wait_for(timeout=2200)
            if not dialog.count():
                break
        except PWTimeout:
            if attempt == 2:
                raise
            page.mouse.move(360, 365)
    else:
        raise RuntimeError("切店菜单未展开")
    items = page.locator(".orgItem-c0rOfP")
    old = items.count()
    previous = items.first.element_handle(timeout=1200) if old == 1 else None
    field.fill(sid)
    # Avoid consuming a previous single search result while the field is debouncing.
    if previous:
        try:
            page.wait_for_function("el => !el.isConnected", arg=previous, timeout=1100)
        except PWTimeout:
            pass
        finally:
            previous.dispose()
    page.wait_for_function(
        "() => document.querySelectorAll('.orgItem-c0rOfP').length === 1", timeout=4500
    )
    item = items.first
    if not item.is_visible():
        top.hover(timeout=2200)
    item.wait_for(timeout=2000)
    title = item.locator(".title-qqTgBQ").first.inner_text(timeout=2000).strip()
    label = item.locator(".sp-tag-content").first
    try:
        if not confirmed:
            label.wait_for(state="attached", timeout=900)
        live = label.inner_text(timeout=900).strip() if label.count() else ""
    except PWTimeout:
        live = ""
    if field.input_value() != sid or items.count() != 1 or not title:
        raise ValueError("未找到唯一门店")
    return item, title, live


def result(entry, name, live, status, values=None, note=""):
    sid, expected, source = entry
    return [
        sid,
        name or expected,
        source,
        live,
        status,
        *(values or [""] * 6),
        time.strftime("%Y-%m-%d %H:%M:%S"),
        note,
    ]


def lookup(page, entry, confirmed=None):
    sid, expected, source = entry
    if confirmed:
        verified_name, verified_status = confirmed
        if expected and verified_name != expected:
            return result(
                entry,
                verified_name,
                verified_status,
                "待复核",
                note="管理页与清单名称不符",
            )
        if verified_status in SKIP:
            return result(
                entry, verified_name, verified_status, "按范围排除", note="门店管理页"
            )
    item, name, live = locate(page, sid, confirmed)
    via = "切店菜单"
    if confirmed:
        if verified_name != name or (live and live != verified_status):
            return result(entry, name, live, "待复核", note="管理页和切店菜单不一致")
        live = verified_status
        via = "门店管理页"
    if expected and name != expected:
        return result(
            entry, name, live, "待复核", note="店名不符，清单名称为 " + expected
        )
    if live in SKIP:
        return result(entry, name, live, "按范围排除")
    if live not in ACTIVE:
        return result(entry, name, live, "待复核", note="页面营业状态缺失或未识别")
    top = page.locator("span.text-zelwvP").first
    if top.inner_text() != name or balances.current_shop_id(page) != sid:
        item.click(timeout=2500)
        fail = page.get_by_text("该门店无法切换", exact=True)
        page.wait_for_function(
            """([name,id])=>{
          const top=document.querySelector('span.text-zelwvP');
          const link=document.querySelector('a[href*="jsls_shop="]');
          return (top?.innerText.trim()===name && link && new URL(link.href).searchParams.get('jsls_shop')===id)
            || Array.from(document.querySelectorAll('[role=dialog]')).some(d=>d.offsetWidth && d.innerText.includes('该门店无法切换'))
        }""",
            arg=[name, sid],
            timeout=12000,
        )
        if fail.first.is_visible():
            if "超管未激活" in page.get_by_role("dialog").last.inner_text():
                return result(entry, name, live, "超管未激活，无法切换")
            raise ValueError("平台提示无法切换")
    else:
        page.mouse.move(360, 365)
    if top.inner_text() != name or balances.current_shop_id(page) != sid:
        raise ValueError("切店校验未通过")
    data = balances.read_current(page, name)
    if (
        data[0] != sid
        or top.inner_text() != name
        or balances.current_shop_id(page) != sid
    ):
        raise ValueError("账户归属不符")
    return result(
        entry,
        name,
        live,
        data[2],
        [data[1], *data[3:]] if data[2] == "已读取" else None,
        note=via,
    )


def export(stores, records):
    dest = Path("指定门店余额.csv")
    tmp = dest.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(HEADER)
        for entry in stores:
            row = records.get(entry[0]) or [*entry, "", "待查询", *([""] * 8)]
            writer.writerow(
                [
                    balances.safe(str(v)) if i in (1, 2, 3, 9, 12) else v
                    for i, v in enumerate(row)
                ]
            )
    tmp.replace(dest)


def run(page, stores):
    page.set_default_timeout(5500)
    journal = Path("id-results")
    journal.mkdir(exist_ok=True)
    records = {}
    for sid, _, _ in stores:
        path = journal / (sid + ".json")
        if path.exists():
            row = json.loads(path.read_text(encoding="utf8"))
            if len(row) != len(HEADER) or row[0] != sid:
                raise ValueError("检查点与门店不符")
            records[sid] = row
    export(stores, records)
    pending = {
        sid for sid, _, _ in stores if sid not in records or records[sid][4] not in DONE
    }
    verified = management(page, pending)
    for i, entry in enumerate(stores, 1):
        sid = entry[0]
        if sid in records and records[sid][4] in DONE:
            continue
        for attempt in range(2):
            try:
                if attempt:
                    page.goto(HOME, wait_until="domcontentloaded", timeout=20000)
                row = lookup(page, entry, verified.get(sid))
                break
            except (Error, RuntimeError, ValueError) as exc:
                print(
                    "核验重试" if not attempt else "核验中断",
                    sid,
                    type(exc).__name__,
                    (str(exc).splitlines() or [""])[0][:65],
                    flush=True,
                )
                if page.is_closed():
                    raise
                worker.check(page)
                if "登录需确认" in str(exc) or "组织不符" in str(exc):
                    raise
                if attempt:
                    reason = (
                        "搜索或页面加载超时"
                        if isinstance(exc, PWTimeout)
                        else (
                            "页面操作失败" if isinstance(exc, Error) else str(exc)[:80]
                        )
                    )
                    name, live = verified.get(sid, ("", ""))
                    row = result(entry, name, live, "待复核", note=reason)
        path = journal / (sid + ".json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(row, ensure_ascii=False), encoding="utf8")
        tmp.replace(path)
        records[sid] = row
        print(f"{i}/{len(stores)} {sid} {row[4]}", flush=True)
        if hasattr(page, "memory_control"):
            page.memory_control.release()
        if i % 10 == 0:
            export(stores, records)
    export(stores, records)
    print("待复核", sum(r[4] == "待复核" for r in records.values()), flush=True)
