//! Interfaz en JSON del cerebro. Es la única puerta que usan el navegador y Python.
//!
//! Una mano es su reparto inicial más la lista de acciones, y todo se deduce de ahí. Lo único que se
//! recuerda entre peticiones son las simulaciones de la última situación, para poder seguir pensando
//! sobre ella (`more`). Las cantidades van en las unidades de la mesa, con decimales si hace falta.

use crate::agent::{board_len, is_all_in, learn, range_grid, range_width, Decision, Hand, Settings, Tally, Tracker};
use crate::cards::{card_str, parse_card, Card};
use crate::eval::Eval;
use crate::game::{bit, Act, State, MAXP, PREFLOP, RIVER};
use crate::human::Human;
use crate::infer::{infer, Snapshot};
use crate::model::Profile;
use crate::names::{describe, hand_name};
use crate::plan::Plan;
use crate::prize::Prizes;
use crate::rng::Rng;
use crate::style::{lean_towards, Style};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::cell::RefCell;

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct PlayerIn {
    #[serde(default)]
    pub name: String,
    /// Fichas al empezar la mano.
    pub stack: f64,
    /// Sus dos cartas, si se conocen.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub cards: Option<Vec<String>>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub profile: Option<Profile>,
}

/// Una mano: reparto inicial y acciones. Solo cuentan los jugadores que recibieron cartas, en orden de asiento.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct HandIn {
    pub players: Vec<PlayerIn>,
    pub button: usize,
    pub sb: f64,
    pub bb: f64,
    #[serde(default)]
    pub ante: f64,
    #[serde(default)]
    pub bb_ante: f64,
    #[serde(default)]
    pub hero: usize,
    #[serde(default)]
    pub board: Vec<String>,
    /// `f` retirarse, `x` pasar, `c` pagar, `r120` apostar o subir hasta 120 en la ronda.
    #[serde(default)]
    pub actions: Vec<String>,
    /// Quién se llevó el bote, para cuando se llega al final pero no se ven todas las cartas.
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub winners: Vec<usize>,
}

/// Una mano ya convertida a enteros, con la escala que se usó.
struct Parsed {
    hand: Hand,
    scale: f64,
    /// Ficha más pequeña: una unidad entera si nadie juega con decimales.
    step: i32,
    shown: Vec<Option<[Card; 2]>>,
    profiles: Vec<Profile>,
}

fn two(cards: &[String]) -> Result<[Card; 2], String> {
    let c = parse_cards(cards)?;
    <[Card; 2]>::try_from(c).map_err(|c| format!("cada jugador lleva 2 cartas, no {}", c.len()))
}

fn parse_cards(cards: &[String]) -> Result<Vec<Card>, String> {
    cards.iter().map(|c| parse_card(c).ok_or_else(|| format!("carta no reconocida: «{c}»"))).collect()
}

