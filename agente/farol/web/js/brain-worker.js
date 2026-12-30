// El cerebro de Farol (WebAssembly) en su propio hilo, para que la página nunca se quede parada.

let engine = null;
let files = null;
const encoder = new TextEncoder();
const decoder = new TextDecoder();

async function download(path, onBytes) {
  const response = await fetch(new URL(path, self.location.href));
  if (!response.ok) throw new Error(`no se ha podido descargar ${path.split('/').pop()} (${response.status})`);
  const chunks = [];
  let size = 0;
  const reader = response.body.getReader();
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    size += value.length;
    onBytes(value.length);
  }
  const out = new Uint8Array(size);
  let at = 0;
  for (const chunk of chunks) {
    out.set(chunk, at);
    at += chunk.length;
  }
  return out;
}

function write(bytes) {
  const at = engine.alloc(bytes.length);
  new Uint8Array(engine.memory.buffer, at, bytes.length).set(bytes);
  return at;
}

async function start() {
  engine = (await WebAssembly.instantiate(files.module, {})).exports;
  const at = write(files.plan);
  const ok = engine.load_plan(at, files.plan.length);
  engine.dealloc(at, files.plan.length);
  if (!ok) throw new Error('la estrategia está dañada o es de otra versión');
}

function call(op, args) {
  const request = encoder.encode(JSON.stringify({ op, ...args }));
  const at = write(request);
  const out = engine.call(at, request.length);
  engine.dealloc(at, request.length);
  const size = new DataView(engine.memory.buffer).getUint32(out, true);
  const answer = JSON.parse(decoder.decode(new Uint8Array(engine.memory.buffer, out + 4, size)));
  engine.dealloc(out, size + 4);
  return answer;
}

const ready = (async () => {
  let bytes = 0;
  const count = (n) => postMessage({ progress: (bytes += n) });
  const [code, plan] = await Promise.all([
    download('../modelos/farol.wasm', count),
    download('../modelos/plan.bin', count),
  ]);
  files = { module: await WebAssembly.compile(code), plan };
  await start();
})();
ready.then(
  () => postMessage({ ready: true }),
  (error) => postMessage({ failed: error.message }),
);

self.onmessage = async ({ data: { id, op, args } }) => {
  try {
    await ready;
    const answer = call(op, args);
    postMessage({ id, ...answer });
  } catch (error) {
    // Tras un fallo interno la memoria del motor no es de fiar: se empieza de cero.
    if (error instanceof WebAssembly.RuntimeError) await start();
    postMessage({ id, error: `fallo interno del motor: ${error.message}` });
  }
};
