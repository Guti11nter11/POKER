//! El cerebro como módulo WebAssembly, con una interfaz mínima que cualquier lenguaje puede usar.
//!
//! Uso desde fuera: reservar memoria con `alloc`, escribir los bytes, llamar y liberar con `dealloc`.
//! `call` recibe una petición JSON (ver `farol_core::api::call`) y devuelve un puntero a
//! `[longitud: u32 little-endian][respuesta en UTF-8]`, que hay que liberar con `longitud + 4`.

use farol_core::plan::Plan;
use std::alloc::{alloc as sys_alloc, dealloc as sys_dealloc, Layout};
use std::sync::OnceLock;

static PLAN: OnceLock<Plan> = OnceLock::new();

fn layout(n: usize) -> Layout {
    Layout::from_size_align(n.max(1), 4).expect("tamaño razonable")
}

#[no_mangle]
pub extern "C" fn alloc(n: usize) -> *mut u8 {
    // SAFETY: el tamaño nunca es cero (ver `layout`).
    unsafe { sys_alloc(layout(n)) }
}

/// # Safety
/// `p` debe venir de `alloc(n)` (o de `call`, con su longitud + 4) y no haberse liberado antes.
#[no_mangle]
pub unsafe extern "C" fn dealloc(p: *mut u8, n: usize) {
    sys_dealloc(p, layout(n));
}

/// Carga la estrategia entrenada. Devuelve 1 si ha ido bien.
///
/// # Safety
/// `p` debe apuntar a `n` bytes ya escritos.
#[no_mangle]
pub unsafe extern "C" fn load_plan(p: *const u8, n: usize) -> u32 {
    let data = std::slice::from_raw_parts(p, n);
    match Plan::load(data) {
        Ok(plan) => PLAN.set(plan).is_ok() as u32,
        Err(_) => 0,
    }
}

/// # Safety
/// `p` debe apuntar a `n` bytes ya escritos.
#[no_mangle]
pub unsafe extern "C" fn call(p: *const u8, n: usize) -> *mut u8 {
    let req = std::slice::from_raw_parts(p, n);
    let answer = match (PLAN.get(), std::str::from_utf8(req)) {
        (None, _) => r#"{"error":"falta cargar la estrategia"}"#.to_string(),
        (_, Err(_)) => r#"{"error":"la petición no es UTF-8"}"#.to_string(),
        (Some(plan), Ok(text)) => farol_core::api::call(plan, text),
    };
    let out = alloc(answer.len() + 4);
    // SAFETY: `out` tiene sitio para la longitud y el texto, y no se solapa con `answer`.
    std::ptr::copy_nonoverlapping((answer.len() as u32).to_le_bytes().as_ptr(), out, 4);
    std::ptr::copy_nonoverlapping(answer.as_ptr(), out.add(4), answer.len());
    out
}
