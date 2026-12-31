"""PDF engine for PDF Desk.

Runs inside the browser (Pyodide) in a Web Worker. Nothing here writes a log,
touches the network, or stores anything: documents live in memory only.
Every page is kept at rotation 0, so all coordinates are "as seen" in points.
"""
import html
import io
import json
import math
import re
import zipfile

import pymupdf

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)

FONT_DIR = "/fonts"
CSS_FONTS = {
    "sarabun": ("Sarabun", {"": "Regular", "b": "Bold", "i": "Italic", "bi": "BoldItalic"}),
    "plex": ("IBMPlexSansThai", {"": "Regular", "b": "Bold", "i": "Regular", "bi": "Bold"}),
}
BUILTIN = {"helv": "sans-serif", "times": "serif", "cour": "monospace"}
THAI = re.compile(r"[\u0e00-\u0e7f]")
UNDO_BYTES = 200 * 1024 * 1024
UNDO_STEPS = 30


class UserError(Exception):
    """Message is shown to the user as is."""


# ------------------------------------------------------------------ helpers
def rgb(h):
    if not h:
        return None
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))


def norm_text(s):
    """Undo the split SARA AM that shaped Thai text produces."""
    s = s.replace("\u00a0", " ").replace("\u200b", "")
    return re.sub("\u0e4d([\u0e48-\u0e4b]?)\u0e32", "\\1\u0e33", s)


def join_lines(parts):
    out = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if out.endswith("-") and p[0].islower():
            out = out[:-1] + p
        elif out and not (THAI.match(out[-1]) and THAI.match(p[0])):
            out += " " + p
        else:
            out += p
    return out


def flatten_rotation(doc):
    for p in doc:
        if p.rotation:
            p.remove_rotation()


def open_pdf(data, password=None):
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        raise UserError("เปิดไฟล์ไม่ได้ ไฟล์อาจเสียหรือไม่ใช่ PDF")
    if doc.needs_pass:
        if not password:
            raise UserError("NEED_PASSWORD")
        if not doc.authenticate(password):
            raise UserError("WRONG_PASSWORD")
        doc = pymupdf.open(stream=doc.tobytes(encryption=pymupdf.PDF_ENCRYPT_NONE), filetype="pdf")
    if doc.page_count == 0:
        raise UserError("ไฟล์นี้ไม่มีหน้าเลย")
    flatten_rotation(doc)
    return doc


def parse_ranges(text, n):
    """'1-3, 5, 8-' -> [[0,1,2],[4],[7,...]]"""
    groups = []
    for part in re.split(r"[,\s]+", text.strip()):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)(-?)(\d*)", part)
        if not m or not (m[1] or m[3]):
            raise UserError(f"อ่านช่วงหน้า “{part}” ไม่ออก ตัวอย่างที่ใช้ได้: 1-3, 5, 8-")
        a = int(m[1] or 1)
        b = int(m[3] or n) if m[2] else a
        if not (1 <= a <= n and 1 <= b <= n):
            raise UserError(f"“{part}” อยู่นอกช่วง ไฟล์นี้มี {n} หน้า")
        groups.append(list(range(a - 1, b)) if a <= b else list(range(a - 1, b - 2, -1)))
    if not groups:
        raise UserError("ยังไม่ได้ระบุหน้า")
    return groups


def page_list(text, n):
    if not (text or "").strip():
        return list(range(n))
    seen = []
    for g in parse_ranges(text, n):
        seen += [i for i in g if i not in seen]
    return seen


_tounicode = None


def fix_tounicode(doc, xrefs=None):
    """Shaped Thai marks use alternate glyphs with no Unicode value, so copied
    text would come out as garbage. Add the right values to each font's CMap."""
    global _tounicode
    if _tounicode is None:
        with open(f"{FONT_DIR}/tounicode.json") as f:
            _tounicode = json.load(f)
    for x in xrefs or range(1, doc.xref_length()):
        if doc.xref_get_key(x, "Subtype")[1] != "/Type0":
            continue
        base = doc.xref_get_key(x, "BaseFont")[1].lstrip("/").replace("#20", " ")
        base = re.sub(r"^[A-Z]{6}\+", "", base).replace("-", " ")
        table = next((t for n, t in _tounicode.items() if n.replace(" ", "") == base.replace(" ", "")), None)
        kind, val = doc.xref_get_key(x, "ToUnicode")
        if not table or kind != "xref":
            continue
        tx = int(val.split()[0])
        cmap = doc.xref_stream(tx)
        if not cmap or b"%PDFDESK" in cmap or b"endcmap" not in cmap:
            continue
        rows = [f"<{g}> <{u}>" for g, u in table.items()]
        extra = "%PDFDESK\n"
        for i in range(0, len(rows), 100):
            chunk = rows[i:i + 100]
            extra += f"{len(chunk)} beginbfchar\n" + "\n".join(chunk) + "\nendbfchar\n"
        doc.update_stream(tx, cmap.replace(b"endcmap", extra.encode() + b"endcmap", 1))


# ------------------------------------------------------------------ text
def original_font(page, name, text):
    """Bytes of the document's own font, when it holds every needed glyph."""
    if THAI.search(text):
        return None
    for f in page.get_fonts(full=True):
        if re.sub(r"^[A-Z]{6}\+", "", f[3]) != re.sub(r"^[A-Z]{6}\+", "", name or ""):
            continue
        try:
            buf = page.parent.extract_font(f[0])[3]
            if buf and all(c in "\n " or pymupdf.Font(fontbuffer=buf).has_glyph(ord(c)) for c in text):
                return buf
        except Exception:
            pass
    return None


