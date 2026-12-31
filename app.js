'use strict';
const $ = (s, r = document) => r.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null) continue;
    if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (k === 'style') Object.assign(n.style, v);
    else if (k in n && k !== 'list') n[k] = v;
    else n.setAttribute(k, v);
  }
  n.append(...kids.filter((k) => k != null));
  return n;
};
const svg = (d) => { const t = document.createElement('template'); t.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`; return t.content.firstChild; };
const BASE = new URL('./', location.href).href;

// ---------------------------------------------------------------- engine
const jobs = new Map();
let seq = 0;
const worker = new Worker(URL.createObjectURL(new Blob([`importScripts(${JSON.stringify(BASE + 'worker.js')})`], { type: 'text/javascript' })));
const ready = new Promise((ok, no) => {
  worker.onmessage = ({ data }) => {
    if (data.ready) return ok();
    if (data.failed) return no(new Error(data.failed));
    const j = jobs.get(data.id);
    jobs.delete(data.id);
    if (data.json.error) { const e = new Error(data.json.error); e.detail = data.json.detail; j.no(e); } else j.ok([data.json.ok, data.out]);
  };
  worker.onerror = (e) => no(new Error(e.message || 'worker'));
});
worker.postMessage({ boot: BASE });
ready.then(() => { $('#engine').textContent = 'พร้อมใช้งาน'; document.body.classList.add('ready'); },
  () => { $('#engine').textContent = 'เบราว์เซอร์นี้เปิดเครื่องมือไม่ได้ ลองอัปเดต Chrome, Edge, Firefox หรือ Safari แล้วโหลดใหม่'; $('#engine').className = 'engine bad'; });
const call = (fn, args = {}, buffers = []) => ready.then(() => new Promise((ok, no) => {
  const id = ++seq;
  jobs.set(id, { ok, no });
  worker.postMessage({ id, fn, args, buffers });
}));

// ---------------------------------------------------------------- small UI
let toastT;
function toast(m, ms = 3500) { const t = $('#toast'); t.textContent = m; t.classList.add('on'); clearTimeout(toastT); toastT = setTimeout(() => t.classList.remove('on'), ms); }
let busyT;
function busy(m) { clearTimeout(busyT); if (!m) { $('#busy').hidden = true; return; } $('#busy span').textContent = m; busyT = setTimeout(() => { $('#busy').hidden = false; }, 180); }
const passMsg = (e) => e.message === 'NEED_PASSWORD' ? 'ไฟล์นี้มีรหัสผ่าน' : e.message === 'WRONG_PASSWORD' ? 'รหัสผ่านไม่ถูกต้อง' : e.message;
function save(buf, name) {
  const type = { pdf: 'application/pdf', zip: 'application/zip', txt: 'text/plain', png: 'image/png', jpg: 'image/jpeg' }[name.split('.').pop()] || 'application/octet-stream';
  const url = URL.createObjectURL(new Blob([buf], { type }));
  el('a', { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}
const size = (n) => n > 1048576 ? (n / 1048576).toFixed(1) + ' MB' : Math.max(1, Math.round(n / 1024)) + ' KB';
const stem = (n) => n.replace(/\.[^.]+$/, '') || 'document';
function pick(accept, multiple = false) {
  return new Promise((ok) => { const p = $('#pick'); p.value = ''; p.accept = accept; p.multiple = multiple; p.onchange = () => ok([...p.files]); p.oncancel = () => ok([]); p.click(); });
}
function dialog(title, desc, body, actions) {
  const d = $('#dlg');
  d.replaceChildren(el('h2', { textContent: title }), desc ? el('p', { textContent: desc }) : null || '', body || '', el('div', { className: 'foot' }, ...actions));
  if (!d.open) d.showModal();
  return d;
}
const closeDlg = () => $('#dlg').close();
$('#dlg').addEventListener('close', () => $('#dlg').replaceChildren());
function ask(title, desc, { value = '', type = 'text', ok = 'ตกลง', multiline = false, error = '' } = {}) {
  return new Promise((res) => {
    let out = null;
    const i = el(multiline ? 'textarea' : 'input', { value, rows: 4, ...(multiline ? {} : { type, autocomplete: 'off' }), 'aria-label': title });
    const go = () => { out = i.value; closeDlg(); };
    i.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !multiline) { e.preventDefault(); go(); } });
    const d = dialog(title, desc, el('div', { className: 'form' }, i, el('p', { className: 'err', textContent: error })),
      [el('button', { textContent: 'ยกเลิก', onclick: closeDlg }), el('button', { className: 'primary', textContent: ok, onclick: go })]);
    d.addEventListener('close', () => res(out), { once: true });
    i.focus(); i.select?.();
  });
}
function confirmBox(title, desc, ok) {
  return new Promise((res) => {
    let out = false;
    const d = dialog(title, desc, null, [el('button', { textContent: 'ยกเลิก', onclick: closeDlg }), el('button', { className: 'primary', textContent: ok, onclick: () => { out = true; closeDlg(); } })]);
    d.addEventListener('close', () => res(out), { once: true });
  });
}

// ---------------------------------------------------------------- editor state
const ed = { pages: [], views: [], zoom: 1, tool: 'select', cur: 0, dirty: false, pend: null, chain: Promise.resolve() };
const style = { font: 'sarabun', size: 16, color: '#000000', bold: false, italic: false };
const pen = { color: '#d02020', width: 2, opacity: 1, hl: '#ffe14d', kind: 'rect', fill: false, fillColor: '#fff3b0', cover: '#ffffff', every: false };
let lastSign = null;

const TOOLS = [
  ['select', 'เลือก/แก้', '<path d="m5 3 14 8-6 2-2 6z"/>', 'แตะข้อความ รูป หรือช่องฟอร์มเพื่อแก้ ย้าย หรือลบ'],
  ['text', 'พิมพ์ข้อความ', '<path d="M5 6V4h14v2M12 4v16M9 20h6"/>', 'แตะตรงที่จะพิมพ์บนหน้า'],
  ['draw', 'เขียน/วาด', '<path d="m4 20 1-5L16 4l4 4L9 19z"/>', 'ลากนิ้วหรือเมาส์เพื่อเขียน'],
  ['image', 'ใส่รูป', '<path d="M3 5h18v14H3z"/><path d="m3 16 5-5 4 4 3-3 6 6"/>'],
  ['sign', 'เซ็นชื่อ', '<path d="M3 17c4-1 6-12 9-12 2 0-3 11 0 11 2 0 2-4 4-4s1 3 5 3M3 21h18"/>'],
  ['highlight', 'ไฮไลต์', '<path d="m9 14 8-10 4 3-8 10H9zM4 20h9"/>', 'ลากทับข้อความ'],
  ['shape', 'รูปทรง', '<path d="M3 4h11v9H3z"/><circle cx="15" cy="15" r="6"/>', 'ลากเพื่อวาง'],
  ['erase', 'ยางลบ', '<path d="m8 20-5-5L14 4l7 7-9 9zM8 20h13"/>', 'ลากคลุมส่วนที่จะลบ ข้อความและภาพข้างใต้ถูกลบจริง'],
  ['redact', 'ปิดทับถาวร', '<path d="M3 8h18v8H3z" fill="currentColor"/>', 'ลากคลุมข้อมูลลับ ข้อมูลใต้แถบดำถูกลบออกจากไฟล์จริง'],
  ['link', 'ลิงก์', '<path d="M10 14a4 4 0 0 0 6 0l3-3a4 4 0 0 0-6-6l-1 1M14 10a4 4 0 0 0-6 0l-3 3a4 4 0 0 0 6 6l1-1"/>', 'ลากกรอบบริเวณที่จะให้กดได้'],
  ['note', 'โน้ต', '<path d="M4 4h16v12H10l-6 5z"/>', 'คลิกตำแหน่งที่จะแปะโน้ต'],
  ['copy', 'คัดลอก', '<path d="M8 8h12v12H8z"/><path d="M4 16V4h12"/>', 'ลากคลุมข้อความที่จะคัดลอก'],
  ['crop', 'ครอป', '<path d="M7 2v15h15M2 7h15v15"/>', 'ลากกรอบส่วนที่จะเก็บไว้'],
];
$('#bar').append(...TOOLS.map(([id, label, d]) => el('button', { id: 't-' + id, 'aria-pressed': 'false', onclick: () => setTool(id) }, svg(d), label)));

const field = (label, node) => el('label', {}, label, node);
const color = (o, k, after) => el('input', { type: 'color', value: o[k], oninput: (e) => { o[k] = e.target.value; after?.(); } });
const range = (o, k, min, max, step) => el('input', { type: 'range', min, max, step, value: o[k], oninput: (e) => { o[k] = +e.target.value; } });
const toggle = (label, cls, o, k, after, title) => el('button', { className: cls + ' icon', textContent: label, title, 'aria-pressed': String(o[k]), onclick: (e) => { o[k] = !o[k]; e.currentTarget.setAttribute('aria-pressed', o[k]); after?.(); } });
function textOpts(st, after, orig) {
  const sel = el('select', { onchange: (e) => { st.font = e.target.value; after?.(); } },
    ...(orig ? [new Option('ฟอนต์เดิม', 'orig')] : []), new Option('Sarabun', 'sarabun'), new Option('IBM Plex Thai', 'plex'), new Option('Helvetica', 'helv'), new Option('Times', 'times'), new Option('Courier', 'cour'));
  sel.value = st.font;
  return [field('ฟอนต์', sel), field('ขนาด', el('input', { type: 'number', min: 4, max: 300, step: .5, value: st.size, oninput: (e) => { if (+e.target.value >= 2) { st.size = +e.target.value; after?.(); } } })),
    field('สี', color(st, 'color', after)), el('div', { className: 'seg' }, toggle('B', 'b', st, 'bold', after, 'ตัวหนา'), toggle('I', 'i', st, 'italic', after, 'ตัวเอียง'))];
}
function showOpts() {
  const t = ed.tool, o = [], tip = TOOLS.find((x) => x[0] === t)[3];
  if (ed.pend?.style) o.push(...textOpts(ed.pend.style, ed.pend.restyle, ed.pend.orig));
  else if (t === 'text') o.push(...textOpts(style));
  else if (t === 'highlight') o.push(field('สี', color(pen, 'hl')));
  else if (t === 'draw' || t === 'shape') {
    if (t === 'shape') {
      const kinds = [['rect', 'สี่เหลี่ยม'], ['ellipse', 'วงรี'], ['line', 'เส้น'], ['arrow', 'ลูกศร']];
      o.push(el('div', { className: 'seg' }, ...kinds.map(([k, l]) => el('button', { textContent: l, 'aria-pressed': String(pen.kind === k), onclick: () => { pen.kind = k; showOpts(); } }))));
    }
    o.push(field('สีเส้น', color(pen, 'color')), field('หนา', range(pen, 'width', .5, 16, .5)), field('ทึบ', range(pen, 'opacity', .1, 1, .05)));
    if (t === 'shape' && (pen.kind === 'rect' || pen.kind === 'ellipse')) o.push(field('', el('input', { type: 'checkbox', checked: pen.fill, onchange: (e) => { pen.fill = e.target.checked; } })), field('เติมสี', color(pen, 'fillColor')));
  } else if (t === 'erase') o.push(field('ทับด้วยสี', color(pen, 'cover')));
  else if (t === 'crop') o.push(field('ใช้กับทุกหน้า', el('input', { type: 'checkbox', checked: pen.every, onchange: (e) => { pen.every = e.target.checked; } })));
  if (tip && !ed.pend) o.push(el('span', { className: 'hint', textContent: tip }));
  $('#opts').replaceChildren(...o);
}
async function setTool(t) {
  await commit();
  ed.tool = t;
  for (const b of $('#bar').children) b.setAttribute('aria-pressed', b.id === 't-' + t);
  $('#pages').className = 't-' + t;
  showOpts();
  if (t === 'image') { const [f] = await pick('image/png,image/jpeg,image/gif,image/bmp,image/tiff'); if (f) placeImage(await f.arrayBuffer()); setSelect(); }
  if (t === 'sign') { const b = await signDialog(); if (b) placeImage(b, 170); setSelect(); }
}
function setSelect() { ed.tool = 'select'; for (const b of $('#bar').children) b.setAttribute('aria-pressed', b.id === 't-select'); $('#pages').className = 't-select'; showOpts(); }

// Every change goes through here, one at a time and in order.
function op(fn, args, buffers, msg) {
  const p = ed.chain.then(async () => {
    busy(msg || 'กำลังทำ');
    try {
      const [st] = await call(fn, args, buffers);
      ed.dirty = true;
      applyState(st);
      return st;
    } catch (e) { toast(e.message); return null; } finally { busy(); }
  });
  ed.chain = p.catch(() => {});
  return p;
}
function applyState(st) {
  ed.pages = st.pages;
  $('#undo').disabled = !st.undo; $('#redo').disabled = !st.redo;
  if (st.dirty === 'all') layout(); else st.dirty.forEach((i) => { ed.views[i].fresh = false; ed.views[i].thumb = false; });
  paint();
}

// ---------------------------------------------------------------- pages
const seen = new IntersectionObserver((es) => { es.forEach((e) => { e.target.view.near = e.isIntersecting; }); paint(); }, { root: $('#stage'), rootMargin: '600px' });
const seenT = new IntersectionObserver((es) => { es.forEach((e) => { e.target.view.nearT = e.isIntersecting; }); paint(); }, { root: $('#thumbs'), rootMargin: '300px' });
function layout() {
  const top = $('#stage').scrollTop, ttop = $('#thumbs').scrollTop;
  seen.disconnect(); seenT.disconnect();
  ed.views = ed.pages.map((_, i) => {
    const v = { i, near: false, nearT: false, fresh: false, thumb: false };
    v.canvas = el('canvas'); v.layer = el('div', { className: 'layer' });
    v.node = el('div', { className: 'page' }, v.canvas, v.layer);
    v.node.view = v;
    v.layer.addEventListener('pointerdown', (e) => pageDown(e, v));
    v.tcanvas = el('canvas', { width: 10, height: 14 });
    const b = (t, d, f) => el('button', { title: t, 'aria-label': `${t} หน้า ${i + 1}`, onclick: (e) => { e.stopPropagation(); commit().then(f); } }, svg(d));
    v.tnode = el('div', { className: 'th', draggable: true, onclick: () => goTo(i) }, v.tcanvas, el('div', { textContent: `หน้า ${i + 1}` }), el('div', { className: 'row' },
      b('หมุนขวา', '<path d="M20 4v6h-6"/><path d="M20 10a8 8 0 1 0 0 5"/>', () => op('rotate', { pages: [i], deg: 90 })),
      b('ทำสำเนา', '<path d="M8 8h12v12H8z"/><path d="M4 16V4h12"/>', () => op('duplicate', { page: i })),
      b('แทรก', '<path d="M12 5v14M5 12h14"/>', () => insertAfter(i)),
      b('ลบ', '<path d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13"/>', () => op('delete_pages', { pages: [i] }))));
    v.tnode.view = v;
    dragThumb(v);
    return v;
  });
  $('#pages').replaceChildren(...ed.views.map((v) => v.node));
  $('#thumbs').replaceChildren(...ed.views.map((v) => v.tnode));
  sizePages();
  $('#stage').scrollTop = top; $('#thumbs').scrollTop = ttop;
  ed.views.forEach((v) => { seen.observe(v.node); seenT.observe(v.tnode); });
  mark();
}
function sizePages() {
  ed.views.forEach((v, i) => { v.node.style.width = ed.pages[i][0] * ed.zoom + 'px'; v.node.style.height = ed.pages[i][1] * ed.zoom + 'px'; });
  $('#zfit').textContent = Math.round(ed.zoom * 75) + '%';
}
function put(canvas, info, buf) { canvas.width = info.w; canvas.height = info.h; canvas.getContext('2d').putImageData(new ImageData(new Uint8ClampedArray(buf), info.w, info.h), 0, 0); }
let painting = false;
async function paint() {
  if (painting) return;
  painting = true;
  try {
    for (;;) {
      const v = ed.views.find((x) => x.near && !x.fresh), t = !v && ed.views.find((x) => x.nearT && !x.thumb);
      if (v) {
        v.fresh = true;
        const [w, h] = ed.pages[v.i], scale = Math.min(ed.zoom * Math.min(devicePixelRatio || 1, 2), Math.sqrt(16e6 / (w * h)));
        const [info, [buf]] = await call('render', { page: v.i, scale });
        const [objs] = await call('objects', { page: v.i });
        if (ed.views[v.i] === v) { put(v.canvas, info, buf); drawObjects(v, objs); }
      } else if (t) {
        t.thumb = true;
        const [w, h] = ed.pages[t.i], [info, [buf]] = await call('render', { page: t.i, scale: 260 / Math.max(w, h) });
        put(t.tcanvas, info, buf);
      } else {
        for (const x of ed.views) if (!x.near && x.fresh) { x.canvas.width = x.canvas.height = 0; x.fresh = false; }
        break;
      }
    }
  } catch (e) { toast(e.message); } finally { painting = false; }
}
function drawObjects(v, o) {
  const z = ed.zoom, at = ([x0, y0, x1, y1]) => ({ left: x0 * z + 'px', top: y0 * z + 'px', width: (x1 - x0) * z + 'px', height: (y1 - y0) * z + 'px' });
  const hit = (cls, b, title, f) => el('button', { className: 'hit ' + cls, style: at(b), title, 'aria-label': title, onclick: (e) => { e.stopPropagation(); if (ed.tool === 'select') commit().then(() => f()); } });
  v.layer.querySelectorAll('.hit').forEach((n) => n.remove());
  v.layer.prepend(
    ...o.images.filter((i) => !i.full).map((i) => hit('image', i.bbox, 'รูป คลิกเพื่อย้ายหรือลบ', () => editImage(v, i))),
    ...o.lines.filter((l) => !l.hidden).map((l) => hit('text', l.bbox, 'แก้: ' + l.text.slice(0, 60), () => editLine(v, l))),
    ...o.fields.map((f) => hit('field', f.bbox, 'ช่องกรอก', () => editField(v, f))));
}
function goTo(i) { ed.views[i].node.scrollIntoView({ block: 'start' }); ed.cur = i; mark(); }
function mark() { ed.views.forEach((v, i) => v.tnode.classList.toggle('cur', i === ed.cur)); }
$('#stage').addEventListener('scroll', () => {
  const m = $('#stage').getBoundingClientRect(), y = m.top + m.height / 3;
  const i = ed.views.findIndex((v) => v.node.getBoundingClientRect().bottom > y);
  if (i >= 0 && i !== ed.cur) { ed.cur = i; mark(); }
}, { passive: true });
function setZoom(z) { commit().then(() => { const s = $('#stage'), k = s.scrollTop / ed.zoom; ed.zoom = Math.max(.2, Math.min(5, z)); sizePages(); ed.views.forEach((v) => { v.fresh = false; }); s.scrollTop = k * ed.zoom; paint(); }); }
const fit = () => setZoom(Math.min(1.6, ($('#stage').clientWidth - (innerWidth < 700 ? 24 : 48)) / Math.max(...ed.pages.map((p) => p[0]))));
$('#zin').onclick = () => setZoom(ed.zoom * 1.2); $('#zout').onclick = () => setZoom(ed.zoom / 1.2); $('#zfit').onclick = fit;

let dragged = null;
function dragThumb(v) {
  const n = v.tnode, clear = () => $('#thumbs').querySelectorAll('.before,.after').forEach((x) => x.classList.remove('before', 'after'));
  const half = (e) => { const r = n.getBoundingClientRect(); return innerWidth < 700 ? e.clientX > r.left + r.width / 2 : e.clientY > r.top + r.height / 2; };
  n.addEventListener('dragstart', (e) => { dragged = v.i; n.classList.add('drag'); e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', ''); });
  n.addEventListener('dragend', () => { dragged = null; n.classList.remove('drag'); clear(); });
  n.addEventListener('dragover', (e) => { if (dragged == null) return; e.preventDefault(); clear(); n.classList.add(half(e) ? 'after' : 'before'); });
  n.addEventListener('drop', (e) => {
    if (dragged == null) return;
    e.preventDefault(); e.stopPropagation(); clear();
    const from = dragged; let to = v.i + (half(e) ? 1 : 0);
    const order = ed.pages.map((_, i) => i); order.splice(from, 1); if (to > from) to--; order.splice(to, 0, from);
    if (to !== from) commit().then(() => op('reorder', { order }));
  });
}
async function insertAfter(i) {
  const b = (t, f) => el('button', { textContent: t, onclick: () => { closeDlg(); f(); } });
  dialog(`แทรกหลังหน้า ${i + 1}`, '', null, [el('button', { textContent: 'ยกเลิก', onclick: closeDlg }), b('หน้าว่าง', () => op('insert_blank', { after: i })), b('PDF หรือรูป', async () => {
    const [f] = await pick('application/pdf,image/*'); if (!f) return;
    const kind = /pdf$/i.test(f.type || f.name) ? 'pdf' : 'image', data = await f.arrayBuffer();
    const password = kind === 'pdf' ? await unlock(data) : ''; if (password === null) return;
    op('insert_file', { after: i, kind, password }, [data]);
  })]);
}

// ---------------------------------------------------------------- pending text / image
function commit() { const p = ed.pend; if (!p) return Promise.resolve(); ed.pend = null; p.node.remove(); showOpts(); return Promise.resolve(p.done()); }
function cancel() { const p = ed.pend; if (!p) return; ed.pend = null; p.node.remove(); showOpts(); }
function dragBy(handle, node, moved) {
  handle.addEventListener('pointerdown', (e) => {
    if (e.target.closest('.grip,textarea') || (e.target.closest('button') && !e.target.closest('.mv'))) return;
    e.preventDefault(); e.stopPropagation(); handle.setPointerCapture(e.pointerId);
    const x = e.clientX - node.offsetLeft, y = e.clientY - node.offsetTop;
    const mv = (m) => { node.style.left = m.clientX - x + 'px'; node.style.top = m.clientY - y + 'px'; moved?.(); };
    const up = () => { handle.removeEventListener('pointermove', mv); handle.removeEventListener('pointerup', up); };
    handle.addEventListener('pointermove', mv); handle.addEventListener('pointerup', up);
  });
}
function mini(v, node, extra = []) {
  const m = el('div', { className: 'mini' }, el('button', { className: 'primary', textContent: 'เสร็จ', onclick: () => commit() }), ...extra, el('button', { textContent: 'ยกเลิก', onclick: cancel }));
  node.append(m); node.classList.toggle('low', node.offsetTop < 46);
  const over = node.offsetLeft + m.offsetWidth + 4 - v.layer.clientWidth;
  if (over > 0) m.style.left = -Math.min(over, node.offsetLeft) + 'px';
}
const measure = document.createElement('canvas').getContext('2d');
const FAM = { sarabun: 'pd-sarabun', plex: 'pd-plex', helv: 'Helvetica,Arial,pd-sarabun', times: '"Times New Roman",Times,pd-sarabun', cour: '"Courier New",Courier,pd-sarabun' };
const LEAD = 1.35;
function textBox(v, { x, y, text = '', st, orig = null, replace = null }) {
  const z = ed.zoom, ta = el('textarea', { value: text, spellcheck: false, 'aria-label': 'ข้อความ' }), node = el('div', { className: 'pend' }, ta);
  let up = 0;
  const box = { x, y };
  const restyle = () => {
    const fam = st.font === 'orig' ? (/[\u0e00-\u0e7f]/.test(ta.value) ? FAM.sarabun : st.mono ? FAM.cour : st.serif ? FAM.times : FAM.helv) : FAM[st.font];
    const px = st.size * z, font = `${st.italic ? 'italic ' : ''}${st.bold ? 700 : 400} ${px}px ${fam}`;
    Object.assign(ta.style, { font, lineHeight: LEAD, color: st.color });
    measure.font = font;
    const m = measure.measureText('ก');
    const asc = m.fontBoundingBoxAscent, desc = m.fontBoundingBoxDescent, nu = (px * LEAD - asc - desc) / 2 + asc;
    node.style.left = box.x * z + 'px'; node.style.top = box.y * z - nu + 'px'; up = nu;
    const lines = ta.value.split('\n');
    ta.style.width = Math.max(px * 1.5, ...lines.map((l) => measure.measureText(l).width)) + px * .6 + 'px';
    ta.style.height = lines.length * px * LEAD + 'px';
  };
  const moved = () => { box.x = node.offsetLeft / z; box.y = (node.offsetTop + up) / z; };
  ta.addEventListener('input', restyle);
  ta.addEventListener('keydown', (e) => { if (e.key === 'Escape') cancel(); if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) commit(); e.stopPropagation(); });
  ta.addEventListener('pointerdown', (e) => e.stopPropagation());
  v.layer.append(node);
  const first = JSON.stringify(st);
  ed.pend = {
    node, style: st, orig, restyle,
    done: () => {
      const a = { page: v.i, x: box.x, y: box.y, text: ta.value, style: { ...st, leading: LEAD } };
      if (!replace) return ta.value.trim() ? op('add_text', a, [], 'กำลังวางข้อความ') : null;
      if (ta.value === text && JSON.stringify(st) === first && Math.abs(box.x - x) < .1 && Math.abs(box.y - y) < .1) return null;
      return op('replace_text', { ...a, bbox: replace }, [], 'กำลังแก้ข้อความ').then((r) => { if (r && !r.kept) toast('ฟอนต์เดิมในไฟล์ไม่มีตัวอักษรครบ เลยใช้ฟอนต์ใกล้เคียงแทน'); });
    },
  };
  restyle();
  const mv = el('button', { className: 'mv', textContent: 'ลากย้าย' });
  mini(v, node, [mv, ...(replace ? [el('button', { textContent: 'ลบ', onclick: () => { ta.value = ''; commit(); } })] : [])]);
  dragBy(mv, node, moved);
  document.fonts.load(`20px ${FAM.sarabun}`, 'ก').then(restyle);
  showOpts(); ta.focus(); if (!replace) return; ta.setSelectionRange(text.length, text.length);
}
const editLine = (v, l) => textBox(v, { x: l.x, y: l.y, text: l.text, orig: l.fontname, replace: l.bbox,
  st: { font: 'orig', fontname: l.fontname, size: l.size, color: l.color, bold: l.bold, italic: l.italic, serif: l.serif, mono: l.mono } });

function imageBox(v, data, r, { done, del }) {
  const z = ed.zoom, url = URL.createObjectURL(new Blob([data])), node = el('div', { className: 'pend img', style: { left: r[0] * z + 'px', top: r[1] * z + 'px', width: (r[2] - r[0]) * z + 'px', height: (r[3] - r[1]) * z + 'px' } }, el('img', { src: url, alt: '' }));
  const grip = el('div', { className: 'grip' }); node.append(grip);
  const ratio = (r[3] - r[1]) / (r[2] - r[0]);
  grip.addEventListener('pointerdown', (e) => {
    e.preventDefault(); e.stopPropagation(); grip.setPointerCapture(e.pointerId);
    const x0 = e.clientX, w0 = node.offsetWidth;
    const mv = (m) => { const w = Math.max(12, w0 + m.clientX - x0); node.style.width = w + 'px'; node.style.height = (m.shiftKey ? Math.max(8, m.clientY - node.getBoundingClientRect().top) : w * ratio) + 'px'; };
    const up = () => { grip.removeEventListener('pointermove', mv); grip.removeEventListener('pointerup', up); };
    grip.addEventListener('pointermove', mv); grip.addEventListener('pointerup', up);
  });
  v.layer.append(node); dragBy(node, node);
  ed.pend = { node, done: () => { URL.revokeObjectURL(url); const b = [parseFloat(node.style.left), parseFloat(node.style.top), parseFloat(node.style.width), parseFloat(node.style.height)].map((n) => n / z); return done([b[0], b[1], b[0] + b[2], b[1] + b[3]]); } };
  mini(v, node, del ? [el('button', { textContent: 'ลบ', onclick: () => { cancel(); del(); } })] : []);
  showOpts();
}
async function placeImage(data, want) {
  let bmp;
  try { bmp = await createImageBitmap(new Blob([data])); } catch { return toast('เปิดรูปนี้ไม่ได้ ลองใช้ JPG หรือ PNG'); }
  const v = ed.views[ed.cur], [pw, ph] = ed.pages[ed.cur];
  const w = Math.min(want || 260, pw * .7, ph * .6 * bmp.width / bmp.height), h = w * bmp.height / bmp.width;
  const s = $('#stage').getBoundingClientRect(), n = v.node.getBoundingClientRect();
  const y = Math.max(20, Math.min(ph - h - 10, ((Math.max(s.top, n.top) + Math.min(s.bottom, n.bottom)) / 2 - n.top) / ed.zoom - h / 2));
  imageBox(v, data, [(pw - w) / 2, y, (pw + w) / 2, y + h], { done: (rect) => op('add_image', { page: v.i, rect }, [data], 'กำลังวางรูป') });
}
async function editImage(v, i) {
  const del = () => op('delete_image', { page: v.i, bbox: i.bbox });
  if (!i.movable) { if (await confirmBox('ลบรูปนี้?', 'รูปนี้ถูกหมุนหรือกลับด้านในไฟล์ จึงย้ายไม่ได้ แต่ลบได้', 'ลบรูป')) del(); return; }
  try {
    const [, [png]] = await call('get_image', { page: v.i, xref: i.xref });
    imageBox(v, png, i.bbox, { del, done: (rect) => rect.some((n, k) => Math.abs(n - i.bbox[k]) > .6) ? op('move_image', { page: v.i, bbox: i.bbox, rect }, [png], 'กำลังย้ายรูป') : null });
  } catch (e) { toast(e.message); }
}
async function editField(v, f) {
  if (f.kind === 'CheckBox' || f.kind === 'RadioButton') return op('set_field', { page: v.i, xref: f.xref, value: !f.on });
  if (f.options.length) {
    const s = el('select', {}, ...f.options.map((o) => new Option(o, o))); s.value = f.value;
    return dialog('เลือกค่า', '', el('div', { className: 'form' }, s), [el('button', { textContent: 'ยกเลิก', onclick: closeDlg }), el('button', { className: 'primary', textContent: 'ตกลง', onclick: () => { const value = s.value; closeDlg(); op('set_field', { page: v.i, xref: f.xref, value }); } })]);
  }
  const value = await ask('กรอกข้อมูล', '', { value: f.value, multiline: f.multiline });
  if (value !== null) op('set_field', { page: v.i, xref: f.xref, value });
}

// ---------------------------------------------------------------- drawing on the page

function pageDown(e, v) {
  if (e.button || e.target.closest('.pend')) return;
  ed.cur = v.i; mark();
  if (ed.pend) { commit(); if (ed.tool === 'text' || ed.tool === 'select') return; }
  const t = ed.tool; if (t === 'select') return;
  e.preventDefault();
  const z = ed.zoom, r = v.layer.getBoundingClientRect(), [W, H] = ed.pages[v.i];
  const at = (m) => [Math.max(0, Math.min(W, (m.clientX - r.left) / z)), Math.max(0, Math.min(H, (m.clientY - r.top) / z))];
  const a = at(e); let b = a;
  if (t === 'text') return void setTimeout(() => textBox(v, { x: a[0], y: a[1] + style.size * .35, st: style }));
  if (t === 'note') return void ask('โน้ต', 'โน้ตจะเป็นไอคอนบนหน้า คลิกอ่านได้ในโปรแกรม PDF', { multiline: true, ok: 'แปะโน้ต' }).then((x) => x?.trim() && op('note', { page: v.i, x: a[0], y: a[1], text: x }));
  v.layer.setPointerCapture(e.pointerId);
  const NS = 'http://www.w3.org/2000/svg';
  let live, pts;
  if (t === 'draw' || t === 'shape') {
    live = document.createElementNS(NS, 'svg'); live.setAttribute('class', 'live'); live.setAttribute('viewBox', `0 0 ${W} ${H}`);
    const tag = t === 'draw' ? 'polyline' : { rect: 'rect', ellipse: 'ellipse' }[pen.kind] || 'line';
    const s = document.createElementNS(NS, tag); live.append(s);
    for (const [k, x] of Object.entries({ fill: t === 'shape' && pen.fill && tag !== 'line' ? pen.fillColor : 'none', stroke: pen.color, 'stroke-width': pen.width, opacity: pen.opacity, 'stroke-linecap': 'round', 'stroke-linejoin': 'round' })) s.setAttribute(k, x);
    pts = [a];
  } else live = el('div', { className: 'box ' + t });
  v.layer.append(live);
  const box = () => [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
  const mv = (m) => {
    b = at(m); const q = box();
    if (t === 'draw') { for (const c of m.getCoalescedEvents?.() || [m]) pts.push(at(c)); live.firstChild.setAttribute('points', pts.join(' ')); } else if (t === 'shape') {
      const s = live.firstChild, set = (o) => Object.entries(o).forEach(([k, x]) => s.setAttribute(k, x));
      if (s.tagName === 'rect') set({ x: q[0], y: q[1], width: q[2] - q[0], height: q[3] - q[1] });
      else if (s.tagName === 'ellipse') set({ cx: (q[0] + q[2]) / 2, cy: (q[1] + q[3]) / 2, rx: (q[2] - q[0]) / 2, ry: (q[3] - q[1]) / 2 });
      else set({ x1: a[0], y1: a[1], x2: b[0], y2: b[1] });
    } else Object.assign(live.style, { left: q[0] * z + 'px', top: q[1] * z + 'px', width: (q[2] - q[0]) * z + 'px', height: (q[3] - q[1]) * z + 'px' });
  };
  const end = async (m) => {
    v.layer.removeEventListener('pointermove', mv); v.layer.removeEventListener('pointerup', end); v.layer.removeEventListener('pointercancel', end);
    const rect = box(), page = v.i, small = rect[2] - rect[0] < 3 && rect[3] - rect[1] < 3;
    if (m.type === 'pointercancel') return live.remove();
    if (t === 'draw') await op('draw', { page, strokes: [pts], color: pen.color, width: pen.width, opacity: pen.opacity });
    else if (small) { /* a click, not a drag */ } else if (t === 'shape') await op('shape', { page, kind: pen.kind, a, b, color: pen.color, fill: pen.fill ? pen.fillColor : null, width: pen.width, opacity: pen.opacity });
    else if (t === 'highlight') await op('highlight', { page, a: rect.slice(0, 2), b: rect.slice(2), color: pen.hl });
    else if (t === 'erase') await op('erase', { page, rect, fill: pen.cover });
    else if (t === 'redact') await op('erase', { page, rect, fill: '#000000' });
    else if (t === 'crop') await op('crop', { page, rect, every: pen.every });
    else if (t === 'link') { const uri = await ask('ใส่ลิงก์', 'เว็บไซต์หรืออีเมล', { ok: 'เพิ่มลิงก์' }); if (uri?.trim()) { await op('link', { page, rect, uri }); toast('เพิ่มลิงก์แล้ว กดได้ในไฟล์ที่ดาวน์โหลด'); } } else if (t === 'copy') {
      const [{ text }] = await call('copy_text', { page, rect });
      if (!text) toast('ไม่พบข้อความในกรอบนี้ ถ้าเป็นภาพสแกนให้ใช้ OCR ก่อน');
      else try { await navigator.clipboard.writeText(text); toast('คัดลอกแล้ว'); } catch { ask('คัดลอกข้อความนี้', '', { value: text, multiline: true }); }
    }
    setTimeout(() => live.remove(), 120);
  };
  v.layer.addEventListener('pointermove', mv); v.layer.addEventListener('pointerup', end); v.layer.addEventListener('pointercancel', end);
}

// ---------------------------------------------------------------- signature
function signDialog() {
  return new Promise((res) => {
    let out = null, tab = 'draw', ink = '#12307a', pts = [], cur = null;
    const pad = el('canvas', { className: 'pad', width: 990, height: 380 }), g = pad.getContext('2d');
    const redraw = () => { g.clearRect(0, 0, 990, 380); g.strokeStyle = ink; g.lineWidth = 6; g.lineCap = g.lineJoin = 'round'; for (const s of pts) { g.beginPath(); s.forEach((p, i) => i ? g.lineTo(...p) : g.moveTo(...p)); if (s.length === 1) g.lineTo(s[0][0] + .1, s[0][1]); g.stroke(); } };
    const at = (e) => { const r = pad.getBoundingClientRect(); return [(e.clientX - r.left) * 990 / r.width, (e.clientY - r.top) * 380 / r.height]; };
    pad.addEventListener('pointerdown', (e) => { pad.setPointerCapture(e.pointerId); cur = [at(e)]; pts.push(cur); redraw(); });
    pad.addEventListener('pointermove', (e) => { if (cur) { cur.push(at(e)); redraw(); } });
    pad.addEventListener('pointerup', () => { cur = null; });
    const typed = el('input', { className: 'typed', placeholder: 'พิมพ์ชื่อ', 'aria-label': 'ชื่อที่จะเซ็น' });
    const err = el('p', { className: 'err' }), body = el('div', { className: 'form' });
    const trim = (c) => new Promise((ok) => {
      const { width: w, height: h } = c, d = c.getContext('2d').getImageData(0, 0, w, h).data; let x0 = w, y0 = h, x1 = 0, y1 = 0;
      for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) if (d[(y * w + x) * 4 + 3]) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
      if (x1 < x0) return ok(null);
      const o = el('canvas', { width: x1 - x0 + 9, height: y1 - y0 + 9 }); o.getContext('2d').drawImage(c, 4 - x0, 4 - y0); o.toBlob((b) => b.arrayBuffer().then(ok), 'image/png');
    });
    const show = () => {
      err.textContent = '';
      const tabs = el('div', { className: 'seg' }, ...[['draw', 'วาด'], ['type', 'พิมพ์'], ['file', 'ใช้รูป'], ...(lastSign ? [['last', 'อันล่าสุด']] : [])].map(([k, l]) => el('button', { textContent: l, 'aria-pressed': String(tab === k), onclick: () => { tab = k; show(); } })));
      const c = field('สีหมึก', el('input', { type: 'color', value: ink, oninput: (e) => { ink = e.target.value; redraw(); } })); c.className = 'c';
      body.replaceChildren(tabs, ...(tab === 'draw' ? [pad, el('div', { className: 'seg' }, el('button', { textContent: 'ล้าง', onclick: () => { pts = []; redraw(); } })), c] : tab === 'type' ? [typed, c] : tab === 'file' ? [el('small', { textContent: 'ใช้ PNG พื้นใสจะดูดีที่สุด' })] : [el('small', { textContent: 'ลายเซ็นที่ใช้ล่าสุดในรอบนี้ ปิดแท็บแล้วหายไป' })]), err);
      if (tab === 'type') typed.focus();
    };
    const go = async () => {
      if (tab === 'draw') out = await trim(pad);
      else if (tab === 'last') out = lastSign;
      else if (tab === 'file') { const [f] = await pick('image/png,image/jpeg'); if (!f) return; out = await f.arrayBuffer(); } else if (typed.value.trim()) {
        await document.fonts.load('160px pd-charm', typed.value);
        const c = el('canvas', { width: 2400, height: 420 }), k = c.getContext('2d'); k.font = '160px pd-charm'; k.fillStyle = ink; k.fillText(typed.value, 40, 270); out = await trim(c);
      }
      if (!out) { err.textContent = 'ยังไม่มีลายเซ็น'; return; }
      lastSign = out; closeDlg();
    };
    const d = dialog('เซ็นชื่อ', 'ลายเซ็นอยู่ในแท็บนี้เท่านั้น', body, [el('button', { textContent: 'ยกเลิก', onclick: closeDlg }), el('button', { className: 'primary', textContent: 'วางบนหน้า', onclick: go })]);
    d.addEventListener('close', () => res(out), { once: true });
    show();
  });
}

// ---------------------------------------------------------------- open / save
async function unlock(data) { // -> password, '' if none, null if the user gave up
  let password = '', error = '';
  for (;;) {
    try { await call('t_info', { password }, [data]); return password; } catch (e) {
      if (!/PASSWORD/.test(e.message)) { toast(e.message, 5000); return null; }
      if (e.message === 'WRONG_PASSWORD') error = 'รหัสผ่านไม่ถูกต้อง';
      password = await ask('ไฟล์นี้มีรหัสผ่าน', 'ใส่รหัสเพื่อเปิด', { type: 'password', ok: 'เปิดไฟล์', error });
      if (password === null) return null;
    }
  }
}
async function openFile(f) {
  if (ed.pages.length && ed.dirty && !await confirmBox('เปิดไฟล์ใหม่?', 'งานที่ยังไม่ได้ดาวน์โหลดจะหายไป', 'เปิดไฟล์ใหม่')) return;
  busy(document.body.classList.contains('ready') ? 'กำลังเปิดไฟล์' : 'กำลังเตรียมเครื่องมือครั้งแรก อาจใช้เวลาสักครู่');
  try {
    const data = await f.arrayBuffer(); await ready; busy();
    const password = await unlock(data); if (password === null) return;
    busy('กำลังเปิดไฟล์');
    const [st] = await call('open', { password }, [data]);
    ed.dirty = false; ed.cur = 0; ed.pend = null; $('#fname').value = stem(f.name);
    document.body.classList.add('open'); $('#start').hidden = true; $('#editor').hidden = false;
    ed.pages = st.pages; ed.zoom = Math.min(1.6, ($('#stage').clientWidth - (innerWidth < 700 ? 24 : 48)) / Math.max(...st.pages.map((p) => p[0])));
    applyState(st); $('#stage').scrollTop = 0; setSelect();
    const [i] = await call('objects', { page: 0 });
    if (!i.lines.length && i.images.some((x) => x.full)) toast('หน้านี้เป็นภาพสแกน แก้ตัวหนังสือเดิมตรงๆ ไม่ได้ ใช้ยางลบแล้วพิมพ์ทับแทน', 7000);
  } catch (e) { toast(e.message, 6000); } finally { busy(); }
}
$('#drop').onclick = async () => { const [f] = await pick('application/pdf'); if (f) openFile(f); };
$('#home').onclick = async () => {
  if (!document.body.classList.contains('open')) return;
  await commit(); await ed.chain;
  if (ed.dirty && !await confirmBox('กลับหน้าแรก?', 'งานที่ยังไม่ได้ดาวน์โหลดจะหายไป', 'กลับหน้าแรก')) return;
  ed.dirty = false; ed.pages = []; ed.views = []; $('#pages').replaceChildren(); $('#thumbs').replaceChildren();
  document.body.classList.remove('open'); $('#start').hidden = false; $('#editor').hidden = true; call('close');
};
$('#undo').onclick = () => commit().then(() => op('undo')); $('#redo').onclick = () => commit().then(() => op('redo'));
$('#save').onclick = async () => {
  await commit(); await ed.chain;
  const pw = el('input', { type: 'password', autocomplete: 'new-password' }), clean = el('input', { type: 'checkbox' });
  const lab = el('label', { className: 'c' }, clean, 'ลบข้อมูลผู้สร้างและโปรแกรมที่ใช้ออกจากไฟล์');
  const go = async () => {
    const a = { password: pw.value || null, clean: clean.checked }; closeDlg(); busy('กำลังสร้างไฟล์');
    try { const [, [b]] = await call('export', a); save(b, ($('#fname').value.trim().replace(/[\\/:*?"<>|]/g, '_') || 'document') + '.pdf'); ed.dirty = false; toast(`ดาวน์โหลดแล้ว ${size(b.byteLength)}`); } catch (e) { toast(e.message, 6000); } finally { busy(); }
  };
  dialog('ดาวน์โหลด PDF', '', el('div', { className: 'form' }, el('label', {}, 'ตั้งรหัสผ่าน (ไม่ใส่ก็ได้)', pw), lab), [el('button', { textContent: 'ยกเลิก', onclick: closeDlg }), el('button', { className: 'primary', textContent: 'ดาวน์โหลด', onclick: go })]);
};
addEventListener('beforeunload', (e) => { if (ed.dirty || ed.pend) e.preventDefault(); });
addEventListener('keydown', (e) => {
  if (!document.body.classList.contains('open') || $('#dlg').open || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
  const k = e.key.toLowerCase(), c = e.ctrlKey || e.metaKey;
  if (c && (k === 'z' || e.code === 'KeyZ')) { e.preventDefault(); $(e.shiftKey ? '#redo' : '#undo').click(); } else if (c && (k === 'y' || e.code === 'KeyY')) { e.preventDefault(); $('#redo').click(); } else if (c && e.code === 'KeyS') { e.preventDefault(); $('#save').click(); } else if (k === 'escape') { if (ed.pend) cancel(); else setSelect(); }
});
addEventListener('dragover', (e) => { if (dragged == null) { e.preventDefault(); document.body.classList.add('over'); } });
addEventListener('dragleave', (e) => { if (!e.relatedTarget) document.body.classList.remove('over'); });
addEventListener('drop', (e) => {
  document.body.classList.remove('over'); if (dragged != null) return;
  e.preventDefault(); const fs = [...e.dataTransfer.files];
  if ($('#dlg').open && $('#dlg').addFiles) return $('#dlg').addFiles(fs);
  const f = fs.find((x) => /\.pdf$/i.test(x.name)); if (f) openFile(f); else if (fs.length) toast('ตรงนี้รับไฟล์ PDF ถ้าจะแปลงรูปใช้ “รูปเป็น PDF”');
});

// ---------------------------------------------------------------- one-shot tools
const PAGES = ['pages', 'หน้า (เว้นว่าง = ทุกหน้า)', 'text', '', 'เช่น 1-3, 5, 8-'];
const TASKS = {
  'จัดการไฟล์': [
    { fn: 't_merge', t: 'รวม PDF', d: 'หลายไฟล์เป็นไฟล์เดียว', multi: 2 },
    { fn: 't_split', t: 'แยก PDF', d: 'แยกตามช่วงหน้าหรือทุก N หน้า', f: [['mode', 'วิธีแยก', { ranges: 'แต่ละช่วงเป็นคนละไฟล์', one: 'ดึงหน้าที่เลือกเป็นไฟล์เดียว', every: 'แยกทุก N หน้า' }], ['ranges', 'ช่วงหน้า', 'text', '', 'เช่น 1-3, 5, 8-', (o) => o.mode !== 'every'], ['n', 'ไฟล์ละกี่หน้า', 'number', 1, '', (o) => o.mode === 'every']] },
    { fn: 't_compress', t: 'บีบอัด', d: 'ลดขนาดไฟล์', f: [['level', 'ระดับ', { normal: 'กลาง เหมาะกับส่งอีเมล', light: 'เบา ภาพคมเกือบเท่าเดิม', strong: 'แรง ไฟล์เล็กสุด ภาพหยาบลง' }]] },
    { fn: 't_watermark', t: 'ลายน้ำ', d: 'ข้อความหรือรูปทุกหน้า', extra: true, f: [['text', 'ข้อความ', 'text', 'สำเนา'], ['color', 'สี', 'color', '#888888'], ['opacity', 'ความทึบ', 'range', .25, [.05, 1, .05]], ['scale', 'ขนาด', 'range', .8, [.1, 1, .05]], ['angle', 'มุม', { 45: 'เฉียง 45°', 0: 'แนวนอน', 90: 'แนวตั้ง' }], PAGES] },
    { fn: 't_numbers', t: 'เลขหน้า', d: 'ใส่เลขหน้าอัตโนมัติ', f: [['format', 'รูปแบบ', { '{n}': '1', '{n}/{total}': '1/10', 'หน้า {n}': 'หน้า 1', 'หน้า {n} จาก {total}': 'หน้า 1 จาก 10' }], ['pos', 'ตำแหน่ง', { 'bottom-center': 'ล่างกลาง', 'bottom-right': 'ล่างขวา', 'bottom-left': 'ล่างซ้าย', 'top-center': 'บนกลาง', 'top-right': 'บนขวา', 'top-left': 'บนซ้าย' }], ['start', 'เริ่มที่เลข', 'number', 1], PAGES] },
  ],
  'แปลงไฟล์': [
    { fn: 'ocr', t: 'OCR ภาพสแกน', d: 'ค้นหาและคัดลอกได้ ไทย/อังกฤษ', f: [['lang', 'ภาษาในเอกสาร', { 'tha+eng': 'ไทยและอังกฤษ', tha: 'ไทย', eng: 'อังกฤษ' }], ['out', 'ผลลัพธ์', { pdf: 'PDF ที่ค้นหาและคัดลอกได้', txt: 'ข้อความล้วน (.txt)' }]], note: 'ใช้เวลาหน้าละไม่กี่วินาที ความแม่นขึ้นกับความชัดของภาพ ควรตรวจทานตัวเลขและชื่อ' },
    { fn: 't_to_docx', t: 'PDF เป็น Word', d: 'เนื้อหา ตาราง และรูป', note: 'เน้นให้แก้เนื้อหาต่อได้ การจัดวางจะไม่เหมือนต้นฉบับทุกจุด' },
    { fn: 't_to_xlsx', t: 'PDF เป็น Excel', d: 'ดึงตารางออกมา', note: 'ตารางที่มีเส้นได้ผลดีที่สุด แต่ละตารางเป็นหนึ่งชีต' },
    { fn: 't_to_images', t: 'PDF เป็น JPG/PNG', d: 'แปลงแต่ละหน้าเป็นรูป', f: [['format', 'ชนิด', { jpg: 'JPG', png: 'PNG' }], ['dpi', 'ความละเอียด', { 150: '150 dpi ทั่วไป', 300: '300 dpi สำหรับพิมพ์', 72: '72 dpi ไฟล์เล็ก' }], PAGES] },
    { fn: 't_from_images', t: 'รูปเป็น PDF', d: 'หลายรูปรวมเป็นไฟล์เดียว', multi: 1, accept: 'image/png,image/jpeg,image/gif,image/bmp,image/tiff', f: [['size', 'ขนาดหน้า', { a4: 'A4', fit: 'เท่าขนาดรูป' }], ['margin', 'เว้นขอบ', 'checkbox', true]] },
    { fn: 't_to_text', t: 'PDF เป็นข้อความ', d: 'ไฟล์ .txt' },
    { fn: 't_extract_images', t: 'ดึงรูปออก', d: 'รูปต้นฉบับทั้งหมดใน PDF' },
  ],
  'ความเป็นส่วนตัว': [
    { fn: 't_protect', t: 'ใส่รหัสผ่าน', d: 'เข้ารหัส AES-256', f: [['new', 'รหัสผ่านใหม่', 'password', '']], note: 'ลืมรหัสแล้วกู้ไม่ได้' },
    { fn: 't_unlock', t: 'ปลดรหัสผ่าน', d: 'ต้องรู้รหัสเดิม' },
    { fn: 't_clean', t: 'ลบข้อมูลแฝง', d: 'ผู้สร้าง โน้ตแนบ และไฟล์แนบ' },
  ],
};
for (const [h, list] of Object.entries(TASKS)) $('#tools').append(el('h2', { textContent: h }), el('div', { className: 'grid' }, ...list.map((k) => el('button', { onclick: () => toolDialog(k) }, el('b', { textContent: k.t }), el('span', { textContent: k.d })))));

function toolDialog(k) {
  let files = [], mark = null;
  const o = {}, list = el('ul', { className: 'files' }), form = el('div', { className: 'form' }), err = el('p', { className: 'err' });
  const accept = k.accept || 'application/pdf', isImg = !!k.accept;
  const go = el('button', { className: 'primary', textContent: 'เริ่ม', disabled: true, onclick: run });
  const add = (fs) => {
    fs = fs.filter((f) => isImg ? /^image\//.test(f.type) : /\.pdf$/i.test(f.name) || f.type === 'application/pdf');
    files = k.multi ? files.concat(fs) : fs.slice(-1).length ? fs.slice(-1) : files; err.textContent = ''; draw();
  };
  const draw = () => {
    const ic = (t, l, f, dis) => el('button', { textContent: t, title: l, 'aria-label': l, onclick: f, disabled: !!dis });
    const swap = (i, j) => { [files[i], files[j]] = [files[j], files[i]]; draw(); };
    list.replaceChildren(...files.map((f, i) => el('li', {}, el('span', { textContent: f.name, title: f.name }), el('small', { textContent: size(f.size) }), ...(k.multi ? [ic('↑', 'เลื่อนขึ้น', () => swap(i, i - 1), !i), ic('↓', 'เลื่อนลง', () => swap(i, i + 1), i === files.length - 1)] : []), ic('✕', 'เอาออก', () => { files.splice(i, 1); draw(); }))));
    go.disabled = files.length < (k.multi || 1);
    choose.textContent = files.length ? (k.multi ? 'เพิ่มไฟล์' : 'เปลี่ยนไฟล์') : isImg ? 'เลือกรูป' : 'เลือก PDF';
  };
  const choose = el('button', { onclick: async () => add(await pick(accept, !!k.multi)) });
  const rows = (k.f || []).map(([key, label, type, def, hint, when]) => {
    let inp;
    if (typeof type === 'object') { inp = el('select', {}, ...Object.entries(type).map(([v, l]) => new Option(l, v))); inp.value = key === 'angle' ? '45' : key === 'dpi' ? '150' : Object.keys(type)[0]; } else {
      inp = el('input', { type, autocomplete: type === 'password' ? 'new-password' : 'off' });
      if (type === 'range') [inp.min, inp.max, inp.step] = hint; else if (hint) inp.placeholder = hint;
      if (type === 'number') inp.min = 1;
      if (type === 'checkbox') inp.checked = def; else inp.value = def;
    }
    const read = () => { o[key] = type === 'checkbox' ? inp.checked : inp.value; rows.forEach((r) => { r.node.hidden = r.when ? !r.when(o) : false; }); };
    inp.addEventListener('input', read);
    return { node: type === 'checkbox' ? el('label', { className: 'c' }, inp, label) : el('label', {}, label, inp), read, when };
  });
  form.append(list, choose, ...rows.map((r) => r.node));
  if (k.extra) { const b = el('button', { textContent: 'ใช้รูปแทนข้อความ', onclick: async () => { [mark] = mark ? [] : await pick('image/png,image/jpeg'); b.textContent = mark ? `ใช้รูป ${mark.name} (กดเพื่อยกเลิก)` : 'ใช้รูปแทนข้อความ'; } }); form.append(b); }
  if (k.note) form.append(el('small', { textContent: k.note }));
  form.append(err); rows.forEach((r) => r.read()); draw();
  async function run() {
    err.textContent = ''; busy(document.body.classList.contains('ready') ? 'กำลังทำ' : 'กำลังเตรียมเครื่องมือครั้งแรก อาจใช้เวลาสักครู่');
    const args = { ...o, stem: stem(files[0].name) };
    try {
      const bufs = await Promise.all(files.map((f) => f.arrayBuffer())); if (mark) bufs.push(await mark.arrayBuffer());
      let password = '';
      if (!k.multi) { await ready; busy(); const keep = [...$('#dlg').childNodes]; password = await unlock(bufs[0]); reopen(keep); if (password === null) return; busy('กำลังทำ'); }
      const [info, [out]] = k.fn === 'ocr' ? await ocr(bufs[0], { ...args, password }) : await call(k.fn, { ...args, password }, bufs);
      save(out, info.name);
      closeDlg();
      const was = files.reduce((s, f) => s + f.size, 0);
      toast(k.fn === 't_compress' ? (info.same ? 'ไฟล์นี้เล็กที่สุดเท่าที่ทำได้แล้ว' : `เหลือ ${size(out.byteLength)} จาก ${size(was)}`) : k.fn === 't_to_xlsx' && !info.tables ? 'ไม่พบตารางที่มีเส้น เลยจัดคอลัมน์จากตำแหน่งข้อความให้ ควรตรวจทานก่อนใช้' : `เสร็จแล้ว ${info.count ? info.count + ' ไฟล์ใน zip ' : ''}${size(out.byteLength)}`, 6000);
    } catch (e) { err.textContent = passMsg(e); } finally { busy(); }
  }
  const acts = [el('button', { textContent: 'ปิด', onclick: closeDlg }), go];
  const reopen = (kids) => { const d = $('#dlg'); d.replaceChildren(...kids); if (!d.open) d.showModal(); d.addFiles = add; };
  const d = dialog(k.t, k.d, form, acts); d.addFiles = add;
  d.addEventListener('close', () => { d.addFiles = null; }, { once: true });
}

// ---------------------------------------------------------------- OCR (tesseract.js, also local)
// Tesseract cuts Thai into single letters and marks. Rejoin them using the spaces in the line's own text.
function ocrRuns(l) {
  const runs = [], { x0, y0, x1, y1 } = l.baseline, h = l.rowAttributes?.rowHeight || l.bbox.y1 - l.bbox.y0;
  let at = 0, cur = null;
  for (const w of l.words) {
    const i = l.text.indexOf(w.text, at), gap = i < 0 ? 1 : i - at;
    if (i >= 0) at = i + w.text.length;
    if (cur && gap < 3) { cur.t += (gap ? ' ' : '') + w.text; cur.b = Math.max(cur.b, w.bbox.x1); } else { cur = { t: w.text, a: w.bbox.x0, b: w.bbox.x1 }; runs.push(cur); }
  }
  return runs.map((q) => [q.t, q.a, x1 > x0 ? y0 + (y1 - y0) * (q.a - x0) / (x1 - x0) : y1, q.b, h]);
}
async function ocr(data, a) {
  if (!window.Tesseract) await new Promise((ok, no) => document.head.append(el('script', { src: 'vendor/tesseract/tesseract.min.js', onload: ok, onerror: () => no(new Error('โหลด OCR ไม่สำเร็จ ลองใหม่อีกครั้ง')) })));
  const [info] = await call('t_ocr_open', { password: a.password }, [data]);
  busy('กำลังเตรียม OCR');
  const v = BASE + 'vendor/tesseract/';
  const w = await Tesseract.createWorker(a.lang.split('+'), 1, { workerPath: v + 'worker.min.js', corePath: v, langPath: v.slice(0, -1), cacheMethod: 'none', gzip: true, errorHandler: () => {} });
  await w.setParameters({ tessedit_pageseg_mode: '3', preserve_interword_spaces: '1' });
  try {
    for (let i = 0; i < info.pages; i++) {
      busy(`กำลังอ่านหน้า ${i + 1} จาก ${info.pages}`);
      if (info.text[i]) continue; // already has real text
      const [, [png]] = await call('t_ocr_page', { page: i });
      const { data: r } = await w.recognize(new Blob([png], { type: 'image/png' }), {}, { text: false, blocks: true });
      const words = (r.blocks || []).flatMap((x) => x.paragraphs).flatMap((x) => x.lines).filter((l) => l.confidence > 15).flatMap(ocrRuns);
      await call('t_ocr_add', { page: i, words });
    }
    return await call('t_ocr_done', { stem: a.stem, out: a.out });
  } catch (e) { await call('t_ocr_done', { cancel: true }).catch(() => {}); throw e; } finally { w.terminate(); }
}
