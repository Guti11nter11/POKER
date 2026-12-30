//! Abstracción de cartas: agrupa las manos por fuerza actual y potencial de mejora.
//!
//! En el river la fuerza es exacta: qué fracción de las manos rivales posibles gana.
//! En el flop y el turn se mira la distribución de esa fuerza sobre todas las cartas
//! que faltan, y se agrupa con k-medias. Así, un proyecto de color y una pareja media
//! con la misma probabilidad de ganar caen en grupos distintos, porque se juegan distinto.

use crate::cards::{Card, COMBOS, N_COMBOS};
use crate::eval::Eval;
use std::sync::OnceLock;

/// Filas por situación postflop (el river usa menos).
pub const K_POST: usize = 64;
pub const K_RIVER: usize = 48;
/// Marca de combinación imposible (choca con el tablero).
pub const DEAD: u8 = 255;
pub const DEAD_HS: u16 = u16::MAX;
/// La fuerza en el river se guarda como `2 * manos que gana + empates`, de 0 a 1980 (990 manos rivales).
pub const HS_MAX: usize = 1980;

/// Umbrales de fuerza con los que se resume la distribución; más finos arriba, donde se decide más dinero.
const THRESHOLDS: [f32; NF] = [0.10, 0.25, 0.40, 0.52, 0.63, 0.73, 0.82, 0.89, 0.94, 0.975];
pub const NF: usize = 10;
pub type Feature = [f32; NF];

struct Luts {
    bin: [u8; HS_MAX + 1],
    river: [u8; HS_MAX + 1],
}

/// (límite superior, grupos en el tramo) en el river: resolución creciente hacia las mejores manos.
const RIVER_SPANS: [(f32, u8); 5] = [(0.50, 12), (0.80, 12), (0.92, 8), (0.98, 8), (1.0, 8)];

/// Fuerza (0 a 1) en el centro de un grupo del river.
pub fn river_level(row: usize) -> f32 {
    let (mut lo, mut base) = (0.0, 0);
    for (hi, k) in RIVER_SPANS {
        if row < base + k as usize {
            return lo + (hi - lo) * ((row - base) as f32 + 0.5) / k as f32;
        }
        lo = hi;
        base += k as usize;
    }
    1.0
}

fn luts() -> &'static Luts {
    static L: OnceLock<Luts> = OnceLock::new();
    L.get_or_init(|| {
        let mut l = Luts { bin: [0; HS_MAX + 1], river: [0; HS_MAX + 1] };
        for h in 0..=HS_MAX {
            let x = h as f32 / HS_MAX as f32;
            l.bin[h] = THRESHOLDS.iter().filter(|&&t| x >= t).count() as u8;
            let (mut lo, mut base) = (0.0f32, 0);
            for (hi, k) in RIVER_SPANS {
                if x < hi || hi == 1.0 {
                    l.river[h] = base + (((x - lo) / (hi - lo) * k as f32) as u8).min(k - 1);
                    break;
                }
                lo = hi;
                base += k;
            }
        }
        l
    })
}

/// Fuerza exacta en el river de las 1326 manos contra una mano rival al azar, a partir de `Eval::rank_all`.
pub fn river_strength(ranks: &[u16; N_COMBOS], out: &mut [u16; N_COMBOS]) {
    // Ordena por valor (radix de dos pasadas) y recorre los grupos de empate,
    // descontando las manos rivales que comparten carta con la propia.
    let mut a = [(0u16, 0u16); N_COMBOS];
    let mut b = [(0u16, 0u16); N_COMBOS];
    let mut n = 0;
    let mut lo = [0u16; 128];
    let mut hi = [0u16; 64];
    for (i, &r) in ranks.iter().enumerate() {
        if r == 0 {
            out[i] = DEAD_HS;
            continue;
        }
        a[n] = (r, i as u16);
        lo[(r & 127) as usize] += 1;
        hi[(r >> 7) as usize] += 1;
        n += 1;
    }
    let prefix = |c: &mut [u16]| {
        let mut s = 0;
        for x in c {
            let k = *x;
            *x = s;
            s += k;
        }
    };
    prefix(&mut lo);
    prefix(&mut hi);
    for &x in &a[..n] {
        let k = &mut lo[(x.0 & 127) as usize];
        b[*k as usize] = x;
        *k += 1;
    }
    for &x in &b[..n] {
        let k = &mut hi[(x.0 >> 7) as usize];
        a[*k as usize] = x;
        *k += 1;
    }
    let mut less = 0u32;
    let mut less_card = [0u32; 52];
    let mut i = 0;
    while i < n {
        let r = a[i].0;
        let mut j = i;
        let mut group_card = [0u32; 52];
        while j < n && a[j].0 == r {
            let c = COMBOS[a[j].1 as usize];
            group_card[c[0] as usize] += 1;
            group_card[c[1] as usize] += 1;
            j += 1;
        }
        let g = (j - i) as u32;
        for x in &a[i..j] {
            let c = COMBOS[x.1 as usize];
            let (c0, c1) = (c[0] as usize, c[1] as usize);
            let win = less - less_card[c0] - less_card[c1];
            let tie = g + 1 - group_card[c0] - group_card[c1];
            out[x.1 as usize] = (2 * win + tie) as u16;
        }
        less += g;
        for c in 0..52 {
            less_card[c] += group_card[c];
        }
        i = j;
    }
}

