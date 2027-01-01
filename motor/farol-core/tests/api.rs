//! El cerebro tal como lo usan el navegador y Python: por JSON y con el plan que se entrega.

use farol_core::api::call;
use farol_core::plan::Plan;
use serde_json::{json, Value};
use std::sync::OnceLock;

fn plan() -> &'static Plan {
    static P: OnceLock<Plan> = OnceLock::new();
    P.get_or_init(|| {
        let path = concat!(env!("CARGO_MANIFEST_DIR"), "/../../agente/farol/modelos/plan.bin");
        Plan::load(&std::fs::read(path).expect("falta el plan entrenado")).expect("plan válido")
    })
}

fn ask(request: Value) -> Result<Value, String> {
    let mut answer: Value = serde_json::from_str(&call(plan(), &request.to_string())).unwrap();
    match answer.get("error") {
        Some(e) => Err(e.as_str().unwrap().to_string()),
        None => Ok(answer["ok"].take()),
    }
}

/// Mesa con ciegas 10/20. El héroe es el asiento 0 y lleva `cards`.
fn hand(stacks: &[u32], button: usize, cards: &str, board: &str, actions: &str) -> Value {
    let list = |s: &str| s.split_whitespace().map(String::from).collect::<Vec<_>>();
    let mut players: Vec<Value> = stacks.iter().enumerate().map(|(i, s)| json!({ "name": format!("J{i}"), "stack": s })).collect();
    players[0]["cards"] = json!(list(cards));
    json!({ "players": players, "button": button, "sb": 10, "bb": 20, "hero": 0, "board": list(board), "actions": list(actions) })
}

fn decide(hand: Value) -> Value {
    ask(json!({ "op": "think", "hand": hand })).unwrap()
}

fn choice<'a>(d: &'a Value, start: &str) -> &'a Value {
    let all = d["choices"].as_array().unwrap();
    all.iter().find(|c| c["action"].as_str().unwrap().starts_with(start)).unwrap_or_else(|| panic!("falta «{start}» en {all:?}"))
}

#[test]
fn view_follows_the_hand() {
    // Seis jugadores, botón en el 3: ciegas en 4 y 5, y habla primero el 0.
    let v = ask(json!({ "op": "view", "hand": hand(&[2000; 6], 3, "As Kd", "", "r50 f c") })).unwrap();
    assert_eq!((v["street"].as_str(), v["pot"].as_f64(), v["to_act"].as_u64()), (Some("preflop"), Some(130.0), Some(3)));
    assert_eq!(v["players"][0]["bet"], 50.0);
    assert_eq!(v["players"][1]["folded"], true);
    assert_eq!(v["legal"]["to_call"], 50.0);
    assert_eq!(v["legal"]["min_raise"], 80.0);
    assert_eq!(v["hand"], "as y rey de distinto palo");
}

#[test]
fn finished_hands_pay_everyone_right() {
    // El corto gana el bote principal; el paralelo es de quien le sigue.
    let mut h = hand(&[1000, 300, 1000], 0, "Kc Kd", "2c 7d 9h Js 3c", "r1000 c c");
    h["players"][1]["cards"] = json!(["Ac", "Ad"]);
    h["players"][2]["cards"] = json!(["Qc", "Qd"]);
    let v = ask(json!({ "op": "view", "hand": h })).unwrap();
    assert_eq!((v["over"].clone(), v["showdown"].clone()), (json!(true), json!(true)));
    let won: Vec<f64> = v["players"].as_array().unwrap().iter().map(|p| p["won"].as_f64().unwrap()).collect();
    assert_eq!(won, [1400.0, 900.0, 0.0]);
    assert_eq!(v["players"][1]["made"], "pareja de ases");
}

#[test]
fn obvious_decisions() {
    // Ases ante un all-in: se paga siempre.
    let d = decide(hand(&[2000; 6], 1, "As Ad", "", "f f r60 f f r2000"));
    assert_eq!(d["action"], "c", "{d}");
    assert!(d["equity"].as_f64().unwrap() > 0.7);
    // La peor mano, el primero de seis en hablar: fuera.
    let d = decide(hand(&[2000; 6], 3, "7s 2d", "", ""));
    assert_eq!(d["action"], "f", "{d}");
    // Nada en el river ante una apuesta del bote.
    let d = decide(hand(&[2000, 2000], 0, "4s 3d", "Ah Kh Qd 9c 8c", "r50 c x x x x r100"));
    assert_eq!(d["action"], "f", "{d}");
}