impl HandIn {
    fn parse(&self) -> Result<Parsed, String> {
        let n = self.players.len();
        if !(2..=MAXP).contains(&n) {
            return Err(format!("la mesa admite de 2 a {MAXP} jugadores, no {n}"));
        }
        if self.button >= n || self.hero >= n {
            return Err("el botón o el héroe no están en la mesa".into());
        }
        let amounts = self.players.iter().map(|p| p.stack).chain([self.sb, self.bb, self.ante, self.bb_ante]);
        let (mut top, mut cents) = (0.0f64, false);
        for x in amounts {
            if !x.is_finite() || x < 0.0 {
                return Err(format!("cantidad no válida: {x}"));
            }
            top = top.max(x);
            cents |= (x - x.round()).abs() > 1e-9;
        }
        if self.bb <= 0.0 || self.sb > self.bb {
            return Err("las ciegas no son válidas".into());
        }
        // Enteros por dentro: centésimas si hay decimales o las ciegas son muy pequeñas.
        let mut scale = if cents || self.bb < 20.0 { 100.0 } else { 1.0 };
        while top * scale > 5e7 {
            scale /= 10.0;
        }
        let int = |x: f64| (x * scale).round() as i32;
        let step = if cents { 1 } else { (scale as i32).max(1) };
        let stacks: Vec<i32> = self.players.iter().map(|p| int(p.stack)).collect();
        if let Some(p) = stacks.iter().position(|&s| s <= 0) {
            return Err(format!("el jugador {} no tiene fichas", p + 1));
        }
        let shown: Vec<Option<[Card; 2]>> =
            self.players.iter().map(|p| p.cards.as_deref().map(two).transpose()).collect::<Result<_, _>>()?;
        let board = parse_cards(&self.board)?;
        let mut seen = 0u64;
        for &c in shown.iter().flatten().flatten().chain(&board) {
            if seen >> c & 1 == 1 {
                return Err(format!("la carta {} está repetida", card_str(c)));
            }
            seen |= 1 << c;
        }
        let actions = self
            .actions
            .iter()
            .map(|a| match a.as_bytes().first() {
                Some(b'f') => Ok(Act::Fold),
                Some(b'x') => Ok(Act::Check),
                Some(b'c') => Ok(Act::Call),
                Some(b'r') => a[1..].parse::<f64>().map(|x| Act::RaiseTo(int(x))).map_err(|_| format!("subida no válida: «{a}»")),
                _ => Err(format!("acción desconocida: «{a}»")),
            })
            .collect::<Result<_, _>>()?;
        let hand = Hand {
            stacks,
            button: self.button as u8,
            sb: int(self.sb),
            bb: int(self.bb).max(1),
            ante: int(self.ante),
            bb_ante: int(self.bb_ante),
            hero: self.hero as u8,
            hole: shown[self.hero],
            board,
            actions,
        };
        let profiles = self.players.iter().map(|p| p.profile.clone().unwrap_or_default()).collect();
        Ok(Parsed { hand, scale, step, shown, profiles })
    }
}

impl Parsed {
    fn out(&self, x: i32) -> f64 {
        x as f64 / self.scale
    }

    fn act_str(&self, a: Act) -> String {
        match a {
            Act::Fold => "f".into(),
            Act::Check => "x".into(),
            Act::Call => "c".into(),
            Act::RaiseTo(x) => format!("r{}", self.out(x)),
        }
    }

    fn state(&self) -> Result<State, String> {
        let mut s = self.hand.initial_state();
        for (i, &a) in self.hand.actions.iter().enumerate() {
            s.try_apply(a).map_err(|e| format!("acción {}: {e}", i + 1))?;
        }
        Ok(s)
    }
}

const STREETS: [&str; 4] = ["preflop", "flop", "turn", "river"];

/// Situación de la mesa tras las acciones: fichas, bote, turno, opciones y, si acabó, quién cobra.
pub fn view(h: &HandIn) -> Result<Value, String> {
    let p = h.parse()?;
    let s = p.state()?;
    let n = s.n as usize;
    let need = if s.showdown() { 5 } else { board_len(s.street) };
    let mut out = json!({
        "street": STREETS[s.street as usize],
        "board_cards": need,
        "pot": p.out(s.pot()),
        "over": s.over,
        "showdown": s.showdown(),
        "players": (0..n).map(|i| json!({
            "name": h.players[i].name,
            "stack": p.out(s.stack[i]),
            "bet": p.out(s.bet[i]),
            "paid": p.out(s.paid[i]),
            "folded": !s.is_in(i as u8),
            "all_in": s.is_in(i as u8) && s.stack[i] == 0,
        })).collect::<Vec<_>>(),
        "sb_seat": s.sb_seat(),
        "bb_seat": s.bb_seat(),
    });
    if let (Some(hole), true) = (p.hand.hole, p.hand.board.len() >= board_len(s.street)) {
        out["hand"] = json!(describe(hole, &p.hand.board[..board_len(s.street)]));
    }
    if !s.over {
        let l = s.legal();
        out["to_act"] = json!(s.to_act);
        out["legal"] = json!({
            "to_call": p.out(l.to_call),
            "min_raise": l.raise.map(|r| p.out(r.0)),
            "max_raise": l.raise.map(|r| p.out(r.1)),
        });
    } else {
        let mut rank = [0u16; MAXP];
        if s.showdown() && !h.winners.is_empty() {
            for &w in &h.winners {
                if w >= n || !s.is_in(w as u8) {
                    return Err("el ganador indicado no estaba en la mano".into());
                }
                rank[w] = 1;
            }
        } else if s.showdown() {
            if p.hand.board.len() != 5 {
                // Falta repartir hasta el river: quien llama lo hace y vuelve a preguntar.
                return Ok(out);
            }
            for i in (0..n).filter(|&i| s.is_in(i as u8)) {
                let c = p.shown[i].ok_or("para repartir el bote hacen falta las cartas de todos")?;
                let mut all = p.hand.board.clone();
                all.extend(c);
                rank[i] = Eval::get().eval(&all);
                out["players"][i]["made"] = json!(hand_name(&all));
            }
        }
        let won = s.payouts(&rank);
        for i in 0..n {
            out["players"][i]["won"] = json!(p.out(won[i]));
        }
        out["settled"] = json!(true);
    }
    Ok(out)
}

