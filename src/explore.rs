//! Evaluate independently replayable alternatives in a bounded worker pool.
use crate::{lang, model::*, route};
use serde_json::{Value, json};
use std::thread;

pub fn select(code: &str, id: u64) -> Res<String> {
    if id > 7 {
        return Err("E_VARIANT expected 0..7".into());
    }
    if code.len() > 131072 {
        return Err("E_LIMIT source exceeds 128 KiB".into());
    }
    let mut result = String::new();
    let mut found = false;
    for line in code.trim_start_matches('\u{feff}').lines() {
        if line
            .split('#')
            .next()
            .and_then(|s| s.split_once('='))
            .is_some_and(|(key, _)| key.trim() == "variant")
        {
            if found {
                return Err("E_VARIANT duplicate variant".into());
            }
            found = true;
            result.push_str(&format!("variant = {id}"));
        } else {
            result.push_str(line)
        }
        result.push('\n');
    }
    if !found {
        result.push_str(&format!("variant = {id}\n"))
    }
    Ok(result)
}
fn metric(d: &Design, penalty: u64) -> (u64, u64, u64, u8) {
    let vias = d.routes.values().map(|v| v.vias.len() as u64).sum::<u64>();
    let length = d.routes.values().map(|v| v.length() as u64).sum::<u64>();
    (
        length
            + vias * penalty
            + d.board
                .constraints
                .evaluate(&d.routes)
                .expect("validated")
                .0,
        vias,
        length,
        d.board.variant,
    )
}
// Retain only the most recent successful batch in an MCP process. All
// candidates already passed the complete geometry and connectivity check.
pub struct Batch {
    pub source: String,
    choices: Vec<(Design, Vec<u64>)>,
}
impl Batch {
    pub fn get(&self, id: u64) -> Option<Design> {
        let (design, _) = self
            .choices
            .iter()
            .find(|(d, aliases)| u64::from(d.board.variant) == id || aliases.contains(&id))?;
        let mut selected = design.clone();
        selected.board.variant = id as u8;
        Some(selected)
    }
}
pub fn search(code: &str, count: u64, penalty: u64) -> Res<(Value, Batch)> {
    if code.len() > 131072 {
        return Err("E_LIMIT source exceeds 128 KiB".into());
    }
    if !(1..=8).contains(&count) || penalty > 1_000_000 {
        return Err("E_ARGUMENT count 1..8, via_cost_um 0..1000000".into());
    }
    // IDs 0..3 and 4..7 share placements. Group identical layouts before
    // routing, but keep the two net orderings separate until paths are known.
    let layouts: Vec<_> = (0..count.min(4))
        .map(|id| select(code, id).and_then(|s| lang::parse(&s)))
        .collect();
    let mut pending: Vec<(Board, Vec<u64>)> = vec![];
    let mut failures = vec![];
    let failed = |id: u64, e: &str| {
        let mut f = crate::edit::error(e);
        f["variant"] = json!(id);
        f
    };
    for id in 0..count {
        match &layouts[id as usize % 4] {
            Err(e) => failures.push(failed(id, e)),
            Ok(b) => {
                if let Some((_, alias)) = pending
                    .iter_mut()
                    .find(|(board, _)| (board.variant >= 4) == (id >= 4) && board.parts == b.parts)
                {
                    alias.push(id);
                } else {
                    let mut board = b.clone();
                    board.variant = id as u8;
                    pending.push((board, vec![]));
                }
            }
        }
    }
    let solves = pending.len();
    let workers = thread::available_parallelism()
        .map_or(1, usize::from)
        .min(4)
        .min(solves);
    let mut jobs = thread::scope(|scope| -> Res<Vec<_>> {
        let mut handles = vec![];
        for worker in 0..workers {
            let work = pending.iter().skip(worker).step_by(workers);
            let h = thread::Builder::new()
                .spawn_scoped(scope, move || {
                    work.map(|(board, alias)| {
                        (
                            board.variant as u64,
                            alias,
                            route::solve(board.clone(), None),
                        )
                    })
                    .collect::<Vec<_>>()
                })
                .map_err(|e| format!("E_WORKER {e}"))?;
            handles.push(h);
        }
        let mut results = Vec::new();
        for h in handles {
            results.extend(h.join().map_err(|_| "E_WORKER failed")?)
        }
        Ok(results)
    })?;
    jobs.sort_by_key(|(id, _, _)| *id);
    let mut distinct: Vec<(Design, Vec<u64>)> = vec![];
    for (id, alias, job) in jobs {
        match job {
            Ok(s) => {
                if let Some((_, same)) = distinct
                    .iter_mut()
                    .find(|(d, _)| d.board.parts == s.board.parts && d.routes == s.routes)
                {
                    same.push(id);
                    same.extend(alias);
                    same.sort_unstable();
                } else {
                    distinct.push((s, alias.clone()))
                }
            }
            Err(e) => {
                for i in std::iter::once(&id).chain(alias) {
                    failures.push(failed(*i, &e))
                }
            }
        }
    }
    failures.sort_by_key(|v| v["variant"].as_u64());
    distinct.sort_by_key(|(d, _)| metric(d, penalty));
    let candidates = distinct
        .iter()
        .map(|(d, same)| {
            let (score, vias, length, id) = metric(d, penalty);
            let mut entry = crate::space::metrics(d);
            entry["score_um"] = json!(score);
            entry["variant"] = json!(id);
            debug_assert_eq!(entry["vias"], vias);
            debug_assert_eq!(entry["length_um"], length);
            if !same.is_empty() {
                entry["equivalent"] = json!(same)
            }
            entry
        })
        .collect::<Vec<_>>();
    let pareto = crate::space::front(&candidates)
        .into_iter()
        .map(|i| &candidates[i]["variant"])
        .collect::<Vec<_>>();
    let report = json!({"pareto":pareto,"status":if distinct.is_empty() {"no_candidate"} else {"ranked"},
        "best":distinct.first().map(|(d,_)|d.board.variant),
        "tried":count,"route_solves":solves,"via_cost_um":penalty,"candidates":candidates,"failures":failures,"release":false});
    Ok((
        report,
        Batch {
            source: code.into(),
            choices: distinct,
        },
    ))
}
