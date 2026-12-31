import io, json, os, sys, zipfile
import pymupdf, pytest
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]
import engine, make_samples
engine.FONT_DIR = ROOT + "/fonts"
make_samples.main()
rd = lambda n: open(f"{make_samples.OUT}/{n}", "rb").read()
Q, SCAN, LOGO = rd("quote.pdf"), rd("scan.pdf"), rd("logo.png")

def call(fn, bufs=(), **a):
    r, out = engine.call(fn, json.dumps(a), list(bufs)); r = json.loads(r)
    assert "ok" in r, r
    return r["ok"], out
def fail(fn, bufs=(), **a): return json.loads(engine.call(fn, json.dumps(a), list(bufs))[0])["error"]
def pdf(b): return pymupdf.open(stream=b, filetype="pdf")
@pytest.fixture
def s(): call("open", [Q]); yield engine.S; call("close")
def out(): return pdf(call("export")[1][0])
def text(d, i=0): return engine.norm_text(d[i].get_text())
def line(t, page=0): return next(l for l in call("objects", page=page)[0]["lines"] if t in l["text"])

THAI = "ที่นี่ปั๊มน้ำมัน ป่าไม้ ผู้ซื้อ ฝ้าย สิทธิ์ ปื้น เป็ด"
@pytest.mark.parametrize("font", ["sarabun", "plex"])
@pytest.mark.parametrize("bold,italic", [(0, 0), (1, 0), (0, 1), (1, 1)])
def test_thai_survives_copy_after_export(s, font, bold, italic):
    call("add_text", page=1, x=50, y=200, text=THAI, style=dict(font=font, size=18, bold=bold, italic=italic))
    assert THAI in text(out(), 1)

def test_replace_keeps_neighbours_and_baseline(s):
    l = line("เลขที่"); before = {x["text"] for x in call("objects", page=0)[0]["lines"]}
    call("replace_text", page=0, bbox=l["bbox"], x=l["x"], y=l["y"], text="เลขที่ QT-9999 วันที่ 8 มีนาคม", style=dict(font="sarabun", size=l["size"], color=l["color"]))
    after = {x["text"] for x in call("objects", page=0)[0]["lines"]}
    assert after == before - {l["text"]} | {"เลขที่ QT-9999 วันที่ 8 มีนาคม"}
    assert abs(line("QT-9999")["y"] - l["y"]) < .6 and abs(line("QT-9999")["x"] - l["x"]) < .1
    l = line("QT-9999")  # text we wrote can itself be edited again
    call("replace_text", page=0, bbox=l["bbox"], x=l["x"], y=l["y"], text="แก้รอบสอง", style=dict(font="sarabun", size=14))
    assert "QT-9999" not in text(out()) and "แก้รอบสอง" in text(out())

def test_multiline(s):
    call("add_text", page=1, x=50, y=200, text="บรรทัดแรก\n\nบรรทัดสาม  เว้นสอง", style=dict(font="sarabun", size=12, leading=1.5))
    assert abs((line("บรรทัดสาม", 1)["y"] - line("บรรทัดแรก", 1)["y"]) - 36) < 1

def test_erase_really_removes(s):
    l = line("ผู้ซื้อ"); call("erase", page=0, rect=l["bbox"], fill="#000000")
    raw = call("export")[1][0]; d = pdf(raw)
    assert "น้ำใส" not in text(d) and "เลขที่" in text(d)
    import pypdf  # a second reader, so this does not rest on one library's view
    assert "น้ำใส" not in engine.norm_text(pypdf.PdfReader(io.BytesIO(raw)).pages[0].extract_text())

def test_erase_scan_pixels():
    call("open", [SCAN]); call("erase", page=0, rect=[40, 40, 300, 140], fill="#ffffff")
    d = out(); im = pymupdf.Pixmap(d, d[0].get_images()[0][0]); im = pymupdf.Pixmap(pymupdf.csGRAY, im)
    k = im.width / 595; assert min(im.pixel(int(x * k), int(y * k))[0] for x in range(45, 295, 2) for y in range(45, 135, 2)) > 240