def put_text(page, ox, oy, text, st, buf=None):
    """Write text whose first baseline starts at (ox, oy). Returns False when the
    document's own font was asked for but could not be used."""
    text = text.rstrip()
    if not text.strip():
        return True
    size = float(st.get("size", 12))
    bold, italic = bool(st.get("bold")), bool(st.get("italic"))
    font, kept = st.get("font", "sarabun"), True
    arch, face, fam = pymupdf.Archive(FONT_DIR), "", None
    if font == "orig":
        if buf:
            arch.add(buf, "orig.font")
            face, fam = "@font-face{font-family:pd;src:url(orig.font)}", "pd"
            bold = italic = False
        else:
            kept = bool(re.match(r"(Helvetica|Times|Courier|Arial)", st.get("fontname") or "")) and not THAI.search(text)
            font = "cour" if st.get("mono") else "times" if st.get("serif") else "helv"
    if fam is None:
        if font in BUILTIN and THAI.search(text):
            font = "sarabun"
        if font in BUILTIN:
            fam = BUILTIN[font]
        else:
            stem, files = CSS_FONTS[font]
            face = f"@font-face{{font-family:pd;src:url({stem}-{files[('b' if bold else '') + ('i' if italic else '')]}.ttf)}}"
            fam, bold, italic = "pd", False, False
    css = (face + f"*{{margin:0;padding:0}} div{{font-family:{fam};font-size:{size}px;line-height:{st.get('leading', 1.35)};"
           f"color:{st.get('color', '#000000')};white-space:pre;"
           f"font-weight:{'bold' if bold else 'normal'};font-style:{'italic' if italic else 'normal'}}}")
    body = "".join(f"<div>{html.escape(l) or '&#160;'}</div>" for l in text.split("\n"))
    big = pymupdf.Rect(0, 0, 4000, 4000)
    # Lay it out once off-page to learn where the first baseline falls.
    tmp = pymupdf.open()
    tp = tmp.new_page(width=4000, height=4000)
    tp.insert_htmlbox(big, body, css=css, archive=arch)
    first = next(s for b in tp.get_text("dict")["blocks"] for l in b.get("lines", []) for s in l["spans"] if s["text"].strip())
    dx, dy = ox - first["origin"][0], oy - first["origin"][1]
    page.insert_htmlbox(big + (dx, dy, dx, dy), body, css=css, archive=arch,
                        opacity=float(st.get("opacity", 1)))
    fix_tounicode(page.parent)
    return kept


def remove_text(page, bbox):
    """Delete the glyphs of one line without touching its neighbours or images."""
    r = pymupdf.Rect(bbox)
    mid, h = (r.y0 + r.y1) / 2, r.height
    page.add_redact_annot(pymupdf.Rect(r.x0 + .3, mid - h * .12, r.x1 - .3, mid + h * .12), fill=False, cross_out=False)
    page.apply_redactions(images=0, graphics=0, text=0)


