//! Herramientas de Farol en la terminal. `farol ayuda` lista las órdenes.

mod bots;
mod charts;
mod kmeans;
mod sim;
mod train;

use farol_core::agent::Settings;
use farol_core::plan::{Plan, Table, K_PRE};
use farol_core::hands::{Buckets, K_POST};
use farol_core::style::Style;
use std::collections::HashMap;

const HELP: &str = "Uso: farol <orden> [--opción valor]

  grupos     --salida grupos.bin                      agrupa las manos por fuerza y potencial
  entrenar   --grupos grupos.bin --salida plan.bin    entrena la estrategia por autojuego
             [--minutos 60] [--epocas 100] [--hilos 4] [--semilla 1]
  tablas     --plan plan.bin                          resume qué juega preflop
             [--jugadores 6 --bb 100 --linea fff]     rejilla de una situación (f tirar, c pagar, r subir, a all-in)
  podar      --plan plan.bin --salida mini.bin        quita las situaciones poco entrenadas
             [--visitas-pre 10 --visitas-post 10]     (mínimo, en potencias de 2)
  simular    --plan plan.bin --mesa farol,amigo,pagador,maniaco,roca,serio
             [--repartos 500 --fichas 100 --simulaciones 2000 --hilos 4 --pronosticos si]
             [--riesgo -2..2 --faroles -1..1 --manos -1..1]   manera de jugar de «farol»
             jugadores: farol, farol-sin-aprender, libro, amigo, pagador, maniaco, roca, serio, azar
";

pub struct Args(HashMap<String, String>);

impl Args {
    fn get(&self, k: &str) -> Option<&str> {
        self.0.get(k).map(|s| s.as_str())
    }
    fn need(&self, k: &str) -> &str {
        self.get(k).unwrap_or_else(|| fail(&format!("falta --{k}")))
    }
    fn num<T: std::str::FromStr>(&self, k: &str, default: T) -> T {
        match self.get(k) {
            None => default,
            Some(v) => v.parse().unwrap_or_else(|_| fail(&format!("--{k} no es un número válido: {v}"))),
        }
    }
}

fn fail(msg: &str) -> ! {
    eprintln!("error: {msg}\n\n{HELP}");
    std::process::exit(2)
}

fn read(path: &str) -> Vec<u8> {
    std::fs::read(path).unwrap_or_else(|e| fail(&format!("no se puede leer {path}: {e}")))
}

fn write(path: &str, data: &[u8]) {
    std::fs::write(path, data).unwrap_or_else(|e| fail(&format!("no se puede escribir {path}: {e}")));
    eprintln!("{path}: {:.2} MB", data.len() as f64 / 1e6);
}

fn load_plan(path: &str) -> Plan {
    Plan::load(&read(path)).unwrap_or_else(|e| fail(&format!("{path}: {e}")))
}

fn empty_plan(buckets: Buckets) -> Plan {
    Plan { buckets, pre: Table::new(K_PRE, vec![], vec![], vec![], vec![]), post: Table::new(K_POST, vec![], vec![], vec![], vec![]) }
}

fn main() {
    let mut it = std::env::args().skip(1);
    let cmd = it.next().unwrap_or_default();
    let mut args = HashMap::new();
    while let Some(k) = it.next() {
        let Some(name) = k.strip_prefix("--") else { fail(&format!("argumento inesperado: {k}")) };
        args.insert(name.to_string(), it.next().unwrap_or_else(|| fail(&format!("--{name} necesita un valor"))));
    }
    let args = Args(args);
    let threads = args.num("hilos", std::thread::available_parallelism().map_or(4, |n| n.get()));
    match cmd.as_str() {
        "grupos" => write(args.need("salida"), &empty_plan(kmeans::build(threads)).save()),
        "entrenar" => {
            let out = args.need("salida").to_string();
            let b = load_plan(args.need("grupos")).buckets;
            let cfg = train::Config {
                threads,
                minutes: args.num("minutos", 60.0),
                epochs: args.num("epocas", 100),
                seed: args.num("semilla", 1),
            };
            train::train(b, &cfg, |plan, epoch| {
                eprintln!("— plan tras la época {epoch}: {} + {} situaciones", plan.pre.keys.len(), plan.post.keys.len());
                write(&out, &plan.save());
                charts::summary(plan);
            });
        }
        "tablas" => {
            let plan = load_plan(args.need("plan"));
            match args.get("linea") {
                Some(line) => charts::grid(&plan, args.num("jugadores", 6), args.num("bb", 100), line.trim_matches('-')),
                None => charts::summary(&plan),
            }
        }
        "podar" => {
            let p = load_plan(args.need("plan"));
            let small = Plan {
                buckets: p.buckets,
                pre: p.pre.pruned(args.num("visitas-pre", 10)),
                post: p.post.pruned(args.num("visitas-post", 10)),
            };
            eprintln!("quedan {} de {} situaciones preflop y {} de {} postflop", small.pre.keys.len(), p.pre.keys.len(), small.post.keys.len(), p.post.keys.len());
            write(args.need("salida"), &small.save());
        }
        "simular" => {
            let plan = load_plan(args.need("plan"));
            let base = Settings::default();
            sim::report(&sim::Match {
                names: args.need("mesa").split(',').map(str::to_string).collect(),
                plan: &plan,
                deals: args.num("repartos", 500),
                depth: args.num("fichas", 100.0),
                cfg: Settings {
                    samples: args.num("simulaciones", 2000),
                    boards: args.num("tableros", 60),
                    book_weight: args.num("peso-libro", base.book_weight),
                    style: Style { risk: args.num("riesgo", 0), bluffs: args.num("faroles", 0), hands: args.num("manos", 0) },
                    ..base
                },
                threads,
                seed: args.num("semilla", 1),
                forecast: args.get("pronosticos") == Some("si"),
            });
        }
        "ayuda" | "" => println!("{HELP}"),
        _ => fail(&format!("orden desconocida: {cmd}")),
    }
}
