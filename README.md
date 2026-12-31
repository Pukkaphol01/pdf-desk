# PDF Desk

แก้ไข รวม แยก และแปลง PDF ในเบราว์เซอร์ **ไฟล์ไม่ออกจากเครื่อง**

เปิดใช้: https://pukkaphol01.github.io/pdf-desk/

## ทำงานอย่างไร

ตัวประมวลผลเป็น Python (`engine.py`) ใช้ [PyMuPDF](https://pymupdf.readthedocs.io/) และรันในเบราว์เซอร์ผ่าน [Pyodide](https://pyodide.org/) จึงไม่มีเซิร์ฟเวอร์รับไฟล์ GitHub Pages ส่งแค่ไฟล์ของเว็บเท่านั้น

| ไฟล์ | หน้าที่ |
|---|---|
| `engine.py` | งาน PDF ทั้งหมด |
| `worker.js` | รัน Python ใน Web Worker |
| `app.js`, `index.html`, `style.css` | หน้าเว็บ |
| `vendor/` | Pyodide, PyMuPDF, Tesseract (เก็บไว้ใน repo ไม่ดึงจาก CDN ภายนอก) |
| `fonts/` | ฟอนต์ไทย และตารางแก้รหัสวรรณยุกต์ `tounicode.json` |

## ความเป็นส่วนตัว

- ไม่มี log ไม่มี analytics ไม่มีคุกกี้ และไม่เขียนลง storage ของเบราว์เซอร์ ปิดแท็บแล้วไฟล์หาย
- Content-Security-Policy ใน `index.html` อนุญาตให้หน้าเว็บติดต่อได้เฉพาะโดเมนของตัวเอง
- GitHub เป็นผู้ให้บริการพื้นที่เว็บ จึงเห็น IP ของคนที่เปิดหน้าเว็บตามปกติ แต่ไม่เห็นไฟล์ที่เปิด

## ข้อจำกัด

- แก้ข้อความทีละบรรทัด ถ้าฟอนต์เดิมในไฟล์มีตัวอักษรไม่ครบจะใช้ฟอนต์ใกล้เคียง
- PDF เป็น Word เน้นให้แก้เนื้อหาต่อได้ การจัดวางไม่เหมือนต้นฉบับทุกจุด
- OCR อ่านผิดได้ ควรตรวจตัวเลขและชื่อ
- ยังไม่มี Word/Excel/PowerPoint เป็น PDF และ PDF เป็น PowerPoint
- "ปิดทับถาวร" ลบข้อความและพิกเซลของภาพใต้กรอบ ส่วนลายเส้นกราฟิกที่ล้ำออกนอกกรอบยังอยู่ใต้แถบสี
- ครอปเป็นการซ่อนส่วนนอกกรอบ ไม่ใช่การลบ ถ้าเป็นข้อมูลลับให้ใช้ "ปิดทับถาวร"

## รันในเครื่อง

```
python -m http.server 8000
```

ทดสอบ: `pip install pymupdf==1.28.2 pytest openpyxl pypdf playwright` แล้วรัน `pytest tests` และ `python tests/test_web.py`

## License

AGPL-3.0 ตาม PyMuPDF ส่วน Pyodide ใช้ MPL-2.0, Tesseract ใช้ Apache-2.0 และฟอนต์ใช้ OFL-1.1