#[derive(Deserialize)]
#[serde(default)]
pub struct ThinkOpts {
    pub samples: u32,
    pub boards: usize,
    pub seed: u64,
    /// Incluye los rangos de los rivales (169 valores por jugador).
    pub ranges: bool,
    /// Si se indica, solo se puede subir hasta estas cantidades (los botones que ofrece la app).
    pub raises: Option<Vec<f64>>,
    /// Pensar en directo: se sigue con las simulaciones de la petición anterior si la situación es la
    /// misma, y se afinan las cifras de todas las opciones aunque la jugada ya esté clara.
    pub more: bool,
    /// Manera de jugar elegida por la persona.
    pub style: Style,
    /// Cómo son sus amigos: normales, pagan, serios o locos.
    pub friends: String,
    /// En torneo, cuántos quedan y cuántos cobran; sin esto se juega por fichas.
    pub prizes: Option<Prizes>,
}

impl Default for ThinkOpts {
    fn default() -> Self {
        let s = Settings::default();
        ThinkOpts { samples: s.samples, boards: s.boards, seed: s.seed, ranges: true, raises: None, more: false, style: Style::default(), friends: String::new(), prizes: None }
    }
}

thread_local! {
    /// La última situación pensada y lo simulado sobre ella.
    static THOUGHT: RefCell<(String, Tally)> = RefCell::default();
}

/// Decide por el héroe y explica por qué. Si no es su turno, dice cómo va: cuántas veces ganaría y qué
/// pueden llevar los demás, con `action` a `null` y sin opciones.
pub fn think(plan: &Plan, h: &HandIn, opts: &ThinkOpts) -> Result<Value, String> {
    // El acumulado solo se puede reutilizar si la situación y todos los ajustes que influyen
    // en las simulaciones/descartes siguen iguales. En particular, el estilo cambia el margen
    // de riesgo y puede haber descartado opciones que otro estilo todavía necesita comparar.
    let id = format!(
        "{} {:?} {} {:?} {} {:?}",
        serde_json::to_string(h).map_err(|e| e.to_string())?,
        opts.raises,
        opts.friends,
        opts.style,
        opts.boards,
        opts.prizes
    );
    let (old, mut tally) = THOUGHT.take();
    if !opts.more || old != id {
        tally = Tally::default();
    }
    let answer = think_on(plan, h, opts, &mut tally);
    if answer.is_ok() {
        THOUGHT.set((id, tally));
    }
    answer
}

