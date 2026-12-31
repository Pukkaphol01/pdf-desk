"""Touch journey on a phone-sized screen: open, type, draw, edit a line, download."""
import http.server, functools, os, sys, threading
from playwright.sync_api import sync_playwright
import pymupdf
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, ROOT)
import engine
SHOTS = "/tmp/shots"; os.makedirs(SHOTS, exist_ok=True)
class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(H, directory=ROOT)); threading.Thread(target=srv.serve_forever, daemon=True).start()
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=os.environ.get("CHROME", "/usr/bin/google-chrome"), args=["--no-sandbox"])
    cx = b.new_context(viewport=dict(width=390, height=800), device_scale_factor=2, is_mobile=True, has_touch=True, accept_downloads=True); g = cx.new_page()
    errs = []; g.on("pageerror", lambda e: errs.append(str(e)))
    g.goto(f"http://127.0.0.1:{srv.server_port}/"); g.locator("body.ready").wait_for(timeout=120000)
    with g.expect_file_chooser() as c: g.tap("#drop")
    c.value.set_files(ROOT + "/tests/samples/quote.pdf"); g.locator(".hit.text").first.wait_for()
    idle = lambda: (g.wait_for_timeout(400), g.locator("#busy").wait_for(state="hidden"), g.wait_for_timeout(500))
    idle(); g.screenshot(path=SHOTS + "/m1.png")
    box = g.locator(".page").first.bounding_box(); z = box["width"] / 595; at = lambda x, y: (box["x"] + x * z, box["y"] + y * z)
    g.tap("#t-text"); idle(); g.touchscreen.tap(*at(430, 180)); g.wait_for_timeout(400); g.screenshot(path=SHOTS + "/m2.png")
    g.locator(".pend textarea").fill("เขียนจากมือถือ"); g.wait_for_timeout(200); g.screenshot(path=SHOTS + "/m3.png")
    m = g.locator(".pend .mini").bounding_box(); print("toolbar", m)
    g.get_by_role("button", name="เสร็จ").tap(); idle()
    g.tap("#t-draw"); idle(); s = cx.new_cdp_session(g)
    pts = [at(60 + i * 12, 460 + (i % 4) * 12) for i in range(20)]
    s.send("Input.dispatchTouchEvent", dict(type="touchStart", touchPoints=[dict(x=pts[0][0], y=pts[0][1])]))
    for x, y in pts[1:]: s.send("Input.dispatchTouchEvent", dict(type="touchMove", touchPoints=[dict(x=x, y=y)]))
    s.send("Input.dispatchTouchEvent", dict(type="touchEnd", touchPoints=[])); idle(); g.screenshot(path=SHOTS + "/m4.png")
    g.tap("#t-select"); g.locator('.hit.text[title*="Payment"]').tap(); g.locator(".pend textarea").fill("Payment terms: 60 days"); g.get_by_role("button", name="เสร็จ").tap(); idle()
    g.tap("#save"); g.screenshot(path=SHOTS + "/m5.png")
    with g.expect_download() as d: g.locator("dialog .primary").tap()
    d.value.save_as("/tmp/m.pdf"); doc = pymupdf.open("/tmp/m.pdf"); t = engine.norm_text(doc[0].get_text())
    print("typed", "เขียนจากมือถือ" in t, "| edited", "60 days" in t and "30 days" not in t, "| drawn", any(len(q["items"]) > 10 for q in doc[0].get_drawings()), "| errors", errs)
    b.close()