#[test]
fn the_best_hand_gets_the_money_in() {
    // Escalera real en el river: retirarse o solo pagar sería regalar fichas.
    let d = decide(hand(&[2000, 2000], 0, "As Ks", "Qs Js Ts 2d 3c", "r50 c x r60 c x r200 c r400"));
    assert!(d["action"].as_str().unwrap().starts_with('r'), "{d}");
    assert_eq!(d["equity"], 1.0);
    assert!(choice(&d, "r")["ev_bb"].as_f64() > choice(&d, "c")["ev_bb"].as_f64());
    assert_eq!(d["hand"], "escalera real");
}

#[test]
fn folding_is_the_zero_of_the_scale() {
    let d = decide(hand(&[2000; 4], 1, "9s 8s", "7h 6d 2c", "c c c x x r60"));
    assert_eq!(choice(&d, "f")["ev_bb"], 0.0);
    let best = d["choices"].as_array().unwrap().iter().filter(|c| c["best"] == true).count();
    assert_eq!(best, 1);
    // Con un proyecto abierto a los dos lados no hay opción que pierda más de lo que se arriesga.
    for c in d["choices"].as_array().unwrap() {
        assert!(c["ev_bb"].as_f64().unwrap().abs() < 100.0, "{c}");
    }
}

#[test]
fn only_offers_the_raises_the_app_has() {
    let h = hand(&[2000; 3], 0, "As Ks", "", "");
    let limited = |raises: Value| ask(json!({ "op": "think", "hand": h, "opts": { "raises": raises } })).unwrap();
    let raises = |d: &Value| -> Vec<String> {
        let mut v: Vec<String> = d["choices"].as_array().unwrap().iter().map(|c| c["action"].as_str().unwrap().to_string()).filter(|a| a.starts_with('r')).collect();
        v.sort();
        v
    };
    assert_eq!(raises(&limited(json!([]))), Vec::<String>::new());
    assert_eq!(raises(&limited(json!([60, 2000]))), ["r2000", "r60"]);
    assert!(raises(&limited(Value::Null)).len() >= 2);
}

#[test]
fn labels_are_written_in_spanish() {
    let d = decide(hand(&[25000, 25000], 0, "As Ad", "", "r60 r25000"));
    assert_eq!(choice(&d, "c")["label"], "Pagar all-in (24.940)");
    assert_eq!(choice(&d, "f")["label"], "Retirarse");
    let mut h = hand(&[100, 100], 0, "As Ad", "", "");
    (h["sb"], h["bb"]) = (json!(0.25), json!(0.5));
    let d = decide(h);
    let label = choice(&d, "r")["label"].as_str().unwrap().to_string();
    assert!(label.starts_with("Subir a ") && !label.contains('.'), "{label}");
}

#[test]
fn learns_who_never_folds() {
    // Un rival que paga hasta el final con cualquier cosa.
    let mut profiles = json!(null);
    for i in 0..30 {
        let mut h = hand(&[2000, 2000], 0, "Ac Kd", "Ah 7d 2s 9c 4h", "r50 c x r60 c x r150 c x r300 c");
        h["players"][1]["cards"] = json!(if i % 2 == 0 { ["8s", "6h"] } else { ["7s", "5h"] });
        if !profiles.is_null() {
            for p in 0..2 {
                h["players"][p]["profile"] = profiles[p].clone();
            }
        }
        let out = ask(json!({ "op": "learn", "hand": h })).unwrap();
        profiles = out["profiles"].clone();
        if i == 29 {
            assert!(out["styles"][1].as_str().unwrap().contains("pagador"), "{out}");
        }
    }
    // Farolear contra él rinde menos que contra un desconocido.
    let bluff = |profile: Value| {
        let mut h = hand(&[2000, 2000], 0, "6c 5c", "Ah Kd 9s 2h 3d", "r50 c x x x x x");
        if !profile.is_null() {
            h["players"][1]["profile"] = profile;
        }
        choice(&decide(h), "r")["ev_bb"].as_f64().unwrap()
    };
    assert!(bluff(profiles[1].clone()) < bluff(Value::Null) - 0.3);
}

