//! Partition independent operating points, never a floating-point reduction.
//! Lanes share only immutable conductor graphs. Jobs with thread-local metering stay serial.
use super::*;
use std::ops::Range;
use std::sync::{Arc, Mutex, Weak};
use std::time::Duration;

type Networks = Map<(i32, usize, String), Weak<Net>>;

// Electrical topology depends only on these immutable inputs, the net name
// and the two mesh parameters. A weak index never pins an unused mesh.
pub(in crate::hdi) struct Scope<'a> {
    board: &'a Board,
    runs: &'a [Run],
    nets: Mutex<Networks>,
    pub(super) heat: crate::physics::HeatPool,
}

impl<'a> Scope<'a> {
    pub(in crate::hdi) fn new(board: &'a Board, runs: &'a [Run]) -> Self {
        Self {
            board,
            runs,
            nets: Mutex::default(),
            heat: crate::physics::HeatPool::default(),
        }
    }

    pub(in crate::hdi) fn design(&self) -> (&'a Board, &'a [Run]) {
        (self.board, self.runs)
    }

    pub(super) fn drive(&self, name: &str, m: &Mesh) -> Res<Driven> {
        let id = (m.pitch, m.refine, name.to_owned());
        let mut nets = self.nets.lock().map_err(|_| "E_RAIL assembly panic")?;
        let graph = match nets.get(&id).and_then(Weak::upgrade) {
            Some(graph) => graph,
            None => {
                nets.retain(|_, n| n.strong_count() > 0);
                let graph = Arc::new(Net::assemble(self.board, self.runs, name, m)?);
                nets.insert(id, Arc::downgrade(&graph));
                graph
            }
        };
        drop(nets);
        Ok(Driven {
            rhs: vec![0.; graph.rhs.len()],
            graph,
        })
    }

    pub(in crate::hdi) fn audit(&self, q: &Value) -> V {
        evaluate(self, q, None, &mut None, &mut Timing::default())
    }
}

#[derive(Default)]
pub(super) struct Timing {
    start: Option<Instant>,
    last: Option<Instant>,
    phases: Map<&'static str, Duration>,
    pcg: Duration,
}

impl Timing {
    pub(super) fn mark(&mut self, phase: &'static str) {
        if let Some(last) = &mut self.last {
            let now = Instant::now();
            *self.phases.entry(phase).or_default() += now.duration_since(*last);
            *last = now;
        }
    }

    pub(super) fn iterations(&mut self) -> Option<&mut Duration> {
        self.start.map(|_| &mut self.pcg)
    }

    fn finish(mut self) -> Option<Value> {
        let start = self.start?;
        self.mark("update");
        let mut row =
            json!({"total":start.elapsed().as_micros(),"electrical_pcg":self.pcg.as_micros()});
        for (key, time) in self.phases {
            row[key] = json!(time.as_micros());
        }
        Some(row)
    }
}

pub(in crate::hdi) type Sample = (V, Option<Value>);

fn one(scope: &Scope<'_>, case: &Value, graphs: &mut Option<Operators>, profile: bool) -> Sample {
    let start = profile.then(Instant::now);
    let mut timing = Timing {
        start,
        last: start,
        ..Timing::default()
    };
    let q = json!({"conditions":case["conditions"]});
    let result = evaluate(scope, &q, None, graphs, &mut timing);
    (result, timing.finish())
}

fn lanes(budget: &Value, cases: &[Value], available: usize) -> usize {
    // A scheduling allowance, not a hard RSS limit. Adaptive volume grids have
    // different memory scaling. Keep those and unbudgeted callers serial.
    if crate::job::metered()
        || cases
            .iter()
            .any(|c| c["conditions"]["heat_model"] == "refined")
    {
        return 1;
    }
    capacity(budget, 1024, available).min(cases.len()).max(1)
}

fn capacity(budget: &Value, mib: u64, available: usize) -> usize {
    if crate::job::metered() {
        return 1;
    }
    let cpu = budget["logical_cpus"].as_u64().unwrap_or(1);
    let memory = budget["rss_mib"].as_u64().unwrap_or_default() / mib;
    // Beyond four independent sparse solves, the cold review sweep showed higher
    // time and peak RSS (docs/composition-solver.md).
    (cpu.min(memory).min(4) as usize).min(available).max(1)
}

fn parallel<T: Send>(
    len: usize,
    n: usize,
    solve: impl Fn(Range<usize>) -> Vec<T> + Sync,
) -> Res<Vec<T>> {
    if n == 1 {
        return Ok(solve(0..len));
    }
    let solve = &solve;
    std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(n - 1);
        for i in 1..n {
            let part = i * len / n..(i + 1) * len / n;
            let handle = std::thread::Builder::new()
                .spawn_scoped(scope, move || solve(part))
                .map_err(|e| format!("E_RAIL worker: {e}"))?;
            handles.push(handle);
        }
        let mut result = solve(0..len / n);
        for handle in handles {
            result.extend(handle.join().map_err(|_| "E_RAIL worker panic")?);
        }
        Ok(result)
    })
}