# ------------------------------------------------------------------ editor session
class Session:
    def __init__(self):
        self.doc, self.undo_, self.redo_ = None, [], []

    # -- state
    def snap(self):
        self.undo_.append(self.doc.tobytes())
        self.redo_.clear()
        while len(self.undo_) > UNDO_STEPS or (len(self.undo_) > 1 and sum(map(len, self.undo_)) > UNDO_BYTES):
            self.undo_.pop(0)

    def state(self, dirty="all", **kw):
        return dict(pages=[[round(p.rect.width, 3), round(p.rect.height, 3)] for p in self.doc],
                    dirty=dirty, undo=len(self.undo_), redo=len(self.redo_), **kw)

    def open(self, data, password=None):
        self.doc = open_pdf(data, password)
        self.undo_, self.redo_ = [], []
        return self.state()

    def close(self):
        self.doc, self.undo_, self.redo_ = None, [], []
        return {}

    def undo(self):
        return self._swap(self.undo_, self.redo_)

    def redo(self):
        return self._swap(self.redo_, self.undo_)

    def _swap(self, src, dst):
        if src:
            dst.append(self.doc.tobytes())
            self.doc = pymupdf.open(stream=src.pop(), filetype="pdf")
        return self.state()

    # -- reading
    def render(self, page, scale):
        pix = self.doc[page].get_pixmap(matrix=pymupdf.Matrix(scale, scale), alpha=False)
        pix = pymupdf.Pixmap(pix, 1)
        return {"w": pix.width, "h": pix.height}, [bytes(pix.samples)]

    def objects(self, page):
        """Everything on a page the user can click: lines, images, form fields, links."""
        p = self.doc[page]
        lines = []
        for b in p.get_text("dict", flags=pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
            for l in b.get("lines", []):
                spans = [s for s in l["spans"] if s["text"].strip()]
                if not spans or abs(l["dir"][1]) > .01 or l["dir"][0] < 0:
                    continue
                m = max(spans, key=lambda s: len(s["text"]))
                f = m["flags"]
                name = m["font"].lower()
                lines.append(dict(
                    bbox=list(l["bbox"]), text=norm_text("".join(s["text"] for s in l["spans"])).rstrip(),
                    x=spans[0]["origin"][0], y=spans[0]["origin"][1], size=round(m["size"], 2),
                    color="#%06x" % m["color"], fontname=m["font"], hidden=m.get("alpha", 255) == 0,
                    bold=bool(f & 16) or "bold" in name, italic=bool(f & 2), serif=bool(f & 4), mono=bool(f & 8)))
        images = []
        for i in p.get_image_info(xrefs=True):
            r = pymupdf.Rect(i["bbox"]) & p.rect
            if i["xref"] and not r.is_empty and r.width > 3 and r.height > 3:
                a, b, c, d = i["transform"][:4]
                images.append(dict(xref=i["xref"], bbox=list(i["bbox"]),
                                   movable=abs(b) < .01 and abs(c) < .01 and a > 0 and d > 0,
                                   full=r.get_area() > .9 * p.rect.get_area()))
        fields = []
        for w in p.widgets() or []:
            if w.field_type in (2, 3, 4, 5, 7) and not (w.field_flags or 0) & 1:
                fields.append(dict(xref=w.xref, bbox=list(w.rect), kind=w.field_type_string,
                                   value=w.field_value if isinstance(w.field_value, (str, bool)) else "",
                                   on=w.field_value not in (False, "Off", "", None),
                                   multiline=bool((w.field_flags or 0) & 4096) and w.field_type == 7,
                                   options=[o if isinstance(o, str) else o[-1] for o in (w.choice_values or [])]))
        return dict(lines=lines, images=images, fields=fields,
                    links=[dict(bbox=list(k["from"]), uri=k["uri"]) for k in p.get_links() if k.get("uri")])

    def copy_text(self, page, rect):
        words = [w for w in self.doc[page].get_text("words", sort=False)
                 if pymupdf.Point((w[0] + w[2]) / 2, (w[1] + w[3]) / 2) in pymupdf.Rect(rect)]
        rows = {}
        for w in words:
            rows.setdefault((w[5], w[6]), []).append(w[4])
        return {"text": norm_text("\n".join(" ".join(r) for r in rows.values()))}

    # -- content
    def add_text(self, page, x, y, text, style):
        self.snap()
        put_text(self.doc[page], x, y, text, style)
        return self.state([page])

    def replace_text(self, page, bbox, x, y, text, style):
        self.snap()
        p, kept = self.doc[page], True
        # Take the original font first: it may leave with the last text that uses it.
        buf = original_font(p, style.get("fontname"), text) if style.get("font") == "orig" else None
        remove_text(p, bbox)
        if text.strip():
            kept = put_text(p, x, y, text, style, buf)
        return self.state([page], kept=kept)

    def add_image(self, page, rect, data):
        self.snap()
        self.doc[page].insert_image(pymupdf.Rect(rect), stream=data, keep_proportion=False)
        return self.state([page])

    def get_image(self, page, xref):
        ex = self.doc.extract_image(xref)
        pix = pymupdf.Pixmap(self.doc, xref)
        if pix.colorspace and pix.colorspace.n > 3 or not pix.colorspace:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix) if pix.colorspace else pix
        if ex.get("smask"):
            mask = pymupdf.Pixmap(self.doc, ex["smask"])
            if (mask.width, mask.height) == (pix.width, pix.height):
                pix = pymupdf.Pixmap(pymupdf.Pixmap(pix, 0) if pix.alpha else pix, mask)
        return {}, [pix.tobytes("png")]

    def _drop_image(self, page, bbox):
        c = pymupdf.Rect(bbox) & self.doc[page].rect
        c = pymupdf.Point((c.x0 + c.x1) / 2, (c.y0 + c.y1) / 2)
        self.doc[page].add_redact_annot(pymupdf.Rect(c.x - .5, c.y - .5, c.x + .5, c.y + .5), fill=False, cross_out=False)
        self.doc[page].apply_redactions(images=1, graphics=0, text=1)

    def delete_image(self, page, bbox):
        self.snap()
        self._drop_image(page, bbox)
        return self.state([page])

    def move_image(self, page, bbox, rect, data):
        self.snap()
        self._drop_image(page, bbox)
        self.doc[page].insert_image(pymupdf.Rect(rect), stream=data, keep_proportion=False)
        return self.state([page])

    def erase(self, page, rect, fill="#ffffff"):
        """Really removes text and image pixels under the box, then paints it."""
        self.snap()
        p = self.doc[page]
        r = pymupdf.Rect(rect) & p.rect
        for a in list(p.annots() or []):
            if a.rect.intersects(r) and a.type[0] != pymupdf.PDF_ANNOT_REDACT:
                p.delete_annot(a)
        for k in p.get_links():
            if pymupdf.Rect(k["from"]).intersects(r):
                p.delete_link(k)
        for w in list(p.widgets() or []):
            if w.rect.intersects(r):
                p.delete_widget(w)
        p.add_redact_annot(r, fill=rgb(fill), cross_out=False)
        p.apply_redactions(images=2, graphics=1, text=0)
        return self.state([page])

    def highlight(self, page, a, b, color):
        p = self.doc[page]
        box = pymupdf.Rect(a, b).normalize()
        words = [w for w in p.get_text("words") if pymupdf.Rect(w[:4]).intersects(box)
                 and box.y0 - 2 < (w[1] + w[3]) / 2 < box.y1 + 2]
        self.snap()
        if words:
            rows = {}
            for w in words:
                r = pymupdf.Rect(w[:4])
                k = (w[5], w[6])
                rows[k] = rows[k] | r if k in rows else r
            rows = [pymupdf.Rect(max(r.x0, box.x0), r.y0, min(r.x1, box.x1), r.y1) for r in rows.values()]
        else:
            rows = [box]
        an = p.add_highlight_annot([r.quad for r in rows if not r.is_empty] or [box.quad])
        an.set_colors(stroke=rgb(color))
        an.update()
        return self.state([page])

    def draw(self, page, strokes, color, width, opacity):
        self.snap()
        s = self.doc[page].new_shape()
        for pts in strokes:
            pts = [pymupdf.Point(q) for q in pts]
            if len(pts) == 1:
                pts.append(pts[0] + (.01, .01))
            s.draw_polyline(pts)
        s.finish(color=rgb(color), width=width, lineCap=1, lineJoin=1, closePath=False, stroke_opacity=opacity)
        s.commit()
        return self.state([page])

    def shape(self, page, kind, a, b, color, fill, width, opacity):
        self.snap()
        s = self.doc[page].new_shape()
        a, b = pymupdf.Point(a), pymupdf.Point(b)
        r = pymupdf.Rect(a, b).normalize()
        if kind == "rect":
            s.draw_rect(r)
        elif kind == "ellipse":
            s.draw_oval(r)
        else:
            s.draw_line(a, b)
        closed = kind in ("rect", "ellipse")
        s.finish(color=rgb(color), fill=rgb(fill) if closed else None, width=width, lineCap=1, lineJoin=1,
                 stroke_opacity=opacity, fill_opacity=opacity)
        if kind == "arrow" and abs(b - a) > 1:
            u = (b - a) / abs(b - a)
            n, h = pymupdf.Point(-u.y, u.x), 6 + 3 * width
            s.draw_polyline([b + u * width, b - u * h + n * h * .5, b - u * h - n * h * .5])
            s.finish(color=rgb(color), fill=rgb(color), width=0.1, fill_opacity=opacity, stroke_opacity=opacity)
        s.commit()
        return self.state([page])

    def link(self, page, rect, uri):
        uri = uri.strip()
        if not re.match(r"(https?://|mailto:|tel:)", uri, re.I):
            uri = ("mailto:" if re.fullmatch(r"[^@\s/]+@[^@\s/]+", uri) else "https://") + uri
        self.snap()
        self.doc[page].insert_link({"kind": pymupdf.LINK_URI, "from": pymupdf.Rect(rect), "uri": uri})
        return self.state([page])

    def note(self, page, x, y, text):
        self.snap()
        a = self.doc[page].add_text_annot((x, y), text, icon="Comment")
        a.set_colors(stroke=(1, .78, .1))
        a.update()
        return self.state([page])

    def set_field(self, page, xref, value):
        self.snap()
        for w in self.doc[page].widgets():
            if w.xref == xref:
                if w.field_type == 2:
                    w.field_value = bool(value)
                elif w.field_type == 5:
                    w.field_value = w.on_state() if value else False
                else:
                    w.field_value = value
                w.update()
                break
        return self.state([page])

    # -- pages
    def rotate(self, pages, deg):
        self.snap()
        for i in pages:
            self.doc[i].set_rotation(deg % 360)
            self.doc[i].remove_rotation()
        return self.state()

    def delete_pages(self, pages):
        if len(pages) >= self.doc.page_count:
            raise UserError("ลบทุกหน้าไม่ได้ ต้องเหลืออย่างน้อย 1 หน้า")
        self.snap()
        self.doc.delete_pages(pages)
        return self.state()

    def reorder(self, order):
        self.snap()
        self.doc.select(order)
        return self.state()

    def duplicate(self, page):
        self.snap()
        self.doc.fullcopy_page(page, page + 1 if page + 1 < self.doc.page_count else -1)
        return self.state()

    def insert_blank(self, after):
        self.snap()
        r = self.doc[max(after, 0)].rect
        self.doc.new_page(after + 1 if after + 1 < self.doc.page_count else -1, width=r.width, height=r.height)
        return self.state()

    def insert_file(self, after, kind, data, password=None):
        src = open_pdf(data, password) if kind == "pdf" else images_doc([data])
        self.snap()
        self.doc.insert_pdf(src, start_at=after + 1 if after + 1 < self.doc.page_count else -1)
        return self.state()

    def crop(self, page, rect, every):
        self.snap()
        r = pymupdf.Rect(rect)
        for i in range(self.doc.page_count) if every else [page]:
            p = self.doc[i]
            c = (r & p.rect)
            if c.width < 10 or c.height < 10:
                continue
            o = p.cropbox.tl
            p.set_cropbox(pymupdf.Rect(c.x0 + o.x, c.y0 + o.y, c.x1 + o.x, c.y1 + o.y))
        return self.state()

    # -- out
    def bytes(self):
        return {}, [self.doc.tobytes()]

    def export(self, password=None, clean=False):
        return {}, [finish(pymupdf.open(stream=self.doc.tobytes(), filetype="pdf"), password, clean)]


