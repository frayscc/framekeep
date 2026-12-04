import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from urllib.error import URLError
from urllib.request import urlopen

import pytest
from playwright.sync_api import expect, sync_playwright

from test_library import jpg


@contextmanager
def server(url, port, data, log):
    with log.open("ab") as output:
        service = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "framekeep.app:app",
             "--host", "127.0.0.1", "--port", str(port)],
            env={**os.environ, "FRAMEKEEP_DATA_DIR": str(data)}, stdout=output, stderr=output,
        )
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and service.poll() is None:
                try:
                    with urlopen(url, timeout=1):
                        break
                except (URLError, TimeoutError):
                    time.sleep(.08)
            else:
                pytest.fail(log.read_text())
            yield
        finally:
            service.terminate()
            service.wait(timeout=10)


def test_browser_workflow(tmp_path):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    source = tmp_path / "摄影师A"
    for name in ("A", "B", "C", "D"):
        jpg(source / f"{name}.JPG")
    (source / "B.3FR").write_bytes(b"example bytes")
    target = tmp_path / "运动会精选"
    target.mkdir()
    log = tmp_path / "uvicorn.log"
    data = tmp_path / "data"
    with sync_playwright() as playwright:
        channel = os.getenv("FRAMEKEEP_TEST_BROWSER")
        browser = playwright.chromium.launch(channel=channel)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", lambda error: errors.append(error.message))
        with server(url, port, data, log):
            page.goto(url)
            expect(page.locator("#emptyTitle")).to_have_text("创建一个项目")
            expect(page.locator("#import")).to_be_disabled()
            guide = page.get_by_role("dialog", name="快速入门")
            expect(guide.get_by_role("heading", name="新建项目")).to_be_visible()
            guide.get_by_role("button", name="下一步").click()
            expect(guide.get_by_role("heading", name="导入照片")).to_be_visible()
            guide.get_by_role("button", name="上一步").click()
            expect(guide.get_by_role("heading", name="新建项目")).to_be_visible()
            for _ in range(4):
                guide.get_by_role("button", name="下一步").click()
            expect(guide.get_by_role("heading", name="复制导出")).to_be_visible()
            guide.get_by_role("button", name="去新建项目").click()
            page.locator("#editProjectName").fill("校运会 2026")
            page.get_by_role("button", name="创建项目", exact=True).click()
            expect(page.locator("#projectName")).to_have_text("校运会 2026")
            expect(page.locator("#emptyTitle")).to_have_text("导入第一批照片")
            for width in (375, 768, 1024, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth === window.innerWidth")
            if screenshot := os.getenv("FRAMEKEEP_TEST_SCREENSHOT"):
                page.screenshot(path=screenshot)
            page.locator("#import").click()
            page.locator("#sourcePhotographer").fill("摄影师A")
            browse = page.get_by_role("button", name="浏览目录")
            picker = page.locator("#directoryPicker")
            browse.click()
            expect(picker.locator("#directoryConfirm")).to_be_enabled()
            expect(picker.get_by_role("button", name="用户目录")).to_be_visible()
            if sys.platform == "darwin":
                expect(picker.get_by_role("button", name="磁盘与挂载点")).to_be_visible()
            page.keyboard.press("Escape")
            expect(browse).to_be_focused()
            expect(page.locator("#sourcePath")).to_have_value("")
            page.locator("#sourcePath").fill(str(tmp_path))
            browse.click()
            picker.get_by_role("button", name=source.name, exact=True).click()
            expect(picker.locator("#directoryPath")).to_have_text(str(source.resolve()))
            picker.get_by_role("button", name="上一级目录").click()
            expect(picker.locator("#directoryPath")).to_have_text(str(tmp_path.resolve()))
            picker.get_by_role("button", name=source.name, exact=True).click()
            picker.get_by_role("button", name="选择此目录").click()
            expect(page.locator("#sourcePath")).to_have_value(str(source.resolve()))
            expect(page.locator("#sourcePhotographer")).to_have_value("摄影师A")
            page.get_by_role("button", name="开始扫描").click()
            cards = page.locator(".card")
            expect(cards).to_have_count(4)
            expect(cards.nth(1).locator(".badge")).to_have_text("JPG+RAW")
            page.locator("#generatePreviews").click()
            expect(page.locator("#previewJobTitle")).to_have_text("选片预览已就绪")
            expect(page.locator("#previewJobCounts")).to_contain_text("4 / 4 组")
            page.locator("#settings").click()
            page.get_by_role("button", name="清空预览缓存").click()
            page.get_by_role("button", name="取消", exact=True).click()
            page.get_by_role("button", name="清空预览缓存").click()
            page.get_by_role("button", name="确认清空").click()
            expect(page.locator("#panelTitle")).to_have_text("预览缓存已清空")
            page.get_by_role("button", name="完成", exact=True).click()
            expect(page.locator("#previewJob")).not_to_be_visible()
            expect(cards).to_have_count(4)
            cards.nth(0).dblclick()
            expect(page.locator("#viewerName")).to_have_text("A")
            expect(page.locator('[data-mark="reject"]')).to_be_enabled()
            page.keyboard.press("3")
            expect(page.locator("#viewerName")).to_have_text("B")
            expect(page.locator('[data-mark="reject"]')).to_be_enabled()
            page.keyboard.press("3")
            expect(page.locator("#viewerName")).to_have_text("C")
            expect(page.locator('[data-mark="maybe"]')).to_be_enabled()
            page.keyboard.press("2")
            expect(page.locator("#viewerName")).to_have_text("D")
            page.keyboard.press("ArrowLeft")
            expect(page.locator("#viewerName")).to_have_text("C")
            expect(page.locator('[data-mark="unpicked"]')).to_be_enabled()
            page.keyboard.press("0")
            expect(page.locator("#viewerName")).to_have_text("D")
            expect(page.locator('[data-mark="keep"]')).to_be_enabled()
            page.keyboard.press("1")
            expect(page.locator('[data-mark="keep"]')).to_have_attribute("aria-pressed", "true")
            page.keyboard.press("Escape")
            page.locator("#statuses").get_by_role("button", name="淘汰").click()
            expect(cards).to_have_count(2)
            cards.first.dblclick()
            expect(page.locator('[data-mark="keep"]')).to_be_enabled()
            page.keyboard.press("1")
            expect(page.locator("#viewerName")).to_have_text("B")
            expect(page.locator("#viewerIndex")).to_have_text("1 / 1")
            page.keyboard.press("Control+z")
            expect(page.locator("#viewerName")).to_have_text("A")
            expect(page.locator("#viewerIndex")).to_have_text("1 / 2")
            expect(page.locator('[data-mark="keep"]')).to_be_enabled()
            page.keyboard.press("1")
            expect(page.locator("#viewerName")).to_have_text("B")
            expect(page.locator('[data-mark="keep"]')).to_be_enabled()
            page.keyboard.press("1")
            expect(page.locator("#viewer")).not_to_be_visible()
            expect(page.locator("#largeView")).to_be_disabled()
            page.locator("#statuses").get_by_role("button", name="留用").click()
            expect(cards).to_have_count(3)
            cards.nth(0).click()
            cards.nth(2).click(modifiers=["Shift"])
            expect(page.locator("#selectedCount")).to_have_text("已选 3 组")
            cards.nth(2).click(modifiers=["Meta" if sys.platform == "darwin" else "Control"])
            expect(page.locator("#selectedCount")).to_have_text("已选 2 组")
            cards.nth(1).click(button="right")
            menu = page.get_by_role("menu", name="照片操作")
            expect(menu).to_contain_text("已选 2 组照片")
            expect(page.locator("#selectedCount")).to_have_text("已选 2 组")
            menu.get_by_role("menuitem", name="添加标签", exact=True).hover()
            tags_menu = page.get_by_role("menu", name="已有标签")
            expect(tags_menu.get_by_role("menuitem")).to_have_count(1)
            tags_menu.get_by_role("menuitem", name="添加新标签…").click()
            page.locator("#editTag").fill("班级合照")
            page.get_by_role("button", name="创建「班级合照」").click()
            page.get_by_role("button", name="保存标签", exact=True).click()
            expect(page.locator("#panel")).not_to_be_visible()
            expect(cards.nth(1)).to_contain_text("#班级合照")
            cards.nth(1).click(button="right")
            menu.get_by_role("menuitem", name="添加事件", exact=True).hover()
            event_menu = page.get_by_role("menu", name="已有事件")
            expect(event_menu.get_by_role("menuitem")).to_have_count(1)
            event_menu.get_by_role("menuitem", name="添加新事件…").click()
            page.locator("#editEvent").press_sequentially("1")
            expect(page.locator("#editEvent")).to_have_value("1")
            page.locator("#editEvent").fill("初三15班·立定跳远")
            page.get_by_role("button", name="保存事件").click()
            expect(page.locator("#panel")).not_to_be_visible()
            cards.nth(2).focus()
            page.keyboard.press("Shift+F10")
            expect(menu).to_contain_text("已选 1 组照片")
            page.keyboard.press("Escape")
            expect(cards.nth(2)).to_be_focused()
            cards.nth(2).click(button="right")
            menu.get_by_role("menuitem", name="添加标签", exact=True).hover()
            expect(tags_menu.get_by_role("menuitem").last).to_have_text("添加新标签…")
            tags_menu.get_by_role("menuitem", name="班级合照", exact=True).click()
            expect(cards.nth(2)).to_contain_text("#班级合照")
            cards.nth(2).click(button="right")
            menu.get_by_role("menuitem", name="添加事件", exact=True).hover()
            expect(event_menu.get_by_role("menuitem").last).to_have_text("添加新事件…")
            event_menu.get_by_role("menuitem", name="初三15班·立定跳远", exact=True).click()
            expect(cards.nth(2)).to_contain_text("初三15班·立定跳远")
            cards.nth(2).dblclick()
            expect(page.locator("#viewerInfo")).to_contain_text("初三15班·立定跳远（主事件）")
            page.keyboard.press("Escape")
            tagged = page.locator("#eventStatuses").get_by_role("button", name="已标记事件")
            untagged = page.locator("#eventStatuses").get_by_role("button", name="未标记事件")
            untagged.click()
            expect(cards).to_have_count(0)
            page.locator("#statuses").get_by_role("button", name="全部照片").click()
            expect(cards).to_have_count(1)
            expect(cards.first).to_contain_text("C")
            cards.first.click(button="right")
            menu.get_by_role("menuitem", name="添加事件", exact=True).hover()
            event_menu.get_by_role("menuitem", name="初三15班·立定跳远", exact=True).click()
            expect(cards).to_have_count(0)
            expect(page.locator("#batchbar")).not_to_be_visible()
            page.locator("#undo").click()
            expect(cards).to_have_count(1)
            tagged.click()
            expect(cards).to_have_count(3)
            page.locator("#statuses").get_by_role("button", name="留用").click()
            page.locator("#photographer").select_option("摄影师A")
            page.locator("#eventFilter").select_option(label="初三15班·立定跳远")
            page.locator("#tagFilter").select_option(label="班级合照")
            expect(cards).to_have_count(3)
            page.locator("#export").click()
            page.locator("#exportTarget").fill(str(tmp_path))
            page.get_by_role("button", name="浏览目录").click()
            expect(picker).to_have_attribute("aria-labelledby", "directoryPickerTitle")
            expect(picker.locator("#directoryPickerTitle")).to_have_text("选择导出目标目录")
            picker.get_by_role("button", name=target.name, exact=True).click()
            picker.get_by_role("button", name="选择此目录").click()
            expect(page.locator("#exportTarget")).to_have_value(str(target.resolve()))
            page.locator("#exportScope").select_option("filtered")
            page.get_by_role("button", name="生成导出预览").click()
            expect(page.locator(".export-summary")).to_contain_text("3 组照片 · 4 个文件")
            expect(page.locator(".export-files")).to_contain_text("初三15班·立定跳远_摄影师A_002.3FR")
            page.get_by_role("button", name="确认复制").click()
            expect(page.locator(".export-summary")).to_contain_text("已完成 4")
            exported = target / "初三15班·立定跳远_摄影师A_002.3FR"
            assert exported.read_bytes() == (source / "B.3FR").read_bytes()
        with server(url, port, data, log):
            page.reload()
            expect(page.locator("#stats")).to_contain_text("4 组匹配")
            page.locator("#statuses").get_by_role("button", name="留用").click()
            page.locator("#eventFilter").select_option(label="初三15班·立定跳远")
            page.locator("#tagFilter").select_option(label="班级合照")
            expect(cards).to_have_count(3)
            page.locator("#export").click()
            page.get_by_role("button", name="导出记录").click()
            expect(page.locator(".export-row")).to_contain_text("已完成 · 3 组")
            page.keyboard.press("Escape")
            moved = source.rename(tmp_path / "挂载路径已变化")
            page.locator("#sourceSettings").click()
            page.get_by_role("button", name="重新定位", exact=True).click()
            page.locator("#sourcePath").fill(str(tmp_path))
            browse.click()
            picker.get_by_role("button", name=moved.name, exact=True).click()
            picker.get_by_role("button", name="选择此目录").click()
            expect(page.locator("#sourcePath")).to_have_value(str(moved.resolve()))
            page.get_by_role("button", name="定位并重扫").click()
            expect(cards).to_have_count(3)
            expect(cards.nth(1).locator(".badge")).to_have_text("JPG+RAW")
            page.locator("#projects").click()
            page.get_by_role("button", name="重命名").click()
            page.locator("#editProjectName").fill("秋季运动会")
            page.get_by_role("button", name="保存名称").click()
            expect(page.locator("#projectName")).to_have_text("秋季运动会")
            page.get_by_role("button", name="新建项目").click()
            page.locator("#editProjectName").fill("春季活动")
            page.get_by_role("button", name="创建项目", exact=True).click()
            expect(page.locator("#projectName")).to_have_text("春季活动")
            expect(page.locator("#stats")).to_contain_text("0 组匹配")
            expect(cards).to_have_count(0)
            page.locator("#projects").click()
            page.locator(".project-row").filter(has_text="秋季运动会").get_by_role("button", name="打开项目").click()
            expect(page.locator("#stats")).to_contain_text("4 组匹配")
            page.locator("#quickStart").click()
            expect(guide.get_by_role("heading", name="新建项目")).to_be_visible()
            guide.get_by_role("button", name="跳过").click()
            expect(guide).not_to_be_visible()
        assert not errors
        browser.close()


def test_virtual_grid_scrolls_and_selects_9000_simulated_records(tmp_path):
    from framekeep.store import Store

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    data = tmp_path / "data"
    preview = tmp_path / "preview.JPG"
    jpg(preview)
    image = preview.read_bytes()
    with Store(data).connect() as db:
        db.execute("INSERT INTO sources(id,path,photographer) VALUES(1,?,'A')", (str(tmp_path),))
        db.executemany("""INSERT INTO photos(id,source_id,parent,stem,photographer,status)
            VALUES(?,1,'.',?,?,'unpicked')""",
            ((i, f"IMG{i:05}", "A" if i <= 8000 else "B") for i in range(1, 9001)))
        db.executemany("""INSERT INTO files(photo_id,relative,extension,kind,bytes,mtime,scan_id)
            VALUES(?,? ,'.JPG','jpg',128,0,'simulation')""",
            ((i, f"IMG{i:05}.JPG") for i in range(1, 9001)))
    with server(url, port, data, tmp_path / "uvicorn.log"), sync_playwright() as playwright:
        browser = playwright.chromium.launch(channel=os.getenv("FRAMEKEEP_TEST_BROWSER"))
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        requests, previews = [], []
        page.on("request", lambda request: requests.append(request.url) if "/api/photos?" in request.url else None)

        def simulated_preview(route):
            previews.append(route.request.url)
            route.fulfill(content_type="image/jpeg", body=image)

        page.route("**/api/photos/*/preview?**", simulated_preview)
        page.goto(url)
        expect(page.locator("#stats")).to_contain_text("9,000 组匹配")
        expect(page.locator('[data-photo="1"]')).to_be_visible()
        initial = page.locator("#gridWindow .card").count()
        assert initial < 120
        assert len(requests) == 1 and "limit=60" in requests[0]
        page.get_by_role("button", name="全选当前结果").click()
        expect(page.locator("#selectedCount")).to_have_text("已选 9000 组")
        expect(page.locator('[data-photo="9000"]')).to_have_count(0)
        page.locator("#clearSelection").click()
        page.locator('[data-photo="1"]').click()
        page.mouse.move(900, 640)
        page.mouse.wheel(0, 1500)
        expect(page.locator('[data-photo="61"]')).to_be_visible()
        expect(page.locator('[data-photo="1"]')).to_have_count(0)
        page.locator('[data-photo="61"]').click(modifiers=["Shift"])
        expect(page.locator("#selectedCount")).to_have_text("已选 61 组")
        page.locator('[data-photo="61"]').click(button="right")
        expect(page.get_by_role("menu")).to_contain_text("已选 61 组照片")
        page.keyboard.press("Escape")

        page.locator('[data-photo="60"]').dblclick()
        expect(page.locator("#viewerIndex")).to_have_text("60 / 9000")
        expect(page.locator("#largeImage img")).to_have_attribute("alt", "IMG00060")
        page.evaluate("""() => {
          const decode = HTMLImageElement.prototype.decode;
          const gates = new Map();
          window.releasePreview = name => gates.get(name)();
          HTMLImageElement.prototype.decode = function () {
            if (!['IMG00061', 'IMG00062'].includes(this.alt)) return decode.call(this);
            return Promise.all([decode.call(this), new Promise(resolve => {
              gates.set(this.alt, () => {
                HTMLImageElement.prototype.decode = decode;
                resolve();
              });
            })]);
          };
        }""")
        page.keyboard.press("ArrowRight")
        expect(page.locator("#viewerIndex")).to_have_text("61 / 9000")
        expect(page.locator("#viewerLoading")).to_contain_text("IMG00061")
        expect(page.locator("#largeImage img")).to_have_attribute("alt", "IMG00060")
        expect(page.locator('[data-mark="keep"]')).to_be_disabled()
        page.keyboard.press("ArrowRight")
        expect(page.locator("#viewerLoading")).to_contain_text("IMG00062")
        expect(page.locator("#largeImage img")).to_have_attribute("alt", "IMG00060")
        page.evaluate("releasePreview('IMG00062')")
        expect(page.locator("#largeImage img")).to_have_attribute("alt", "IMG00062")
        page.evaluate("releasePreview('IMG00061')")
        expect(page.locator("#largeImage img")).to_have_attribute("alt", "IMG00062")
        expect(page.locator('[data-mark="keep"]')).to_be_enabled()
        page.keyboard.press("ArrowLeft")
        expect(page.locator("#viewerIndex")).to_have_text("61 / 9000")
        page.keyboard.press("Escape")
        expect(page.locator('[data-photo="61"]')).to_be_focused()
        page.locator('[data-photo="61"]').dblclick()
        page.keyboard.down("ArrowRight")
        page.wait_for_function("Number(document.querySelector('#viewerIndex').textContent.split('/')[0]) >= 64")
        page.keyboard.up("ArrowRight")
        held_index = page.locator("#viewerIndex").inner_text()
        page.wait_for_timeout(400)
        expect(page.locator("#viewerIndex")).to_have_text(held_index)
        page.keyboard.down("ArrowLeft")
        page.wait_for_function("Number(document.querySelector('#viewerIndex').textContent.split('/')[0]) <= 61")
        page.keyboard.up("ArrowLeft")
        last_photo = page.locator("#viewerIndex").inner_text().split("/")[0].strip()
        page.keyboard.press("Escape")
        expect(page.locator("#gridView")).to_have_attribute("aria-pressed", "true")
        expect(page.locator(f'[data-photo="{last_photo}"]')).to_be_focused()

        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        expect(page.locator('[data-photo="9000"]')).to_be_in_viewport()
        assert page.locator("#gridWindow .card").count() < 120
        assert len(requests) < 12
        assert len(previews) < 250
        expect(page.locator('[data-photo="1"]')).to_have_count(0)
        page.evaluate("window.scrollTo(0, 0)")
        expect(page.locator('[data-photo="1"]')).to_be_in_viewport()
        print(f"9000-photo simulated grid: {initial} initial cards, {len(requests)} metadata requests, "
              f"{len(previews)} preview requests across jumps")
        page.locator("#photographer").select_option("B")
        expect(page.locator("#stats")).to_contain_text("1,000 组匹配")
        page.locator("#photographer").focus()
        page.keyboard.press("Control+a")
        expect(page.locator("#selectedCount")).to_have_text("已选 1000 组")
        expect(page.locator('[data-photo="1"]')).to_have_count(0)
        expect(page.locator('[data-photo="9000"]')).to_have_count(0)
        page.locator("#clearSelection").click()
        page.keyboard.press("Meta+a")
        expect(page.locator("#selectedCount")).to_have_text("已选 1000 组")
        browser.close()