// Solve at most one wave ahead of a stop decision. Return domain errors
// as row data until consumed in declaration order. A metered caller never
// transfers work away from its thread-local counter.
pub(in crate::hdi) fn ordered<T: Send>(
    budget: &Value,
    refined: bool,
    indices: &[usize],
    solve: impl Fn(usize) -> T + Sync,
    mut accept: impl FnMut(usize, T) -> Res<bool>,
) -> Res<bool> {
    let n = capacity(
        budget,
        if refined { 2048 } else { 1024 },
        std::thread::available_parallelism().map_or(1, usize::from),
    );
    for wave in indices.chunks(n) {
        let answers = parallel(wave.len(), wave.len(), |range| {
            range.map(|j| solve(wave[j])).collect()
        })?;
        for (&i, answer) in wave.iter().zip(answers) {
            if !accept(i, answer)? {
                return Ok(false);
            }
        }
    }
    Ok(true)
}

pub(in crate::hdi) fn schedule<'a>(
    b: &'a Board,
    runs: &'a [Run],
    cases: &'a [Value],
    budget: &Value,
    reuse: bool,
    profile: bool,
) -> Res<(usize, impl Iterator<Item = Sample> + 'a)> {
    let count = if reuse {
        0
    } else {
        lanes(
            budget,
            cases,
            std::thread::available_parallelism().map_or(1, usize::from),
        )
    };
    let scope = Scope::new(b, runs);
    let ready = if count > 1 {
        parallel(cases.len(), count, |range| {
            let mut graphs = None;
            cases[range]
                .iter()
                .map(|c| one(&scope, c, &mut graphs, profile))
                .collect()
        })?
    } else {
        Vec::new()
    };
    let mut graphs = None;
    let serial = cases
        .iter()
        .take(if count == 1 { cases.len() } else { 0 })
        .map(move |case| one(&scope, case, &mut graphs, profile));
    Ok((count, ready.into_iter().chain(serial)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ordered_stops_at_first_domain_failure_and_respects_memory() {
        use std::sync::atomic::{AtomicUsize, Ordering};
        let budget = json!({"logical_cpus":8,"rss_mib":4096});
        assert_eq!(capacity(&budget, 2048, 16), 2);
        assert_eq!(capacity(&budget, 2048, 1), 1);
        assert_eq!(capacity(&json!({"logical_cpus":8}), 2048, 16), 1);
        let calls = AtomicUsize::new(0);
        let mut visited = vec![];
        let ok = ordered(
            &budget,
            true,
            &[5, 2, 3, 0],
            |i| {
                calls.fetch_add(1, Ordering::Relaxed);
                if i == 2 { Err("later error") } else { Ok(i) }
            },
            |i, answer| {
                assert_eq!(answer, Ok(i));
                visited.push(i);
                Ok(false)
            },
        )
        .unwrap();
        assert!(!ok);
        assert_eq!(visited, [5]);
        assert!((1..=2).contains(&calls.load(Ordering::Relaxed)));
        let mut order = vec![];
        assert!(
            ordered(
                &budget,
                false,
                &[4, 1, 7, 0, 3],
                |i| i * 2,
                |i, y| {
                    order.push((i, y));
                    Ok(true)
                }
            )
            .unwrap()
        );
        assert_eq!(order, [(4, 8), (1, 2), (7, 14), (0, 0), (3, 6)]);
    }

    #[test]
    fn bound_lanes_by_resources_and_heat_model() {
        let mut cases = vec![json!({"conditions":{}}); 12];
        let cap = json!({"logical_cpus":16,"rss_mib":16384});
        assert_eq!(lanes(&cap, &cases, 32), 4);
        assert_eq!(lanes(&cap, &cases, 3), 3);
        assert_eq!(lanes(&cap, &cases[..2], 16), 2);
        for missing in [
            json!({}),
            json!({"logical_cpus":8}),
            json!({"rss_mib":4096}),
        ] {
            assert_eq!(lanes(&missing, &cases, 16), 1);
        }
        assert_eq!(
            lanes(&json!({"logical_cpus":2,"rss_mib":8192}), &cases, 16),
            2
        );
        assert_eq!(
            lanes(&json!({"logical_cpus":8,"rss_mib":4095}), &cases, 16),
            3
        );
        cases[5]["conditions"]["heat_model"] = json!("refined");
        assert_eq!(lanes(&cap, &cases, 16), 1);
    }
}