def finish(doc, password=None, clean=False):
    """Smallest clean output. Unused objects (including removed text) are dropped."""
    try:
        doc.subset_fonts()
        fix_tounicode(doc)
    except Exception:
        pass
    if clean:
        doc.set_metadata({})
        doc.del_xml_metadata()
    kw = dict(garbage=4, deflate=True, deflate_fonts=True, deflate_images=True, use_objstms=1)
    if password:
        kw.update(encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw=password, owner_pw=password)
    return doc.tobytes(**kw)


# ------------------------------------------------------------------ one-shot tools
def zip_of(files):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in files:
            z.writestr(n, d)
    return b.getvalue()


def pack(files, stem):
    """One file comes back as itself, several as a zip."""
    if not files:
        raise UserError("ไม่มีอะไรให้บันทึกจากไฟล์นี้")
    return ({"name": files[0][0]}, [files[0][1]]) if len(files) == 1 else ({"name": f"{stem}.zip", "count": len(files)}, [zip_of(files)])


def images_doc(datas, size="fit", margin=0):
    doc = pymupdf.open()
    for d in datas:
        try:
            pix = pymupdf.Pixmap(d)
        except Exception:
            raise UserError("เปิดรูปไม่ได้ รองรับ JPG, PNG, GIF, BMP, TIFF")
        w, h = pix.width, pix.height
        if size == "a4":
            W, H = (842, 595) if w > h else (595, 842)
            p = doc.new_page(width=W, height=H)
            p.insert_image(p.rect + (margin, margin, -margin, -margin), stream=d)
        else:
            k = min(72 / 150, 1200 / max(w, h))
            p = doc.new_page(width=w * k + 2 * margin, height=h * k + 2 * margin)
            p.insert_image(p.rect + (margin, margin, -margin, -margin), stream=d)
    return doc


