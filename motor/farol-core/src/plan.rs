//! El "plan": la estrategia entrenada por autojuego, lista para consultar.
//!
//! Para cada situación (`ctx::context`) y grupo de mano guarda la probabilidad de cada
//! acción abstracta y cuánto cuesta equivocarse con cada una (en botes). Lo primero dice cómo
//! juega Farol; lo segundo, qué errores son creíbles en una persona: pagar con una mano que casi
//! da para pagar es mucho más probable que hacerlo con basura.
//! En disco va cuantizado y comprimido; en memoria, un byte por celda.

use crate::cards::N_COMBOS;
use crate::ctx::N_ACT;
use crate::hands::{Buckets, K_POST, NF};
use std::collections::HashMap;
use std::sync::RwLock;

pub const K_PRE: usize = 169;
const MAGIC: &[u8; 8] = b"FAROL-03";
const N_FLOPS: usize = 1755;
/// Niveles de cuantización de las probabilidades (0..=40 → pasos de 2,5 %).
const Q: f32 = 40.0;

pub type Probs = [f32; N_ACT];

/// Límites de los niveles de coste, en fracciones de bote.
const COST_EDGES: [f32; 7] = [0.01, 0.025, 0.05, 0.09, 0.15, 0.27, 0.5];
/// Coste representativo de cada nivel.
pub const COST_LEVELS: [f32; 8] = [0.0, 0.017, 0.037, 0.068, 0.115, 0.2, 0.36, 0.9];

pub fn cost_level(cost: f32) -> u8 {
    COST_EDGES.iter().filter(|&&e| cost >= e).count() as u8
}

/// Estrategia de una situación: `filas * N_ACT` probabilidades cuantizadas.
pub struct Table {
    rows: usize,
    pub keys: Vec<u32>,
    pub cells: Vec<u8>,
    /// Nivel de coste (`COST_LEVELS`) de cada acción, con la misma forma que `cells`.
    pub costs: Vec<u8>,
    /// Cuánto se entrenó cada situación: logaritmo en base 2 de las visitas.
    pub visits: Vec<u8>,
    /// Dispersión abierta: (clave + 1, bloque).
    index: Vec<(u32, u32)>,
    /// Situaciones no entrenadas → la más parecida que sí lo está.
    alias: RwLock<HashMap<u32, u32>>,
}

impl Table {
    pub fn new(rows: usize, keys: Vec<u32>, visits: Vec<u8>, cells: Vec<u8>, costs: Vec<u8>) -> Table {
        assert_eq!(cells.len(), keys.len() * rows * N_ACT);
        assert_eq!(visits.len(), keys.len());
        assert_eq!(costs.len(), cells.len());
        let mut index = vec![(0, 0); (keys.len() * 3).next_power_of_two().max(16)];
        for (i, &k) in keys.iter().enumerate() {
            let mut at = hash(k) & (index.len() - 1);
            while index[at].0 != 0 {
                at = (at + 1) & (index.len() - 1);
            }
            index[at] = (k + 1, i as u32);
        }
        Table { rows, keys, cells, costs, visits, index, alias: RwLock::default() }
    }

    #[inline]
    fn find(&self, key: u32) -> Option<usize> {
        let mut at = hash(key) & (self.index.len() - 1);
        loop {
            match self.index[at] {
                (0, _) => return None,
                (k, i) if k == key + 1 => return Some(i as usize),
                _ => at = (at + 1) & (self.index.len() - 1),
            }
        }
    }

    /// Posición del bloque de esa situación, o de la más parecida.
    #[inline]
    pub fn slot(&self, key: u32) -> usize {
        self.find(key).unwrap_or_else(|| self.similar(key))
    }

    #[cold]
    fn similar(&self, key: u32) -> usize {
        if let Some(&i) = self.alias.read().unwrap().get(&key) {
            return i as usize;
        }
        let i = (0..self.keys.len()).min_by_key(|&i| distance(key, self.keys[i])).expect("plan vacío");
        self.alias.write().unwrap().insert(key, i as u32);
        i
    }

    /// Copia sin las situaciones con menos de `2^min` visitas: ocupan sitio y apenas saben más que sus vecinas.
    pub fn pruned(&self, min: u8) -> Table {
        let w = self.rows * N_ACT;
        let keep: Vec<usize> = (0..self.keys.len()).filter(|&i| self.visits[i] >= min).collect();
        let pick = |v: &[u8]| keep.iter().flat_map(|&i| v[i * w..(i + 1) * w].iter().copied()).collect();
        Table::new(
            self.rows,
            keep.iter().map(|&i| self.keys[i]).collect(),
            keep.iter().map(|&i| self.visits[i]).collect(),
            pick(&self.cells),
            pick(&self.costs),
        )
    }

    pub fn is_trained(&self, key: u32) -> bool {
        self.find(key).is_some()
    }

