//! Construye los grupos de manos del flop y del turn (k-medias sobre la distribución de fuerza).

use farol_core::cards::N_COMBOS;
use farol_core::eval::Eval;
use farol_core::hands::*;
use farol_core::rng::Rng;
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Mutex;

fn kmeans(data: &[Feature], k: usize, iters: usize, seed: u64) -> Vec<Feature> {
    let mut rng = Rng::new(seed);
    // Semillas repartidas (k-medias++).
    let mut centers = vec![data[rng.below(data.len() as u32) as usize]];
    let mut d = vec![f32::MAX; data.len()];
    while centers.len() < k {
        let c = *centers.last().unwrap();
        let mut total = 0.0f64;
        for (x, di) in data.iter().zip(d.iter_mut()) {
            let e: f32 = (0..NF).map(|i| (x[i] - c[i]).powi(2)).sum();
            *di = di.min(e);
            total += *di as f64;
        }
        let mut t = rng.f32() as f64 * total;
        let pick = d.iter().position(|&x| {
            t -= x as f64;
            t <= 0.0
        });
        centers.push(data[pick.unwrap_or(0)]);
    }
    for _ in 0..iters {
        let mut sum = vec![[0f64; NF]; k];
        let mut n = vec![0u32; k];
        for x in data {
            let c = nearest(&centers, x);
            n[c] += 1;
            for i in 0..NF {
                sum[c][i] += x[i] as f64;
            }
        }
        for c in 0..k {
            if n[c] > 0 {
                centers[c] = std::array::from_fn(|i| (sum[c][i] / n[c] as f64) as f32);
            } else {
                centers[c] = data[rng.below(data.len() as u32) as usize];
            }
        }
    }
    centers.sort_by(|a, b| mean_strength(a).total_cmp(&mean_strength(b)));
    centers
}

fn parallel<T: Send>(n: usize, threads: usize, f: impl Fn(usize) -> T + Sync) -> Vec<T> {
    let next = AtomicUsize::new(0);
    let out = Mutex::new(Vec::with_capacity(n));
    std::thread::scope(|s| {
        for _ in 0..threads {
            s.spawn(|| loop {
                let i = next.fetch_add(1, Ordering::Relaxed);
                if i >= n {
                    break;
                }
                let x = f(i);
                out.lock().unwrap().push((i, x));
            });
        }
    });
    let mut v = out.into_inner().unwrap();
    v.sort_by_key(|x| x.0);
    v.into_iter().map(|x| x.1).collect()
}

pub fn build(threads: usize) -> Buckets {
    let ev = Eval::get();
    let idx = FlopIndex::get();

    eprintln!("Flop: distribución de fuerza en los {} flops distintos…", idx.canon.len());
    let flops: Vec<Vec<Option<Feature>>> = parallel(idx.canon.len(), threads, |i| {
        let h = flop_histogram(ev, idx.canon[i]);
        (0..N_COMBOS).map(|c| h.feature(c)).collect()
    });
    let mut rng = Rng::new(1);
    let mut sample = Vec::new();
    for (i, f) in flops.iter().enumerate() {
        for _ in 0..idx.weight[i] as usize * 12 {
            if let Some(x) = f[rng.below(N_COMBOS as u32) as usize] {
                sample.push(x);
            }
        }
    }
    let centers = kmeans(&sample, K_POST, 40, 2);
    let flop: Vec<Vec<u8>> = parallel(flops.len(), threads, |i| {
        flops[i].iter().map(|f| f.map_or(DEAD, |f| nearest(&centers, &f) as u8)).collect()
    });

    eprintln!("Turn: muestra de tableros…");
    let turns: Vec<Vec<Feature>> = parallel(6000, threads, |i| {
        let mut rng = Rng::new(1000 + i as u64);
        let mut b = [0u8; 4];
        rng.deal(&mut 0, &mut b);
        let h = turn_histogram(ev, b);
        (0..50).filter_map(|_| h.feature(rng.below(N_COMBOS as u32) as usize)).collect()
    });
    let sample: Vec<Feature> = turns.into_iter().flatten().collect();
    let turn = kmeans(&sample, K_POST, 40, 3);

    for (name, c) in [("flop", &centers), ("turn", &turn)] {
        let m: Vec<String> = c.iter().map(|f| format!("{:.2}", mean_strength(f))).collect();
        eprintln!("Fuerza media por grupo ({name}): {}", m.join(" "));
    }
    Buckets { flop: flop.concat(), turn }
}