def t_info(files, o):
    d = open_pdf(files[0], o.get("password"))
    return {"pages": d.page_count, "text": sum(len(p.get_text().strip()) for p in d)}, []


def t_merge(files, o):
    out = pymupdf.open()
    for f in files:
        try:
            out.insert_pdf(open_pdf(f, o.get("password")))
        except UserError as e:
            if "PASSWORD" in str(e):
                raise UserError("มีไฟล์ที่ใส่รหัสไว้ ปลดรหัสก่อนแล้วค่อยรวม")
            raise
    return {"name": "merged.pdf"}, [finish(out)]


def t_split(files, o):
    d = open_pdf(files[0], o.get("password"))
    n = d.page_count
    if o["mode"] == "every":
        k = max(1, int(o.get("n") or 1))
        groups = [list(range(i, min(i + k, n))) for i in range(0, n, k)]
    else:
        groups = parse_ranges(o.get("ranges", ""), n)
        if o["mode"] == "one":
            groups = [[i for g in groups for i in g]]
    out = []
    for i, g in enumerate(groups):
        x = pymupdf.open(stream=d.tobytes(), filetype="pdf")
        x.select(g)
        label = f"{g[0] + 1}" if len(g) == 1 else f"{g[0] + 1}-{g[-1] + 1}"
        out.append((f"{o['stem']}_{i + 1:02d}_p{label}.pdf" if len(groups) > 1 else f"{o['stem']}_p{label}.pdf", finish(x)))
    return pack(out, o["stem"] + "_split")


def t_compress(files, o):
    d = open_pdf(files[0], o.get("password"))
    dpi, q = {"light": (200, 85), "normal": (150, 72), "strong": (96, 50)}[o["level"]]
    d.rewrite_images(dpi_threshold=dpi + 20, dpi_target=dpi, quality=q)
    out = finish(d)
    if len(out) >= len(files[0]) and not o.get("password"):
        return {"name": o["stem"] + ".pdf", "same": True}, [files[0]]
    return {"name": o["stem"] + "_small.pdf"}, [out]


def t_watermark(files, o):
    d = open_pdf(files[0], o.get("password"))
    img = files[1] if len(files) > 1 else None
    # Build the mark once, then stamp the same object on every page.
    m = pymupdf.open()
    if img:
        pix = pymupdf.Pixmap(img)
        mp = m.new_page(width=pix.width, height=pix.height)
        mp.insert_image(mp.rect, stream=img)
    else:
        text = (o.get("text") or "").strip()
        if not text:
            raise UserError("ยังไม่ได้ใส่ข้อความลายน้ำ")
        t = pymupdf.open()
        tp = t.new_page(width=4000, height=400)
        put_text(tp, 40, 200, text, dict(font="sarabun", size=60, bold=True, color=o.get("color", "#888888")))
        box = pymupdf.Rect()
        for b in tp.get_text("blocks"):
            box |= pymupdf.Rect(b[:4])
        mp = m.new_page(width=box.width, height=box.height)
        mp.show_pdf_page(mp.rect, t, 0, clip=box)
    angle, op = float(o.get("angle", 45)), float(o.get("opacity", .25))
    c, s = abs(math.cos(math.radians(angle))), abs(math.sin(math.radians(angle)))
    set_opacity(m, op)
    for i in page_list(o.get("pages"), d.page_count):
        p = d[i]
        W, H = p.rect.width * float(o.get("scale", .8)), p.rect.height * float(o.get("scale", .8))
        w, h = mp.rect.width, mp.rect.height
        k = min(W / (w * c + h * s), H / (w * s + h * c))
        bw, bh = (w * c + h * s) * k, (w * s + h * c) * k
        cx, cy = p.rect.width / 2, p.rect.height / 2
        p.show_pdf_page(pymupdf.Rect(cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2), m, 0, rotate=angle)
    fix_tounicode(d)
    return {"name": o["stem"] + "_watermark.pdf"}, [finish(d)]


def set_opacity(doc, op):
    p = doc[0]
    gs = doc.get_new_xref()
    doc.update_object(gs, f"<</Type/ExtGState/ca {op}/CA {op}>>")
    p.clean_contents()
    doc.xref_set_key(p.xref, "Resources/ExtGState/PDwm", f"{gs} 0 R")
    x = p.get_contents()[0]
    doc.update_stream(x, b"/PDwm gs\n" + doc.xref_stream(x))


