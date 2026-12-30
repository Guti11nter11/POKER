//! Cartas, las 1326 combinaciones de dos cartas y las 169 clases preflop.
//!
//! Una carta es un `u8` de 0 a 51: `rango * 4 + palo`, con rango 0 = dos … 12 = as
//! y palo 0 = tréboles, 1 = diamantes, 2 = corazones, 3 = picas.

pub type Card = u8;

pub const N_COMBOS: usize = 1326;
pub const RANK_CHARS: &[u8; 13] = b"23456789TJQKA";
pub const SUIT_CHARS: &[u8; 4] = b"cdhs";

#[inline(always)]
pub const fn rank(c: Card) -> u8 {
    c >> 2
}

#[inline(always)]
pub const fn suit(c: Card) -> u8 {
    c & 3
}

#[inline(always)]
pub const fn make_card(rank: u8, suit: u8) -> Card {
    rank * 4 + suit
}

/// Índice de la combinación {a, b}, con a != b, en 0..1326.
#[inline(always)]
pub const fn combo_index(a: Card, b: Card) -> usize {
    let (lo, hi) = if a < b { (a as usize, b as usize) } else { (b as usize, a as usize) };
    hi * (hi - 1) / 2 + lo
}

/// Clase preflop en 0..169: `x * 13 + y`; x > y del mismo palo, x < y de distinto palo, x = y pareja.
#[inline(always)]
pub const fn class169(a: Card, b: Card) -> usize {
    let (ra, rb) = (rank(a) as usize, rank(b) as usize);
    let (hi, lo) = if ra > rb { (ra, rb) } else { (rb, ra) };
    if suit(a) == suit(b) {
        hi * 13 + lo
    } else {
        lo * 13 + hi
    }
}

const fn build_combos() -> [[Card; 2]; N_COMBOS] {
    let mut out = [[0u8; 2]; N_COMBOS];
    let mut hi = 1u8;
    while hi < 52 {
        let mut lo = 0u8;
        while lo < hi {
            out[combo_index(lo, hi)] = [lo, hi];
            lo += 1;
        }
        hi += 1;
    }
    out
}

const fn build_masks() -> [u64; N_COMBOS] {
    let mut out = [0u64; N_COMBOS];
    let mut i = 0;
    while i < N_COMBOS {
        out[i] = (1u64 << COMBOS[i][0]) | (1u64 << COMBOS[i][1]);
        i += 1;
    }
    out
}

const fn build_classes() -> [u8; N_COMBOS] {
    let mut out = [0u8; N_COMBOS];
    let mut i = 0;
    while i < N_COMBOS {
        out[i] = class169(COMBOS[i][0], COMBOS[i][1]) as u8;
        i += 1;
    }
    out
}

/// Las dos cartas de cada combinación (la menor primero).
pub static COMBOS: [[Card; 2]; N_COMBOS] = build_combos();
/// Máscara de 52 bits de cada combinación.
pub static COMBO_MASK: [u64; N_COMBOS] = build_masks();
/// Clase 169 de cada combinación.
pub static COMBO_CLASS: [u8; N_COMBOS] = build_classes();

/// Nombre habitual de la clase: `AKs`, `T9o`, `77`.
pub fn class_name(class: usize) -> String {
    let (x, y) = (class / 13, class % 13);
    let (hi, lo) = (x.max(y), x.min(y));
    let mut s = String::with_capacity(3);
    s.push(RANK_CHARS[hi] as char);
    s.push(RANK_CHARS[lo] as char);
    if x > y {
        s.push('s');
    } else if x < y {
        s.push('o');
    }
    s
}

/// Cuántas combinaciones tiene la clase: 6 las parejas, 4 del mismo palo, 12 de distinto palo.
pub const fn class_combos(class: usize) -> u32 {
    let (x, y) = (class / 13, class % 13);
    if x == y {
        6
    } else if x > y {
        4
    } else {
        12
    }
}

pub fn card_str(c: Card) -> String {
    let mut s = String::with_capacity(2);
    s.push(RANK_CHARS[rank(c) as usize] as char);
    s.push(SUIT_CHARS[suit(c) as usize] as char);
    s
}

/// Acepta `As`, `Td`, `10d`, `qh` y también los símbolos ♠ ♥ ♦ ♣.
pub fn parse_card(s: &str) -> Option<Card> {
    let s = s.trim();
    let suit_ch = s.chars().last()?;
    let rank_part = &s[..s.len() - suit_ch.len_utf8()];
    let r = match rank_part.to_ascii_uppercase().as_str() {
        "10" | "T" => 8,
        "J" => 9,
        "Q" => 10,
        "K" => 11,
        "A" | "1" => 12,
        d if d.len() == 1 => {
            let v = d.as_bytes()[0];
            if !(b'2'..=b'9').contains(&v) {
                return None;
            }
            v - b'2'
        }
        _ => return None,
    };
    let p = match suit_ch {
        'c' | 'C' | '♣' | '♧' => 0,
        'd' | 'D' | '♦' | '♢' => 1,
        'h' | 'H' | '♥' | '♡' => 2,
        's' | 'S' | '♠' | '♤' => 3,
        _ => return None,
    };
    Some(make_card(r, p))
}

pub fn cards_mask(cards: &[Card]) -> u64 {
    cards.iter().fold(0, |m, &c| m | 1 << c)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn combos_are_a_bijection() {
        for (i, c) in COMBOS.iter().enumerate() {
            assert!(c[0] < c[1]);
            assert_eq!(combo_index(c[0], c[1]), i);
            assert_eq!(combo_index(c[1], c[0]), i);
        }
    }

    #[test]
    fn classes_cover_all_combos() {
        let mut count = [0u32; 169];
        for &c in COMBO_CLASS.iter() {
            count[c as usize] += 1;
        }
        for (k, &n) in count.iter().enumerate() {
            assert_eq!(n, class_combos(k), "{}", class_name(k));
        }
    }

    #[test]
    fn parses_and_prints() {
        for c in 0..52u8 {
            assert_eq!(parse_card(&card_str(c)), Some(c));
        }
        assert_eq!(parse_card("10♥"), parse_card("Th"));
        assert_eq!(parse_card("1h"), parse_card("Ah"));
        assert_eq!(parse_card("Zh"), None);
        assert_eq!(parse_card("0h"), None);
        assert_eq!(parse_card(""), None);
        assert_eq!(class_name(class169(parse_card("Kd").unwrap(), parse_card("Ad").unwrap())), "AKs");
        assert_eq!(class_name(class169(parse_card("Kd").unwrap(), parse_card("Ac").unwrap())), "AKo");
    }
}
