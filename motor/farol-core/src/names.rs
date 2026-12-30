//! Nombres de las manos en español: «pareja de reyes», «as y rey del mismo palo».

use crate::cards::{rank, suit, Card};
use crate::eval::{category, Eval};

const ONE: [&str; 13] =
    ["dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez", "jota", "reina", "rey", "as"];
const MANY: [&str; 13] =
    ["doses", "treses", "cuatros", "cincos", "seises", "sietes", "ochos", "nueves", "dieces", "jotas", "reinas", "reyes", "ases"];

/// Máscara de valores con el as también por debajo del dos, para buscar escaleras.
fn with_low_ace(mask: u32) -> u32 {
    mask << 1 | (mask >> 12 & 1)
}

/// Valor de la carta más alta de la mejor escalera, si la hay.
fn straight_top(mask: u32) -> Option<usize> {
    let m = with_low_ace(mask);
    (0..10).rev().find(|&i| m >> i & 0b11111 == 0b11111).map(|i| i + 3)
}

fn up_to(r: usize) -> String {
    let article = if ONE[r].ends_with('a') { "a la" } else { "al" };
    format!("{article} {}", ONE[r])
}

struct Shape {
    count: [u8; 13],
    by_suit: [u32; 4],
}

impl Shape {
    fn new(cards: &[Card]) -> Shape {
        let mut s = Shape { count: [0; 13], by_suit: [0; 4] };
        for &c in cards {
            s.count[rank(c) as usize] += 1;
            s.by_suit[suit(c) as usize] |= 1 << rank(c);
        }
        s
    }

    fn mask(&self) -> u32 {
        self.by_suit.iter().fold(0, |m, s| m | s)
    }

    /// Valores repetidos al menos `n` veces, de mayor a menor.
    fn sets(&self, n: u8) -> impl Iterator<Item = usize> + '_ {
        (0..13).rev().filter(move |&r| self.count[r] >= n)
    }
}

/// Nombre de la mejor jugada que hay en 5, 6 o 7 cartas.
pub fn hand_name(cards: &[Card]) -> String {
    let value = Eval::get().eval(cards);
    let s = Shape::new(cards);
    let flush = s.by_suit.iter().copied().max_by_key(|m| m.count_ones()).unwrap_or(0);
    let top = |m: u32| 31 - m.leading_zeros() as usize;
    match category(value) {
        0 => format!("carta alta, {}", ONE[top(s.mask())]),
        1 => format!("pareja de {}", MANY[s.sets(2).next().unwrap()]),
        2 => {
            let mut p = s.sets(2);
            format!("dobles parejas de {} y {}", MANY[p.next().unwrap()], MANY[p.next().unwrap()])
        }
        3 => format!("trío de {}", MANY[s.sets(3).next().unwrap()]),
        4 => format!("escalera {}", up_to(straight_top(s.mask()).unwrap())),
        5 => format!("color {}", up_to(top(flush))),
        6 => {
            let three = s.sets(3).next().unwrap();
            let two = s.sets(2).find(|&r| r != three).unwrap();
            format!("full de {} y {}", MANY[three], MANY[two])
        }
        7 => format!("póker de {}", MANY[s.sets(4).next().unwrap()]),
        _ if value == 7462 => "escalera real".into(),
        _ => format!("escalera de color {}", up_to(straight_top(flush).unwrap())),
    }
}

/// Lo que uno tiene ahora mismo: su jugada y los proyectos que le quedan por ligar.
pub fn describe(hole: [Card; 2], board: &[Card]) -> String {
    let (a, b) = (rank(hole[0]).max(rank(hole[1])) as usize, rank(hole[0]).min(rank(hole[1])) as usize);
    if board.len() < 3 {
        return if a == b {
            format!("pareja de {}", MANY[a])
        } else {
            let kind = if suit(hole[0]) == suit(hole[1]) { "del mismo palo" } else { "de distinto palo" };
            format!("{} y {} {kind}", ONE[a], ONE[b])
        };
    }
    let mut all = hole.to_vec();
    all.extend_from_slice(board);
    let s = Shape::new(&all);
    let kind = category(Eval::get().eval(&all));
    let mut parts = vec![hand_name(&all)];
    let repeated = match kind {
        1 => s.sets(2).next(),
        3 => s.sets(3).next(),
        _ => None,
    };
    if repeated.is_some_and(|r| r != a && r != b) {
        parts[0] += " de la mesa";
    }
    if board.len() < 5 {
        if kind < 5 && hole.iter().any(|&c| s.by_suit[suit(c) as usize].count_ones() == 4) {
            parts.push("proyecto de color".into());
        }
        if kind < 4 {
            match (0..13).filter(|r| straight_top(s.mask() | 1 << r).is_some()).count() {
                0 => {}
                1 => parts.push("proyecto de escalera con un hueco".into()),
                _ => parts.push("proyecto de escalera".into()),
            }
        }
    }
    let last = parts.pop().unwrap();
    if parts.is_empty() {
        last
    } else {
        format!("{} y {last}", parts.join(", "))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::cards::parse_card;

    fn cards(s: &str) -> Vec<Card> {
        s.split_whitespace().map(|x| parse_card(x).unwrap()).collect()
    }

    #[test]
    fn names() {
        for (c, name) in [
            ("Ah Kh Qh Jh Th 2c 2d", "escalera real"),
            ("9h 8h 7h 6h 5h Ah 2d", "escalera de color al nueve"),
            ("Ac Ad Ah As Kc Kd Kh", "póker de ases"),
            ("Kc Kd Kh 7s 7c 2d 2h", "full de reyes y sietes"),
            ("Kc Kd Kh 7s 7c 7d 2h", "full de reyes y sietes"),
            ("2h 5h 9h Jh Qh Ac Ad", "color a la reina"),
            ("Ac 2d 3h 4s 5c 9d Kh", "escalera al cinco"),
            ("9c Td Jh Qs 8c 2d 2h", "escalera a la reina"),
            ("7c 7d 7h Ks Qc 2d 3h", "trío de sietes"),
            ("7c 7d Kh Ks 2c 2d 3h", "dobles parejas de reyes y sietes"),
            ("Tc Td Kh Qs 2c 4d 3h", "pareja de dieces"),
            ("Tc 8d Kh Qs 2c 4d 3h", "carta alta, rey"),
        ] {
            assert_eq!(hand_name(&cards(c)), name);
        }
    }

    #[test]
    fn describes_what_you_hold() {
        for (hole, board, text) in [
            ("Ac Kd", "", "as y rey de distinto palo"),
            ("9h Th", "", "diez y nueve del mismo palo"),
            ("7c 7d", "", "pareja de sietes"),
            ("Ah Kh", "Qh 7h 2c", "carta alta, as y proyecto de color"),
            ("9c 8d", "7h 6s 2c", "carta alta, nueve y proyecto de escalera"),
            ("9c 8d", "7h 5s 2c", "carta alta, nueve y proyecto de escalera con un hueco"),
            ("9h 8h", "7h 6h 9c", "pareja de nueves, proyecto de color y proyecto de escalera"),
            ("Ac 3d", "7h 7s 2c Kd", "pareja de sietes de la mesa"),
            ("Ac 7d", "7h 7s 2c", "trío de sietes"),
            ("Ah Kh", "Qh 7h 2c 2d 3s", "pareja de doses de la mesa"),
        ] {
            let h = cards(hole);
            assert_eq!(describe([h[0], h[1]], &cards(board)), text);
        }
    }
}
