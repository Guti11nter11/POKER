//! Evaluador de manos de 5, 6 y 7 cartas.
//!
//! Devuelve un valor de 1 a 7462 (mayor es mejor): una posición por cada clase de
//! mano distinta del póker. La parte sin color se resuelve con un hash perfecto
//! sobre la suma `5^rango`, que identifica cada multiconjunto de rangos; el color,
//! con una tabla indexada por la máscara de 13 bits del palo.

use crate::cards::{rank, suit, Card, COMBOS, N_COMBOS};
use std::sync::OnceLock;

/// Suma que identifica un multiconjunto de rangos: cada rango aparece como mucho 4 veces.
pub const RANK_KEY: [u32; 13] = {
    let mut k = [1u32; 13];
    let mut i = 1;
    while i < 13 {
        k[i] = k[i - 1] * 5;
        i += 1;
    }
    k
};

const BUCKET_BITS: u32 = 14;
const TABLE_BITS: u32 = 17;

pub struct Eval {
    mult: u64,
    disp: Box<[u32]>,
    table: Box<[u16]>,
    flush: Box<[u16]>,
}

/// Mejor jugada de cinco cartas a partir de cuántas hay de cada rango, como entero comparable.
fn strength_from_counts(counts: &[u8; 13]) -> u32 {
    let mut mask = 0u32;
    let (mut quads, mut trips, mut pairs) = (Vec::new(), Vec::new(), Vec::new());
    for r in (0..13).rev() {
        if counts[r] > 0 {
            mask |= 1 << r;
        }
        match counts[r] {
            4 => quads.push(r as u32),
            3 => trips.push(r as u32),
            2 => pairs.push(r as u32),
            _ => {}
        }
    }
    let top = |exclude: &[u32], n: usize| -> u32 {
        let mut v = 0;
        let mut taken = 0;
        for r in (0..13u32).rev() {
            if taken == n {
                break;
            }
            if mask >> r & 1 == 1 && !exclude.contains(&r) {
                v = v * 13 + r;
                taken += 1;
            }
        }
        v
    };
    let cat = |c: u32, v: u32| (c << 20) | v;
    if let Some(&q) = quads.first() {
        return cat(7, q * 13 + top(&[q], 1));
    }
    if let Some(&t) = trips.first() {
        let pair = trips.get(1).into_iter().chain(pairs.first()).max();
        if let Some(&p) = pair {
            return cat(6, t * 13 + p);
        }
    }
    if let Some(s) = straight_high(mask) {
        return cat(4, s);
    }
    if let Some(&t) = trips.first() {
        return cat(3, t * 169 + top(&[t], 2));
    }
    if pairs.len() >= 2 {
        let (a, b) = (pairs[0], pairs[1]);
        return cat(2, (a * 13 + b) * 13 + top(&[a, b], 1));
    }
    if let Some(&p) = pairs.first() {
        return cat(1, p * 2197 + top(&[p], 3));
    }
    cat(0, top(&[], 5))
}

/// Carta alta de la escalera (el cinco en A-2-3-4-5), si la hay.
fn straight_high(mask: u32) -> Option<u32> {
    let m = mask << 1 | (mask >> 12 & 1);
    (0..10u32).rev().find(|&i| m >> i & 0b11111 == 0b11111).map(|i| i + 3)
}

fn strength_flush(mask: u32) -> u32 {
    if let Some(s) = straight_high(mask) {
        return (8 << 20) | s;
    }
    let mut v = 0;
    let mut taken = 0;
    for r in (0..13u32).rev() {
        if taken < 5 && mask >> r & 1 == 1 {
            v = v * 13 + r;
            taken += 1;
        }
    }
    (5 << 20) | v
}

fn for_each_multiset(size: usize, f: &mut impl FnMut(&[u8; 13])) {
    fn rec(r: usize, left: usize, counts: &mut [u8; 13], f: &mut impl FnMut(&[u8; 13])) {
        if r == 13 {
            if left == 0 {
                f(counts);
            }
            return;
        }
        for k in 0..=left.min(4) {
            counts[r] = k as u8;
            rec(r + 1, left - k, counts, f);
        }
        counts[r] = 0;
    }
    rec(0, size, &mut [0; 13], f);
}