#[test]
fn practice_rivals_play_legal_moves() {
    for style in ["roca", "pagador", "maniaco", "amigo", "serio", "farol"] {
        let mut h = hand(&[2000; 5], 2, "Th 9h", "8h 7c 2d", "r60 c c f f");
        let mut order = 0;
        loop {
            let v = match ask(json!({ "op": "view", "hand": h })) {
                Ok(v) if v["over"] == false && order <= 12 => v,
                Ok(_) => break,
                // Se llegó al final: aquí nadie ha enseñado sus cartas.
                Err(e) => break assert!(e.contains("cartas de todos"), "{style}: {e}"),
            };
            // Todos juegan con las cartas del asiento 0: aquí solo importa que la jugada sea legal.
            let seat = v["to_act"].as_u64().unwrap() as usize;
            let mut turn = h.clone();
            turn["players"][0].as_object_mut().unwrap().remove("cards");
            turn["players"][seat]["cards"] = json!(["Th", "9h"]);
            turn["hero"] = json!(seat);
            let cards = v["board_cards"].as_u64().unwrap() as usize;
            let board: Vec<&str> = ["8h", "7c", "2d", "Kc", "3s"][..cards].to_vec();
            (turn["board"], h["board"]) = (json!(board), json!(board));
            let a = ask(json!({ "op": "bot", "hand": turn, "style": style, "samples": 500 })).unwrap_or_else(|e| panic!("{style}: {e}"));
            h["actions"].as_array_mut().unwrap().push(a["action"].clone());
            order += 1;
        }
    }
}

#[test]
fn keeps_simulating_the_same_spot() {
    let h = hand(&[2000; 4], 0, "As Ks", "Kh 7d 2c", "r60 c f c x x");
    let more = |h: &Value, seed: u32| ask(json!({ "op": "think", "hand": h, "opts": { "samples": 1000, "seed": seed, "more": true } })).unwrap();
    let start = more(&h, 1);
    assert_eq!(start["samples"], 1000);
    let mut last = start.clone();
    for seed in 2..12 {
        last = more(&h, seed);
    }
    assert_eq!(last["samples"], 11000);
    let error = |d: &Value| choice(d, "r")["error_bb"].as_f64().unwrap();
    assert!(error(&last) < error(&start), "simular más tiene que afinar: {} y {}", error(&start), error(&last));
    // Otra situación empieza de cero, y sin pedir `more` también.
    assert_eq!(more(&hand(&[2000; 4], 0, "As Qs", "Kh 7d 2c", "r60 c f c x x"), 1)["samples"], 1000);
    assert_eq!(ask(json!({ "op": "think", "hand": h, "opts": { "samples": 500 } })).unwrap()["samples"], 500);
}

#[test]
fn changing_style_or_board_pool_resets_accumulated_samples() {
    let h = hand(&[2000; 4], 0, "As Ks", "Kh 7d 2c", "r60 c f c x x");
    let think = |style: Value, boards: usize| {
        ask(json!({
            "op": "think",
            "hand": h,
            "opts": {
                "samples": 1000,
                "seed": 7,
                "more": true,
                "style": style,
                "boards": boards
            }
        })).unwrap()
    };

    let first = think(json!({}), 60);
    assert_eq!(first["samples"], 1000);

    // Un estilo distinto no debe heredar opciones descartadas con el estilo anterior.
    let bolder = think(json!({ "risk": 2 }), 60);
    assert_eq!(bolder["samples"], 1000);

    // Tampoco se deben mezclar muestras generadas con reservas de tableros distintas.
    let more_boards = think(json!({ "risk": 2 }), 120);
    assert_eq!(more_boards["samples"], 1000);
}

