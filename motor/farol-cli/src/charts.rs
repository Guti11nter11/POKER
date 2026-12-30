//! Muestra en texto qué manos juega el plan en situaciones preflop conocidas.

use farol_core::cards::{class_combos, class_name};
use farol_core::ctx::{context, options, A_CALL, A_FOLD, A_SMALL, N_ACT};
use farol_core::game::{Act, State};
use farol_core::plan::Plan;

/// Mesa de `n` con `bb` ciegas por jugador, botón en el 0, tras aplicar `line` (f, c, r = subida pequeña, a = all-in).
pub fn spot(n: usize, bb: i32, line: &str) -> State {
    let mut s = State::new(&vec![bb * 100; n], 0, 50, 100, 0, 0);
    for ch in line.chars() {
        let o = options(&s, 1.0);
        s.apply(match ch {
            'f' => Act::Fold,
            'c' => o.act(A_CALL),
            'r' => o.act(if o.has(A_SMALL) { A_SMALL } else { 5 }),
            'a' => o.act(5),
            _ => panic!("acción desconocida {ch}"),
        });
    }
    s
}

/// Porcentaje de manos que hace cada acción.
pub fn frequencies(plan: &Plan, s: &State) -> [f32; N_ACT] {
    let (key, o) = (context(s), options(s, 1.0));
    let mut f = [0.0; N_ACT];
    for c in 0..169 {
        let p = plan.probs(key, c, o.mask);
        for a in 0..N_ACT {
            f[a] += p[a] * class_combos(c) as f32 / 13.26;
        }
    }
    f
}

pub fn summary(plan: &Plan) {
    println!("{:<34} {:>7} {:>7} {:>7} {:>7} {:>7}  tabla", "situación", "tirar", "pagar", "subir", "subir+", "all-in");
    for (name, n, bb, line) in [
        ("UTG de 9, 100 bb", 9, 100, ""),
        ("UTG de 6, 100 bb", 6, 100, ""),
        ("CO de 6, 100 bb", 6, 100, "ff"),
        ("Botón de 6, 100 bb", 6, 100, "fff"),
        ("Ciega pequeña de 6, 100 bb", 6, 100, "ffff"),
        ("Ciega grande vs botón", 6, 100, "fffrf"),
        ("Ciega grande vs UTG", 6, 100, "rffff"),
        ("Botón vs subida de UTG", 6, 100, "rff"),
        ("UTG ante resubida del botón", 6, 100, "rffrff"),
        ("Botón tras 2 que solo pagan", 6, 100, "ccf"),
        ("Mano a mano, botón 100 bb", 2, 100, ""),
        ("Mano a mano, ciega vs subida", 2, 100, "r"),
        ("Mano a mano, botón 10 bb", 2, 10, ""),
        ("Mano a mano, ciega vs all-in 10 bb", 2, 10, "a"),
        ("Botón de 6, 10 bb", 6, 10, "fff"),
        ("UTG de 9, 10 bb", 9, 10, ""),
    ] {
        let s = spot(n, bb, line);
        let f = frequencies(plan, &s);
        println!(
            "{:<34} {:>6.1}% {:>6.1}% {:>6.1}% {:>6.1}% {:>6.1}%  {}",
            name,
            f[0],
            f[1],
            f[2],
            f[3] + f[4],
            f[5],
            if plan.pre.is_trained(context(&s)) { "sí" } else { "aproximada" }
        );
    }
}

/// Rejilla 13×13: porcentaje de veces que cada mano no se tira.
pub fn grid(plan: &Plan, n: usize, bb: i32, line: &str) {
    let s = spot(n, bb, line);
    let (key, o) = (context(&s), options(&s, 1.0));
    for i in (0..13).rev() {
        let row: Vec<String> = (0..13)
            .rev()
            .map(|j| {
                // Arriba a la derecha del mismo palo, como en las tablas habituales.
                let class = if i > j { i * 13 + j } else { i.min(j) * 13 + i.max(j) };
                let class = if i == j { i * 13 + i } else { class };
                let p = plan.probs(key, class, o.mask);
                let (raise, call) = (1.0 - p[A_FOLD] - p[A_CALL], p[A_CALL]);
                format!("{:>4}{:>3.0}/{:<3.0}", class_name(class), raise * 100.0, call * 100.0)
            })
            .collect();
        println!("{}", row.join(" "));
    }
}