pub fn river_buckets(hs: &[u16; N_COMBOS], out: &mut [u8; N_COMBOS]) {
    let l = &luts().river;
    for (o, &h) in out.iter_mut().zip(hs) {
        *o = if h == DEAD_HS { DEAD } else { l[h as usize] };
    }
}

/// Acumula en cuántos finales la mano cae en cada tramo de fuerza.
pub struct Histogram {
    counts: Vec<[u16; NF + 1]>,
}

impl Default for Histogram {
    fn default() -> Self {
        Histogram { counts: vec![[0; NF + 1]; N_COMBOS] }
    }
}

impl Histogram {
    #[inline]
    pub fn add(&mut self, hs: &[u16; N_COMBOS]) {
        let bin = &luts().bin;
        for (c, &h) in self.counts.iter_mut().zip(hs) {
            if h != DEAD_HS {
                c[bin[h as usize] as usize] += 1;
            }
        }
    }

    /// Distribución acumulada: probabilidad de quedar por debajo de cada umbral. `None` si la mano es imposible.
    #[inline]
    pub fn feature(&self, combo: usize) -> Option<Feature> {
        let c = &self.counts[combo];
        let total: u32 = c.iter().map(|&x| x as u32).sum();
        if total == 0 {
            return None;
        }
        let inv = 1.0 / total as f32;
        let mut f = [0.0; NF];
        let mut s = 0;
        for k in 0..NF {
            s += c[k] as u32;
            f[k] = s as f32 * inv;
        }
        Some(f)
    }
}

/// Fuerza media (0 a 1) que resume una distribución; sirve para ordenar grupos y para explicaciones.
pub fn mean_strength(f: &Feature) -> f32 {
    let mut lo = 0.0;
    let mut m = 0.0;
    let mut prev = 0.0;
    for k in 0..=NF {
        let (hi, cdf) = if k < NF { (THRESHOLDS[k], f[k]) } else { (1.0, 1.0) };
        m += (cdf - prev) * (lo + hi) * 0.5;
        lo = hi;
        prev = cdf;
    }
    m
}

pub fn nearest(centroids: &[Feature], f: &Feature) -> usize {
    let mut best = (f32::MAX, 0);
    for (k, c) in centroids.iter().enumerate() {
        let mut d = 0.0;
        for i in 0..NF {
            let x = c[i] - f[i];
            d += x * x;
        }
        if d < best.0 {
            best = (d, k);
        }
    }
    best.1
}

/// Reduce los 22.100 flops a los 1755 esencialmente distintos (los palos son intercambiables).
pub struct FlopIndex {
    /// Para cada trío de cartas: flop canónico y permutación de palos que lleva hasta él.
    map: Vec<(u16, u8)>,
    pub canon: Vec<[Card; 3]>,
    /// Cuántos flops reales representa cada canónico.
    pub weight: Vec<u8>,
}

pub const PERMS: [[u8; 4]; 24] = {
    let mut out = [[0u8; 4]; 24];
    let (mut n, mut a) = (0, 0);
    while a < 4 {
        let mut b = 0;
        while b < 4 {
            let mut c = 0;
            while c < 4 {
                if a != b && a != c && b != c {
                    out[n] = [a, b, c, 6 - a - b - c];
                    n += 1;
                }
                c += 1;
            }
            b += 1;
        }
        a += 1;
    }
    out
};

#[inline(always)]
pub fn permute(c: Card, perm: &[u8; 4]) -> Card {
    c & !3 | perm[(c & 3) as usize]
}

fn triple_index(f: [Card; 3]) -> usize {
    let (a, b, c) = (f[0] as usize, f[1] as usize, f[2] as usize);
    c * (c - 1) * (c - 2) / 6 + b * (b - 1) / 2 + a
}

fn sorted3(mut f: [Card; 3]) -> [Card; 3] {
    f.sort_unstable();
    f
}