fn think_on(plan: &Plan, h: &HandIn, opts: &ThinkOpts, tally: &mut Tally) -> Result<Value, String> {
    let mut p = h.parse()?;
    p.profiles.iter_mut().for_each(|x| lean_towards(x, &opts.friends));
    let mut t = Tracker::new(plan, &p.hand, &p.profiles);
    t.replay(&p.hand.actions)?;
    let cfg = Settings { samples: opts.samples.max(250), boards: opts.boards.max(8), step: p.step, seed: opts.seed, thorough: opts.more, style: opts.style, prizes: opts.prizes, ..Default::default() };
    let s = &t.state;
    let bb = p.hand.bb as f32;
    let opponents: Vec<Value> = (0..s.n)
        .filter(|&q| q != t.hero && s.is_in(q))
        .map(|q| {
            let r = &t.ranges[q as usize];
            let mut o = json!({
                "seat": q,
                "name": h.players[q as usize].name,
                "width": round(range_width(r), 1),
                "style": p.profiles[q as usize].style(),
                "hands": p.profiles[q as usize].stats.hands,
            });
            if opts.ranges {
                o["grid"] = json!(range_grid(r).iter().map(|&x| round(x, 2)).collect::<Vec<_>>());
            }
            o
        })
        .collect();
    let hole = t.hole.ok_or("faltan las cartas del héroe")?;
    let made = describe(hole, t.current_board());
    let mut out = json!({ "action": null, "label": null, "choices": [], "to_call": 0, "pot_odds": 0, "pot": p.out(s.pot()) });
    if s.over || s.to_act != t.hero {
        let equity = t.watch(&cfg, tally)?;
        out["reasons"] = json!([standing(equity, &made, s, opponents.len())]);
    } else {
        let raises: Option<Vec<i32>> = opts.raises.as_ref().map(|v| v.iter().map(|x| (x * p.scale).round() as i32).collect());
        let d = t.decide(&cfg, raises.as_deref(), tally)?;
        let label = |a: Act| {
            let all_in = is_all_in(s, a);
            match a {
                Act::Fold => "Retirarse".to_string(),
                Act::Check => "Pasar".to_string(),
                Act::Call if all_in => format!("Pagar all-in ({})", money(p.out(d.to_call))),
                Act::Call => format!("Pagar {}", money(p.out(d.to_call))),
                Act::RaiseTo(x) if all_in => format!("All-in ({})", money(p.out(x))),
                Act::RaiseTo(x) if s.cur_bet == 0 => format!("Apostar {}", money(p.out(x))),
                Act::RaiseTo(x) => format!("Subir a {}", money(p.out(x))),
            }
        };
        let best = &d.choices[d.best];
        let mut order: Vec<usize> = (0..d.choices.len()).collect();
        order.sort_by(|&a, &b| d.choices[b].ev.total_cmp(&d.choices[a].ev));
        let odds = d.to_call as f32 / (d.pot + d.to_call).max(1) as f32;
        out["action"] = json!(p.act_str(best.act));
        out["label"] = json!(label(best.act));
        out["ev_bb"] = json!(round(best.ev / bb, 3));
        out["pot_odds"] = json!(round(odds, 4));
        out["to_call"] = json!(p.out(d.to_call));
        out["choices"] = order
            .iter()
            .map(|&i| {
                let c = &d.choices[i];
                json!({
                    "action": p.act_str(c.act),
                    "label": label(c.act),
                    "ev_bb": round(c.ev / bb, 3),
                    "error_bb": if c.act == Act::Fold { 0.0 } else { round(c.se / bb, 3) },
                    "swing_bb": round(c.swing / bb, 1),
                    "book": round(c.book, 3),
                    "best": i == d.best,
                })
            })
            .collect();
        if !opts.style.is_standard() {
            let usual = &d.choices[d.standard];
            out["standard"] = json!({
                "action": p.act_str(usual.act),
                "label": label(usual.act),
                "cost_bb": round(((usual.ev - best.ev) / bb).max(0.0), 3),
            });
        }
        let mut why = reasons(&d, s, &made, bb, odds, &opponents);
        if let Some(line) = opts.prizes.and_then(|z| prize_line(z, t.prize_curve(z), s)) {
            why.insert(1, line);
        }
        out["reasons"] = json!(why);
    }
    out["equity"] = json!(round(tally.equity(), 4));
    out["hand"] = json!(made);
    out["samples"] = json!(tally.deals);
    out["settled"] = json!(tally.settled());
    if let Some(e) = &tally.example {
        out["example"] = json!({
            "cards": e.cards.iter().map(|(q, c)| json!({ "seat": q, "cards": c.map(card_str) })).collect::<Vec<_>>(),
            "board": e.board.iter().map(|&c| card_str(c)).collect::<Vec<_>>(),
            "shared_by": e.shared_by,
        });
    }
    out["opponents"] = json!(opponents);
    Ok(out)
}