#[test]
fn says_how_it_is_going_between_turns() {
    // Turno de otro: no hay nada que decidir, pero sí cómo va la mano y un ejemplo de lo simulado.
    let d = decide(hand(&[2000; 3], 0, "As Ad", "Kh 7d 2c", "r60 c c"));
    assert_eq!((d["action"].clone(), d["choices"].clone()), (Value::Null, json!([])));
    assert!(d["equity"].as_f64().unwrap() > 0.6, "{d}");
    assert_eq!(d["opponents"].as_array().unwrap().len(), 2);
    let example = &d["example"];
    let mut cards: Vec<String> = ["As", "Ad", "Kh", "7d", "2c"].map(String::from).to_vec();
    for c in example["cards"].as_array().unwrap().iter().flat_map(|x| x["cards"].as_array().unwrap()).chain(example["board"].as_array().unwrap()) {
        cards.push(c.as_str().unwrap().into());
    }
    assert_eq!(cards.len(), 11, "dos rivales y dos cartas por salir: {example}");
    cards.sort();
    cards.dedup();
    assert_eq!(cards.len(), 11, "ninguna carta repetida: {example}");
}

#[test]
fn deals_different_cards() {
    let d = ask(json!({ "op": "deal", "players": 9, "seed": 3 })).unwrap();
    let mut all: Vec<&str> = d["holes"].as_array().unwrap().iter().flat_map(|h| h.as_array().unwrap()).chain(d["board"].as_array().unwrap()).map(|c| c.as_str().unwrap()).collect();
    assert_eq!(all.len(), 23);
    all.sort();
    all.dedup();
    assert_eq!(all.len(), 23);
}

#[test]
fn explains_what_is_wrong() {
    let bad = |h: Value| ask(json!({ "op": "think", "hand": h })).unwrap_err();
    assert_eq!(bad(hand(&[2000; 3], 0, "As As", "", "")), "la carta As está repetida");
    assert_eq!(bad(hand(&[2000; 3], 0, "As Xx", "", "")), "carta no reconocida: «Xx»");
    assert_eq!(bad(hand(&[2000; 3], 0, "", "", "")), "cada jugador lleva 2 cartas, no 0");
    assert!(bad(hand(&[2000; 3], 0, "As Ks", "", "x")).starts_with("acción 1"));
    assert_eq!(bad(hand(&[2000; 3], 0, "As Ks", "", "f c")), "el héroe ya no está en la mano");
    assert_eq!(bad(hand(&[2000], 0, "As Ks", "", "")), "la mesa admite de 2 a 10 jugadores, no 1");
    assert!(ask(json!({ "op": "volar" })).unwrap_err().contains("volar"));
    assert!(serde_json::from_str::<Value>(&call(plan(), "{no es json")).unwrap()["error"].is_string());
}

/// Una app que solo deja subir lo mínimo o todo. Seis jugadores; habla el héroe el primero.
fn all_or_minimum(cards: &str, stack: u32) -> Value {
    ask(json!({ "op": "think", "hand": hand(&[stack; 6], 3, cards, "", ""), "opts": { "raises": [40, stack] } })).unwrap()
}

fn ev(d: &Value, start: &str) -> f64 {
    choice(d, start)["ev_bb"].as_f64().unwrap()
}

/// Con 100 ciegas, abrir con todo casi solo lo pagan manos mejores.
#[test]
fn does_not_shove_a_hundred_blinds_for_nothing() {
    for cards in ["As Qd", "Tc Td", "Ah 5h"] {
        let d = all_or_minimum(cards, 2000);
        assert_ne!(d["action"], "r2000", "{cards}: {d}");
        assert!(ev(&d, "r2000") < 2.0, "{cards}: {d}");
    }
}

/// Sin saltos raros: con pilas cortas sí se va con todo, y con manos malas nunca.
#[test]
fn shoving_gets_worse_as_stacks_grow() {
    let short = all_or_minimum("Tc Td", 240);
    assert!(ev(&short, "r240") > 1.5, "{short}");
    let shove = |stack: u32| ev(&all_or_minimum("As Qd", stack), &format!("r{stack}"));
    let (a, b, c) = (shove(640), shove(1000), shove(4000));
    assert!(a < 3.0 && b < a + 0.5 && c < b, "{a} {b} {c}");
    let trash = all_or_minimum("7h 2d", 2000);
    assert_eq!(trash["action"], "f", "{trash}");
}

