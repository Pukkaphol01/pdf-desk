"""Drives the real page in Chrome. Run: python tests/test_web.py [url]"""
import http.server, functools, os, sys, threading, time
from playwright.sync_api import sync_playwright
import pymupdf
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path[:0] = [ROOT, ROOT + "/tests"]
import engine
S, SHOTS = ROOT + "/tests/samples/", os.environ.get("SHOTS", "/tmp/shots"); os.makedirs(SHOTS, exist_ok=True)
class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
if len(sys.argv) > 1: URL = sys.argv[1]
else:
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=ROOT)); threading.Thread(target=srv.serve_forever, daemon=True).start(); URL = f"http://127.0.0.1:{srv.server_port}/"
HOST = URL.split("/")[2]
def text(path, i=0): return engine.norm_text(pymupdf.open(path)[i].get_text())
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    cx = b.new_context(viewport=dict(width=1360, height=860), accept_downloads=True); g = cx.new_page()
    reqs, errs = [], []
    cx.on("request", lambda r: reqs.append((r.method, r.url, r.post_data))); g.on("console", lambda m: errs.append(m.text) if m.type in ("error", "warning") else None); g.on("pageerror", lambda e: errs.append(str(e)))
    t = time.time(); g.goto(URL); g.locator("body.ready").wait_for(timeout=120000); print(f"ready in {time.time() - t:.1f}s"); g.screenshot(path=SHOTS + "/home.png")
    def choose(click, *f):
        with g.expect_file_chooser() as c: click()
        c.value.set_files([S + x for x in f])
    def dl(click):
        with g.expect_download(timeout=180000) as d: click()
        path = "/tmp/dl_" + d.value.suggested_filename; d.value.save_as(path); return path
    idle = lambda: (g.wait_for_timeout(350), g.locator("#busy").wait_for(state="hidden"), g.wait_for_timeout(500))
    # editor
    choose(lambda: g.click("#drop"), "quote.pdf"); g.locator(".hit.text").first.wait_for(); idle(); g.screenshot(path=SHOTS + "/editor.png")
    g.locator('.hit.text[title*="เลขที่"]').click(); g.screenshot(path=SHOTS + "/edit.png")
    g.locator(".pend textarea").fill("เลขที่ QT-7777 วันที่ 9 มีนาคม ปื้นที่"); g.get_by_role("button", name="เสร็จ").click(); idle()
    pg = g.locator(".page").first; box = pg.bounding_box(); z = box["width"] / 595
    at = lambda x, y: (box["x"] + x * z, box["y"] + y * z)
    def drag(a, c): g.mouse.move(*at(*a)); g.mouse.down(); g.mouse.move(*at((a[0] + c[0]) / 2, (a[1] + c[1]) / 2)); g.mouse.move(*at(*c)); g.mouse.up(); idle()
    g.click("#t-text"); g.mouse.click(*at(300, 150)); g.locator(".pend textarea").fill("ข้อความใหม่ที่นี่"); g.screenshot(path=SHOTS + "/typing.png"); g.get_by_role("button", name="เสร็จ").click(); idle()
    g.click("#t-redact"); drag((48, 116), (300, 136))
    g.click("#t-highlight"); drag((50, 350), (200, 362))
    g.click("#t-draw"); drag((420, 130), (520, 180))
    g.click("#t-shape"); drag((330, 340), (400, 390))
    g.click("#t-sign"); g.locator("dialog .seg button", has_text="พิมพ์").click(); g.locator(".typed").fill("สมชาย ตัวอย่าง"); g.screenshot(path=SHOTS + "/sign.png"); g.get_by_role("button", name="วางบนหน้า").click(); g.locator(".pend.img").wait_for(); g.wait_for_timeout(200); g.get_by_role("button", name="เสร็จ").click(); idle()
    g.click("#undo"); idle(); g.click("#redo"); idle()
    g.locator('.th button[title="ลบ"]').nth(1).click(); idle(); g.screenshot(path=SHOTS + "/after.png")
    g.click("#save"); f = dl(lambda: g.locator("dialog .primary").click()); d = pymupdf.open(f); s = text(f)
    assert d.page_count == 2 and "QT-7777 วันที่ 9 มีนาคม ปื้นที่" in s and "ข้อความใหม่ที่นี่" in s and "น้ำใส" not in s and "QT-0001" not in s, s
    d[0].get_pixmap(dpi=80).save(SHOTS + "/export.png"); g.click("#home"); print("editor ok")
    # tools
    def tool(name, files, ext, prep=lambda: None):
        g.locator(".grid button", has=g.locator("b", has_text=name)).first.click(); choose(lambda: g.locator("dialog .form > button").first.click(), *files); prep()
        f = dl(lambda: g.locator("dialog .foot .primary").click()); assert f.endswith(ext), f; g.locator("dialog").wait_for(state="hidden"); print("tool", name, os.path.getsize(f)); return f
    assert pymupdf.open(tool("รวม PDF", ["quote.pdf", "scan.pdf"], ".pdf")).page_count == 4
    tool("แยก PDF", ["quote.pdf"], ".zip", lambda: g.locator("dialog select").select_option("every"))
    tool("บีบอัด", ["scan.pdf"], ".pdf"); assert "สำเนา" in text(tool("ลายน้ำ", ["quote.pdf"], ".pdf"), 1); tool("เลขหน้า", ["quote.pdf"], ".pdf")
    for n, e in (("PDF เป็น Word", ".docx"), ("PDF เป็น Excel", ".xlsx"), ("PDF เป็น JPG", ".zip"), ("PDF เป็นข้อความ", ".txt"), ("ดึงรูปออก", ".png"), ("ลบข้อมูลแฝง", ".pdf")): tool(n, ["quote.pdf"], e)
    tool("รูปเป็น PDF", ["logo.png"], ".pdf")
    lock = tool("ใส่รหัสผ่าน", ["quote.pdf"], ".pdf", lambda: g.locator("dialog input[type=password]").fill("pw12")); os.replace(lock, S + "locked.pdf")
    g.locator(".grid button", has_text="ปลดรหัสผ่าน").click(); choose(lambda: g.locator("dialog .form > button").first.click(), "locked.pdf"); g.locator("dialog .foot .primary").click(); g.locator("dialog input[type=password]").fill("pw12")
    f = dl(lambda: g.locator("dialog .foot .primary").click()); assert not pymupdf.open(f).needs_pass; print("tool unlock"); g.locator("dialog").wait_for(state="hidden")
    t = time.time(); f = tool("OCR", ["scan.pdf"], ".pdf"); assert "ผู้ซื้อ: บริษัท" in text(f) and "12,500.00" in text(f); print(f"ocr {time.time() - t:.1f}s:", text(f)[:300].replace("\n", " | "))
    # privacy: nothing leaves, nothing is stored
    out = [r for r in reqs if r[1].startswith("http") and (r[0] != "GET" or r[2] or r[1].split("/")[2] != HOST or "?" in r[1])]; assert not out, out
    st = g.evaluate("async () => [localStorage.length, sessionStorage.length, document.cookie, (await indexedDB.databases()).length, (await caches.keys()).length]"); assert st == [0, 0, "", 0, 0], st
    blocked = g.evaluate("async () => { try { await fetch('https://api.github.com/'); return false } catch { return true } }"); assert blocked
    print("privacy ok:", len(reqs), "requests, all GET to", HOST); print("console:", [e for e in errs if "api.github.com" not in e])
    m = b.new_context(viewport=dict(width=390, height=800), device_scale_factor=2, is_mobile=True, has_touch=True, color_scheme="dark").new_page(); m.goto(URL); m.locator("body.ready").wait_for(timeout=120000); m.screenshot(path=SHOTS + "/m-home.png")
    with m.expect_file_chooser() as c: m.click("#drop")
    c.value.set_files(S + "quote.pdf"); m.locator(".hit.text").first.wait_for(); m.wait_for_timeout(1200); m.screenshot(path=SHOTS + "/m-edit.png"); b.close(); print("ALL OK")