fn round(x: f32, digits: i32) -> f64 {
    let k = 10f64.powi(digits);
    (x as f64 * k).round() / k
}

/// Cantidades como se escriben en español: `12.500`, `0,75`.
fn money(x: f64) -> String {
    let cents = (x * 100.0).round() as i64;
    let (whole, cents) = (cents / 100, cents % 100);
    let digits = whole.to_string();
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push('.');
        }
        out.push(c);
    }
    match cents {
        0 => out,
        _ => out + &format!(",{cents:02}"),
    }
}

fn pct(x: f32) -> String {
    format!("{:.0} %", x * 100.0)
}

fn bbs(x: f32) -> String {
    format!("{:+.1}", x).replace('.', ",")
}

/// Cómo va el héroe ahora mismo, en una frase.
fn standing(equity: f32, made: &str, s: &State, rivals: usize) -> String {
    let against = match rivals {
        1 => "contra lo que puede llevar tu rival".to_string(),
        n => format!("contra lo que pueden llevar tus {n} rivales"),
    };
    let what = if s.street == PREFLOP { format!("Con {made}") } else { format!("Tienes {made}:") };
    format!("{what} ganas el {} de las veces {against}.", pct(equity))
}

/// Explicación breve, en español, de los números que hay detrás de la decisión.
fn reasons(d: &Decision, s: &State, made: &str, bb: f32, odds: f32, opps: &[Value]) -> Vec<String> {
    let best = &d.choices[d.best];
    let mut out = vec![standing(d.equity, made, s, opps.len())];
    if d.to_call > 0 {
        let cmp = match (d.equity >= odds, best.act) {
            (true, _) => "Tienes más de lo necesario",
            (false, Act::Call) if s.street < RIVER => "Aun así compensa: si ligas, en las rondas siguientes puedes ganar bastante más de lo que pagas ahora",
            (false, Act::Call) => "Aun así compensa: tu rival a veces apuesta sin tener nada",
            _ => "No llegas a lo necesario",
        };
        out.push(format!("Para que pagar salga a cuenta hace falta ganar el {}. {cmp}.", pct(odds)));
    }
    let by = |k: fn(&Act) -> bool| d.choices.iter().filter(|c| k(&c.act)).max_by(|a, b| a.ev.total_cmp(&b.ev));
    let passive = by(|a| matches!(a, Act::Check | Act::Call));
    let raise = by(|a| matches!(a, Act::RaiseTo(_)));
    let gain = |a: &crate::agent::Choice, b: &crate::agent::Choice| (a.ev - b.ev) / bb;
    match (best.act, passive, raise) {
        (Act::RaiseTo(_), Some(p), _) if gain(best, p) > 0.05 => {
            let verb = if d.to_call > 0 { "pagar" } else { "pasar" };
            let why = if d.equity > 0.5 { "te pagan manos peores" } else { "se retiran bastantes manos mejores" };
            out.push(format!("Apostar fuerte rinde {} ciegas más que {verb}: {why}.", bbs(gain(best, p)).trim_start_matches('+')));
        }
        (Act::Check | Act::Call, _, Some(r)) if gain(best, r) > 0.05 => {
            out.push(format!("Subir rendiría {} ciegas menos: te seguirían casi solo manos mejores.", bbs(gain(best, r)).trim_start_matches('+')));
        }
        (Act::Fold, Some(p), _) => out.push(format!("Pagar costaría de media {} ciegas.", bbs(-p.ev / bb).trim_start_matches('+'))),
        _ => {}
    }
    if let Some(line) = position(s, opps) {
        out.push(line);
    }
    if let Some(line) = short_stack(d, s, bb) {
        out.push(line);
    }
    out.extend(read_on_rivals(opps));
    out
}