impl Eval {
    /// Tablas compartidas; se construyen una sola vez (unos milisegundos).
    pub fn get() -> &'static Eval {
        static T: OnceLock<Eval> = OnceLock::new();
        T.get_or_init(Eval::build)
    }

    fn build() -> Eval {
        // 1) Orden total de las 7462 clases de cinco cartas.
        let mut classes: Vec<u32> = Vec::with_capacity(7462);
        for_each_multiset(5, &mut |c| classes.push(strength_from_counts(c)));
        for m in 0u32..8192 {
            if m.count_ones() == 5 {
                classes.push(strength_flush(m));
            }
        }
        classes.sort_unstable();
        classes.dedup();
        assert_eq!(classes.len(), 7462);
        let dense = |s: u32| (classes.binary_search(&s).expect("clase conocida") + 1) as u16;

        // 2) Color: mejor jugada con cinco o más cartas de un palo.
        let flush: Box<[u16]> = (0u32..8192)
            .map(|m| if m.count_ones() >= 5 { dense(strength_flush(m)) } else { 0 })
            .collect();

        // 3) Resto: hash perfecto por desplazamiento.
        let mut entries: Vec<(u32, u16)> = Vec::with_capacity(73_775);
        for size in 5..=7 {
            for_each_multiset(size, &mut |c| {
                let key = (0..13).map(|r| c[r] as u32 * RANK_KEY[r]).sum();
                entries.push((key, dense(strength_from_counts(c))));
            });
        }
        let mut mult = 0x9E37_79B9_7F4A_7C15u64;
        loop {
            if let Some((disp, table)) = Self::try_hash(&entries, mult) {
                return Eval { mult, disp, table, flush };
            }
            mult = mult.wrapping_mul(0xD134_2543_DE82_EF95).wrapping_add(2) | 1;
        }
    }

    fn split(mult: u64, key: u32) -> (usize, usize) {
        let h = (key as u64).wrapping_mul(mult);
        let b = (h >> (64 - BUCKET_BITS)) as usize;
        let i = (h >> (64 - BUCKET_BITS - TABLE_BITS)) as usize & ((1 << TABLE_BITS) - 1);
        (b, i)
    }

    #[allow(clippy::type_complexity)]
    fn try_hash(entries: &[(u32, u16)], mult: u64) -> Option<(Box<[u32]>, Box<[u16]>)> {
        let mut buckets: Vec<Vec<(usize, u16)>> = vec![Vec::new(); 1 << BUCKET_BITS];
        for &(k, v) in entries {
            let (b, i) = Self::split(mult, k);
            if buckets[b].iter().any(|&(j, _)| j == i) {
                return None;
            }
            buckets[b].push((i, v));
        }
        let mut order: Vec<usize> = (0..buckets.len()).collect();
        order.sort_by_key(|&b| std::cmp::Reverse(buckets[b].len()));
        let mut table = vec![0u16; 1 << TABLE_BITS];
        let mut disp = vec![0u32; 1 << BUCKET_BITS];
        for b in order {
            if buckets[b].is_empty() {
                break;
            }
            let d = (0..1usize << TABLE_BITS).find(|d| buckets[b].iter().all(|&(i, _)| table[i ^ d] == 0))?;
            disp[b] = d as u32;
            for &(i, v) in &buckets[b] {
                table[i ^ d] = v;
            }
        }
        Some((disp.into(), table.into()))
    }

    /// Valor de un multiconjunto de rangos (sin color) dado como suma de `RANK_KEY`.
    #[inline(always)]
    pub fn by_key(&self, key: u32) -> u16 {
        let (b, i) = Self::split(self.mult, key);
        // Los índices caben siempre: `split` los recorta al tamaño exacto de las tablas.
        self.table[(i ^ self.disp[b] as usize) & ((1 << TABLE_BITS) - 1)]
    }

    #[inline(always)]
    pub fn by_flush(&self, mask: u32) -> u16 {
        self.flush[(mask & 8191) as usize]
    }

    /// Evalúa de 5 a 7 cartas.
    #[inline]
    pub fn eval(&self, cards: &[Card]) -> u16 {
        debug_assert!((5..=7).contains(&cards.len()));
        let mut key = 0;
        let mut suits = [0u32; 4];
        for &c in cards {
            key += RANK_KEY[rank(c) as usize];
            suits[suit(c) as usize] |= 1 << rank(c);
        }
        for m in suits {
            if m.count_ones() >= 5 {
                // Con 7 cartas, si hay color no puede haber póker ni full.
                return self.by_flush(m);
            }
        }
        self.by_key(key)
    }

    /// Evalúa las 1326 combinaciones sobre un tablero de cinco cartas.
    /// Las que chocan con el tablero quedan a 0.
    pub fn rank_all(&self, board: &[Card; 5], out: &mut [u16; N_COMBOS]) {
        let mut key = 0;
        let mut masks = [0u32; 4];
        let mut dead = 0u64;
        for &c in board {
            key += RANK_KEY[rank(c) as usize];
            masks[suit(c) as usize] |= 1 << rank(c);
            dead |= 1 << c;
        }
        let fs = (0..4).find(|&s| masks[s].count_ones() >= 3);
        for hi in 1..52u8 {
            let base = hi as usize * (hi as usize - 1) / 2;
            if dead >> hi & 1 == 1 {
                out[base..base + hi as usize].fill(0);
                continue;
            }
            let khi = key + RANK_KEY[rank(hi) as usize];
            for lo in 0..hi {
                out[base + lo as usize] =
                    if dead >> lo & 1 == 1 { 0 } else { self.by_key(khi + RANK_KEY[rank(lo) as usize]) };
            }
        }
        if let Some(s) = fs {
            let bm = masks[s];
            let need = 5 - bm.count_ones() as i32;
            for (i, c) in COMBOS.iter().enumerate() {
                let (a, b) = (suit(c[0]) as usize == s, suit(c[1]) as usize == s);
                if out[i] == 0 || (a as i32 + b as i32) < need {
                    continue;
                }
                let mut m = bm;
                if a {
                    m |= 1 << rank(c[0]);
                }
                if b {
                    m |= 1 << rank(c[1]);
                }
                out[i] = self.by_flush(m);
            }
        }
    }
}