def test_undo_redo(s):
    call("add_text", page=1, x=50, y=200, text="ชั่วคราว", style={}); assert "ชั่วคราว" in text(out(), 1)
    st = call("undo")[0]; assert (st["undo"], st["redo"]) == (0, 1) and "ชั่วคราว" not in text(out(), 1)
    call("redo"); assert "ชั่วคราว" in text(out(), 1)

def test_image_move_delete(s):
    im = call("objects", page=0)[0]["images"][0]; assert im["movable"]
    png = call("get_image", page=0, xref=im["xref"])[1][0]
    call("move_image", [png], page=0, bbox=im["bbox"], rect=[300, 500, 420, 560])
    ims = call("objects", page=0)[0]["images"]; assert len(ims) == 1 and abs(ims[0]["bbox"][0] - 300) < 1
    call("delete_image", page=0, bbox=ims[0]["bbox"]); assert not call("objects", page=0)[0]["images"]
    call("add_image", [LOGO], page=0, rect=[10, 10, 60, 40]); assert len(call("objects", page=0)[0]["images"]) == 1

def test_marks(s):
    call("highlight", page=0, a=[50, 90], b=[250, 102], color="#ffe14d")
    call("draw", page=0, strokes=[[[10, 10], [50, 60]], [[70, 70]]], color="#ff0000", width=3, opacity=.5)
    for k in ("rect", "ellipse", "line", "arrow"): call("shape", page=0, kind=k, a=[100, 500], b=[200, 560], color="#0055aa", fill=None, width=2, opacity=1)
    call("link", page=0, rect=[50, 60, 100, 80], uri="example.com"); call("note", page=0, x=20, y=20, text="โน้ตไทย")
    p = out()[0]; assert {a.type[1] for a in p.annots()} == {"Highlight", "Text"} and p.get_links()[0]["uri"] == "https://example.com"
    assert "เลขที่" in call("copy_text", page=0, rect=[40, 80, 400, 110])[0]["text"]

def test_fields(s):
    f = call("objects", page=0)[0]["fields"]; assert [x["kind"] for x in f] == ["Text", "CheckBox"]
    call("set_field", page=0, xref=f[0]["xref"], value="REF 42"); call("set_field", page=0, xref=f[1]["xref"], value=True)
    v = [w.field_value for w in out()[0].widgets()]; assert v[0] == "REF 42" and v[1] not in ("Off", False)

def test_pages(s):
    st = call("rotate", pages=[0], deg=90)[0]; assert st["pages"][0][0] > st["pages"][0][1]
    call("undo"); call("reorder", order=[2, 0, 1]); assert "หน้าสาม" in text(out(), 0)
    call("duplicate", page=0); call("insert_blank", after=3); assert out().page_count == 5
    call("insert_file", [LOGO], after=4, kind="image"); call("insert_file", [Q], after=-1, kind="pdf"); assert out().page_count == 9 and "ใบเสนอราคา" in text(out(), 0)
    call("delete_pages", pages=[0, 1, 2]); assert out().page_count == 6
    assert "อย่างน้อย" in fail("delete_pages", pages=list(range(6)))
    st = call("crop", page=0, rect=[20, 20, 220, 320], every=False)[0]; assert st["pages"][0] == [200, 300]
    st = call("crop", page=0, rect=[10, 10, 110, 110], every=False)[0]; assert st["pages"][0] == [100, 100]

def test_rotated_page_edits(s):
    call("add_text", page=2, x=60, y=300, text="บนหน้าหมุน", style={}); l = line("บนหน้าหมุน", 2); assert abs(l["x"] - 60) < 1.5 and abs(l["y"] - 300) < 1

def test_merge_split():
    assert pdf(call("t_merge", [Q, SCAN])[1][0]).page_count == 4
    m, o = call("t_split", [Q], mode="every", n=1, stem="q"); assert m["count"] == 3 and len(zipfile.ZipFile(io.BytesIO(o[0])).namelist()) == 3
    m, o = call("t_split", [Q], mode="one", ranges="3, 1-2", stem="q"); assert "หน้าสาม" in text(pdf(o[0]))
    assert "นอกช่วง" in fail("t_split", [Q], mode="ranges", ranges="9", stem="q")

