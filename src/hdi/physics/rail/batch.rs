//! Partition independent operating points, never a floating-point reduction.
//! Each lane owns its geometry cache. Jobs with thread-local metering stay serial.
use super::*;
use std::time::Duration;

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

fn one(
    b: &Board,
    runs: &[Run],
    case: &Value,
    graphs: &mut Option<Operators>,
    profile: bool,
) -> Sample {
    let start = profile.then(Instant::now);
    let mut timing = Timing {
        start,
        last: start,
        ..Timing::default()
    };
    let q = json!({"conditions":case["conditions"]});
    let result = evaluate(b, runs, &q, None, graphs, &mut timing);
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
    let cpu = budget["logical_cpus"].as_u64().unwrap_or(1);
    let memory = budget["rss_mib"].as_u64().unwrap_or_default() / 1024;
    // Beyond four independent sparse solves, the cold review sweep showed higher
    // time and peak RSS (docs/composition-solver.md).
    (cpu.min(memory).min(4) as usize)
        .min(available)
        .min(cases.len())
        .max(1)
}

fn parallel(b: &Board, runs: &[Run], cases: &[Value], n: usize, profile: bool) -> Res<Vec<Sample>> {
    let solve = |part: &[Value]| {
        let mut graphs = None;
        part.iter()
            .map(|c| one(b, runs, c, &mut graphs, profile))
            .collect::<Vec<_>>()
    };
    std::thread::scope(|scope| {
        let mut handles = Vec::with_capacity(n - 1);
        for i in 1..n {
            let part = &cases[i * cases.len() / n..(i + 1) * cases.len() / n];
            let handle = std::thread::Builder::new()
                .spawn_scoped(scope, move || solve(part))
                .map_err(|e| format!("E_RAIL worker: {e}"))?;
            handles.push(handle);
        }
        // The caller is a worker too. Join in input order. Domain errors stay
        // with their row until the existing sequential policy checks reach it.
        let mut result = solve(&cases[..cases.len() / n]);
        for handle in handles {
            result.extend(handle.join().map_err(|_| "E_RAIL worker panic")?);
        }
        Ok(result)
    })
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
    let ready = if count > 1 {
        parallel(b, runs, cases, count, profile)?
    } else {
        Vec::new()
    };
    let mut graphs = None;
    let serial = cases
        .iter()
        .take(if count == 1 { cases.len() } else { 0 })
        .map(move |case| one(b, runs, case, &mut graphs, profile));
    Ok((count, ready.into_iter().chain(serial)))
}

#[cfg(test)]
mod tests {
    use super::*;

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