/// Si alguien va con cien ciegas de golpe se le paga con lo mejor, no con cualquier as.
#[test]
fn calls_a_huge_shove_only_with_the_best() {
    let facing = |cards: &str| decide(hand(&[2000; 6], 2, cards, "", "r2000"));
    assert_eq!(facing("As Ad")["action"], "c");
    assert_eq!(facing("Ah 5h")["action"], "f");
    assert_eq!(facing("Kc Td")["action"], "f");
}

/// Después del flop, apostar veinte veces el bote sin nada no hace dinero, y con una gran mano
/// se gana más apostando algo que puedan pagar.
#[test]
fn giant_bets_after_the_flop_get_little_action() {
    let flop = |cards: &str| {
        let h = hand(&[2000; 6], 0, cards, "9c 7d 2h", "f f f r50 f c x");
        ask(json!({ "op": "think", "hand": h, "opts": { "raises": [60, 1950] } })).unwrap()
    };
    let (set, air) = (flop("9s 9d"), flop("5s 4d"));
    assert!(ev(&set, "r60") > ev(&set, "r1950"), "{set}");
    assert!(ev(&air, "r1950") < ev(&air, "x"), "{air}");
}

/// La manera de jugar inclina la balanza, pero nunca cede más de lo permitido.
#[test]
fn style_leans_without_giving_money_away() {
    let base = hand(&[2000; 6], 0, "As Qd", "Qh 7h 2c", "f f f r50 f c x");
    let think = |h: &Value, opts: Value| ask(json!({ "op": "think", "hand": h, "opts": opts })).unwrap();
    let usual = think(&base, json!({ "seed": 5 }));
    let same = think(&base, json!({ "seed": 5, "style": { "risk": 0 }, "friends": "normales" }));
    assert_eq!(usual, same, "estándar tiene que ser lo de siempre");
    // Una mano floja en primera posición: se tira siempre, por atrevido que uno se sienta.
    let trash = hand(&[2000; 6], 3, "7h 2d", "", "");
    let wild = json!({ "style": { "risk": 2, "bluffs": 1, "hands": 1 } });
    assert_eq!(think(&trash, wild.clone())["action"], "f");
    for cards in ["As Qd", "9h 8h", "Jc Ts", "5s 5d"] {
        for style in [wild.clone(), json!({ "style": { "risk": -2, "bluffs": -1, "hands": -1 } })] {
            let d = think(&hand(&[2000; 6], 3, cards, "", ""), style);
            assert!(d["standard"]["cost_bb"].as_f64().unwrap() <= 0.8, "{cards}: {d}");
        }
    }
}

/// Con el todo dentro casi igual de rentable, el prudente evita jugarse toda la pila.
#[test]
fn careful_players_avoid_big_swings() {
    let think = |risk: i32| {
        let h = hand(&[1000; 6], 0, "Ah 9h", "Kh 7h 2c", "f f f r50 f c r60");
        ask(json!({ "op": "think", "hand": h, "opts": { "style": { "risk": risk }, "seed": 3, "samples": 20000 } })).unwrap()
    };
    let swing = |d: &Value| d["choices"].as_array().unwrap().iter().find(|c| c["best"] == true).unwrap()["swing_bb"].as_f64().unwrap();
    let (safe, bold) = (think(-2), think(2));
    assert!(swing(&safe) <= swing(&bold), "{safe} {bold}");
}

fn reasons(d: &Value) -> String {
    d["reasons"].as_array().unwrap().iter().map(|r| r.as_str().unwrap()).collect::<Vec<_>>().join(" | ")
}

/// Con pocas ciegas avisa de que es todo o nada; con muchas, no.
#[test]
fn warns_when_few_blinds_are_left() {
    let short = reasons(&decide(hand(&[160; 6], 3, "Tc Td", "", "")));
    assert!(short.contains("Te quedan 8 ciegas"), "{short}");
    let deep = reasons(&decide(hand(&[2000; 6], 3, "Tc Td", "", "")));
    assert!(!deep.contains("Te quedan"), "{deep}");
}