def test_compress(): 
    d = pymupdf.open()
    import random; random.seed(1); p = d.new_page(); W = 1600
    p.insert_image(p.rect, pixmap=pymupdf.Pixmap(pymupdf.csRGB, W, W, bytes(random.getrandbits(8) for _ in range(W * W * 3)), False)); b = d.tobytes()
    assert len(call("t_compress", [b], level="normal", stem="a")[1][0]) < len(b) / 2  # pure noise, the worst case

def test_watermark_numbers():
    m, o = call("t_watermark", [Q], text="สำเนาถูกต้อง", angle=45, opacity=.3, stem="q"); d = pdf(o[0]); assert all("สำเนาถูกต้อง" in text(d, i) for i in range(3))
    call("t_watermark", [Q, LOGO], angle=0, opacity=.3, scale=.4, stem="q")
    d = pdf(call("t_numbers", [Q], format="หน้า {n}/{total}", pos="bottom-center", stem="q")[1][0]); assert "หน้า 2/3" in text(d, 1)

def test_password():
    b = call("t_protect", [Q], new="s3cret", stem="q")[1][0]; assert pdf(b).needs_pass
    assert fail("t_unlock", [b], stem="q") == "NEED_PASSWORD" and fail("t_unlock", [b], password="x", stem="q") == "WRONG_PASSWORD"
    assert not pdf(call("t_unlock", [b], password="s3cret", stem="q")[1][0]).needs_pass
    call("open", [b], password="s3cret")

def test_images():
    m, o = call("t_to_images", [Q], format="jpg", dpi=72, stem="q"); assert m["count"] == 3
    assert call("t_to_images", [Q], format="png", dpi=72, pages="2", stem="q")[0]["name"] == "q_002.png"
    assert pdf(call("t_from_images", [LOGO, LOGO], size="a4", margin=True)[1][0]).page_count == 2
    call("t_extract_images", [Q], stem="q"); assert "ไม่พบรูป" in fail("t_extract_images", [call("t_split", [Q], mode="one", ranges="2", stem="q")[1][0]], stem="q")

def test_clean():
    d = pdf(Q); d.set_metadata({"author": "Someone"}); d = pdf(call("t_clean", [d.tobytes()], stem="q")[1][0]); assert not d.metadata["author"] and "ใบเสนอราคา" in text(d)

def test_office():
    import openpyxl
    assert "ปั๊มน้ำ" in call("t_to_text", [Q], stem="q")[1][0].decode("utf-8-sig")
    m, o = call("t_to_xlsx", [Q], stem="q"); assert m["tables"] == 1
    ws = openpyxl.load_workbook(io.BytesIO(o[0])).worksheets[0]; assert [c.value for c in ws[2]] == ["ปั๊มน้ำ", 2, 12500]
    o = call("t_to_docx", [Q], stem="q")[1][0]; open("/tmp/q.docx", "wb").write(o); x = zipfile.ZipFile(io.BytesIO(o)).read("word/document.xml").decode(); assert "ใบเสนอราคา" in x and "<w:tbl>" in x
    assert "OCR" in fail("t_to_docx", [SCAN], stem="s")

def test_ocr_layer():
    assert call("t_ocr_open", [SCAN])[0]["text"] == [False]; call("t_ocr_page", page=0)
    call("t_ocr_add", page=0, words=[["ผู้ซื้อ", 210, 550, 390, 60], ["น\u0e4d\u0e49าใส", 450, 550, 600, 60]]); d = pdf(call("t_ocr_done", stem="s")[1][0]); assert "ผู้ซื้อ" in text(d) and "น้ำใส" in text(d)

def test_bad_file(): assert "เปิดไฟล์ไม่ได้" in fail("open", [b"hello"])