impl FlopIndex {
    pub fn get() -> &'static FlopIndex {
        static F: OnceLock<FlopIndex> = OnceLock::new();
        F.get_or_init(|| {
            let mut map = vec![(0u16, 0u8); 22_100];
            let mut canon: Vec<[Card; 3]> = Vec::with_capacity(1755);
            let mut weight = Vec::with_capacity(1755);
            for c in 2..52u8 {
                for b in 1..c {
                    for a in 0..b {
                        let me = triple_index([a, b, c]);
                        let (best, perm) = (0..24)
                            .map(|p| (triple_index(sorted3([a, b, c].map(|x| permute(x, &PERMS[p])))), p))
                            .min()
                            .unwrap();
                        let id = if best == me {
                            canon.push([a, b, c]);
                            weight.push(0u8);
                            canon.len() - 1
                        } else {
                            // El canónico es el menor de su clase en este mismo orden: ya se ha visto.
                            map[best].0 as usize
                        };
                        weight[id] += 1;
                        map[me] = (id as u16, perm as u8);
                    }
                }
            }
            FlopIndex { map, canon, weight }
        })
    }

    pub fn lookup(&self, flop: [Card; 3]) -> (usize, &'static [u8; 4]) {
        let (id, p) = self.map[triple_index(sorted3(flop))];
        (id as usize, &PERMS[p as usize])
    }
}

/// Tablas de agrupación entrenadas: grupo de cada mano en cada flop, y centros para el turn.
pub struct Buckets {
    /// `[flop canónico][combinación]`
    pub flop: Vec<u8>,
    pub turn: Vec<Feature>,
}

impl Buckets {
    pub fn flop_buckets(&self, flop: [Card; 3], out: &mut [u8; N_COMBOS]) {
        let (id, perm) = FlopIndex::get().lookup(flop);
        let row = &self.flop[id * N_COMBOS..(id + 1) * N_COMBOS];
        for (o, c) in out.iter_mut().zip(COMBOS.iter()) {
            *o = row[crate::cards::combo_index(permute(c[0], perm), permute(c[1], perm))];
        }
    }

    /// Agrupa las 1326 manos en un turn mirando los 48 rivers.
    pub fn turn_buckets(&self, ev: &Eval, board: [Card; 4], out: &mut [u8; N_COMBOS]) {
        self.assign_turn(&turn_histogram(ev, board), out);
    }

    pub fn assign_turn(&self, h: &Histogram, out: &mut [u8; N_COMBOS]) {
        for (i, o) in out.iter_mut().enumerate() {
            *o = h.feature(i).map_or(DEAD, |f| nearest(&self.turn, &f) as u8);
        }
    }
}

pub fn turn_histogram(ev: &Eval, board: [Card; 4]) -> Histogram {
    let mut h = Histogram::default();
    let (mut ranks, mut hs) = ([0u16; N_COMBOS], [0u16; N_COMBOS]);
    for r in 0..52u8 {
        if !board.contains(&r) {
            ev.rank_all(&[board[0], board[1], board[2], board[3], r], &mut ranks);
            river_strength(&ranks, &mut hs);
            h.add(&hs);
        }
    }
    h
}

pub fn flop_histogram(ev: &Eval, flop: [Card; 3]) -> Histogram {
    let mut h = Histogram::default();
    let (mut ranks, mut hs) = ([0u16; N_COMBOS], [0u16; N_COMBOS]);
    for t in 1..52u8 {
        for r in 0..t {
            if !flop.contains(&t) && !flop.contains(&r) {
                ev.rank_all(&[flop[0], flop[1], flop[2], t, r], &mut ranks);
                river_strength(&ranks, &mut hs);
                h.add(&hs);
            }
        }
    }
    h
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cards::{cards_mask, COMBO_MASK};
    use crate::rng::Rng;

    #[test]
    fn river_strength_matches_brute_force() {
        let ev = Eval::get();
        let mut rng = Rng::new(3);
        let (mut ranks, mut hs) = ([0u16; N_COMBOS], [0u16; N_COMBOS]);
        for _ in 0..20 {
            let mut dead = 0;
            let mut b = [0u8; 5];
            rng.deal(&mut dead, &mut b);
            ev.rank_all(&b, &mut ranks);
            river_strength(&ranks, &mut hs);
            for i in (0..N_COMBOS).step_by(7) {
                if ranks[i] == 0 {
                    assert_eq!(hs[i], DEAD_HS);
                    continue;
                }
                let mut v = 0;
                let mut n = 0;
                for j in 0..N_COMBOS {
                    if ranks[j] != 0 && COMBO_MASK[i] & COMBO_MASK[j] == 0 {
                        n += 1;
                        v += match ranks[i].cmp(&ranks[j]) {
                            std::cmp::Ordering::Greater => 2,
                            std::cmp::Ordering::Equal => 1,
                            _ => 0,
                        };
                    }
                }
                assert_eq!((n, hs[i]), (990, v));
            }
        }
    }

    #[test]
    fn flops_reduce_to_1755() {
        let f = FlopIndex::get();
        assert_eq!(f.canon.len(), 1755);
        assert_eq!(f.weight.iter().map(|&w| w as u32).sum::<u32>(), 22_100);
        let mut rng = Rng::new(5);
        for _ in 0..2000 {
            let mut dead = 0;
            let mut b = [0u8; 3];
            rng.deal(&mut dead, &mut b);
            let (id, perm) = f.lookup(b);
            assert_eq!(cards_mask(&b.map(|c| permute(c, perm))), cards_mask(&f.canon[id]));
        }
    }
}