/// Si hablas el último (o el primero) en lo que queda de mano: quien habla después ve antes qué hacen los
/// demás, y eso vale fichas. Con varios rivales y en medio, no se dice nada.
fn position(s: &State, opps: &[Value]) -> Option<String> {
    let order = |q: u8| (q + s.n - s.button - 1) % s.n;
    let me = order(s.to_act);
    let seats: Vec<u8> = opps.iter().filter_map(|o| o["seat"].as_u64()).map(|q| q as u8).collect();
    if seats.is_empty() || s.street == RIVER && s.cur_bet > 0 {
        return None;
    }
    let when = if s.street == PREFLOP { "después del flop hablarás" } else { "hablas" };
    if seats.iter().all(|&q| order(q) < me) {
        let who = if seats.len() == 1 { "qué hace tu rival" } else { "qué hacen los demás" };
        Some(format!("Tienes posición: {when} el último y verás antes {who}."))
    } else if seats.len() == 1 && order(seats[0]) > me {
        Some(format!("Sin posición: {when} antes que tu rival, y eso te obliga a jugar más cerrado."))
    } else {
        None
    }
}

/// En torneo, si el premio cambia las cuentas: cuánto más cuesta perderlo todo que doblar.
fn prize_line(z: Prizes, c: crate::prize::Curve, s: &State) -> Option<String> {
    let me = s.stack[s.to_act as usize] as f32;
    let risk = c.risk(me);
    let place = if z.left <= z.paid {
        format!("Ya estás en premios (quedan {}, cobran {})", z.left, z.paid)
    } else {
        format!("Quedan {} y cobran {}", z.left, z.paid)
    };
    if risk < 1.1 {
        return (z.left <= 2 * z.paid).then(|| format!("{place}: aún se juega casi igual que por fichas."));
    }
    let times = format!("{:.1}", risk).replace('.', ",");
    Some(format!("{place}: perder tus fichas te costaría {times} veces lo que ganas doblándolas, así que arriesgo menos en los all-in."))
}

/// Con 10 ciegas o menos, antes del flop, el torneo se juega a todo o nada: se avisa.
fn short_stack(d: &Decision, s: &State, bb: f32) -> Option<String> {
    let me = s.to_act as usize;
    let left = ((s.stack[me] + s.bet[me]) as f32 / bb).round() as i32;
    if s.street != PREFLOP || left > 10 || left < 1 {
        return None;
    }
    let best = d.choices[d.best].act;
    let all_in = is_all_in(s, best) || (best == Act::Call && d.to_call >= s.stack[me]);
    let tail = match best {
        _ if all_in => "ir con todo es mejor que subir poco, que te dejaría sin margen para seguir",
        Act::Fold => "lo normal es ir all-in o retirarse, y esta mano no da para ir con todo",
        _ => "ojo: si entras a medias, lo normal es acabar con todo en el bote",
    };
    Some(format!("Te quedan {left} ciegas. Con tan pocas, {tail}."))
}