/// Dice de quién ha usado lo aprendido y de quién aún no sabe nada.
#[test]
fn says_which_rival_styles_it_used() {
    let unknown = reasons(&decide(hand(&[2000, 2000], 1, "Ac Kd", "", "r60")));
    assert!(unknown.contains("De J1 aún sé poco"), "{unknown}");
    let mut profile = json!(null);
    for _ in 0..20 {
        let mut h = hand(&[2000, 2000], 0, "Ac Kd", "Ah 7d 2s 9c 4h", "r50 c x r60 c x r150 c x r300 c");
        h["players"][1]["cards"] = json!(["8s", "6h"]);
        if !profile.is_null() {
            h["players"][1]["profile"] = profile.clone();
        }
        profile = ask(json!({ "op": "learn", "hand": h })).unwrap()["profiles"][1].clone();
    }
    let mut h = hand(&[2000, 2000], 1, "Ac Kd", "", "r60");
    h["players"][1]["profile"] = profile;
    let known = reasons(&decide(h));
    assert!(known.contains("Tengo en cuenta cómo juega J1 (visto en 20 manos)"), "{known}");
    assert!(!known.contains("aún sé poco"), "{known}");
}

/// Con 10 ciegas, como en las tablas de empuje de los libros de torneo: todo o nada, nunca a medias.
#[test]
fn few_blinds_is_all_or_nothing() {
    let spots = [("UTG", 3, ""), ("HJ", 2, "f"), ("CO", 1, "f f"), ("BTN", 0, "f f f"), ("SB", 5, "f f f f")];
    let act = |b: usize, before: &str, cards: &str| {
        let h = hand(&[200; 6], b, cards, "", before);
        let d = ask(json!({ "op": "think", "hand": h, "opts": { "seed": 7, "samples": 6000 } })).unwrap();
        d["action"].as_str().unwrap().to_string()
    };
    for (pos, b, before) in spots {
        for cards in ["Ah Kd", "9c 9d", "Ac Td", "Kh Qd", "6c 6d"] {
            assert_eq!(act(b, before, cards), "r200", "{pos} {cards}");
        }
        for cards in ["7c 2d", "9h 5d"] {
            assert_eq!(act(b, before, cards), "f", "{pos} {cards}");
        }
    }
    // Desde la ciega pequeña, solo contra la grande, se va con todo con muchas más manos.
    for cards in ["Kc 5d", "Qh 6d", "Jc 7d", "Ah 2d", "8h 7h"] {
        assert_eq!(act(5, "f f f f", cards), "r200", "SB {cards}");
    }
}

/// Además del %, dice si hablas el último o el primero en lo que queda de mano.
#[test]
fn says_who_speaks_last() {
    // Cara a cara, el del botón habla último después del flop; el héroe es la ciega grande.
    let blind = reasons(&decide(hand(&[2000, 2000], 1, "Ac Kd", "", "r60")));
    assert!(blind.contains("Sin posición"), "{blind}");
    // Seis en la mesa, todos se retiran hasta el héroe, que tiene el botón.
    let button = reasons(&decide(hand(&[2000; 6], 0, "Ac Kd", "", "f f f")));
    assert!(button.contains("Tienes posición"), "{button}");
    // En el flop, cara a cara y con el botón.
    let flop = reasons(&decide(hand(&[2000, 2000], 0, "9c 8c", "Ah 7d 2c", "r60 c x")));
    assert!(flop.contains("Tienes posición: hablas el último"), "{flop}");
}

/// En torneo, justo antes de cobrar, pagar un all-in con AK ya no compensa; lejos de cobrar, sí. Con QQ, siempre.
#[test]
fn near_the_money_risks_less() {
    let spot = |cards: &str, prizes: Value| {
        let h = hand(&[400; 6], 0, cards, "", "r400 f f");
        ask(json!({ "op": "think", "hand": h, "opts": { "seed": 7, "samples": 8000, "prizes": prizes } })).unwrap()
    };
    let far = json!({ "left": 194, "paid": 20 });
    let bubble = json!({ "left": 22, "paid": 20 });
    assert_eq!(spot("Ac Kd", far.clone())["action"], "c");
    let close = spot("Ac Kd", bubble.clone());
    assert_eq!(close["action"], "f");
    assert!(reasons(&close).contains("Quedan 22 y cobran 20"), "{}", reasons(&close));
    assert_eq!(spot("Qs Qd", bubble)["action"], "c");
    assert!(!reasons(&spot("Ac Kd", far)).contains("cobran"));
}
