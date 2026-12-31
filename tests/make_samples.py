"""Sample files for the tests. All names and figures are invented."""
import io, os, sys
import pymupdf
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import engine
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "samples")

def logo():
    d = pymupdf.open(); p = d.new_page(width=120, height=60)
    p.draw_rect(p.rect, fill=(.1, .35, .6), color=None); p.draw_circle((30, 30), 18, fill=(1, .8, .2), color=None)
    return p.get_pixmap(dpi=144).tobytes("png")

def main():
    os.makedirs(OUT, exist_ok=True)
    d = pymupdf.open(); p = d.new_page()
    T = lambda pg, x, y, s, **k: engine.put_text(pg, x, y, s, dict(dict(font="sarabun", size=14), **k))
    p.insert_image((430, 40, 550, 100), stream=logo())
    T(p, 50, 70, "ใบเสนอราคา", size=26, bold=True)
    T(p, 50, 100, "เลขที่ QT-0001 วันที่ 5 มกราคม")
    T(p, 50, 130, "ผู้ซื้อ: บริษัท ตัวอย่างน้ำใส จำกัด")
    p.insert_text((50, 160), "Payment terms: 30 days net", fontsize=12, fontname="helv")
    p.insert_text((50, 178), "Prepared by Example Studio", fontsize=12, fontname="tiro", color=(.7, .1, .1))
    rows = [["รายการ", "จำนวน", "ราคา"], ["ปั๊มน้ำ", "2", "12,500.00"], ["ท่อเหล็ก", "10", "3,400.50"], ["ค่าติดตั้ง", "1", "8,000"]]
    for r in range(5): p.draw_line((50, 210 + r * 28), (545, 210 + r * 28))
    for x in (50, 280, 400, 545): p.draw_line((x, 210), (x, 322))
    for r, row in enumerate(rows):
        for c, v in enumerate(row): T(p, (56, 286, 406)[c], 229 + r * 28, v, size=12, bold=r == 0)
    T(p, 50, 360, "หมายเหตุ: ราคานี้ยังไม่รวมภาษี ที่อยู่จัดส่งแจ้งภายหลัง")
    w = pymupdf.Widget(); w.field_type = 7; w.field_name = "ref"; w.rect = pymupdf.Rect(50, 400, 250, 424); w.border_color = (.4, .4, .4); p.add_widget(w)
    w = pymupdf.Widget(); w.field_type = 2; w.field_name = "ok"; w.rect = pymupdf.Rect(270, 402, 290, 422); w.border_color = (.4, .4, .4); p.add_widget(w)
    p = d.new_page(); T(p, 50, 80, "หน้าสอง", size=22); p = d.new_page(width=842, height=595); T(p, 50, 80, "หน้าสาม แนวนอน", size=22); p.set_rotation(90)
    d.save(f"{OUT}/quote.pdf")
    src = pymupdf.open(f"{OUT}/quote.pdf"); s = pymupdf.open(); q = s.new_page(); q.insert_image(q.rect, pixmap=src[0].get_pixmap(dpi=200)); s.save(f"{OUT}/scan.pdf", deflate=True)
    open(f"{OUT}/logo.png", "wb").write(logo())
if __name__ == "__main__": engine.FONT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "fonts"); main()