/// Qué parte del consejo sale de lo aprendido de cada rival, y de quién aún no se sabe nada.
fn read_on_rivals(opps: &[Value]) -> Vec<String> {
    let name = |o: &Value| o["name"].as_str().filter(|x| !x.is_empty()).unwrap_or("un rival").to_string();
    let mut out = Vec::new();
    let mut unknown = Vec::new();
    for o in opps {
        let Some(style) = o["style"].as_str() else {
            unknown.push(name(o));
            continue;
        };
        let label = style.split(':').next().unwrap_or(style);
        let tip = match label {
            "maníaco" => "sube con muchas manos flojas, así que compensa pagarle más",
            "suelto y pagador" => "paga con demasiado, así que no le farolees y apuesta cuando tengas algo",
            "agresivo" => "sube a menudo sin tener nada fuerte",
            "pasivo" => "casi nunca sube, así que si lo hace suele tener algo",
            "muy cerrado" => "solo entra con manos fuertes, así que respeta sus subidas",
            "sólido" => "juega pocas manos y bien",
            _ => "si sube, suele tenerlo",
        };
        let hands = o["hands"].as_u64().unwrap_or(0);
        out.push(format!("Tengo en cuenta cómo juega {} (visto en {hands} manos): {label}, {tip}.", name(o)));
    }
    match unknown.len() {
        0 => {}
        n if n == opps.len() && n > 1 => out.push("De tus rivales aún sé poco: los trato como jugadores normales.".into()),
        1 => out.push(format!("De {} aún sé poco: lo trato como un jugador normal.", unknown[0])),
        _ => {
            let last = unknown.pop().unwrap();
            out.push(format!("De {} y {last} aún sé poco: los trato como jugadores normales.", unknown.join(", ")));
        }
    }
    out
}

/// Actualiza los perfiles tras una mano terminada. Devuelve uno por jugador.
pub fn learn_from(plan: &Plan, h: &HandIn) -> Result<Value, String> {
    let mut p = h.parse()?;
    learn(plan, &p.hand, &p.shown, &mut p.profiles)?;
    Ok(json!({
        "profiles": p.profiles,
        "styles": p.profiles.iter().map(|x| x.style()).collect::<Vec<_>>(),
    }))
}

/// Acción de un bot de práctica con estilo propio, o de Farol si el estilo es `farol`.
pub fn bot(plan: &Plan, h: &HandIn, style: &str, seed: u64, samples: u32) -> Result<Value, String> {
    if style == "farol" {
        let opts = ThinkOpts { samples, boards: 60, seed, ranges: false, ..Default::default() };
        let d = think_on(plan, h, &opts, &mut Tally::default())?;
        return Ok(json!({ "action": d["action"], "label": d["label"] }));
    }
    let human = Human::by_name(style).ok_or_else(|| format!("no hay ningún bot llamado «{style}»"))?;
    let p = h.parse()?;
    let s = p.state()?;
    if s.over || s.to_act != p.hand.hero {
        return Err("no es el turno de ese bot".into());
    }
    let hole = p.hand.hole.ok_or("faltan las cartas del bot")?;
    let a = human.play(&s, hole, &p.hand.board, &mut Rng::new(seed));
    // Las personas apuestan cantidades redondas.
    let a = match (a, s.legal().raise) {
        (Act::RaiseTo(x), Some((lo, hi))) if x < hi => {
            let step = (p.hand.bb / 2).max(1);
            Act::RaiseTo(((x + step / 2) / step * step).clamp(lo, hi))
        }
        _ => a,
    };
    Ok(json!({ "action": p.act_str(a) }))
}

/// Lo que se ve de una mesa ajena en un momento dado.
#[derive(Clone, Debug, Deserialize)]
pub struct SeenIn {
    /// Mano conocida hasta ahora (al menos el reparto inicial).
    pub hand: HandIn,
    pub board: Vec<String>,
    /// Por asiento: si sigue con cartas (`null`: no se ve bien) y lo que tiene apostado en esta ronda.
    pub in_hand: Vec<Option<bool>>,
    pub bets: Vec<f64>,
    /// Fichas que le quedan a cada uno, si se ven.
    #[serde(default)]
    pub stacks: Vec<Option<f64>>,
    /// Bote total, contando las apuestas de esta ronda.
    #[serde(default)]
    pub pot: Option<f64>,
    /// Quién tiene el turno y cuánto le cuesta seguir, si se sabe.
    #[serde(default)]
    pub to_act: Option<u8>,
    #[serde(default)]
    pub to_call: Option<f64>,
}