    #[inline]
    pub fn row(&self, slot: usize, row: usize) -> &[u8] {
        let at = (slot * self.rows + row) * N_ACT;
        &self.cells[at..at + N_ACT]
    }

    #[inline]
    pub fn cost_row(&self, slot: usize, row: usize) -> &[u8] {
        let at = (slot * self.rows + row) * N_ACT;
        &self.costs[at..at + N_ACT]
    }
}

#[inline(always)]
fn hash(key: u32) -> usize {
    ((key as u64).wrapping_mul(0x9E37_79B9_7F4A_7C15) >> 36) as usize
}

/// Campos de cada tipo de situación: (desplazamiento, bits, peso de la diferencia).
/// Los pesos grandes marcan rasgos que casi nunca conviene confundir.
const PRE_FIELDS: [(u32, u32, u32); 9] =
    [(0, 3, 400), (3, 3, 60), (6, 4, 6), (10, 2, 12), (12, 1, 15), (13, 4, 8), (17, 1, 4), (18, 3, 5), (21, 4, 10)];
const HU_FIELDS: [(u32, u32, u32); 9] =
    [(0, 2, 300), (2, 2, 200), (4, 2, 60), (6, 3, 12), (9, 2, 40), (11, 3, 14), (14, 2, 12), (16, 2, 8), (18, 1, 6)];

fn distance(a: u32, b: u32) -> u32 {
    if (a ^ b) >> 31 != 0 {
        return u32::MAX;
    }
    let fields = if a >> 31 == 0 { &PRE_FIELDS } else { &HU_FIELDS };
    let mut d = 0;
    for &(shift, bits, w) in fields {
        let m = (1 << bits) - 1;
        d += w * (a >> shift & m).abs_diff(b >> shift & m);
    }
    // Tener o no una apuesta delante cambia hasta las acciones posibles.
    if a >> 31 == 1 && (a >> 6 & 7 == 0) != (b >> 6 & 7 == 0) {
        d += 5000;
    }
    d
}

pub struct Plan {
    pub buckets: Buckets,
    pub pre: Table,
    pub post: Table,
}

impl Plan {
    pub fn table(&self, key: u32) -> &Table {
        if key >> 31 == 0 {
            &self.pre
        } else {
            &self.post
        }
    }

    /// Probabilidad de cada acción legal (`mask`) para la mano `row` en la situación `key`.
    #[inline]
    pub fn probs(&self, key: u32, row: usize, mask: u8) -> Probs {
        let t = self.table(key);
        normalize(t.row(t.slot(key), row), mask)
    }

    pub fn save(&self) -> Vec<u8> {
        let mut raw = Vec::with_capacity(8 << 20);
        raw.extend_from_slice(MAGIC);
        raw.extend((self.buckets.turn.len() as u32).to_le_bytes());
        for f in &self.buckets.turn {
            for x in f {
                raw.extend(x.to_le_bytes());
            }
        }
        // Las manos imposibles no aportan información: se guardan como el grupo anterior para comprimir mejor.
        let mut prev = 0;
        for &b in &self.buckets.flop {
            if b != crate::hands::DEAD {
                prev = b;
            }
            raw.push(prev);
        }
        for t in [&self.pre, &self.post] {
            raw.extend((t.keys.len() as u32).to_le_bytes());
            for k in &t.keys {
                raw.extend(k.to_le_bytes());
            }
            raw.extend(&t.visits);
            // Por acción y fila: las celdas vecinas se parecen y comprimen mucho mejor.
            for src in [&t.cells, &t.costs] {
                for s in 0..t.keys.len() {
                    for a in 0..N_ACT {
                        for r in 0..t.rows {
                            raw.push(src[(s * t.rows + r) * N_ACT + a]);
                        }
                    }
                }
            }
        }
        let mut out = (raw.len() as u32).to_le_bytes().to_vec();
        out.extend(miniz_oxide::deflate::compress_to_vec(&raw, 9));
        out
    }

