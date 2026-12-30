#!/usr/bin/env bash
# Compila el cerebro a WebAssembly y lo deja donde lo usan Python y la página web.
set -euo pipefail
cd "$(dirname "$0")/../motor"
cargo build --release -p farol-wasm --target wasm32-unknown-unknown
out=../agente/farol/modelos/farol.wasm
cp target/wasm32-unknown-unknown/release/farol.wasm "$out"
# Si está instalado binaryen, lo hace más pequeño y algo más rápido.
if command -v wasm-opt >/dev/null; then
  wasm-opt -O3 --enable-simd --enable-bulk-memory --enable-nontrapping-float-to-int --enable-sign-ext \
    --enable-mutable-globals "$out" -o "$out"
fi
ls -l "$out"
