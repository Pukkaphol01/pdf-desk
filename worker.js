// Runs engine.py in the browser. Started from a blob: URL so that it inherits the
// page's Content-Security-Policy, which only allows requests to this site itself.
let py, engine;

async function boot(base) {
  importScripts(base + 'vendor/pyodide/pyodide.js');
  const get = async (p) => {
    const r = await fetch(base + p);
    if (!r.ok) throw new Error(p + ' ' + r.status);
    return new Uint8Array(await r.arrayBuffer());
  };
  const fonts = ['Sarabun-Regular', 'Sarabun-Bold', 'Sarabun-Italic', 'Sarabun-BoldItalic', 'IBMPlexSansThai-Regular', 'IBMPlexSansThai-Bold'];
  const files = Promise.all([get('engine.py'), get('fonts/tounicode.json'), ...fonts.map((f) => get(`fonts/${f}.ttf`))]);
  const quiet = () => {};
  py = await loadPyodide({ indexURL: base + 'vendor/pyodide/', stdout: quiet, stderr: quiet });
  await py.loadPackage(base + 'vendor/pymupdf-1.28.2-cp313-abi3-pyemscripten_2025_0_wasm32.whl',
    { checkIntegrity: false, messageCallback: quiet, errorCallback: quiet });
  const [src, map, ...ttf] = await files;
  py.FS.mkdirTree('/fonts');
  py.FS.writeFile('/fonts/tounicode.json', map);
  fonts.forEach((f, i) => py.FS.writeFile(`/fonts/${f}.ttf`, ttf[i]));
  py.FS.writeFile('/home/pyodide/engine.py', src);
  engine = py.pyimport('engine');
}

function run({ fn, args, buffers }) {
  const list = py.toPy([]);
  for (const b of buffers) {
    const v = py.toPy(new Uint8Array(b));
    const bytes = v.tobytes();
    list.append(bytes);
    bytes.destroy?.();
    v.destroy();
  }
  const res = engine.call(fn, JSON.stringify(args), list);
  const json = res.get(0), outs = res.get(1), out = [];
  for (let i = 0; i < outs.length; i++) {
    const b = outs.get(i), view = b.getBuffer();
    out.push(view.data.slice().buffer);
    view.release();
    b.destroy();
  }
  outs.destroy(); res.destroy(); list.destroy();
  return { json: JSON.parse(json), out };
}

let ready;
onmessage = async ({ data }) => {
  if (data.boot) {
    ready = boot(data.boot);
    ready.then(() => postMessage({ ready: true }), (e) => postMessage({ failed: String(e) }));
    return;
  }
  try {
    await ready;
    const { json, out } = run(data);
    postMessage({ id: data.id, json, out }, out);
  } catch (e) {
    postMessage({ id: data.id, json: { error: 'หน่วยความจำไม่พอ หรือไฟล์นี้ซับซ้อนเกินไป ลองโหลดหน้าเว็บใหม่', detail: String(e).slice(-200) }, out: [] });
  }
};