    pub fn load(data: &[u8]) -> Result<Plan, String> {
        let size = data.get(..4).ok_or("plan vacío")?;
        let size = u32::from_le_bytes(size.try_into().unwrap()) as usize;
        let raw = miniz_oxide::inflate::decompress_to_vec_with_limit(&data[4..], size)
            .map_err(|e| format!("plan dañado: {e:?}"))?;
        let mut r = Reader { raw: &raw, at: 0 };
        if r.take(8)? != MAGIC {
            return Err("el archivo no es un plan de Farol, o es de otra versión".into());
        }
        let nt = r.u32()? as usize;
        let mut turn = vec![[0f32; NF]; nt];
        for f in turn.iter_mut() {
            for x in f.iter_mut() {
                *x = f32::from_le_bytes(r.take(4)?.try_into().unwrap());
            }
        }
        let flop = r.take(N_FLOPS * N_COMBOS)?.to_vec();
        let mut tables = Vec::new();
        for rows in [K_PRE, K_POST] {
            let n = r.u32()? as usize;
            let keys = r.take(n * 4)?.chunks(4).map(|c| u32::from_le_bytes(c.try_into().unwrap())).collect();
            let visits = r.take(n)?.to_vec();
            let mut planes = || -> Result<Vec<u8>, String> {
                let src = r.take(n * rows * N_ACT)?;
                let mut out = vec![0u8; src.len()];
                for s in 0..n {
                    let (from, to) = (&src[s * rows * N_ACT..], &mut out[s * rows * N_ACT..]);
                    for a in 0..N_ACT {
                        for r in 0..rows {
                            to[r * N_ACT + a] = from[a * rows + r];
                        }
                    }
                }
                Ok(out)
            };
            let (cells, costs) = (planes()?, planes()?);
            tables.push(Table::new(rows, keys, visits, cells, costs));
        }
        let post = tables.pop().unwrap();
        let pre = tables.pop().unwrap();
        Ok(Plan { buckets: Buckets { flop, turn }, pre, post })
    }
}

struct Reader<'a> {
    raw: &'a [u8],
    at: usize,
}

impl<'a> Reader<'a> {
    fn take(&mut self, n: usize) -> Result<&'a [u8], String> {
        let out = self.raw.get(self.at..self.at + n).ok_or("plan incompleto")?;
        self.at += n;
        Ok(out)
    }

    fn u32(&mut self) -> Result<u32, String> {
        Ok(u32::from_le_bytes(self.take(4)?.try_into().unwrap()))
    }
}

/// Convierte una fila cuantizada en probabilidades sobre las acciones legales.
/// Lo que el plan daba a una acción que aquí no existe pasa a la legal más cercana.
#[inline]
pub fn normalize(cells: &[u8], mask: u8) -> Probs {
    let mut p = [0.0; N_ACT];
    let mut sum = 0.0;
    for a in 0..N_ACT {
        let c = cells[a] as f32;
        if c == 0.0 {
            continue;
        }
        sum += c;
        if mask >> a & 1 == 1 {
            p[a] += c;
        } else if a == 0 {
            p[1] += c;
        } else {
            // Un tamaño que no está: el agresivo legal más próximo, y si no hay, pagar o pasar.
            let near = (2..N_ACT).filter(|&b| mask >> b & 1 == 1).min_by_key(|&b| b.abs_diff(a)).unwrap_or(1);
            p[near] += c;
        }
    }
    if sum == 0.0 {
        // Celda sin entrenar: lo más prudente disponible.
        p[if mask & 1 == 1 { 0 } else { 1 }] = 1.0;
        return p;
    }
    let inv = 1.0 / sum;
    p.map(|x| x * inv)
}

/// Cuantiza una fila de probabilidades; lo que no llega al 4 % es ruido del entrenamiento y se descarta.
pub fn quantize(p: &Probs) -> [u8; N_ACT] {
    let sum: f32 = p.iter().sum();
    if sum <= 0.0 {
        return [0; N_ACT];
    }
    p.map(|x| {
        let x = x / sum;
        if x < 0.04 {
            0
        } else {
            (x * Q).round().max(1.0) as u8
        }
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn save_and_load() {
        let mut cells = vec![0u8; 2 * K_PRE * N_ACT];
        cells[7 * N_ACT + 1] = 40;
        cells[(K_PRE + 3) * N_ACT + 2] = 13;
        let post_cells = vec![5u8; K_POST * N_ACT];
        let costs = vec![3u8; cells.len()];
        let p = Plan {
            buckets: Buckets { flop: vec![3; N_FLOPS * N_COMBOS], turn: vec![[0.5; NF]; 4] },
            pre: Table::new(K_PRE, vec![9, 1 << 13 | 9], vec![4, 9], cells.clone(), costs.clone()),
            post: Table::new(K_POST, vec![1 << 31], vec![7], post_cells.clone(), post_cells),
        };
        let q = Plan::load(&p.save()).unwrap();
        assert_eq!(q.pre.cells, cells);
        assert_eq!(q.pre.costs, costs);
        assert_eq!(q.pre.keys, p.pre.keys);
        assert_eq!(q.buckets.turn[3], [0.5; NF]);
        assert_eq!(q.probs(9, 7, 0b11)[1], 1.0);
        // Una situación desconocida usa la más parecida.
        assert_eq!(q.pre.slot(2 << 13 | 9), 1);
        assert!(Plan::load(b"basura").is_err());
        let small = q.pre.pruned(5);
        assert_eq!((small.keys.len(), small.row(0, 3)[2]), (1, 13));
    }

    #[test]
    fn illegal_sizes_move_to_nearest() {
        let p = normalize(&[10, 10, 0, 20, 0, 0], 0b100010);
        assert_eq!(p, [0.0, 0.5, 0.0, 0.0, 0.0, 0.5]);
    }
}