def t_numbers(files, o):
    d = open_pdf(files[0], o.get("password"))
    n, start, size = d.page_count, int(o.get("start") or 1), float(o.get("size") or 11)
    f = pymupdf.Font(fontfile=f"{FONT_DIR}/Sarabun-Regular.ttf")
    pages = page_list(o.get("pages"), n)
    for k, i in enumerate(pages):
        p = d[i]
        s = o.get("format", "{n}").replace("{n}", str(start + k)).replace("{total}", str(start + len(pages) - 1))
        w = f.text_length(s, size)
        v, h = o.get("pos", "bottom-center").split("-")
        x = {"left": 36, "center": (p.rect.width - w) / 2, "right": p.rect.width - 36 - w}[h]
        put_text(p, x, 30 if v == "top" else p.rect.height - 24, s, dict(font="sarabun", size=size))
    return {"name": o["stem"] + "_numbered.pdf"}, [finish(d)]


def t_to_images(files, o):
    d = open_pdf(files[0], o.get("password"))
    ext, out = o.get("format", "jpg"), []
    for i in page_list(o.get("pages"), d.page_count):
        pix = d[i].get_pixmap(dpi=int(o.get("dpi", 150)))
        out.append((f"{o['stem']}_{i + 1:03d}.{ext}", pix.tobytes("jpeg", jpg_quality=90) if ext == "jpg" else pix.tobytes("png")))
    return pack(out, o["stem"] + "_images")


def t_from_images(files, o):
    return {"name": "images.pdf"}, [finish(images_doc(files, o.get("size", "a4"), 24 if o.get("margin") else 0))]


def t_extract_images(files, o):
    d = open_pdf(files[0], o.get("password"))
    out, seen = [], set()
    for p in d:
        for im in p.get_images(full=True):
            if im[0] in seen or im[2] < 8 or im[3] < 8:
                continue
            seen.add(im[0])
            e = d.extract_image(im[0])
            if e:
                out.append((f"{o['stem']}_p{p.number + 1}_{len(out) + 1}.{e['ext']}", e["image"]))
    if not out:
        raise UserError("ไม่พบรูปฝังอยู่ในไฟล์นี้")
    return pack(out, o["stem"] + "_images")


def t_protect(files, o):
    if not o.get("new"):
        raise UserError("ยังไม่ได้ตั้งรหัสผ่าน")
    return {"name": o["stem"] + "_locked.pdf"}, [finish(open_pdf(files[0], o.get("password")), o["new"])]


def t_unlock(files, o):
    return {"name": o["stem"] + "_unlocked.pdf"}, [finish(open_pdf(files[0], o.get("password")))]


def t_clean(files, o):
    d = open_pdf(files[0], o.get("password"))
    d.scrub(redact_images=0, remove_links=False, reset_fields=False, reset_responses=True, hidden_text=False,
            clean_pages=False, redactions=False)
    return {"name": o["stem"] + "_clean.pdf"}, [finish(d, clean=True)]


# -- text, Word, Excel
def blocks_of(page):
    """Reading-order content: ('table', y, rows) | ('text', y, runs) | ('image', ...)."""
    items, boxes = [], []
    try:
        for t in page.find_tables().tables:
            rows = [[norm_text(page.get_text("text", clip=c)).strip() if c else "" for c in r.cells] for r in t.rows]
            if len(rows) > 1 and len(rows[0]) > 1 and any(any(r) for r in rows):
                boxes.append(pymupdf.Rect(t.bbox))
                items.append(("table", t.bbox[1], rows))
    except Exception:
        pass
    for b in page.get_text("dict", sort=True)["blocks"]:
        r = pymupdf.Rect(b["bbox"])
        if b["type"] == 1:
            if r.width > 8 and r.height > 8 and b.get("image"):
                items.append(("image", r.y0, (b["image"], b["ext"], r.width, r.height)))
            continue
        lines = [l for l in b["lines"] if l["spans"] and not any(
            pymupdf.Point((l["bbox"][0] + l["bbox"][2]) / 2, (l["bbox"][1] + l["bbox"][3]) / 2) in t for t in boxes)]
        if lines:
            items.append(("text", r.y0, lines))
    return sorted(items, key=lambda i: i[1])


def need_text(d):
    if not any(p.get_text().strip() for p in d):
        raise UserError("ไฟล์นี้เป็นภาพสแกน ไม่มีตัวหนังสือให้ดึง ใช้ “OCR” ก่อนแล้วค่อยแปลง")


def t_to_text(files, o):
    d = open_pdf(files[0], o.get("password"))
    need_text(d)
    s = "\n\n".join(norm_text(p.get_text(sort=True)).rstrip() for p in d)
    return {"name": o["stem"] + ".txt"}, [("\ufeff" + s).encode("utf-8")]


def xml(s):
    return html.escape(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]", "", s), quote=True)


def run_xml(s, size, bold, italic, color):
    hp = max(2, round(size * 2))
    return ('<w:r><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Tahoma"/>'
            + ("<w:b/><w:bCs/>" if bold else "") + ("<w:i/><w:iCs/>" if italic else "")
            + (f'<w:color w:val="{color}"/>' if color != "000000" else "")
            + f'<w:sz w:val="{hp}"/><w:szCs w:val="{hp}"/></w:rPr><w:t xml:space="preserve">{xml(s)}</w:t></w:r>')