/// Categoría de 0 (carta alta) a 8 (escalera de color).
pub fn category(value: u16) -> u8 {
    match value {
        0..=1277 => 0,
        1278..=4137 => 1,
        4138..=4995 => 2,
        4996..=5853 => 3,
        5854..=5863 => 4,
        5864..=7140 => 5,
        7141..=7296 => 6,
        7297..=7452 => 7,
        _ => 8,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cards::parse_card;
    use crate::rng::Rng;

    fn ev(s: &str) -> u16 {
        let c: Vec<Card> = s.split_whitespace().map(|x| parse_card(x).unwrap()).collect();
        Eval::get().eval(&c)
    }

    #[test]
    fn hand_order() {
        let order = [
            "7c 5d 4h 3s 2c",
            "Ac Kd Qh Js 9c",
            "2c 2d 5h 4s 3c",
            "Ac Ad Kh Qs Jc",
            "2c 2d 3h 3s 4c",
            "Ac Ad Kh Ks Qc",
            "2c 2d 2h 4s 3c",
            "5c 4d 3h 2s Ac",
            "Ac Kd Qh Js Tc",
            "7c 5c 4c 3c 2c",
            "2c 2d 2h 3s 3c",
            "Ac Ad Ah Ks Kc",
            "2c 2d 2h 2s 3c",
            "5c 4c 3c 2c Ac",
            "Ac Kc Qc Jc Tc",
        ];
        let v: Vec<u16> = order.iter().map(|h| ev(h)).collect();
        assert!(v.windows(2).all(|w| w[0] < w[1]), "{v:?}");
        assert_eq!((v[0], v[14]), (1, 7462));
    }

    /// Frecuencias exactas de las 133.784.560 manos de siete cartas.
    #[test]
    fn seven_card_frequencies() {
        let e = Eval::get();
        let mut count = [0u64; 9];
        let mut keys = [0u32; 8];
        let mut suits = [[0u32; 4]; 8];
        #[allow(clippy::too_many_arguments)]
        fn rec(e: &Eval, start: u8, depth: usize, keys: &mut [u32; 8], suits: &mut [[u32; 4]; 8], count: &mut [u64; 9]) {
            if depth == 7 {
                let v = match suits[7].iter().find(|m| m.count_ones() >= 5) {
                    Some(&m) => e.by_flush(m),
                    None => e.by_key(keys[7]),
                };
                count[category(v) as usize] += 1;
                return;
            }
            for c in start..=(52 - (7 - depth) as u8) {
                keys[depth + 1] = keys[depth] + RANK_KEY[rank(c) as usize];
                suits[depth + 1] = suits[depth];
                suits[depth + 1][suit(c) as usize] |= 1 << rank(c);
                rec(e, c + 1, depth + 1, keys, suits, count);
            }
        }
        rec(e, 0, 0, &mut keys, &mut suits, &mut count);
        assert_eq!(
            count,
            [23_294_460, 58_627_800, 31_433_400, 6_461_620, 6_180_020, 4_047_644, 3_473_184, 224_848, 41_584]
        );
    }

    #[test]
    fn rank_all_matches_eval() {
        let e = Eval::get();
        let mut rng = Rng::new(7);
        let mut out = [0u16; N_COMBOS];
        for _ in 0..300 {
            let mut dead = 0;
            let mut b = [0u8; 5];
            rng.deal(&mut dead, &mut b);
            e.rank_all(&b, &mut out);
            for (i, c) in COMBOS.iter().enumerate() {
                if dead >> c[0] & 1 == 1 || dead >> c[1] & 1 == 1 {
                    assert_eq!(out[i], 0);
                } else {
                    assert_eq!(out[i], e.eval(&[b[0], b[1], b[2], b[3], b[4], c[0], c[1]]));
                }
            }
        }
    }
}