/// Completa la lista de acciones de `hand` para que lleve a lo que se ve. `doubt` es lo que ha habido
/// que forzar las lecturas: 0 si todo cuadra, 1 por cada apuesta que falta, 3 por cada una mal leída.
pub fn catch_up(x: &SeenIn) -> Result<Value, String> {
    let p = x.hand.parse()?;
    let s = p.state()?;
    let n = s.n as usize;
    if x.in_hand.len() != n || x.bets.len() != n {
        return Err("hay que indicar todos los asientos".into());
    }
    let street = match x.board.len() {
        0 => 0,
        3 => 1,
        4 => 2,
        5 => 3,
        k => return Err(format!("un tablero no puede tener {k} cartas")),
    };
    let int = |v: f64| (v * p.scale).round() as i32;
    let mask = |what: Option<bool>| (0..n).filter(|&i| x.in_hand[i] == what).fold(0, |m, i| m | bit(i as u8));
    let snap = Snapshot {
        street,
        in_hand: mask(Some(true)),
        unsure: mask(None),
        paid: (0..n).map(|i| x.stacks.get(i).copied().flatten().map(|now| s.total(i as u8) - int(now))).collect(),
        bets: x.bets.iter().map(|&b| int(b)).collect(),
        pot: x.pot.map(int),
        to_act: x.to_act,
        price: x.to_call.map(int),
    };
    let (more, doubt) = infer(&s, &snap)?;
    let mut h = x.hand.clone();
    h.board = x.board.clone();
    h.actions.extend(more.iter().map(|&a| p.act_str(a)));
    Ok(json!({ "hand": h, "added": more.len(), "doubt": (doubt * 100.0).round() / 100.0 }))
}

/// Baraja y reparte: 5 cartas comunes y 2 por jugador.
pub fn deal(players: usize, seed: u64) -> Result<Value, String> {
    if !(2..=MAXP).contains(&players) {
        return Err(format!("la mesa admite de 2 a {MAXP} jugadores"));
    }
    let mut deck = vec![0u8; 5 + 2 * players];
    Rng::new(seed).deal(&mut 0, &mut deck);
    let c: Vec<String> = deck.iter().map(|&c| card_str(c)).collect();
    Ok(json!({ "board": c[..5], "holes": c[5..].chunks(2).collect::<Vec<_>>() }))
}

/// Punto de entrada único: `{"op": "...", ...}` → `{"ok": ...}` o `{"error": "..."}`.
pub fn call(plan: &Plan, request: &str) -> String {
    let run = || -> Result<Value, String> {
        let mut v: Value = serde_json::from_str(request).map_err(|e| format!("petición no válida: {e}"))?;
        let op = v["op"].as_str().unwrap_or_default().to_string();
        let mut take = |k: &str| v.get_mut(k).map(Value::take).unwrap_or(Value::Null);
        fn read<T: serde::de::DeserializeOwned>(v: Value, what: &str) -> Result<T, String> {
            serde_json::from_value(v).map_err(|e| format!("{what} no válido: {e}"))
        }
        let seed = |v: Value| v.as_u64().unwrap_or(1);
        match op.as_str() {
            "view" => view(&read(take("hand"), "mano")?),
            "think" => {
                let opts = match take("opts") {
                    Value::Null => ThinkOpts::default(),
                    o => read(o, "opciones")?,
                };
                think(plan, &read(take("hand"), "mano")?, &opts)
            }
            "learn" => learn_from(plan, &read(take("hand"), "mano")?),
            "bot" => {
                let h = read(take("hand"), "mano")?;
                let style: String = read(take("style"), "estilo")?;
                let samples = take("samples").as_u64().unwrap_or(3000) as u32;
                bot(plan, &h, &style, seed(take("seed")), samples)
            }
            "catch_up" => catch_up(&read(v, "mesa")?),
            "deal" => deal(take("players").as_u64().unwrap_or(0) as usize, seed(take("seed"))),
            "version" => Ok(json!({ "version": env!("CARGO_PKG_VERSION"), "preflop": plan.pre.keys.len(), "postflop": plan.post.keys.len() })),
            _ => Err(format!("operación desconocida: «{op}»")),
        }
    };
    match run() {
        Ok(v) => json!({ "ok": v }),
        Err(e) => json!({ "error": e }),
    }
    .to_string()
}