def t_to_docx(files, o):
    d = open_pdf(files[0], o.get("password"))
    need_text(d)
    body, media = [], []
    for p in d:
        for kind, _, c in blocks_of(p):
            if kind == "table":
                n = max(len(r) for r in c)
                g = "".join('<w:gridCol w:w="%d"/>' % (9000 // n) for _ in range(n))
                edge = "".join(f'<w:{e} w:val="single" w:sz="4" w:color="808080"/>' for e in ("top", "left", "bottom", "right", "insideH", "insideV"))
                rows = "".join("<w:tr>" + "".join(
                    f'<w:tc><w:tcPr><w:tcW w:w="{9000 // n}" w:type="dxa"/></w:tcPr>' + "".join(
                        f"<w:p>{run_xml(l, 10, False, False, '000000')}</w:p>" for l in (cell or "").split("\n")) + "</w:tc>"
                    for cell in r + [""] * (n - len(r))) + "</w:tr>" for r in c)
                body.append(f'<w:tbl><w:tblPr><w:tblW w:w="5000" w:type="pct"/><w:tblBorders>{edge}</w:tblBorders></w:tblPr><w:tblGrid>{g}</w:tblGrid>{rows}</w:tbl><w:p/>')
            elif kind == "image":
                data, ext, w, h = c
                if ext not in ("png", "jpeg", "jpg", "gif", "bmp"):
                    try:
                        data, ext = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(data)).tobytes("png"), "png"
                    except Exception:
                        continue
                i, k = len(media) + 1, min(1, 450 / w)
                cx, cy = int(w * k * 12700), int(h * k * 12700)
                media.append((f"image{i}.{ext}", data))
                body.append(
                    f'<w:p><w:r><w:drawing><wp:inline distT="0" distB="0" distL="0" distR="0"><wp:extent cx="{cx}" cy="{cy}"/><wp:docPr id="{i}" name="Image {i}"/>'
                    f'<a:graphic><a:graphicData uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic><pic:nvPicPr><pic:cNvPr id="{i}" name="Image {i}"/><pic:cNvPicPr/></pic:nvPicPr>'
                    f'<pic:blipFill><a:blip r:embed="rIm{i}"/><a:stretch><a:fillRect/></a:stretch></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="{cx}" cy="{cy}"/></a:xfrm><a:prstGeom prst="rect"><a:avLst/></a:prstGeom></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
            else:
                runs, last = [], ""
                right = max(l["bbox"][2] for l in c)
                mid = p.rect.width / 2
                centred = all(abs((l["bbox"][0] + l["bbox"][2]) / 2 - mid) < 6 and l["bbox"][0] > p.rect.width * .2 for l in c)
                for li, l in enumerate(c):
                    for si, s in enumerate(l["spans"]):
                        t = norm_text(s["text"])
                        if not t:
                            continue
                        if li and si == 0 and last and not last.isspace() and not (THAI.match(last) and THAI.match(t[0])):
                            t = " " + t
                        st = (round(s["size"] * 2) / 2, bool(s["flags"] & 16), bool(s["flags"] & 2), "%06x" % s["color"])
                        if runs and runs[-1][1] == st:
                            runs[-1][0] += t
                        else:
                            runs.append([t, st])
                        last = t[-1]
                body.append("<w:p>" + ('<w:pPr><w:jc w:val="center"/></w:pPr>' if centred else "")
                            + "".join(run_xml(t, *st) for t, st in runs) + "</w:p>")
        if p.number < d.page_count - 1:
            body.append('<w:p><w:r><w:br w:type="page"/></w:r></w:p>')
    W, H = d[0].rect.width * 20, d[0].rect.height * 20
    doc = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
           'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
           'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><w:body>'
           + "".join(body) + f'<w:sectPr><w:pgSz w:w="{W:.0f}" w:h="{H:.0f}"/><w:pgMar w:top="1080" w:right="1080" w:bottom="1080" w:left="1080" w:header="0" w:footer="0" w:gutter="0"/></w:sectPr></w:body></w:document>')
    R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    PK = "http://schemas.openxmlformats.org/package/2006"
    return {"name": o["stem"] + ".docx"}, [zip_of([
        ("[Content_Types].xml", f'<?xml version="1.0" encoding="UTF-8"?><Types xmlns="{PK}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>'
         + "".join(f'<Default Extension="{e}" ContentType="image/{"jpeg" if e in ("jpg", "jpeg") else e}"/>' for e in sorted({m[0].split(".")[-1] for m in media}))
         + '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'),
        ("_rels/.rels", f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PK}/relationships"><Relationship Id="rId1" Type="{R}/officeDocument" Target="word/document.xml"/></Relationships>'),
        ("word/_rels/document.xml.rels", f'<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="{PK}/relationships">'
         + "".join(f'<Relationship Id="rIm{i + 1}" Type="{R}/image" Target="media/{m[0]}"/>' for i, m in enumerate(media)) + "</Relationships>"),
        ("word/document.xml", doc)] + [("word/media/" + n, b) for n, b in media])]


def col(i):
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def t_to_xlsx(files, o):
    d = open_pdf(files[0], o.get("password"))
    need_text(d)
    sheets = []
    for p in d:
        tabs = [i[2] for i in blocks_of(p) if i[0] == "table"]
        for k, t in enumerate(tabs):
            sheets.append((f"p{p.number + 1}" + (f"_{k + 1}" if len(tabs) > 1 else ""), t))
    found = len(sheets)
    if not found:  # no ruled tables: rebuild rows from word positions
        for p in d:
            rows = {}
            for w in p.get_text("words"):
                rows.setdefault(round((w[1] + w[3]) / 2 / 5), []).append(w)
            grid = []
            for k in sorted(rows):
                cells, prev = [], None
                for w in sorted(rows[k]):
                    if prev is not None and w[0] - prev < (w[3] - w[1]) * .8:
                        cells[-1] += " " + w[4]
                    else:
                        cells.append(w[4])
                    prev = w[2]
                grid.append([norm_text(c) for c in cells])
            if grid:
                sheets.append((f"p{p.number + 1}", grid))

    def cell(r, c, v):
        ref = f"{col(c)}{r + 1}"
        n = v.replace(",", "")
        if re.fullmatch(r"-?(0|[1-9]\d{0,14})(\.\d+)?", n) and re.fullmatch(r"-?\d{1,3}(,\d{3})*(\.\d+)?|-?\d+(\.\d+)?", v):
            return f'<c r="{ref}"><v>{n}</v></c>'
        return f'<c r="{ref}" t="inlineStr"><is><t xml:space="preserve">{xml(v)}</t></is></c>' if v else ""
    M, PK = "http://schemas.openxmlformats.org/spreadsheetml/2006/main", "http://schemas.openxmlformats.org/package/2006"
    R = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    H = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    n = len(sheets)
    parts = [
        ("[Content_Types].xml", f'{H}<Types xmlns="{PK}/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
         + "".join(f'<Override PartName="/xl/worksheets/sheet{i + 1}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(n)) + "</Types>"),
        ("_rels/.rels", f'{H}<Relationships xmlns="{PK}/relationships"><Relationship Id="rId1" Type="{R}/officeDocument" Target="xl/workbook.xml"/></Relationships>'),
        ("xl/workbook.xml", f'{H}<workbook xmlns="{M}" xmlns:r="{R}"><sheets>' + "".join(f'<sheet name="{s[0]}" sheetId="{i + 1}" r:id="rId{i + 1}"/>' for i, s in enumerate(sheets)) + "</sheets></workbook>"),
        ("xl/_rels/workbook.xml.rels", f'{H}<Relationships xmlns="{PK}/relationships">' + "".join(f'<Relationship Id="rId{i + 1}" Type="{R}/worksheet" Target="worksheets/sheet{i + 1}.xml"/>' for i in range(n)) + "</Relationships>")]
    for i, (_, rows) in enumerate(sheets):
        parts.append((f"xl/worksheets/sheet{i + 1}.xml", f'{H}<worksheet xmlns="{M}"><sheetFormatPr defaultRowHeight="15"/><cols><col min="1" max="50" width="18" customWidth="1"/></cols><sheetData>'
                      + "".join(f'<row r="{r + 1}">' + "".join(cell(r, c, v) for c, v in enumerate(row)) + "</row>" for r, row in enumerate(rows)) + "</sheetData></worksheet>"))
    return {"name": o["stem"] + ".xlsx", "tables": found}, [zip_of(parts)]


# -- OCR (recognition itself runs in tesseract.js; this adds the invisible text)
OCR_DPI = 300


class Ocr:
    doc = None


def t_ocr_open(files, o):
    Ocr.doc = open_pdf(files[0], o.get("password"))
    return {"pages": Ocr.doc.page_count, "text": [bool(p.get_text().strip()) for p in Ocr.doc]}, []


def t_ocr_page(files, o):
    return {}, [Ocr.doc[o["page"]].get_pixmap(dpi=OCR_DPI).tobytes("png")]


def t_ocr_add(files, o):
    """o["words"]: [text, x0, baseline y, x1, row height] in pixels of the OCR image."""
    p, k = Ocr.doc[o["page"]], 72 / OCR_DPI
    f = pymupdf.Font(fontfile=f"{FONT_DIR}/Sarabun-Regular.ttf")
    for text, x0, y, x1, h in o["words"]:
        text = norm_text(text).strip()
        unit = f.text_length(text, 1)
        if not text or unit <= 0:
            continue
        size = max(2, min((x1 - x0) * k / unit, h * k * 1.3))
        p.insert_text((x0 * k, y * k), text, fontsize=size, fontname="pdocr",
                      fontfile=f"{FONT_DIR}/Sarabun-Regular.ttf", render_mode=3)
    return {}, []


def t_ocr_done(files, o):
    d, Ocr.doc = Ocr.doc, None
    if o.get("cancel"):
        return {}, []
    if o.get("out") == "txt":
        s = "\n\n".join(norm_text(p.get_text(sort=True)).rstrip() for p in d)
        return {"name": o["stem"] + ".txt"}, [("\ufeff" + s).encode()]
    return {"name": o["stem"] + "_ocr.pdf"}, [finish(d)]


# ------------------------------------------------------------------ entry point
S = Session()


def call(fn, args_json, buffers):
    """-> (json, [bytes]). Buffers follow the JSON arguments."""
    a = json.loads(args_json)
    try:
        if fn.startswith("t_"):
            r = globals()[fn](list(buffers), a)
        else:
            r = getattr(S, fn)(**a, **({"data": buffers[0]} if buffers else {}))
        r = r if isinstance(r, tuple) else (r, [])
        return json.dumps({"ok": r[0]}), r[1]
    except UserError as e:
        return json.dumps({"error": str(e)}), []
    except Exception as e:
        return json.dumps({"error": "ทำขั้นตอนนี้กับไฟล์นี้ไม่สำเร็จ", "detail": f"{type(e).__name__}: {e}"[:200]}), []
